> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 播客广告位推荐

媒介排期员通过广告投放单核对候选。听众偏差、节奏预算、档期与竞品隔离。

## 开始验证

```sh
docker compose up -d --build
docker compose exec -T app pytest -q
docker compose exec -T app python -m podslots.cli search primary
```

本地端口为 `18206`。查询接口为 `POST /api/v1/search`，接口清单位于 `/docs`。通过接口或 CLI 使用。

```sh
docker compose exec -T app python -m podslots.cli cases
docker compose exec -T app python -m podslots.cli search exception
docker compose exec -T app python -m podslots.cli evaluate --cutoff 5
```

## 整组购买与净触达

在放行档位上结合听众重合证据出一组可购买档位：同一听众跨节目只计一次，叠买只增完播不增触达，整组费用不超过当期节奏余款。

```sh
# 默认 0.6 净触达 / 0.4 预计完播，可调权
docker compose exec -T app python -m podslots.cli plan primary
docker compose exec -T app python -m podslots.cli plan primary --reach-weight 1 --completion-weight 0
# 用只有汇总重合量的 pairwise 证据
docker compose exec -T app python -m podslots.cli plan primary --overlap sample_data/audience_overlap_feed_pairwise.json
# 保存复核单后按冻结的原版证据回放
docker compose exec -T app python -m podslots.cli replay 复核包.json
```

接口：`POST /api/v1/reach_plan` 出方案、`POST /api/v1/reach_plan/replay` 复核回放、`GET /api/v1/overlap/feed` 查看版本化证据。上游重合记录更新后内容指纹变化，回放时通过 `staleness` 标记触发重算，但历史结论仍按原版证据复现。

## 输入和复核

- 使用 `GET /api/v1/cases` 获取完整查询样例。将 `request` 对象发送到搜索接口，可修改业务条件进行复盘。
- 若需使用新台账，将文件挂载到容器并执行 `python -m podslots.cli inspect 请求.json --ledger 台账.json`。
- `results` 是放行且位于截位内的候选。`alternatives` 保留同一排序中的截位外项。`rejections` 带裁决理由和证据。
- [字段及计算](docs/SPEC.md) · [模块与边界测试](docs/DEPTH.md)

| 业务模块 | 查询入口 |
|---|---|
| `brief_parser` | `/api/v1/brief_parser` |
| `episode_inventory` | `/api/v1/episode_inventory` |
| `audience_overlap` | `/api/v1/audience_overlap` |
| `sponsor_exclusion` | `/api/v1/sponsor_exclusion` |
| `campaign_pacing` | `/api/v1/campaign_pacing` |
| `placement_audit` | `/api/v1/placement_audit` |
| `reach_planning` | `/api/v1/reach_plan`、`/api/v1/reach_plan/replay`、`/api/v1/overlap/feed` |
