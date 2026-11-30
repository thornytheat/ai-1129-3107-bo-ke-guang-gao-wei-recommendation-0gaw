"""净触达整组规划的应用服务与复核回放。

``plan_bundle`` 接当前流水线的放行结论与最新重合证据，产出可购买档位组；
``replay_bundle`` 只依赖复核单里冻结的证据原样重算，复现当时的档位组合与净触达。
"""
from .contracts import BundleItem, BundlePlan
from .feed import parse_overlap_feed
from .optimizer import _normalize_weights, build_candidates, pacing_allowance, solve
from .reach import marginal_reach, union_reach


def _snapshot_stamp(view):
    return getattr(view, 'stamp', None)


def plan_bundle(request, view, eligible, feed, weights=None):
    """对一张投放单产出整组购买方案。"""
    brief = request.campaign_brief
    budget = pacing_allowance(brief)
    candidates, missing = build_candidates(eligible, feed, brief['max_repeats'])

    units, score, net, completions, spent, solve_trace = solve(candidates, budget, feed, weights)
    selected_ids = [c.slot_id for c, n in zip(candidates, units) if n]

    items = []
    chosen_so_far = []
    # 按确定性槽位顺序展开，叠买的第 2 次及以后边际净触达为 0。
    for candidate, n in zip(candidates, units):
        if n == 0:
            continue
        add_reach = marginal_reach(feed, chosen_so_far, candidate.slot_id)
        item = BundleItem(
            candidate.slot_id, candidate.group, n, candidate.unit_cost_cents,
            n * candidate.unit_cost_cents, candidate.listeners,
            candidate.completion_rate, n * candidate.completions_per_unit,
            add_reach, {'revision': candidate.revision,
                        'max_units_allowed': candidate.max_units,
                        'gross_reach_listeners': candidate.listeners})
        items.append(item)
        chosen_so_far.append(candidate.slot_id)

    gross = sum(item.gross_listeners for item in items)
    # 防御性守恒：净触达必须不超过毛触达，且费用不得突破余款。
    if net > gross or spent > budget or any(item.charge_cents < 0 for item in items):
        raise ValueError('整组方案违反费用或触达守恒')
    if net != union_reach(feed, selected_ids):
        raise ValueError('净触达复核不一致')

    # 单档费用本身就超过整期余款：任何组合都无法购买，区别于“买完余款不足”。
    unaffordable = tuple(sorted(
        c.slot_id for c in candidates
        if c.slot_id not in selected_ids and c.unit_cost_cents > budget))

    # 权重以归一化后的实际口径记录，避免引用易变的默认值。
    reach_w, comp_w = _normalize_weights(weights)
    objective = {
        'weights': {'reach': round(reach_w, 6), 'completion': round(comp_w, 6)},
        'reach_normalized': round(net / solve_trace['reach_ref'], 6)
        if solve_trace['reach_ref'] else 0.0,
        'completion_normalized': round(completions / solve_trace['completion_ref'], 6)
        if solve_trace['completion_ref'] else 0.0,
    }

    evidence = {
        'solver': solve_trace['solver'],
        'enumerated_combos': solve_trace['enumerated_combos'],
        'reach_ref_listeners': solve_trace['reach_ref'],
        'completion_ref': solve_trace['completion_ref'],
        'pacing_allowance_cents': budget,
        # 冻结当次考虑过的全部档位证据（含未购项），回放才能重建同一候选集。
        'overlap_feed': feed.as_receipt(),
        'snapshot_stamp': _snapshot_stamp(view),
        'missing_overlap_evidence': list(missing),
        'budget_source': 'campaign_pacing_allowance',
    }
    return BundlePlan(tuple(items), budget, spent, budget - spent, gross, net,
                      completions, score, objective,
                      tuple(c.slot_id for c in candidates),
                      unaffordable, evidence)


def replay_bundle(archived_receipt, request, view, eligible, weights=None):
    """用复核单冻结的重合证据回放，校验可复现性。

    若当前上游证据版本与存档不同，调用方应通过 ``stale`` 字段感知并重算，
    而不是让复核结果被新数据悄悄改写。
    """
    frozen = parse_overlap_feed(archived_receipt['evidence']['overlap_feed'])
    plan = plan_bundle(request, view, eligible, frozen, weights)
    receipt = plan.as_receipt()
    reproducible = (
        [item['id'] for item in receipt['bundle']]
        == [item['id'] for item in archived_receipt['bundle']]
        and [item['units'] for item in receipt['bundle']]
        == [item['units'] for item in archived_receipt['bundle']]
        and receipt['net_reach_listeners'] == archived_receipt['net_reach_listeners']
        and receipt['expected_completions'] == archived_receipt['expected_completions']
        and receipt['spent_cents'] == archived_receipt['spent_cents']
    )
    return {
        'reproduced': reproducible,
        'archived_feed_version': frozen.feed_version,
        'archived_feed_stamp': frozen.stamp,
        'replayed_receipt': receipt,
        'archived_receipt': archived_receipt,
    }


def feed_staleness(archived_receipt, current_feed):
    """对比存档证据与当前上游证据，判断是否需要重算。"""
    frozen_stamp = archived_receipt['evidence']['overlap_feed']['stamp']
    return {'stale': frozen_stamp != current_feed.stamp,
            'archived_stamp': frozen_stamp,
            'current_stamp': current_feed.stamp,
            'archived_feed_version': archived_receipt['evidence']['overlap_feed']['feed_version'],
            'current_feed_version': current_feed.feed_version}
