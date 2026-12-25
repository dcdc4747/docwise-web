# B-W4-1 集成复核报告（A，2026-12-25 23:58）

- 结论：**B-W4-1 代码修复有效但 shadow 门槛未过（按标准重建流程 FAIL，需返工/补充）**。
  - 合并提交：`59db220`（merge `5c218e2` = `e593031` + `5c218e2`）。
  - 标准重建（从 `.w2_a_verify/eval_db_1399_a.db` / `eval_db_tables_a.db` **全新副本**重建一次 g2）后 shadow 三次：`chunks_auto R@5 = 0.9456 / 0.9456 / 0.9456`（中位 **0.9456 < 0.9472**，差 0.0016 = 1 题）；`legacy_auto` 0.9339；`chunks_fts` 0.8211；`chunks_auto_rrf` 0.9206；表格 26/26、串表 0、mean_rank 1.00。三次完全一致（确定性）。
  - B 交付单自报 `0.9489` 经复现确认来自 **DB 状态差异**：B 把 A 旧的 `eval_db_1399_v2.db`（含旧切块器 g2 1189 块）复制后再建 g3，旧 g2 的 1189 条 FTS 行仍留在 `retrieval_chunks_fts` 中，改变了 bm25 语料统计；用同一脚本跑 B 的 `final1399.db` 可复现 0.9489（`chunks_fts` 0.8278）。两边 active 代 chunk 内容哈希完全一致（1203 块）。
  - 唯一差异题：**S02-144（D13 p1，「文中AIGC这一缩写的含义是什么？」）**——干净副本 FTS 中 p1 块排第 **11**（top8 之外，不进 RRF/rerank，召回 0.0）；B 叠加副本排第 **4**（召回 1.0）。即 bm25 排序受非 active 代 FTS 行影响，结果依赖 DB 历史，不可作为标准验收口径。

## 1. 门禁复核（集成 HEAD `59db220`）

| 检查 | 结果 |
|---|---|
| 改动范围 | 仅授权文件：`chunker.py`、`retrieval_backend.py`、`tests/test_weknora_b_w4_*.py`、`test_weknora_b_helpers.py`（3 行测试辅助）、交付单；未改契约默认参数 |
| 不变量（全新重建） | 跨页合并 **0**（原 20）、重复表块 **0**（D3 15 表 15 块，原 17）、重复 logical_key 0、orphan 0、warning 0；1399 副本 1203 块、tables 副本 1217 块；integrity ok |
| 后端全量 pytest | **1536 passed**（1531 + 新增 5） |
| ruff / 契约闸 | All checks passed / **103 = 103 = 103** |
| 前端 vitest + build | **67 files / 840 passed** + build 成功 |
| 泄漏 / 受保护 / 主库 | 0 命中；受保护文件与主库 `26faf405…` 未变；默认开关全 false |
| 模型调用 | DeepSeek 0、glm-4v-flash 0；shadow 3 次 rerank 3×652 次 / 4,897,953 tokens（免费）；bge-m3 HTTP 0 |

## 2. 根因（FTS 候选受非 active 代影响）

- `_fts_search` 的 `WHERE` 已按 `rc.generation = active_generation` 过滤结果，但 SQLite FTS5 `bm25()` 的语料统计覆盖整张 `retrieval_chunks_fts` 表（含旧代行）→ 旧代行数变化会改变同代块的相对 bm25 排序。
- S02-144：干净库（FTS 行 = g1 1399 + g2 1203）p1 块排第 11；B 叠加库（+旧 g2 1189 行）排第 4。`chunks_fts` 与 `chunks_auto` 由此差 1 题。
- 结论：标准验收必须以「全新副本重建一次」为准（与 W4 口径一致、可复现）；叠加旧代库不可作验收基准。B 的修复本身有效（相对 A-W4-2 基线 0.9267 → 0.9456，+0.0189；确定性 FTS 0.7894 → 0.8211），但离 0.9472 仍差 1 题。

## 3. 返工令建议（B-W4-1 补充，授权文件不变）

- 任务：让「全新副本重建一次」的 shadow 达标（`chunks_auto R@5` 3 次中位 ≥0.9472），不得依赖旧代残留行。
- 建议方向（B 自选，不改契约默认参数则无需 §18 proposal）：
  1. FTS 候选池/进入 RRF+rerank 的候选数：当前 `_FTS_SCAN_MULTIPLIER`/`_MIN_SCAN_LIMIT` 与 `top_k=8` 只让 FTS 前 8 进 RRF；S02-144 的 p1 块在干净库排 11，扩大 FTS→RRF/rerank 候选（或融合前保留更多 FTS 候选）可让其进入 rerank 重排；需实测不引入其他回归。
  2. 或处理非 active 代 FTS 行对 bm25 的污染（例如检索期对 FTS 语料按代隔离的等价方案；不得物理删除历史代事实/破坏显式 `generation=` 查询）。
- 验收（必须按此流程）：从 `.w2_a_verify/eval_db_1399_a.db`、`eval_db_tables_a.db` 全新复制 → A 的 `rebuild_v2_generations.py`（集成分支代码）重建一次 → `run_w4_shadow_eval.py` 3 次：`chunks_auto R@5` 中位 ≥0.9472（报区间 + 同轮 `legacy_auto`）、表格 26/26 串表 0、跨页合并 0/重复表块 0；后端全量 ≥1536 + 新增、ruff 干净；不改共享/契约/主库/开关；DeepSeek 0。
- A-W4-3 严格评测（已获批 600–620 次/1.5–4.0M tokens）**继续 BLOCKED**，待 shadow 达标后在最终候选版本上执行，避免浪费一次性额度。
