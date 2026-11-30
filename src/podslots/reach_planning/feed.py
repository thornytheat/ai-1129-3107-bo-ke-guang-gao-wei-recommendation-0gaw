"""上游听众重合记录的加载、校验与版本化。

证据是外部不可信数据：这里做严格结构校验、对称性归一并计算内容指纹，
使后续重算与复核能够识别“同一版证据”。
"""
import hashlib
import json

from .contracts import DEDUPE_MODES, OverlapEdge, OverlapFeed, SlotAudience


def _canonical(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('utf-8')


def _stamp(feed_version, dedupe_mode, audiences, edges):
    table = [
        'exact' if dedupe_mode == 'exact' else 'pairwise',
        feed_version,
        sorted((item.slot_id, item.group, item.total_listeners,
                tuple(item.listener_ids)) for item in audiences),
        sorted((edge.left, edge.right, edge.shared) for edge in edges),
    ]
    return hashlib.sha256(_canonical(table)).hexdigest()


def _require_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{label} 应为非空文本')
    return value


def _require_int(value, label, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f'{label} 应为不小于 {minimum} 的整数')
    return value


def parse_overlap_feed(payload):
    """把原始 JSON 结构校验并归一为 :class:`OverlapFeed`。"""
    if not isinstance(payload, dict):
        raise ValueError('重合证据应为对象')
    feed_version = _require_text(payload.get('feed_version'), 'feed_version')
    generated_at = _require_text(payload.get('generated_at'), 'generated_at')
    dedupe_mode = payload.get('dedupe_mode')
    if dedupe_mode not in DEDUPE_MODES:
        raise ValueError(f"dedupe_mode 应取 {DEDUPE_MODES} 之一")

    raw_audiences = payload.get('audiences')
    if not isinstance(raw_audiences, list) or not raw_audiences:
        raise ValueError('audiences 应为非空列表')

    audiences = []
    seen = set()
    for row in raw_audiences:
        if not isinstance(row, dict):
            raise ValueError('听众证据条目应为对象')
        slot_id = _require_text(row.get('id'), '听众档位标识')
        if slot_id in seen:
            raise ValueError(f'听众证据重复：{slot_id}')
        seen.add(slot_id)
        group = _require_text(row.get('group'), '来源节目')
        total = _require_int(row.get('total_listeners'), 'total_listeners', 1)
        ids = row.get('listener_ids', [])
        if not isinstance(ids, list) or any(not isinstance(x, str) or not x for x in ids):
            raise ValueError(f'{slot_id} 的 listener_ids 应为非空字符串列表')
        if dedupe_mode == 'exact':
            if not ids:
                raise ValueError(f'{slot_id} 在 exact 口径下必须提供 listener_ids')
            if len(set(ids)) != len(ids):
                raise ValueError(f'{slot_id} 的 listener_ids 存在重复')
            if len(ids) != total:
                raise ValueError(f'{slot_id} 的 listener_ids 数量与 total_listeners 不一致')
        elif ids and len(ids) != total:
            raise ValueError(f'{slot_id} 的 listener_ids 数量与 total_listeners 不一致')
        audiences.append(SlotAudience(slot_id, group, total, tuple(ids)))

    raw_edges = payload.get('edges', [])
    if not isinstance(raw_edges, list):
        raise ValueError('edges 应为列表')
    edges = []
    edge_seen = set()
    known = {item.slot_id for item in audiences}
    for row in raw_edges:
        if not isinstance(row, dict):
            raise ValueError('重合记录条目应为对象')
        left = _require_text(row.get('left'), '重合来源标识')
        right = _require_text(row.get('right'), '重合目标标识')
        shared = _require_int(row.get('shared_listeners'), 'shared_listeners', 0)
        if left == right:
            raise ValueError('重合记录的两个档位标识不能相同')
        if left not in known or right not in known:
            raise ValueError(f'重合记录 {left}/{right} 引用了未知档位')
        a, b = sorted((left, right))
        if (a, b) in edge_seen:
            raise ValueError(f'重合记录重复：{a}/{b}')
        edge_seen.add((a, b))
        cap = min(x.total_listeners for x in audiences if x.slot_id in (a, b))
        if shared > cap:
            raise ValueError(f'{a}/{b} 的重合量超过较小档位听众量')
        edges.append(OverlapEdge(a, b, shared))

    stamp = _stamp(feed_version, dedupe_mode, tuple(audiences), tuple(edges))
    return OverlapFeed(feed_version, generated_at, dedupe_mode,
                       tuple(audiences), tuple(edges), stamp)


def load_overlap_feed(path):
    with open(path, encoding='utf-8-sig') as handle:
        payload = json.load(handle)
    return parse_overlap_feed(payload)
