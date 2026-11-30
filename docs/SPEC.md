# 播客广告位推荐的输入与排序

核对台账接入或结果异常时阅读。先固定 `as_of` 并运行主样例，再按候选 ID 核对台账条目和复核单。

## 查询单字段

`text` 保存自由检索文本，`as_of` 为必填带时区时间，`top_k` 为 1 至 30。下列字段放入 `criteria`。

| 字段 | 业务含义 | 类型 |
|---|---|---|
| `category` | 品牌类目 | `text` |
| `audience` | 目标听众 | `tags` |
| `budget` | 余款分 | `int` |
| `percent` | 已过投期百分比 | `int` |
| `spent` | 已花费分 | `int` |
| `max_repeats` | 听众曝光上限 | `int` |
| `hours` | 可等待小时 | `int` |

## 台账与有效版本

`sample_data/播客商业插播档案.json` 中的记录包含 `id`、`revision`、`published_at`、`effective_from`、`effective_to`、`status`、`title`、`index_text`、`group` 和 `facts`。业务事实字段为 `topics`、`neighbors`、`frequency`、`cpm`、`listeners`、`hours`、`completion`、`samples`。

收录条件是快照时点已发布，且落在左闭右开的生效区间。区间内优先取修订号最大、发布时间最新的版本。同一修订和发布时间有冲突、或最新版本业务值不合法时隔离该标识。下架时不退回旧版。

## 召回与裁决

- 查询保留 NFKC 文本与原始字符区间映射。关键词通路与业务信号通路分别求秩，再使用平方根秩加权融合。各通路得分含义不同，合并以同一通路下的候选相对顺序为准。
- 听众偏差、节奏预算、档期与竞品隔离。具体筛选与排序证据见 `rejections[].evidence`、`results[].evidence`；所有失败原因同时保留。
- 纯关键词基线也使用同一套硬约束。批量评估使用人工 0–3 级标签，NDCG、召回和精确率仅对存在正例的单据求平均，无正例单独计数。

## 内置待验场景

- **户外装备排期** · A-12、A-17、A-32
- **低频补量** · A-17、A-32
- **类目无目标** · 核验无放行候选

## 整组购买与净触达

在资格裁决放行的档位上，结合上游听众重合证据，给一张投放单出一组可购买档位（允许同档叠买）。入口为 `POST /api/v1/reach_plan`，复核回放入口为 `POST /api/v1/reach_plan/replay`，证据清单见 `GET /api/v1/overlap/feed`。

### 重合证据（版本化输入）

样例 `sample_data/audience_overlap_feed.json`（exact）与 `audience_overlap_feed_pairwise.json`（pairwise）。顶层字段为 `feed_version`、`generated_at`、`dedupe_mode`、`audiences`、`edges`。

| 字段 | 含义 |
|---|---|
| `audiences[].id` | 档位标识，必须能对应到放行记录 |
| `audiences[].total_listeners` | 档位毛听众量，需与台账 `facts.listeners` 一致，不一致直接报错而非隐式取舍 |
| `audiences[].listener_ids` | exact 口径的听众标识全集，数量须等于毛听众量，复核回放原样冻结 |
| `edges[].left/right/shared_listeners` | 两档共享听众数，归一无向边，不得超过较小档位听众量 |

内容指纹 `stamp` 由上述字段规范化哈希得到；上游任一记录更新都会改变指纹，作为“需要重算”的判据。缺重合证据的放行档位进入 `evidence.missing_overlap_evidence`，不参与购买。

### 去重口径

- `exact`：对 `listener_ids` 求并集，同一听众跨节目只计一次，可逐人复核；
- `pairwise`：仅有汇总重合量时按一阶/二阶容斥估计 `Σ|Ai| − Σ|Ai∩Aj|`，下界截到 0。

同一档位第二次及以后叠买的边际净触达恒为 0，只累计预计完播。

### 预算与目标

- 预算口径与 `sponsor_exclusion` 硬约束同源（`pacing_allowance`）：`min(budget, (percent+12)%·(spent+budget) − spent)`，整组 `spent_cents` 不得超过该余款。
- 单档购买次数上限为 `max_repeats − facts.frequency`。
- 净触达与预计完播分别按“不受预算约束的参考上限”归一化，再加权（默认 0.6/0.4，可经 `--reach-weight/--completion-weight` 调整），避免两个量纲直接相加。
- 候选组合规模不超过 20 万时枚举全部可行购买向量取全局最优（`exact_enumeration`）；超过则回落到带“最佳单档”兜底的预算覆盖贪心（`greedy_coverage`），求解器与枚举量写入证据。

### 复核与回放

回执 `evidence.overlap_feed` 冻结当次考虑过的**全部**档位证据（含未购项与完整听众标识）。复核时只依赖这份冻结证据重算，`replay_bundle` 逐字段比对档位、购买次数、净触达、预计完播与费用；`feed_staleness` 用指纹判断当前上游证据是否已更新。上游更新会标记 `stale=true` 触发重算，但不会改写按原版证据回放的历史结论。
