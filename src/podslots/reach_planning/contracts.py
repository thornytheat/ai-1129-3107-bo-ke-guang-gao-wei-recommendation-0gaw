"""净触达规划的领域契约。

所有结构均为不可变值对象，证据字段使用基础类型，便于序列化为复核单并原样回放。
"""
from dataclasses import dataclass, field
from typing import Any


# 去重口径：exact 用听众标识集合直接求并集；pairwise 用两两重合记录做容斥估计。
DEDUPE_MODES = ('exact', 'pairwise')


@dataclass(frozen=True, slots=True)
class OverlapEdge:
    """两个档位之间的听众重合证据（无向，按标识字典序归一边）。"""
    left: str
    right: str
    shared: int

    def as_receipt(self):
        return {'left': self.left, 'right': self.right, 'shared_listeners': self.shared}


@dataclass(frozen=True, slots=True)
class SlotAudience:
    """单个档位的听众证据。"""
    slot_id: str
    group: str
    total_listeners: int
    listener_ids: tuple[str, ...] = ()

    def as_receipt(self):
        # exact 口径回放依赖完整听众标识集合，必须原样冻结，不能只存计数。
        return {'id': self.slot_id, 'group': self.group,
                'total_listeners': self.total_listeners,
                'listener_id_count': len(self.listener_ids),
                'listener_ids': list(self.listener_ids)}


@dataclass(frozen=True, slots=True)
class OverlapFeed:
    """某个上游数据版本下，对一组档位生效的重合证据。"""
    feed_version: str
    generated_at: str
    dedupe_mode: str
    audiences: tuple[SlotAudience, ...]
    edges: tuple[OverlapEdge, ...]
    stamp: str

    def audience_map(self):
        return {item.slot_id: item for item in self.audiences}

    def edge_map(self):
        table = {}
        for edge in self.edges:
            table[(edge.left, edge.right)] = edge.shared
        return table

    def as_receipt(self):
        return {'feed_version': self.feed_version, 'generated_at': self.generated_at,
                'dedupe_mode': self.dedupe_mode, 'stamp': self.stamp,
                'audiences': [item.as_receipt() for item in self.audiences],
                'edges': [item.as_receipt() for item in self.edges]}


@dataclass(frozen=True, slots=True)
class BundleItem:
    """整组购买中的一行：某个档位购买 ``units`` 次（叠买）。"""
    slot_id: str
    group: str
    units: int
    unit_cost_cents: int
    charge_cents: int
    gross_listeners: int
    completion_rate: float
    expected_completions: int
    marginal_reach: int
    evidence: dict[str, Any]

    def as_receipt(self):
        return {'id': self.slot_id, 'group': self.group, 'units': self.units,
                'unit_cost_cents': self.unit_cost_cents, 'charge_cents': self.charge_cents,
                'gross_listeners': self.gross_listeners, 'completion_rate': round(self.completion_rate, 6),
                'expected_completions': self.expected_completions,
                'marginal_reach_listeners': self.marginal_reach, 'evidence': self.evidence}


@dataclass(frozen=True, slots=True)
class BundlePlan:
    """一张投放单的整组购买结论与可回放证据。"""
    items: tuple[BundleItem, ...]
    budget_cents: int
    spent_cents: int
    remaining_cents: int
    gross_reach: int
    net_reach: int
    expected_completions: int
    score: float
    objective: dict[str, Any]
    considered: tuple[str, ...]
    skipped_unaffordable: tuple[str, ...]
    evidence: dict[str, Any] = field(default_factory=dict)

    def as_receipt(self):
        return {
            'bundle': [item.as_receipt() for item in self.items],
            'budget_cents': self.budget_cents,
            'spent_cents': self.spent_cents,
            'remaining_cents': self.remaining_cents,
            'gross_reach_listeners': self.gross_reach,
            'net_reach_listeners': self.net_reach,
            'overlap_penalty_listeners': self.gross_reach - self.net_reach,
            'expected_completions': self.expected_completions,
            'objective_score': round(self.score, 6),
            'objective': self.objective,
            'considered_slot_ids': list(self.considered),
            'skipped_unaffordable': list(self.skipped_unaffordable),
            'evidence': self.evidence,
        }
