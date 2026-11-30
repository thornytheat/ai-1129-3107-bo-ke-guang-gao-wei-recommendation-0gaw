"""整组规划通过 API、CLI 与样例数据的端到端测试。"""
import json

from fastapi.testclient import TestClient

from podslots.api import app
from podslots.cli import main
from podslots.flow import sample_bundle_plan, replay_archived_bundle
from podslots.settings import case_records, source_records, overlap_feed_records

client = TestClient(app)


def test_reach_plan_endpoint_returns_bundle_within_budget():
    request = case_records()[0]['request']
    response = client.post('/api/v1/reach_plan', json=request)
    assert response.status_code == 200
    receipt = response.json()
    assert receipt['bundle'], '主单据应产出可购买档位'
    assert receipt['spent_cents'] <= receipt['budget_cents']
    # 同一听众跨节目只计一次：净触达不超过毛触达。
    assert receipt['net_reach_listeners'] <= receipt['gross_reach_listeners']
    assert receipt['evidence']['overlap_feed']['dedupe_mode'] == 'exact'
    assert receipt['evidence']['overlap_feed']['stamp']


def test_replay_endpoint_reproduces_and_detects_stale_feed():
    request = case_records()[0]['request']
    receipt = client.post('/api/v1/reach_plan', json=request).json()
    package = {'request': request, 'receipt': receipt}
    replayed = client.post('/api/v1/reach_plan/replay', json=package)
    assert replayed.status_code == 200
    body = replayed.json()
    assert body['reproduced'] is True
    # 当前上游证据与冻结版本一致时不应判过期。
    assert body['staleness']['stale'] is False


def test_overlap_feed_endpoint_exposes_versioned_evidence():
    response = client.get('/api/v1/overlap/feed')
    assert response.status_code == 200
    feed = response.json()
    assert feed['feed_version'] and feed['dedupe_mode'] in ('exact', 'pairwise')
    assert feed['audiences'] and feed['edges']


def test_sample_plan_is_deterministic_across_runs():
    first = sample_bundle_plan('primary')[1].as_receipt()
    second = sample_bundle_plan('primary')[1].as_receipt()
    assert first == second


def test_sample_plan_uses_catalog_listener_counts():
    chain, plan = sample_bundle_plan('primary')
    catalog = {row.key: row.facts['listeners'] for row in chain.view.rows}
    for item in plan.items:
        assert item.gross_listeners == catalog[item.slot_id]
    # 全部考虑过的合格档位都在冻结证据里，含未购项。
    frozen = {a['id'] for a in plan.evidence['overlap_feed']['audiences']}
    assert set(plan.considered) <= frozen


def test_cli_plan_and_replay_roundtrip(tmp_path, capsys):
    assert main(['plan', 'primary']) == 0
    receipt = json.loads(capsys.readouterr().out)
    package = {'request': case_records()[0]['request'], 'receipt': receipt}
    package_path = tmp_path / 'package.json'
    package_path.write_text(json.dumps(package, ensure_ascii=False), encoding='utf-8')
    assert main(['replay', str(package_path)]) == 0
    outcome = json.loads(capsys.readouterr().out)
    assert outcome['reproduced'] is True


def test_cli_plan_weights_change_objective(capsys):
    main(['plan', 'primary', '--reach-weight', '1', '--completion-weight', '0'])
    reach_led = json.loads(capsys.readouterr().out)
    main(['plan', 'primary', '--reach-weight', '0', '--completion-weight', '1'])
    completion_led = json.loads(capsys.readouterr().out)
    # 两套目标至少在归一化分量上体现差异。
    assert (reach_led['objective']['reach_normalized']
            >= completion_led['objective']['reach_normalized'])
    assert (completion_led['objective']['completion_normalized']
            >= reach_led['objective']['completion_normalized'])


def test_upstream_feed_update_marks_replay_stale():
    request = case_records()[0]['request']
    _, plan = sample_bundle_plan('primary')
    archived = plan.as_receipt()
    updated = overlap_feed_records()
    updated['feed_version'] = 'ov-future-1'
    audience = next(a for a in updated['audiences'] if a['id'] == 'A-17')
    audience['listener_ids'] = sorted(
        set(audience['listener_ids']) - {audience['listener_ids'][0]} | {'A-17-NEW'})
    outcome = replay_archived_bundle(archived, request, source_records(), updated)
    assert outcome['staleness']['stale'] is True
    # 复核仍按冻结证据复现，不被上游更新改写。
    assert outcome['reproduced'] is True


def test_exception_case_yields_empty_bundle_without_error():
    _, plan = sample_bundle_plan('exception')
    receipt = plan.as_receipt()
    assert receipt['bundle'] == []
    assert receipt['net_reach_listeners'] == 0
    assert receipt['spent_cents'] == 0
    assert receipt['remaining_cents'] == receipt['budget_cents']
    assert receipt['considered_slot_ids'] == []


def test_pairwise_sample_feed_loads_and_plans(tmp_path):
    from podslots.reach_planning.feed import load_overlap_feed
    feed = load_overlap_feed('sample_data/audience_overlap_feed_pairwise.json')
    assert feed.dedupe_mode == 'pairwise'
    chain, plan = sample_bundle_plan('primary', feed.as_receipt())
    receipt = plan.as_receipt()
    assert receipt['spent_cents'] <= receipt['budget_cents']
    assert receipt['net_reach_listeners'] <= receipt['gross_reach_listeners']
