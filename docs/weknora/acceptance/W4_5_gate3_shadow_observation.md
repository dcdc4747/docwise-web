# W4.5 门禁 3：shadow 观察（active-only FTS 可复现性 + 检索指标）

- 门禁编号：**G3**（独立门禁；不替代 G1 副本演练/G2 主库迁移/G4 切流）
- 责任：A 主执行（评测脚本/副本在仓库外）；B 提供检索实现；D 提供 active FTS 迁移/完整性检查与记录；负责人审阅
- 当前状态：**方案/记录模板就绪，待 active-only FTS 集成后执行**；W4 基线 shadow 0.9456 未达门槛（`W4_B1_recheck.md`）

## 1. 观察目标

1. **可复现性**：同一 active 内容在干净库与叠加历史代库上，active-only FTS 行集/排名/分数完全一致；FTS 不再受旧代/归档/历史残留影响。
2. **检索指标**：最终候选版本在干净副本上重建 15 文档后，`chunks_auto R@5` 三次中位 ≥0.9472（报告区间 + 同轮 `legacy_auto` 对照），表格题 26/26、串表 0、degraded 0，确定性阶段一致。
3. **不挑单次最优**：三次运行全部上报，不隐藏差次。

## 2. 固定实验条件（记录到表）

- 代码 SHA：`git rev-parse HEAD`（集成分支待测版本，工作树干净）
- 干净副本起点：`.w2_a_verify/eval_db_1399_a.db` / `eval_db_tables_a.db` 的全新副本（每次重建前复制，不复用旧重建库）
- 文档：15 文档；题集：300 题 + 26 表格题；模型固定 `bge-m3` + `bge-reranker-v2-m3`（`embed-input-v2`）
- 记录：副本路径/sha256、active generation、chunk 数/hash、FTS 行数、embedding/rerank 版本与调用量、degraded 数、耗时
- 模型调用：仅免费 bge-m3 / bge-reranker；**DeepSeek 0**（严格评测另走批准额度）；glm-4v-flash 0

## 3. 观察步骤

| 步骤 | 动作 | 记录/通过标准 |
|---|---|---|
| 1 干净重建 | 从干净副本起点复制 → 运行 A 的 `rebuild_v2_generations.py` 重建一次真实 v2 parse/chunk 代 | 15/15 成功；active generation 记录；跨页合并 0/重复表块 0；orphan/warning 如实报 |
| 2 active FTS 迁移/对账 | 在重建后的副本上执行 active FTS 迁移（或由重建流程创建）；跑 `--fts-active --verify` | expected=actual；missing=0；orphan=0；mismatch=0；FTS/DB integrity_check ok；FTS 行数 = active 投影块数 |
| 3 历史叠加可复现性 | 复制一份步骤 2 副本，人为叠加旧代行（如旧 g2/g1 历史代）并重迁/重建其 FTS 行（模拟历史库）；对比干净 vs 叠加库的 active FTS 行数/内容与同题 bm25 排名/分数 | 两库 active FTS 行集/行数相同；同题（含 W4 的 S02-144）FTS 排名/分数一致；默认检索结果一致 |
| 4 显式历史代查询 | 在 active=g2 的副本上执行 `generation="g1"` 显式查询 | 走历史回退路径返回 g1 命中；不误用 active FTS；stages 有标注（按 B/A 口径） |
| 5 shadow 三次 | `run_w4_shadow_eval.py` 运行 3 次（`chunks_auto`、同轮 `legacy_auto`、`chunks_fts`、`chunks_auto_rrf`） | 三次结果全部记录；`chunks_auto R@5` 中位 ≥0.9472；表格 26/26、串表 0、mean_rank 1.00、degraded 0；确定性阶段三次一致 |
| 6 统计与归档 | 汇总 R@1/R@3/R@5/MRR@5/nDCG@5、区间、调用量、缓存统计；归档输出文件 | 报告含三次全部结果与区间；无挑单次最优；附副本 sha/FTS 行数/chunk hash |

## 4. 通过标准（G3 通过判据）

- [ ] 步骤 1–6 全部完成并留证
- [ ] 干净库 vs 叠加历史代库：active FTS 行集/行数一致，同题 FTS 排名/分数一致（可复现性阻塞解除）
- [ ] 三次 `chunks_auto R@5` 中位 ≥0.9472（不调阈值、不选最高分）
- [ ] 表格 26/26、串表 0、degraded 0；确定性阶段三次一致
- [ ] 显式历史代查询可用（回退路径）
- [ ] DeepSeek 0、glm-4v-flash 0；免费模型调用量如实记录
- [ ] 无单题特判/关键词/文档白名单；改动有通用理由与多文档/多题解释

## 5. 停止/返工条件

- 任一指标未达门槛、三次结果不一致且无解释、active FTS 行集对账非零、显式历史代查询回归：**停止**并回报 A/负责人；不得放宽阈值或挑选单次结果；修复后从步骤 1 重新走完整流程。

## 6. 记录表

| 运行 | 阶段 | R@1 | R@3 | R@5 | MRR@5 | nDCG@5 | degraded | 备注 |
|---|---|---|---|---|---|---|---|---|
| #1 | chunks_auto |  |  |  |  |  |  |  |
| #2 | chunks_auto |  |  |  |  |  |  |  |
| #3 | chunks_auto |  |  |  |  |  |  |  |
| 3 次 | legacy_auto |  |  |  |  |  |  | 同轮对照 |
| 3 次 | chunks_fts |  |  |  |  |  |  | 确定性 |
| 3 次 | chunks_auto_rrf |  |  |  |  |  |  | 降级对照 |

- 副本 SHA/active generation/chunk hash/FTS 行数：__________
- embedding/rerank 版本与调用量：__________
- 干净 vs 叠加历史代对比结果：__________
- 执行人/复核人/日期：__________
