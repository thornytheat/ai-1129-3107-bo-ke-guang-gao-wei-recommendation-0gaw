"""净触达计算：同一听众跨节目只计一次。

- ``exact``：基于听众标识集合求并集，结果确定、可逐人复核；
- ``pairwise``：基于两两重合记录做容斥估计，适配只有汇总重合量的上游数据。

叠买同一档位不会带来新听众，其第二次及以后购买的边际净触达为 0。
"""


def _pairwise_union(slot_ids, totals, edge_map):
    """一阶/二阶容斥：|∪Ai| ≈ Σ|Ai| − Σ|Ai∩Aj|。"""
    ordered = sorted(slot_ids)
    union = sum(totals[slot_id] for slot_id in ordered)
    for i, left in enumerate(ordered):
        for right in ordered[i + 1:]:
            key = (left, right) if (left, right) in edge_map else (right, left)
            union -= edge_map.get(key, 0)
    return max(0, union)


def union_reach(feed, slot_ids):
    """返回一组档位（每个按购买一次）去重后的净触达听众数。"""
    targets = [slot_id for slot_id in dict.fromkeys(slot_ids)
               if slot_id in feed.audience_map()]
    if not targets:
        return 0
    if feed.dedupe_mode == 'exact':
        union = set()
        for item in feed.audiences:
            if item.slot_id in targets:
                union.update(item.listener_ids)
        return len(union)
    totals = {item.slot_id: item.total_listeners for item in feed.audiences}
    return _pairwise_union(targets, totals, feed.edge_map())


def marginal_reach(feed, selected, candidate):
    """把 ``candidate`` 加入已选集合后新增的净触达。

    已选过的档位（叠买）边际为 0；否则为加入前后的并集差。
    """
    if candidate in selected:
        return 0
    before = union_reach(feed, selected)
    after = union_reach(feed, [*selected, candidate])
    return max(0, after - before)
