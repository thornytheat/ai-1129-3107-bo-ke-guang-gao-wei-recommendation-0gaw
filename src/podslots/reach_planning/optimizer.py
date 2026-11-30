"""整组购买求解：在节奏余款内权衡净触达与预计完播。

求解器有两种，选择过程写入证据以便复核：

- ``exact_enumeration``：候选组合规模可控时，枚举各档位购买次数的全部可行向量，
  取全局最优；
- ``greedy_coverage``：规模过大时退化为带“最佳单档”兜底的预算覆盖贪心，
  每一步按单位费用的边际目标增益选档，叠买边际净触达为 0、仅累计完播。

目标分数把净触达与预计完播分别按“不受预算约束的上限”归一化后加权，
避免两个量纲被直接相加。
"""
from dataclasses import dataclass
from itertools import product
from math import isfinite

from .reach import marginal_reach, union_reach

EXACT_COMBO_LIMIT = 200_000
DEFAULT_WEIGHTS = {'reach': 0.6, 'completion': 0.4}


@dataclass(frozen=True, slots=True)
class Candidate:
    slot_id: str
    group: str
    revision: int
    unit_cost_cents: int
    listeners: int
    completion_rate: float
    max_units: int

    @property
    def completions_per_unit(self):
        return int(self.listeners * self.completion_rate + 0.5)


def pacing_allowance(brief):
    """当期节奏余款：与 sponsor_exclusion 的硬约束口径保持一致。"""
    total = brief['spent'] + brief['budget']
    phase = max(0, min(100, brief['percent'] + 12))
    accrued = phase * total // 100
    return max(0, min(brief['budget'], accrued - brief['spent']))


def _normalize_weights(weights):
    if weights is None:
        weights = DEFAULT_WEIGHTS
    reach_w = float(weights.get('reach', DEFAULT_WEIGHTS['reach']))
    comp_w = float(weights.get('completion', DEFAULT_WEIGHTS['completion']))
    if not all(isfinite(x) and x >= 0 for x in (reach_w, comp_w)) or reach_w + comp_w <= 0:
        raise ValueError('目标权重无效')
    total = reach_w + comp_w
    return reach_w / total, comp_w / total


def build_candidates(eligible, feed, max_repeats):
    """从放行档位与重合证据构建规划候选，缺证据的档位显式剔除。"""
    audience = feed.audience_map()
    candidates, missing = [], []
    for decision in eligible.admitted:
        if decision.key not in audience:
            missing.append(decision.key)
            continue
        facts = decision.business_row
        if audience[decision.key].total_listeners != facts['listeners']:
            raise ValueError(f'{decision.key} 听众量与重合证据不一致，拒绝隐式取舍')
        charge = decision.evidence['charge_cents']
        if type(charge) is not int or charge <= 0:
            raise ValueError(f'{decision.key} 档位费用必须为正整数')
        cap = max_repeats - facts['frequency']
        if cap <= 0:
            continue
        candidates.append(Candidate(
            decision.key, decision.group, decision.revision,
            charge, facts['listeners'],
            decision.evidence['conservative_completion'], cap))
    candidates.sort(key=lambda item: item.slot_id)
    return tuple(candidates), tuple(sorted(missing))


def _reference_bounds(candidates, feed):
    distinct = [c.slot_id for c in candidates]
    reach_ref = union_reach(feed, distinct)
    completion_ref = sum(c.max_units * c.completions_per_unit for c in candidates)
    return reach_ref, completion_ref


def _assignment_metrics(candidates, units, feed):
    chosen = [c for c, n in zip(candidates, units) if n > 0]
    distinct = [c.slot_id for c in chosen]
    net = union_reach(feed, distinct)
    gross = sum(c.listeners for c in chosen)
    completions = sum(n * c.completions_per_unit for c, n in zip(candidates, units))
    spent = sum(n * c.unit_cost_cents for c, n in zip(candidates, units))
    return net, gross, completions, spent


def _score(net, completions, reach_ref, completion_ref, reach_w, comp_w):
    reach_part = net / reach_ref if reach_ref else 0.0
    comp_part = completions / completion_ref if completion_ref else 0.0
    return reach_w * reach_part + comp_w * comp_part


def _tie_key(candidates, units):
    return tuple((c.slot_id, n) for c, n in zip(candidates, units) if n)


def _best_assignment(candidates, scored):
    """ scored: list of (units, score, net, completions, spent) 取确定性最优。"""
    def rank(row):
        units, score, net, completions, spent = row
        return (-score, -net, -completions, spent, _tie_key(candidates, units))
    return min(scored, key=rank)


def solve_exact(candidates, budget, feed, reach_w, comp_w):
    reach_ref, completion_ref = _reference_bounds(candidates, feed)
    ranges = [range(min(c.max_units, budget // c.unit_cost_cents) + 1) for c in candidates]
    combos = 1
    for r in ranges:
        combos *= len(r)
    scored = []
    for units in product(*ranges):
        spent = sum(n * c.unit_cost_cents for c, n in zip(candidates, units))
        if spent > budget:
            continue
        net, gross, completions, _ = _assignment_metrics(candidates, units, feed)
        score = _score(net, completions, reach_ref, completion_ref, reach_w, comp_w)
        scored.append((units, score, net, completions, spent))
    if not scored:
        scored.append((tuple(0 for _ in candidates), 0.0, 0, 0, 0))
    units, score, net, completions, spent = _best_assignment(candidates, scored)
    return units, score, net, completions, spent, {'solver': 'exact_enumeration',
                                                  'enumerated_combos': combos,
                                                  'reach_ref': reach_ref,
                                                  'completion_ref': completion_ref}


def solve_greedy(candidates, budget, feed, reach_w, comp_w):
    reach_ref, completion_ref = _reference_bounds(candidates, feed)
    units = [0] * len(candidates)
    remaining = budget
    while True:
        options = []
        for index, candidate in enumerate(candidates):
            if units[index] >= candidate.max_units or candidate.unit_cost_cents > remaining:
                continue
            selected = [c.slot_id for c, n in zip(candidates, units) if n]
            if units[index] == 0:
                add_reach = marginal_reach(feed, selected, candidate.slot_id)
            else:
                add_reach = 0
            add_comp = candidate.completions_per_unit
            gain = (reach_w * add_reach / reach_ref if reach_ref else 0.0) + \
                   (comp_w * add_comp / completion_ref if completion_ref else 0.0)
            density = gain / candidate.unit_cost_cents
            options.append((density, index))
        if not options:
            break
        _, index = min(options, key=lambda choice: (-choice[0], candidates[choice[1]].slot_id))
        units[index] += 1
        remaining -= candidates[index].unit_cost_cents

    # 最佳单档兜底：防止密度贪心在预算覆盖问题上选偏；与贪心结果去重后再比。
    fallback = [tuple(n if i == j else 0 for j in range(len(candidates)))
                for i, c in enumerate(candidates)
                for n in (min(c.max_units, budget // c.unit_cost_cents),) if n]
    pool = [tuple(units)]
    for vector in fallback:
        if vector not in pool:
            pool.append(vector)
    scored = []
    for vector in pool:
        net, gross, completions, spent = _assignment_metrics(candidates, vector, feed)
        score = _score(net, completions, reach_ref, completion_ref, reach_w, comp_w)
        scored.append((vector, score, net, completions, spent))
    units, score, net, completions, spent = _best_assignment(candidates, scored)
    return units, score, net, completions, spent, {'solver': 'greedy_coverage',
                                                  'enumerated_combos': None,
                                                  'reach_ref': reach_ref,
                                                  'completion_ref': completion_ref}


def combo_size(candidates, budget):
    combos = 1
    for c in candidates:
        combos *= min(c.max_units, budget // c.unit_cost_cents) + 1
    return combos


def solve(candidates, budget, feed, weights=None):
    reach_w, comp_w = _normalize_weights(weights)
    if not candidates:
        zeros = tuple()
        return zeros, 0.0, 0, 0, 0, {'solver': 'exact_enumeration',
                                    'enumerated_combos': 1,
                                    'reach_ref': 0, 'completion_ref': 0}
    if combo_size(candidates, budget) <= EXACT_COMBO_LIMIT:
        return solve_exact(candidates, budget, feed, reach_w, comp_w)
    return solve_greedy(candidates, budget, feed, reach_w, comp_w)
