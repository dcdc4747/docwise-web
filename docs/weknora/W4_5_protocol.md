# W4.5 实验协议（A 发布，2026-12-26，所有组必须遵守）

## 1. 固定条件（任何实验不得偷换）

| 项 | 固定值 |
|---|---|
| 语料 | 15 文档（D1–D15），`eval_db_1399`（300 页级金标题）与 `eval_db_tables`（+D3 表体补块 17，26 表格题） |
| 起点 | **全新副本**：从 `.w2_a_verify/eval_db_1399_a.db`（sha256 `2dc3c362b2d8f8f90027b104284e136049f281779064e5c542558fa998b81e9e`）、`.w2_a_verify/eval_db_tables_a.db`（`592b055d4e45f0fc55f798a764790eb8ea08b0e057144bb5b7c1cfe0e4fb289e`）复制 → 用**当前集成代码**跑 `rebuild_v2_generations.py` 重建一次（不复制已含旧 v2 代的库） |
| 代码 | 同一实验只用**一个**代码 SHA（集成分支或经 A 批准的候选提交；实验报告必须写 SHA） |
| 重建脚本 | `.weknora_w4_eval/rebuild_v2_generations.py`（仓库外；不提交） |
| 评测脚本 | `.weknora_w4_eval/run_w4_shadow_eval.py`（同 `.w2_a_verify/run_a_verify_eval.py` 口径，仅换 DB 路径）；`workers=3`、`DOCWISE_STAGE1_HYBRID_TOP_N=8`、`RRF_K=60`、`top_k=8`、`mode=auto` |
| 嵌入 | `BAAI/bge-m3`（`model_version=BAAI/bge-m3@embed-input-v2`），磁盘缓存 `.stage1_b2_eval/cache` |
| 重排 | `BAAI/bge-reranker-v2-m3`（固定，不换） |
| 付费模型 | DeepSeek **不得调用**（仅 A-W4-3 在最终候选版本按批准额度执行） |
| 判定 | 页级金标 `recall@1/3/5/8`、MRR@5、nDCG@5；表格题 `expected_in_top8/top2`、`mean_rank`、串表污染；`degraded` |

## 2. 必录字段（每次实验报告必须给出；缺项视为无效实验）

1. **代码 SHA**（`git rev-parse HEAD`）与工作树是否干净（是否有未提交改动）。
2. **副本**：文件名、sha256；源基础库 sha256；是否全新复制（`fresh=true/false`）。
3. **重建**：每文档结果摘要、active generation 名、15/15 成功与否、orphan 数、warning 数、跨页合并块数（应为 0）、重复 `table_key` 表块数（应为 0）、重复 `logical_key` 数（应为 0）。
4. **块登记**：总块数与按 `chunk_level`/`chunk_type` 分布；**chunk 内容哈希**（对 active 代按 `document_id|chunk_type|chunk_level|page|text` 排序后 sha256）。
5. **FTS 登记**：`retrieval_chunks_fts` 总行数、各代行数（`retrieval_chunks` by generation）。
6. **模型调用量**：embedding HTTP 次数/缓存命中/miss；rerank 调用次数与 tokens；DeepSeek 0。
7. **指标**：三次完整运行的 R@1/R@3/R@5/MRR@5/nDCG@5、**中位数与区间**、同轮 `legacy_auto` 对照、确定性阶段（`chunks_fts`、`chunks_auto_rrf`）三次是否一致；26 表格题 `26/26`、串表 0、mean_rank。
8. **命令与输出路径**（out json / per_query jsonl 文件名）。

## 3. 基线登记（当前 clean 副本，代码 `381a89a`）

| 副本 | sha256 | active gen | 块数 | chunk_hash | FTS 行数 | 各代块数 |
|---|---|---|---|---|---|---|
| `.weknora_w4_eval/eval_db_1399_v2.db` | `e8dc43804f099c73f87056257035bf8235d185b2d867ffb547f901aa2dabb47f` | `g2` | 1203 | `4a79f55ebda09f7aabdcefbd1eb89e805e90793b6c77deff89bcbb1eefd14b63` | 2602 | g1 1399 / g2 1203 |
| `.weknora_w4_eval/eval_db_tables_v2.db` | `ae12e0023abb2842c681d7c8d623f95a8466769f73343071e0e392b506f67411` | `g2` | 1217 | `13b64f9132ed4ad6258f26d865c031703757143feda457e023e8936b08394711` | 2633 | g1 1416 / g2 1217 |

基线指标（`w4b1_1/2/3`，三次完全一致）：`chunks_auto R@5 = 0.9456`（门槛 **0.9472**，差 0.0016 = 1 题 S02-212）；R@1 0.7367；MRR@5 0.8597；nDCG@5 0.8729；`legacy_auto R@5 = 0.9339`；`chunks_fts = 0.8211`；`chunks_auto_rrf = 0.9206`；表格 26/26、串表 0、mean_rank 1.00；三次 rerank 各 652 次 / 1,632,651 tokens，bge-m3 HTTP 0。
已知差异（只读核查）：clean v2 vs g1 只差 1 题差（S02-212 1.0→0.0）+1 题好（S02-227 0.5→1.0）；S02-144 是 g1 与 clean 都 0.0 的基线 miss（B 叠加副本因旧代 FTS 行才 1.0，不作验收口径）。

## 4. 实验纪律（硬性）

1. **单因素**：一次实验只改一个因素（如仅合并策略、仅 FTS 口径、仅候选池）；多因素组合须先各自单测，再在最终候选版本做合并验证并标明。
2. **确定性阶段先筛选**：先看 `chunks_fts` 与 `chunks_auto_rrf`（不耗 rerank、完全可复现）判断方向；**完整 rerank 最多选两档**（每轮实验最多 2 个候选配置进入完整 300 题 + 26 表格题 rerank 评测）。
3. **三次全报**：每个进入完整评测的配置必须跑 3 次完整 shadow，**三次结果全部报告**（含中位数与区间），不挑最高分、不只报一次。
4. **门槛不降**：`chunks_auto R@5` 3 次中位 ≥ **0.9472**；表格 **26/26**、串表 **0**、degraded **0**；确定性阶段三次一致。
5. **禁止单题补丁**：不得针对 S02-212/S02-144 等单题加特判、关键词、文档/页码白名单或硬编码；改动须给通用机制解释。
6. **禁止 300 题过拟合**：不得用评测集题目/答案调参、不得按评测集挑选阈值/规则/白名单；参数变更须有多文档/多题型（T1–T8）分布证据与通用理由；同一机制在不同文档上应一致生效。
7. **报告诚实**：未测写「未测」，失败如实写 FAIL；不得只报有利阶段；不得把叠加旧代的库当干净口径；发现副本/代码 SHA 不一致立即停手报 A。
8. **回退**：每组实验保留可回退提交；不破坏旧代数据/不删历史事实；不改默认开关（默认全 `false`）。

## 5. 报告模板（交付单/汇报必含）

```
实验号 / 组别 / 任务：
代码 SHA：            工作树：干净/脏（列出）
副本：1399_db sha256=…（fresh=true）  tables_db sha256=…（fresh=true）
重建：15/15，active_gen=g?，块数 1399=… / tables=…，chunk_hash=…
不变量：跨页合并=0，重复表块=0，重复 logical_key=0，orphan=0，warning=0
FTS：总行数=…，按代=…
单因素：改了什么（仅一项）/ 通用机制理由 / 不涉及单题特判
确定性阶段：chunks_fts R@5=…（3 次一致？） chunks_auto_rrf R@5=…
完整 rerank（≤2 档）：档位=… 三次 R@5=…/…/…（中位 …，区间 …） R@1=… MRR@5=… nDCG@5=… legacy_auto R@5=…（同轮）
表格：26/26？ 串表=0？ mean_rank=…
调用量：embedding HTTP=… 缓存命中=… rerank 次数/tokens=… DeepSeek=0
门禁：专项测试=… 全量 pytest=… ruff=… 泄漏=… 主库/受保护/开关=…
结论：PASS / FAIL / BLOCKED（证据路径）
```
