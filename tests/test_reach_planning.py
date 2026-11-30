"""净触达整组规划的边界与回归测试。

用小型可控的听众集合精确手算净触达，覆盖：去重口径、跨节目换档、叠买、
费用守恒、证据版本化、复核回放与上游更新重算、精确/贪心求解一致性。
"""
from copy import deepcopy

import pytest

from podslots.reach_planning.contracts import OverlapFeed
from podslots.reach_planning.feed import parse_overlap_feed
from podslots.reach_planning.reach import union_reach, marginal_reach
from podslots.reach_planning.optimizer import (
    build_candidates, pacing_allowance, solve, solve_exact, solve_greedy,
    combo_size, EXACT_COMBO_LIMIT, Candidate,
)
from podslots.reach_planning.service import plan_bundle, replay_bundle, feed_staleness
from podslots.sponsor_exclusion.contracts import PlacementDecision


def _ids(prefix, start, stop):
    return [f'{prefix}-{i:03d}' for i in range(start, stop)]


def _decision(slot_id, group, listeners, charge, completion, frequency=0, revision=1):
    return PlacementDecision(
        key=slot_id, title=f'{slot_id} 口播', revision=revision, group=group,
        reasons=(), relevance=0.5,
        business_row={'id': slot_id, 'listeners': listeners, 'frequency': frequency,
                      'cpm': 1000, 'completion': completion, 'samples': 100,
                      'hours': 24, 'topics': ['x'], 'neighbors': []},
        evidence={'charge_cents': charge, 'conservative_completion': completion,
                  'matched_audience': ['x'], 'paced_limit_cents': 0})


class _View:
    stamp = 'snapshot-stamp-1'


# S1/S2 同节目高重合（共享 b 的 10 人），C1/C2 跨节目低重合（仅共享 x、y 两人）。
def make_feed():
    payload = {
        'feed_version': 'ov-test-1', 'generated_at': '2026-11-29T08:00:00+08:00',
        'dedupe_mode': 'exact',
        'audiences': [
            {'id': 'S1', 'group': '同节目', 'total_listeners': 20,
             'listener_ids': _ids('s1', 0, 20)},
            {'id': 'S2', 'group': '同节目', 'total_listeners': 15,
             'listener_ids': [*_ids('s1', 0, 10), *_ids('s2', 10, 15)]},
            {'id': 'C1', 'group': '节目甲', 'total_listeners': 10,
             'listener_ids': ['x', 'y', *_ids('c1', 0, 8)]},
            {'id': 'C2', 'group': '节目乙', 'total_listeners': 10,
             'listener_ids': ['x', 'y', *_ids('c2', 0, 8)]},
        ],
        'edges': [
            {'left': 'S1', 'right': 'S2', 'shared_listeners': 10},
            {'left': 'C1', 'right': 'C2', 'shared_listeners': 2},
        ],
    }
    return parse_overlap_feed(payload)


def make_eligible():
    class _Eligible:
        admitted = (
            _decision('S1', '同节目', 20, 1000, 0.8),
            _decision('S2', '同节目', 15, 1000, 0.8),
            _decision('C1', '节目甲', 10, 1000, 0.8),
            _decision('C2', '节目乙', 10, 1000, 0.8),
        )
        rejected = ()
    return _Eligible()


def make_brief(budget=2000, max_repeats=2):
    # 让节奏余款恰好等于给定 budget：accrued-spent 钳制到 budget。
    return {'budget': budget, 'spent': 0, 'percent': 100,
            'max_repeats': max_repeats, 'hours': 72,
            'category': '测试', 'audience': ['x']}


class _Request:
    def __init__(self, brief):
        self.campaign_brief = brief


# ---------- 证据加载与校验 ----------

def test_feed_stamp_is_content_addressable():
    first = make_feed()
    again = make_feed()
    assert first.stamp == again.stamp
    changed = parse_overlap_feed({**deepcopy(first.as_receipt()),
                                  'feed_version': 'ov-test-2'})
    assert changed.stamp != first.stamp


def test_feed_rejects_unknown_edge_slot():
    payload = make_feed().as_receipt()
    payload['edges'].append({'left': 'S1', 'right': 'GHOST', 'shared_listeners': 1})
    with pytest.raises(ValueError, match='未知档位'):
        parse_overlap_feed(payload)


def test_feed_rejects_shared_exceeding_smaller_audience():
    payload = make_feed().as_receipt()
    payload['edges'] = [{'left': 'S1', 'right': 'S2', 'shared_listeners': 99}]
    with pytest.raises(ValueError, match='超过较小档位'):
        parse_overlap_feed(payload)


def test_exact_feed_requires_full_listener_ids():
    payload = make_feed().as_receipt()
    payload['audiences'][0].pop('listener_ids')
    with pytest.raises(ValueError, match='listener_ids'):
        parse_overlap_feed(payload)


# ---------- 净触达口径 ----------

def test_union_dedupes_same_listener_once():
    feed = make_feed()
    # S1∪S2：20+15-10=25；C1∪C2：10+10-2=18
    assert union_reach(feed, ['S1', 'S2']) == 25
    assert union_reach(feed, ['C1', 'C2']) == 18
    assert union_reach(feed, ['S1', 'S1']) == 20  # 集合语义，重复不重算


def test_marginal_reach_reflects_overlap_and_repeat_buy():
    feed = make_feed()
    assert marginal_reach(feed, ['S1'], 'S2') == 5   # 同节目高重合，只新增 5 人
    assert marginal_reach(feed, ['C1'], 'C2') == 8   # 跨节目低重合，新增 8 人
    assert marginal_reach(feed, ['S1'], 'S1') == 0   # 叠买无新听众


def test_pairwise_mode_matches_inclusion_exclusion():
    payload = make_feed().as_receipt()
    payload['dedupe_mode'] = 'pairwise'
    for audience in payload['audiences']:
        audience.pop('listener_ids')
    feed = parse_overlap_feed(payload)
    assert feed.dedupe_mode == 'pairwise'
    assert union_reach(feed, ['S1', 'S2']) == 25
    assert union_reach(feed, ['C1', 'C2', 'S1']) == 10 + 10 + 20 - 2


# ---------- 规划与费用守恒 ----------

def test_plan_never_exceeds_pacing_allowance():
    feed = make_feed()
    brief = make_brief(budget=2500)
    plan = plan_bundle(_Request(brief), _View(), make_eligible(), feed)
    receipt = plan.as_receipt()
    assert receipt['spent_cents'] <= receipt['budget_cents'] == 2500
    assert receipt['spent_cents'] == sum(i['charge_cents'] for i in receipt['bundle'])
    assert receipt['remaining_cents'] == receipt['budget_cents'] - receipt['spent_cents']


def test_pacing_allowance_matches_hard_rule():
    brief = {'budget': 160000, 'spent': 330000, 'percent': 75,
             'max_repeats': 3, 'hours': 72, 'category': '鞋履', 'audience': ['城市跑步']}
    # 与 sponsor_exclusion.rules.screen 同一口径：min(budget, 87%*total - spent)
    total = brief['spent'] + brief['budget']
    expected = max(0, min(brief['budget'], 87 * total // 100 - brief['spent']))
    assert pacing_allowance(brief) == expected


def test_reach_weight_prefers_cross_show_switch():
    # 构造两组二选一的二档组合：同节目高重合 vs 跨节目低重合，单档同价。
    payload = {
        'feed_version': 'ov-switch-1', 'generated_at': '2026-11-29T08:00:00+08:00',
        'dedupe_mode': 'exact',
        'audiences': [
            {'id': 'H1', 'group': '同节目', 'total_listeners': 5,
             'listener_ids': _ids('h', 0, 5)},
            {'id': 'H2', 'group': '同节目', 'total_listeners': 6,
             'listener_ids': [*_ids('h', 0, 5), 'H2-ONLY']},          # 重合 5，并集仅 6
            {'id': 'L1', 'group': '节目甲', 'total_listeners': 10,
             'listener_ids': ['z', *_ids('l1', 0, 9)]},
            {'id': 'L2', 'group': '节目乙', 'total_listeners': 10,
             'listener_ids': ['z', *_ids('l2', 0, 9)]},              # 仅重合 1，并集 19
        ],
        'edges': [{'left': 'H1', 'right': 'H2', 'shared_listeners': 5},
                  {'left': 'L1', 'right': 'L2', 'shared_listeners': 1}],
    }
    feed = parse_overlap_feed(payload)

    class _Elig:
        admitted = (
            _decision('H1', '同节目', 5, 1000, 0.8),
            _decision('H2', '同节目', 6, 1000, 0.8),
            _decision('L1', '节目甲', 10, 1000, 0.8),
            _decision('L2', '节目乙', 10, 1000, 0.8),
        )
        rejected = ()

    brief = make_brief(budget=2000)  # 只够买两档
    plan = plan_bundle(_Request(brief), _View(), _Elig(), feed,
                       {'reach': 1.0, 'completion': 0.0})
    picked = {item.slot_id for item in plan.items}
    # 同节目组合并集 11，跨节目组合并集 19：净触达最大化应换到跨节目两档。
    assert picked == {'L1', 'L2'}
    assert plan.net_reach == 19
    assert plan.gross_reach == 20 and plan.net_reach < plan.gross_reach


def test_completion_weight_allows_repeat_buy_with_zero_marginal_reach():
    feed = make_feed()
    brief = make_brief(budget=3000, max_repeats=3)
    plan = plan_bundle(_Request(brief), _View(), make_eligible(), feed,
                       {'reach': 0.0, 'completion': 1.0})
    # 完播导向下允许叠买；同一档位第 2 次及以后购买的边际净触达必须为 0。
    counts = {}
    for item in plan.items:
        counts[item.slot_id] = item.units
    assert any(n > 1 for n in counts.values())
    repeated = next(slot for slot, n in counts.items() if n > 1)
    assert marginal_reach(feed, [repeated], repeated) == 0
    # 预计完播 = Σ 次数 × round(听众数 × 完播率)，逐行可复算。
    assert plan.expected_completions == sum(
        item.units * item.expected_completions // item.units for item in plan.items)
    assert plan.expected_completions == sum(
        item.units * int(item.gross_listeners * item.completion_rate + 0.5)
        for item in plan.items)


def test_repeat_buy_respects_frequency_cap():
    feed = make_feed()
    eligible = make_eligible()
    brief = make_brief(budget=9000, max_repeats=2)  # cap = max_repeats - frequency
    candidates, _ = build_candidates(eligible, feed, brief['max_repeats'])
    assert all(c.max_units == brief['max_repeats'] for c in candidates)
    # 即便预算充足，也不会超过每档 cap。
    plan = plan_bundle(_Request(brief), _View(), eligible, feed,
                       {'reach': 0.0, 'completion': 1.0})
    for item in plan.items:
        assert item.units <= item.evidence['max_units_allowed']


def test_missing_overlap_evidence_excludes_slot_explicitly():
    feed = make_feed()
    eligible = make_eligible()
    brief = make_brief()
    # 构造一个没有重合证据的额外合格档位。
    extra = _decision('NO-EVIDENCE', '神秘节目', 5, 500, 0.7)
    eligible.admitted = eligible.admitted + (extra,)
    plan = plan_bundle(_Request(brief), _View(), eligible, feed)
    assert plan.evidence['missing_overlap_evidence'] == ['NO-EVIDENCE']
    assert all(item.slot_id != 'NO-EVIDENCE' for item in plan.items)


def test_listener_count_mismatch_is_rejected_not_silently_rounded():
    feed = make_feed()
    eligible = make_eligible()
    bad = _decision('S1', '同节目', 21, 1000, 0.8)  # 证据里 S1 是 20
    eligible.admitted = (bad,) + eligible.admitted[1:]
    with pytest.raises(ValueError, match='听众量与重合证据不一致'):
        plan_bundle(_Request(make_brief()), _View(), eligible, feed)


# ---------- 求解器：精确与贪心 ----------

def test_exact_and_greedy_agree_on_small_instance():
    feed = make_feed()
    eligible = make_eligible()
    brief = make_brief(budget=2500)
    candidates, _ = build_candidates(eligible, feed, brief['max_repeats'])
    budget = pacing_allowance(brief)
    exact = solve_exact(candidates, budget, feed, 0.6, 0.4)
    greedy = solve_greedy(candidates, budget, feed, 0.6, 0.4)
    assert exact[:4] == greedy[:4]  # 单位、分数、净触达、完播一致


def test_solver_selection_threshold_is_deterministic():
    feed = make_feed()
    candidates, _ = build_candidates(make_eligible(), feed, 2)
    small = solve(candidates, 2000, feed)[5]['solver']
    assert small == 'exact_enumeration'
    # 人造一个超出枚举上限的候选规模，验证回落到贪心且仍给可行解。
    big = tuple(Candidate(f'X{i}', 'g', 1, 100, 1000, 0.5, 40) for i in range(12))
    assert combo_size(big, 4000) > EXACT_COMBO_LIMIT
    units, score, net, completions, spent, trace = solve(big, 4000, feed)
    assert trace['solver'] == 'greedy_coverage'
    assert spent <= 4000


# ---------- 复核回放与上游更新 ----------

def test_replay_reproduces_bundle_and_net_reach():
    feed = make_feed()
    brief = make_brief()
    plan = plan_bundle(_Request(brief), _View(), make_eligible(), feed)
    archived = plan.as_receipt()
    outcome = replay_bundle(archived, _Request(brief), _View(), make_eligible())
    assert outcome['reproduced'] is True
    assert outcome['replayed_receipt']['net_reach_listeners'] == archived['net_reach_listeners']
    assert ([i['id'] for i in outcome['replayed_receipt']['bundle']]
            == [i['id'] for i in archived['bundle']])


def test_replay_uses_frozen_evidence_even_when_upstream_changes():
    feed = make_feed()
    brief = make_brief()
    archived = plan_bundle(_Request(brief), _View(), make_eligible(), feed).as_receipt()
    # 上游更新：改一个听众并升版本，内容指纹随之变化。
    updated_payload = feed.as_receipt()
    updated_payload['feed_version'] = 'ov-test-2'
    c1 = next(a for a in updated_payload['audiences'] if a['id'] == 'C1')
    c1['listener_ids'] = sorted(set(c1['listener_ids']) - {c1['listener_ids'][0]} | {'NEW'})
    current = parse_overlap_feed(updated_payload)
    staleness = feed_staleness(archived, current)
    assert staleness['stale'] is True
    # 复核仍用冻结证据，结果不变。
    outcome = replay_bundle(archived, _Request(brief), _View(), make_eligible())
    assert outcome['reproduced'] is True
    assert outcome['archived_feed_stamp'] == archived['evidence']['overlap_feed']['stamp']


def test_input_order_does_not_change_plan():
    feed = make_feed()
    eligible = make_eligible()
    brief = make_brief()
    first = plan_bundle(_Request(brief), _View(), eligible, feed)
    flipped = make_eligible()
    flipped.admitted = tuple(reversed(eligible.admitted))
    second = plan_bundle(_Request(brief), _View(), flipped, feed)
    assert first.as_receipt() == second.as_receipt()
