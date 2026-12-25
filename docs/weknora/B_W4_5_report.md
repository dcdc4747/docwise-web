# B-W4.5 实验报告：FTS 语料隔离 + 短段合并边界保护（候选版本）

- 组别：B 检索证据链
- 分支：`refactor/weknora-retrieval`（worktree `D:/新建文件夹/docwise-web项目/.weknora_worktrees/retrieval`）
- 基线：`381a89ac3a525df04069daea873b1794ccaa08fa`（`refactor/weknora-agent-integration`，`git fetch origin && git merge --ff-only` 快进）
- 共同基线口径：W0–W3 INTEGRATED；W4 INTEGRATED_WITH_BLOCKERS；干净副本重建一次 shadow `chunks_auto R@5 = 0.9456`（门槛 0.9472）；表格 26/26、串表 0；后端 1536、前端 840、契约闸 103；主库未迁移、默认开关未切、未合并 main
- 子 Agent 峰值：**1**（只读审计子 Agent：FTS/BM25 语料统计与候选池真实限制；未改任何文件；配额 B≤1 已用 1）
- 模型：固定 `BAAI/bge-m3` + `BAAI/bge-reranker-v2-m3`；DeepSeek **0** 次、glm-4v-flash **0** 次；翻译线 OCR 未动
- 改动文件（仅 B 授权）：`backend/app/decouple/chunker.py`、`backend/app/decouple/retrieval_backend.py`、`backend/tests/test_weknora_b_w4_chunker.py`、`backend/tests/test_weknora_b_w4_retrieval.py`、本报告 + `docs/weknora/B_W4_5_fts_proposal.md`；未改共享/契约/前端/C/D/`routers/**`/`worker.py`/`engine/**`；未改契约默认参数

## 0. 结论先行

- **干净副本全新重建一次**（从 `.w2_a_verify/eval_db_1399_a.db` / `eval_db_tables_a.db` 新复制 → 用 B 代码重建 g2 一次 → 全量 shadow 3 次）：`chunks_auto R@5 = 0.9522 / 0.9522 / 0.9522`（中位 **0.9522**，区间 0.9522–0.9522 ≥ 0.9472；相对 W4 干净基线 0.9456 **+0.0066**）；同轮 `legacy_auto = 0.9339`；表格 **26/26、mean_rank 1.00、串表 0**；degraded 0。
- 两项通用质量升级（非单题补丁、未用任何题目特判）：
  1. **查询期 active-only FTS 语料隔离**（`retrieval_backend.py`）：FTS 临时表只装入当前用户 active 代的块，`bm25()` 语料统计不再受历史代/归档行影响 → 结果可复现、不删历史事实、显式 `generation=` 查询仍可用；同时修复 S02-144 类历史污染（干净库 S02-144 p1 原排第 11 → 进入 top8）。
  2. **短段合并边界保护**（`chunker.py`）：多行且各行均不以句末标点收尾的结构化短块（作者/单位/图注类，如姓名+职务+机构）不并入相邻段 → 保留原始 evidence 边界（S02-212 由 0.0 恢复 1.0；非针对单题，规则为通用版面启发式）。
- 不变量保持：跨页合并 **0**、重复表块 **0**（15 表 15 块）、重复 logical_key 0、orphan 0、warning 0、locator/页级出处不丢；表格 26/26、串表 0。

## 1. 实验协议执行记录

| 项 | 记录 |
|---|---|
| 干净起点 | `.w2_a_verify/eval_db_1399_a.db`、`eval_db_tables_a.db` 全新复制到仓库外 `b_w45/`（未改 A 的源库） |
| 重建 | 干净副本重建一次：基线代码（381a89a 集成分支脚本）→ g2 1203 块 / 1217 块；改进代码（B worktree，同重建逻辑）→ g2 **1218** 块 / **1232** 块 |
| active generation | 均为 `g2` |
| FTS 行数 | 干净基线库 2602（g1 1399 + g2 1203）；污染复现库 3791（+旧 g2 1189）；改进库 2617 / 2648（表行含历史 g1） |
| chunk 内容哈希（active 代，sha256 前 16 位） | 基线 1203 块 `f4a5df5dc1f4ae67`；改进 1399 库 1218 块 `a81d7c917e4ff011`；改进 tables 库 1232 块 `1ae5b7805b171552` |
| 模型版本 | `BAAI/bge-m3`（embedding）/ `BAAI/bge-reranker-v2-m3`（rerank），固定不变 |
| 单因素原则 | 先做确定性阶段（`chunks_fts` / `chunks_auto_rrf`）单因素筛选；完整 rerank **只选 1 档**（≤2 档上限）：合并保护 + active-only FTS + 父块不参与召回 + 子窗去重 + 默认 `top_n=8` |
| 三次全报 | 完整 rerank 3 次结果全报（见 §4），不挑最高分 |

## 2. FTS 污染复现与 active-only 原型

### 2.1 复现（修复前，干净库 vs 叠加库）

| 库 | 状态 | retrieval_chunks 行 | FTS 表行数 | S02-144（D13 p1）FTS 位置 | chunks_fts R@5 | chunks_auto_rrf R@5 |
|---|---|---|---|---|---|---|
| `clean1399.db` | 全新重建一次（g1 1399 + g2 1203） | 1399 + 1203 | **2602** | 第 **11**（top8 外，p1 未召回） | 0.8211 | 0.9206 |
| `final1399.db` | 在旧 v2 库上再建 g3（含旧 g2 1189 行） | 1399 + 1189 + 1203 | **3791** | 第 **4**（p1 召回） | 0.8278 | — |

- 根因确认：`_fts_search` 的 `WHERE` 已按 active 代过滤结果，但 SQLite FTS5 `bm25()` 的 N/df/avgdl 统计覆盖整张 `retrieval_chunks_fts`（含历史代/归档/其他文档行）；叠加旧代行改变 bm25 排序，S02-144 因此差 1 题（0.9456 vs 0.9489）。属 DB 历史依赖，不可作验收口径。

### 2.2 active-only FTS 原型（查询期临时 FTS 表，不改 schema）

- 实现：`_scope_sql(query, corpus_only=True)` 生成"当前用户 + active 代 + active 状态 + 有效文档"的语料条件；`_fts_search` 每次查询在 `temp.retrieval_chunks_fts_scope`（FTS5 trigram，列同主表）装入该语料，结果再按完整查询作用域（`document_ids` / `filters` / `chunk_levels` / 切窗父块排除）过滤并 `bm25()` 排序；**不删除/不改写任何历史代行**。
- 复现验证（同一 S02-144 查询）：
  - `clean1399.db` 与 `final1399.db`（FTS 行 2602 vs 3791）返回的 top8 页与 bm25 分数**逐项完全一致**（`[2,3,2,1,3,8,4,7]`，top3 分数 `-6.5279 / -6.4708 / -6.4589`），p1 均进入 top8。
  - 显式 `generation="g1"` 查询仍命中历史代（测试覆盖，见 §6）。
- 对整体指标（干净基线 chunks，确定性）：`chunks_fts R@5` 0.8211 → **0.8311**（+0.0100），`chunks_auto_rrf R@5` 0.9206 → 0.9206；S02-144 FTS/RRF 均 1.0。
- 方案文档见 `docs/weknora/B_W4_5_fts_proposal.md`（含后续 schema 级 active FTS 表 proposal 与取舍，未获批准前只落地查询期原型，不改 models/contracts）。

## 3. 因素实验（确定性阶段，单因素；固定 chunk artifacts）

### 3.1 检索因素（干净基线 chunks 1203，active-only FTS，`top_n=8`）

| 配置 | 切窗父段落参与召回 | 子窗去重 | chunks_fts R@5 | chunks_fts R@1 / MRR@5 | chunks_auto_rrf R@5 | chunks_auto_rrf R@1 / MRR@5 |
|---|---|---|---|---|---|---|
| **默认（采用）** | 否（仅上下文） | 是 | **0.8311** | 0.5783 / 0.7132 | **0.9206** | 0.6206 / 0.7771 |
| 父块参与 | 是 | 是 | 0.8194 | 0.5783 / 0.7102 | 0.9139 | 0.6072 / 0.7714 |
| 去重关 | 否 | 否 | 0.8261 | 0.5783 / 0.7128 | 0.9156 | 0.6172 / 0.7764 |
| 两者都关（W4 旧口径） | 是 | 否 | 0.8128 | 0.5783 / 0.7088 | 0.9106 | 0.6072 / 0.7697 |

结论：父块仅作上下文与同父子窗去重均为正向因素，叠加最优。

### 3.2 切块因素（active-only FTS，默认检索口径）

| 配置 | 块数 | chunks_fts R@5 | chunks_auto_rrf R@5 | 说明 |
|---|---|---|---|---|
| W4 基线块（merge+window） | 1203 | 0.8311 | 0.9206 | 跨页 0、重复表块 0 |
| **结构化短块保护（采用）** | **1218** | **0.8311** | **0.9239** | 179 个合并块（原 188）；S02-212 RRF 0.0→1.0；保留作者/单位块 evidence 边界 |
| 不合并（`min_paragraph_merge=false`） | 1557 | 0.8178 | 0.9206 | 窗口保留；切块更碎 |
| 不切窗（`chunk_size_max=5000`） | 1063 | 0.8378 | 0.9244 | 确定性最高但需改契约默认参数，未采用（未改默认值） |
| 逐节点块（`parent_child=false`） | 1400 | 0.8211 | 0.9311 | 无合并无窗口；仅作对照 |

结论：结构化短块保护在**不改契约默认参数**前提下同时提升 FTS/RRF 并恢复 S02-212；"不切窗"虽确定性略高但属契约默认值变更（需 A 裁决），本波未改默认参数。

### 3.3 候选池筛选（固定 guard chunks 1218，active-only FTS）

| top_n | FTS 候选召回 | Dense 候选召回 | Union 候选召回 | Union 平均大小 | 确定性 chunks_auto_rrf R@5 | R@8 |
|---|---|---|---|---|---|---|
| **8（默认，采用）** | 0.8394 | 0.9272 | 0.9506 | 11.46 | **0.9239** | 0.9306 |
| 12 | 0.8722 | 0.9583 | 0.9750 | 16.74 | 0.9178 | 0.9411 |
| 16 | 0.8972 | 0.9583 | 0.9817 | 21.45 | 0.9211 | 0.9411 |

结论：放宽候选池提升候选召回与 R@8，但 RRF@5 不升且 rerank 输入/token 增加；确定性筛选保留默认 `top_n=8`（候选池真实限制：FTS 仅前 `top_n` 进 RRF、dense 全量打分取 `top_n`、union ≤2×`top_n`、rerank 输入=union）。

## 4. 完整 rerank 结果（1 档配置，3 次全报）

配置：结构化短块保护 + active-only FTS + 父块仅上下文 + 子窗去重 + 默认 `top_n=8`；干净副本全新重建一次（g2 1218 块 / tables 1232 块）。

| 运行 | chunks_auto R@1 | R@3 | R@5 | MRR@5 | nDCG@5 | 平均延迟 | p95 | legacy_auto R@5（同轮） | degraded |
|---|---|---|---|---|---|---|---|---|---|
| #1 | 0.7400 | 0.9033 | **0.9522** | 0.8633 | 0.8773 | 513.3 ms | 692.9 ms | 0.9339 | 0.0 |
| #2 | 0.7400 | 0.9033 | **0.9522** | 0.8638 | 0.8776 | 514.2 ms | 671.1 ms | 0.9339 | 0.0 |
| #3 | 0.7333 | 0.9033 | **0.9522** | 0.8599 | 0.8747 | 431.7 ms | 550.2 ms | 0.9339 | 0.0 |

- **chunks_auto R@5 三次中位 = 0.9522（区间 0.9522–0.9522）≥ 门槛 0.9472**；同轮 legacy_auto 0.9339；未挑单次最优、未放宽阈值。
- 确定性阶段三次一致：`chunks_fts R@5 = 0.8311`（R@1 0.5783 / MRR@5 0.7132）、`chunks_auto_rrf R@5 = 0.9239`（degraded 1.0 强制）；`legacy_auto_rrf = 0.9194`。
- 表格题（26 题）：三次均 **26/26（top8）**、top2 26/26、mean_rank **1.00**、**串表 0**、degraded 0；同轮 legacy 26/26（mean_rank 1.04、串表 0）。
- 模型调用（3 次完整 shadow 合计）：`bge-reranker-v2-m3` **1956 次 / 4,912,068 tokens**（每次 652 次 / 1,637,356 tokens，免费）；`bge-m3` 3 次运行 HTTP **0 次**（embedding 缓存命中 83,270–83,549 次/次，miss 0）；诊断阶段真实免费调用合计 bge-m3 **2 次 / 794 tokens**；**DeepSeek 0、glm-4v-flash 0**。

## 5. 代码变更清单与设计说明

| 文件 | 变更 |
|---|---|
| `backend/app/decouple/chunker.py` | 新增 `_is_structured_short_block`：短块（<120 字）且 `markdown` 多行、各行均不以句末标点收尾（作者/单位/图注类）不参与短段合并（既不作为合并起点也不被并入）；保留原有同页/同章节/非保护区/证据页一致约束。合并块仍保留 `evidence_keys` 全量列表与首证据定位（原始 evidence 边界不被抹掉）；"组合块仅作派生视图"的 schema 级方案见 §7 与 proposal。 |
| `backend/app/decouple/retrieval_backend.py` | ① `_scope_sql(query, corpus_only=False)`：新增语料口径（用户 + active 代 + active 状态 + 有效文档，不含文档/过滤条件）；② `_fts_search`：查询期 `temp.retrieval_chunks_fts_scope` FTS5 trigram 表装入 active 语料，`bm25()` 在 active 语料上计算，结果再按完整作用域过滤；不删历史行、不改 schema；③ 模块级实验开关 `_EXCLUDE_WINDOW_PARENTS` / `_DEDUP_CHILD_WINDOWS`（默认 True=生产口径，仅实验脚本 monkeypatch 拆因素）；其余 W4 修复（父块仅上下文、FTS/dense/最终子窗去重）保持。 |
| `backend/tests/test_weknora_b_w4_chunker.py` | 新增 1 用例：作者/单位结构化短块不被并入相邻问句，保留各自 evidence_key。 |
| `backend/tests/test_weknora_b_w4_retrieval.py` | 新增 1 用例：两份文档 g2 内容相同但 g1 历史代是否含目标词不同 → active-only FTS 的 g2 命中分数完全一致；显式 `generation="g1"` 仍可检索历史代。 |

## 6. 测试与门禁

```text
$ python -m ruff check .        # 整个 backend
All checks passed!

$ python -m pytest -q --basetemp="D:/新建文件夹/docwise-web项目/.weknora_worktrees/_bw45_tmp"
1538 passed, 2 warnings in 236.04s (0:03:56)   # W4 基线 1536 + 新增 2
```

- 不变量（改进重建库）：跨页合并 **0**、重复表块 **0**（15 表 15 块）、重复 logical_key 0、orphan 0、warning 0、integrity ok；表格 26/26、串表 0；locator/页级出处未丢（合并块 `page` 与 `evidence_keys` 页一致，子窗保留自身 evidence/page）。
- 禁区自查：主库 `docwise.db` sha256 `26faf405e192…` 未变；`backend/tests/test_agent_core.py`（`a8387dd5…`）与 `frontend/src/style.css`（`d540f9cc…`）未变；默认开关全 false；未合并 main、未自行并入集成分支、未强推；无 Key 泄漏。
- 评测副本/脚本均在仓库外 `D:/新建文件夹/docwise-web项目/.weknora_w4_eval/b_w45/`（未提交）；A 的 `.weknora_w4_eval` 原脚本与 DB 未被修改。

## 7. 限制、未采用项与回退

- 未改契约默认参数（`chunk_size_max=900` / `min_paragraph_merge=true` / `parent_child=true` / `top_n=8`）；未改 schema/models/contracts；active-only FTS 以查询期临时表实现，后续 schema 级常驻 active FTS 表方案见 `B_W4_5_fts_proposal.md`（待 A/D 批准）。
- "组合块仅作派生视图"（原 evidence 块为叶子、合并/窗口仅派生检索视图）需要 `RetrievalChunk` 新字段或新表/契约修订，本波只做到：结构化短块不合并 + 合并块保留 `evidence_keys` 全量 + 窗口子块保留原 evidence/page；完整派生视图方案已在 proposal 列出，等 A 裁决。
- 候选池放宽（top_n 12/16）确定性候选召回更高但 RRF@5 不升，未采用；若后续重排预算允许可再评估。
- 未执行 A-W4-3 严格通过率（DeepSeek 一次性额度），未调用 DeepSeek/glm-4v-flash；未迁移主库/切流。
- 回退：`git revert <本波提交>`（仅 2 个源文件 + 2 个测试文件 + 文档）；运行期默认开关全 false 时旧路径不变；无 schema/数据改动，无需 DB 回滚。
