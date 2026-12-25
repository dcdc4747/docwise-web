# W4.6 基线冻结清单（A，2026-12-26）

> 冻结含义：W4.6 全部实验/验收以本清单为基线对照；基线代码/数据/指标不改写、不重算替换；W4.6 任何改动与基线对比须可复现。

## 1. 代码与仓库基线

| 项 | 冻结值 |
|---|---|
| 集成分支 | `refactor/weknora-agent-integration` @ **`16ad02343279bb63bd90078748aa168f58e2ce90`**（origin+gitee 同步，工作树干净） |
| W4.6 起始前状态 | W4.5 `INTEGRATED`（候选）；W4 `INTEGRATED_WITH_BLOCKERS`（已被 W4.5 解决）；W3 `INTEGRATED`；未合并 `main`；未迁移主库；默认开关全 `false`（backend `legacy`） |
| 后端全量 pytest | **1587 passed**（W4.5 候选 1564 + C-W4.5-1 10 + D-W4.5-1 13）；ruff 干净 |
| 前端 | **67 files / 840 passed** + `vite build` 成功 |
| 契约闸 | **103 = 103 = 103** |
| 泄漏扫描 | 807 文件 0 命中 |
| 受保护两文件 | `backend/tests/test_agent_core.py` sha256 `6eeef0f383e92131876412abec64a8e1a04536db16652d1d39f1355d8df76702`；`frontend/src/style.css` sha256 `d540f9cca6be2ecb76fbe7b2d3ad10872ea68d8fed045e2a5086f10d8f2bdcfe`（未触碰） |
| 主库 | `docwise-web/backend/data/docwise.db` sha256 `26faf405e192f157f6f820c0d409100f511913e4230bcce3b476cf05c76d219e`（未迁移、未写入） |

## 2. 评测副本基线（干净副本：全新复制基础库 → 基线代码重建一次）

基础库（只读源）：`.w2_a_verify/eval_db_1399_a.db` sha256 `2dc3c362b2d8f8f90027b104284e136049f281779064e5c542558fa998b81e9e`；`.w2_a_verify/eval_db_tables_a.db` sha256 `592b055d4e45f0fc55f798a764790eb8ea08b0e057144bb5b7c1cfe0e4fb289e`。

| 副本（`.weknora_w4_eval/`） | sha256 | active gen | 块数 | chunk_hash（active 代） | FTS 行数 | 不变量 |
|---|---|---|---|---|---|---|
| `eval_db_1399_v2.db` | `46f2b423ece297cb7236d972398c16a2808d797483e54aee41d6321f9316b01f` | g2 | 1218 | `771851e1c0fc15d4f614b63821931a990ba3540469726b6c55b8f9a3d6768c13` | 2617 | 跨页合并 0 / 重复表块 0 / 重复 logical_key 0 / orphan 0 / warning 0 / integrity ok |
| `eval_db_tables_v2.db` | `619177304cdecdbff4b8386611c12bf66d863d0ee282820f8d5d3d7eb16e1a25` | g2 | 1232 | `78d5a79e3cdee02e085dddb5cd20808d91fb1aba9faab5126a646d7a02de41f5` | 2648 | 同上 |

- 重建脚本（仓库外）：`.weknora_w4_eval/rebuild_v2_generations.py`；评测脚本：`.weknora_w4_eval/run_w4_shadow_eval.py`（同 `.w2_a_verify/run_a_verify_eval.py` 口径）；严格评测脚本：`.weknora_w4_eval/run_w4_strict_eval.py`。
- 模型版本冻结：`BAAI/bge-m3`（`BAAI/bge-m3@embed-input-v2`）、`BAAI/bge-reranker-v2-m3`、`glm-4v-flash`、`deepseek-flash`（唯一付费）。

## 3. 基线指标（W4.5 候选，冻结）

**检索 shadow（3 次，`w45_1/2/3`，`TOP_N=8`，`top_k=8`，`workers=3`）**
- `chunks_auto R@5 = 0.9506 / 0.9522 / 0.9522`（**中位 0.9522 ≥ 0.9472**，区间 0.9506–0.9522）；#1/#2 仅差 `S02-232` 0.5→1.0（免费 rerank 抖动）。
- R@1 0.7367–0.7400；R@3 0.9033–0.9050；MRR@5 0.8622–0.8641；nDCG@5 0.8763–0.8775；degraded 0。
- 确定性阶段三次一致：`chunks_fts R@5 = 0.8311`、`chunks_auto_rrf = 0.9239`；同轮 `legacy_auto R@5 = 0.9322 / 0.9322 / 0.9339`。
- 表格题：三次均 **26/26、mean_rank 1.00、串表 0、degraded 0**。
- 关键题：S02-212=1.0、S02-144=1.0、S02-227=1.0。
- 免费模型调用（3 次）：rerank 3×652=1956 次 / 4,912,068 tokens；bge-m3 HTTP 0；DeepSeek 0、glm-4v-flash 0。
- 输出：`.weknora_w4_eval/out/w4a1_eval_w45_{1,2,3}_*.json` 与对应 `per_query_*.jsonl`。

**严格评测（A-W4-3，已执行一次，冻结不再重跑除非另行批准）**
- 结果：**226/300 = 75.33%** correct；partial 23（7.67%）；incorrect 51（17.00%，其中 6 条模型非合法 JSON 计 incorrect）；answer_errors 6。
- 输出文件 sha256：`answers_locked_w4strict.jsonl` `c815c89181a5fee73a564f498cfede013c51501529eb28ce13654bd8e4757704`；`judge_results_w4strict.jsonl` `8019382866d949e73f4379b833f5f4522798643926ec2e42a80109bea9bcca95`；`strict_eval_w4strict.json` `8be25a5a5acce2242826994f66d5f7789a5da367ed075b594a579b129c0a7a54`。
- 实际 DeepSeek 调用：**605 次 / 713,825 tokens**（全量 603 次/713,042 + 冒烟 2 次/783；answer 309 含重试、judge 294；answer prompt 492,449/completion 97,053；judge prompt 113,396/completion 10,144）。批准额度 600–620 次 / 1.5–4.0M tokens；**余 15 次未用，6 条非 JSON 不重试**；W4.6-0..3 不再调用 DeepSeek。
- 逐题差异基线（只读核查）：S02-212 页级命中 page 3 但 top8 上下文为相邻问句块（图注块 dense/rerank 排 >20）→ 模型诚实拒答判 incorrect（页级 R@5 ≠ 证据入上下文）；S02-144 由 active-only FTS 修复（p1 FTS #11→#4）。
- 严格评测错误分布（初步关键词归类，详见 `W4_6_error_taxonomy.md`）：incorrect 51 = 拒答 32 + JSON/空 6 + 数值/单位 3 + 表格 2 + 不完整 2 + 其他 6；partial 23 = 不完整 16 + 含糊 1 + 其他 6。

## 4. 实验口径冻结（W4.6 继续沿用并补充）

1. 同一干净副本起点（全新复制基础库 → 当前代码重建一次）、同一代码 SHA、15 文档、300 题、26 表格题；记录副本 sha256、active generation、块数、chunk_hash、FTS 行数、模型版本与调用量（`W4_5_protocol.md` 模板）。
2. 每次只改一个因素；确定性阶段（`chunks_fts` / `chunks_auto_rrf`）先筛选；完整 rerank 每轮最多两档；三次结果全报（不挑最高分）。
3. 检索门槛不降：`chunks_auto R@5` 3 次中位 ≥0.9472、表格 26/26、串表 0、degraded 0。
4. 禁止单题补丁（S02-212/S02-144 等不得写特判/关键词/文档白名单）、禁止 300 题过拟合（不得用评测集调参/挑阈值）。
5. **DeepSeek 调用**：W4.6-0..3 一律 0；8 题冒烟 / 30 题 / 300 题评测须负责人另行批准；获批后按批准次数/token 上限执行并记录实际用量；未获批不得发起。
6. 免费模型（bge-m3 / bge-reranker-v2-m3 / glm-4v-flash）可跑但必须记录次数/tokens；固定模型/版本不换。
7. 每批集成顺序：C → B → A → D（A 为问答主链路与共享文件唯一写入）；每批先测再合；禁止多组同时改同一文件。
