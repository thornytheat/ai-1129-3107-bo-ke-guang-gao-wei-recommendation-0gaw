# 业务模块与边界测试

领域 `AI/ML` · 子方向 `搜索与推荐`。

## 功能模块

| 编号 | 业务子包 | 职责 | 核心文件 | 测试 |
|---|---|---|---|---|
| M1 | brief_parser | 广告投放单约束与归一化 | `src/podslots/brief_parser/parsing.py` | `tests/test_brief_parser.py` |
| M2 | episode_inventory | 按查询时间重建版本与隔离脏行 | `src/podslots/episode_inventory/mapping.py` | `tests/test_episode_inventory.py` |
| M3 | audience_overlap | 关键词和业务结构多路检索 | `src/podslots/audience_overlap/matching.py` | `tests/test_audience_overlap.py` |
| M4 | sponsor_exclusion | 业务硬约束与裁决理由 | `src/podslots/sponsor_exclusion/rules.py` | `tests/test_sponsor_exclusion.py` |
| M5 | campaign_pacing | 业务价值重排和结果摘要 | `src/podslots/campaign_pacing/scoring.py` | `tests/test_campaign_pacing.py` |
| M6 | placement_audit | 批内守恒、基线对比与结果复核 | `src/podslots/placement_audit/metrics.py` | `tests/test_placement_audit.py` |
| M7 | reach_planning | 重合证据去重、整组购买与净触达回放 | `src/podslots/reach_planning/optimizer.py` | `tests/test_reach_planning.py`、`tests/test_reach_integration.py` |

## 风险与验证

| 编号 | 业务风险 | 处理位置 | 测试 |
|---|---|---|---|
| TRAP-45 | 全角、组合字符使查询证据偏移 | `src/podslots/brief_parser/parsing.py` | `tests/test_brief_parser.py::test_original_offsets` |
| TRAP-42 | 未来版本污染索引 | `src/podslots/audience_overlap/matching.py` | `tests/test_audience_overlap.py::test_session_uses_historical_index` |
| TRAP-25 | 同一版本冲突时任取一条 | `src/podslots/episode_inventory/mapping.py` | `tests/test_episode_inventory.py::test_conflicting_revisions_are_isolated` |
| TRAP-23 | 生效窗口端点双算 | `src/podslots/episode_inventory/mapping.py` | `tests/test_episode_inventory.py::test_exact_effective_end_belongs_to_next_window` |
| TRAP-50 | 把关键词与业务原始得分直接相加 | `src/podslots/audience_overlap/matching.py` | `tests/test_audience_overlap.py::test_rank_fusion_is_scale_invariant` |
| TRAP-43 | 无正例单据评估除零 | `src/podslots/placement_audit/metrics.py` | `tests/test_placement_audit.py::test_empty_truth_kept_as_separate_slice` |
| TRAP-53 | 回放顺序改变单据得分 | `src/podslots/placement_audit/metrics.py` | `tests/test_placement_audit.py::test_batch_does_not_change_short_request` |
| TRAP-61 | 毛触达相加，同一听众跨节目重复计 | `src/podslots/reach_planning/reach.py` | `tests/test_reach_planning.py::test_union_dedupes_same_listener_once` |
| TRAP-62 | 叠买把老听众当新增触达 | `src/podslots/reach_planning/reach.py` | `tests/test_reach_planning.py::test_marginal_reach_reflects_overlap_and_repeat_buy` |
| TRAP-63 | 高重合档位挤掉跨节目新人触达 | `src/podslots/reach_planning/optimizer.py` | `tests/test_reach_planning.py::test_reach_weight_prefers_cross_show_switch` |
| TRAP-64 | 整组费用突破当期节奏余款 | `src/podslots/reach_planning/service.py` | `tests/test_reach_planning.py::test_plan_never_exceeds_pacing_allowance` |
| TRAP-65 | 上游证据更新后历史复核被悄悄改写 | `src/podslots/reach_planning/service.py` | `tests/test_reach_planning.py::test_replay_uses_frozen_evidence_even_when_upstream_changes` |
| TRAP-66 | 证据听众量与台账不一致时任取其一 | `src/podslots/reach_planning/optimizer.py` | `tests/test_reach_planning.py::test_listener_count_mismatch_is_rejected_not_silently_rounded` |
| TRAP-67 | 输入顺序改变整组结论 | `src/podslots/reach_planning/optimizer.py` | `tests/test_reach_planning.py::test_input_order_does_not_change_plan` |
