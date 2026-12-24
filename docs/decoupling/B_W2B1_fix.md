# W2-B1-fix 交付单：续表表头/表键边界与译文只读视图检索对齐（2026-12-25）

- 组：B（解耦重构 · 检索证据链）
- 分支：`refactor/decouple-w2b1-fix`
- worktree：`.decouple_worktrees/w2b1-fix`
- 基线：`refactor/decouple-integration` @ `5a5d54ee1a7c1a61ac78302c86e95d1b2e7c16c8`（W1-A1/B1/C1/D1 + W2-B1/B2/C1 已集成；W2-B1 需返工）
- 实现提交：`fb520a9f5cd9d8f2821b3a1682a5677194427f98`
- 交付单提交：本文件所在提交（分支 HEAD）
- 契约：`docs/contracts/decoupling-v1.md`（`decoupling-v1.1` §5/§6/§7/§9/§10/§13）
- 结论：**可释放给 A 集成**；W2-B1 验收两类未通过项均已修复，300 题 `chunks_auto` 各项指标均不低于 `legacy_auto`，26 表格题保持 26/26、串表 0、mean rank 1.00

## 1. 交付文件清单（均为 B 独占 + 本次返工授权文件）

| 文件 | 类型 | 说明 |
|---|---|---|
| `backend/app/decouple/evidence_builder.py` | 改 | 删除从表体文本/`raw_text` 反推表头（`table_header_of`）；新增 `table_number_from_key` 稳健解析自动键/续表键；续表沿 `parent_table_key` 用 C 的 `resolve_header_rows` 继承根表表头（用于警告/n_cols，不写回伪造值）；表号→Table 根表优先；表题绑定优先同页续表；`续表`/`(continued)` 表题识别；无表题自动键续表继承根表表号用于检索（key 保持唯一） |
| `backend/app/decouple/indexer.py` | 改 | `_header_context` 在 `Table.header_rows=[]` 且 `parent_table_key` 非空时用 `resolve_header_rows(table, tables_by_key)` 解析继承表头；整表块/`table_row` 子块文本与 `header_context` 实际使用继承表头 |
| `backend/app/decouple/retrieval_backend.py` | 改 | 只读加载 `TranslationBinding.translated_text`（最新 binding 优先、按 evidence_keys 顺序拼接去重）进入嵌入/重排文本；FTS 译文召回与阶段1 分词/兜底口径对齐；迁移表题块有效表号用于表号作用域（不改 DB/`chunk_store`） |
| `backend/tests/test_decouple_evidence.py` | 改 | 更新 1 处旧断言：`header_rows=[]` 时不再从表体反推表头（断言 `[]` + 缺少表头警告） |
| `backend/tests/test_decouple_evidence_w2fix.py` | 新 | 4 个用例：`table_number_from_key`、不反推表头、续表继承表头/根表优先/表题绑定、C→B 续表端到端（同表号续表 + 无表题跨页续表自动 key + 无父表无表头表） |
| `backend/tests/test_decouple_retrieval_translation.py` | 新 | 7 个用例：译文进入 embed/rerank 且 `hit.text` 保持原文、仅译文命中（fts+hybrid）召回、无译文行为不变、FTS 分词口径对齐、短词兜底、迁移表题块有效表号、多 evidence_keys/最新 binding |
| `docs/decoupling/B_W2B1_fix.md` | 新 | 本交付单 |

**未改动**（核对过 `git status`）：`chunk_store.py`、`chunk_edit.py`、`parsers/**`（仅只读 import `resolve_header_rows`）、`models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py`、`routers/**`、`agent/**`、`worker.py`、`frontend/**`、`engine/**`、`translation.py`、`adapters/**`、`docs/contracts/**`、迁移脚本、两处受保护改动（`backend/tests/test_agent_core.py`、`frontend/src/style.css`）；未合并/未推送 `main`；未删数据/未迁移主库；未 force-push。

## 2. 接口与口径变化

### 2.1 续表表头/表键（C→B 边界，契约 §5）

1. **禁止反推表头**：`EvidenceBuilder` 已删除从表体块文本 / `Table.raw_text` 用 `table_header_of` 推导 `header_rows` 的逻辑；缺表头时 `header_rows=[]` 并诚实 warning `表 {key} 缺少表头（未编造）`。旧迁移 Table 自带 `header_rows` 原样保留。
2. **续表继承表头**：对 `header_rows=[]` 且 `parent_table_key` 非空的表，沿 `parent_table_key` 调用 `parsers.table_extractor.resolve_header_rows(table, tables_by_key)`（最大深度沿用 C 实现 5）继承根表表头；取不到保持 `[]`，不编造。
   - `EvidenceBuilder` 用继承后的有效表头计算 `n_cols` 与缺失表头 warning（续表有继承表头不误报「缺少表头」）；**不写回** `Table.header_rows`（保留 C 契约「续表本页无表头」形状）。
   - `Indexer.build_chunks` 同时按 `tables_by_key` 解析有效表头，因此即使 DB 中续表 `header_rows` 仍为空，整表块与 `table_row` 子块的 `header_context` 与文本也实际前置继承表头。
3. **表键解析 `table_number_from_key`**（`evidence_builder.py`）：
   - `tbl:{doc}:p{page}:{seq}` → `None`（自动键不得把 `p{page}:{seq}` 当表号）；
   - `tbl:{doc}:{number}:p{page}`（及 `:p{page}:{suffix}`）→ `{number}`；
   - `tbl:{doc}:{number}` → `{number}`。
4. **表号→Table 映射根表优先**：同表号多表（根表 + 续表）时，`table_by_number` 优先根表（`parent_table_key` 为空/不在表集合内，其次 page 最小）；表题绑定优先同页表（续表页上的表题绑定到该页续表，否则根表）；表体绑定继续显式 `block.table_key` → 同页唯一表 → 同页最近表。
5. **无表题续表（自动 key）口径**：不把 `p{page}:{seq}` 当表号；沿 `parent_table_key` 继承根表真实 `table_number`（用于表号筛选/优先），`table_key` 保持自动 key 唯一（如 `tbl:{doc}:p3:1` + `table_number="1"`）。
6. **表题识别兼容**：`looks_like_table_caption` 支持 `(continued)` / `(续)` 括号表题与 `续表 1 ...` 前缀（只用于表题绑定，不改 C 解析器）。
7. **迁移表题块有效表号**：`retrieval_backend` 对 `table_number` 为空的历史迁移块按「字段 → `table_key` → 表题文本」计算有效表号，用于表号作用域匹配/过滤与 `hit.table_number`/`table_caption` flag，对齐阶段1 legacy 对表题块的表号口径（不改 DB 字段）。

### 2.2 检索质量对齐（译文只读视图 + FTS 口径）

1. **译文只读视图加载**：按 chunk 的 `evidence_keys` 顺序（含 `evidence_key`）读取 `TranslationBinding.translated_text`（`status="ok"`，按 `translation_artifact_id DESC, binding_id DESC` 最新优先），拼接去重非空译文；不写库、不改 `RetrievalChunk.text` 契约语义/数据库 text 字段/`hit.text`。
2. **Dense 嵌入文本**：标题面包屑（如有）+ `chunk.text` + `"\n"` + 译文（若有），对齐阶段1 `combined_text = text + "\n" + translated`。
3. **Rerank 文本**：保留表块/行块 `[Table N 表体]` 前缀与表头逻辑 + `chunk.text` + `"\n"` + 译文（若有），统一截断 ≤1200 字符。
4. **FTS 口径**：
   - `retrieval_chunks_fts` 仍只索引 `chunk.text`/`markdown`（未改 schema/触发器）；
   - `_query_tokens` / `_short_cjk_terms` 只读对齐 `services.search.task_query_tokens` / `task_short_cjk_terms`（ASCII ≥3、CJK 去虚词后 3 字滑窗 + 2 字滑窗兜底，上限 16）；
   - 译文召回：对作用域内（user/active 文档/current ParseArtifact/filters/chunk_levels/document_ids）chunks，用 `TranslationBinding.translated_text` 做 LIKE 匹配 query tokens + 短词，映射到 `chunk_id`；同一 (chunk, evidence_key) 仅取最新 binding，同一 chunk 匹配词数去重；译文命中分=匹配词数（不伪造 bm25）；
   - 合并排序：存在「强命中」（`retrieval_chunks_fts` 文本 bm25 或译文 tokens 命中）时，按 `-bm25 + 0.5 × 译文匹配词数` 降序、平局 `(document_id, chunk_key)` 升序；FTS 命中保留 bm25 原分，纯译文命中给匹配词数；无强命中时走短 CJK LIKE 兜底（译文 OR 原文），按 `(document_id, ordinal, chunk_key)` 文档顺序排序（对齐阶段1 LIKE 兜底顺序）；
   - `fts` 模式与 `auto`/`hybrid` 模式均生效；降级矩阵、stages、scores/ranks 语义保持 W2-B1 原样。

## 3. 测试真实结果（本机，2026-12-25）

| 项目 | 命令 | 结果 |
|---|---|---|
| B 相关定向测试 | `pytest tests/test_decouple_evidence.py tests/test_decouple_indexer.py tests/test_decouple_retrieval.py tests/test_decouple_retrieval_e2e.py tests/test_decouple_retrieval_hybrid.py tests/test_decouple_evidence_w2fix.py tests/test_decouple_retrieval_translation.py -q` | **52 passed**（1 warning：starlette DeprecationWarning；含新增 4 + 7 用例） |
| 后端全量 | `pytest -q --basetemp <仓库外 .decouple_w2b1_fix_eval/pytest_tmp_full>` | **1180 passed, 2 warnings**（147.00s；基线 1169 + 新增 11；warnings 与基线同类） |
| ruff（整个 backend，含 scripts） | `python -m ruff check .` | **All checks passed** |
| 契约闸 | `python scripts/check_contract.py` | **通过：锚点 90 = 代码 90 = 声明 90** |
| 泄漏扫描（提交后 tracked） | `python scripts/scan_secrets.py --repo <worktree>` | **677 文件 / 0 命中**（跳过二进制 29；含新增 2 测试 + 本交付单） |
| 前端 | 未触碰 `frontend/**`，未运行 | 以 A 交接基线为准 |
| 受保护两文件 | `test_agent_core.py` / `style.css` | 未触碰、未提交 |
| 付费调用 | DeepSeek | **0 次** |

## 4. 离线对比评测（仓库外脚本/结果不提交进仓库）

- 脚本：`D:/新建文件夹/docwise-web项目/.decouple_w2b_eval/run_w2b1_fix_eval.py`（仓库外，未提交）
- 最终结果：`D:/新建文件夹/docwise-web项目/.decouple_w2b_eval/out/w2b1_fix_eval_full2_20261225_064905.json`（探针：`w2b1_fix_eval_probe_20261225_064210.json`；中间全量：`w2b1_fix_eval_full_20261225_064331.json`）
- 评测库（均仓库外，不碰主库）：复用已迁移的 `eval_db_1399.db` / `eval_db_tables.db` 的只读副本 `eval_db_1399_fix.db` / `eval_db_tables_fix.db`（15 文档；1399 / 1416 块；0 迁移重跑，不改旧库/旧结果）；旧表只读。
- 免费模型调用：SiliconFlow `BAAI/bge-m3` + `BAAI/bge-reranker-v2-m3`（免费）；Key 只从主仓 `backend/.env` 只读进进程环境变量，不打印/不落盘；`DOCWISE_STAGE1_HYBRID_CACHE_DIR=D:/新建文件夹/docwise-web项目/.stage1_b2_eval/cache` 复用磁盘缓存。
  - 最终全量（`full2`）：`embedding_http_requests=0`、`embedding_cache_hits=163628`、`embedding_cache_misses=0`；`rerank_http_requests=652`、`rerank_tokens=1,506,709`、重试 0；
  - 探针（`probe 3`）：`embedding_http_requests=0`、`embedding_cache_hits=13373`；`rerank_http_requests=58`、`rerank_tokens=109,948`；
  - 中间全量（`full`）：`embedding_http_requests=0`；`rerank_http_requests=652`、`rerank_tokens=1,448,600`；
  - 本轮合计：embedding HTTP **0**、rerank HTTP **1,362**、rerank tokens **3,065,257**、重试 0；**DeepSeek 0 次**。

### 4.1 300 条页级金标（`eval_db_1399_fix`，页级金标，top_k=8，workers=3）

| 阶段 | R@1 | R@3 | R@5 | R@8 | MRR@5 | nDCG@5 | 降级率 | used |
|---|---|---|---|---|---|---|---|---|
| legacy_fts | 0.4456 | 0.7239 | 0.7878 | 0.8328 | 0.6248 | 0.6568 | 0.0 | legacy_fts 300 |
| chunks_fts | **0.5572** | **0.7539** | **0.8228** | **0.8544** | **0.6991** | **0.7202** | 0.0 | chunk_fts 300 |
| legacy_auto_rrf（强制 rerank 失败） | 0.6272 | 0.8544 | 0.9194 | 0.9328 | 0.7821 | 0.8086 | 1.0（强制） | legacy_hybrid_rrf 300 |
| chunks_auto_rrf（强制 rerank 失败） | 0.6372 | 0.8600 | 0.9311 | 0.9361 | 0.7922 | 0.8181 | 1.0（强制） | chunk_hybrid_rrf 300 |
| legacy_auto（真实 hybrid_rerank） | 0.7317 | 0.8883 | 0.9339 | 0.9506 | 0.8493 | 0.8617 | 0.0 | legacy_hybrid_rerank 300 |
| chunks_auto（真实 hybrid_rerank） | **0.7467** | **0.9100** | **0.9472** | **0.9522** | **0.8661** | **0.8776** | 0.0 | chunk_hybrid_rerank 300 |

- 对比 W2-B1 原基线：`chunks_auto` R@5 0.9322 → **0.9472**、MRR@5 0.8235 → **0.8661**、nDCG@5 0.8423 → **0.8776**；`chunks_fts` R@5 0.6933 → **0.8228**。
- 耗时（per-query）：`legacy_auto` avg 362.85ms / p95 589.93ms / total 108.85s；`chunks_auto` avg 371.82ms / p95 599.97ms / total 111.55s；`legacy_fts` avg 13.44ms / total 4.03s；`chunks_fts` avg 8.39ms / total 2.52s。
- 降级率说明：`*_auto_rrf` 行为是评测脚本**强制** `embeddings.rerank` 抛 `rerank_unavailable` 以采集 RRF 顺序（降级率 1.0 属预期）；真实 `*_auto` 两后端降级率均 **0.0**（300/300 均达到 hybrid_rerank）。

### 4.2 26 条表格题（`eval_db_tables_fix`，真实 hybrid_rerank）

| 系统 | expected_in_top8 | expected_in_top2 | rank 分布 | mean rank | 串表污染行 | 降级率 | 耗时 |
|---|---|---|---|---|---|---|---|
| legacy_auto | 26 / 26 | 26 / 26 | 1×25、2×1 | 1.04 | 0 | 0.0 | avg 341.39ms / p95 595.07ms / total 8.88s |
| chunks_auto | 26 / 26 | 26 / 26 | 1×26 | 1.00 | 0 | 0.0 | avg 331.86ms / p95 411.88ms / total 8.63s |

- 串表污染 `other_table_bodies`：命中 top8 中 `chunk_type="table"`/`table_body` 且 `table_number` 非空且 ≠ 请求表号的块数；两系统均为 0。
- 表格题结论与 W2-B1 基线保持一致（26/26、串表 0、mean rank 1.00），未回退。

## 5. 回退方式

- 代码级：`git revert fb520a9f5cd9d8f2821b3a1682a5677194427f98`（实现与测试提交）；如已集成，再 `git revert <本交付单提交>`。本任务只改 B 独占文件与授权测试/交付单，无 schema/迁移/旧链路改动。
- 运行时：默认 `DOCWISE_DECOUPLE_ENABLED=false`、`DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`；即使切 `chunks`，也可用 `settings.docwise_stage1_hybrid_retrieval=false` 或 `mode="fts"` 回退纯 FTS5。
- 数据级：未触碰主库与任何旧表；评测临时库/脚本/结果均在仓库外 `.decouple_w2b_eval/` 与 `.decouple_w2b1_fix_eval/`，可按 A 需要清理（不在仓库内）。

## 6. 限制与遗留（如实说明）

- 单测全部 mock 外部模型（不真实发外网/不真实 sleep）；离线评测使用真实免费模型（bge-m3 / bge-reranker-v2-m3），无 DeepSeek 调用；Key 未进仓库/日志/结果/交付单。
- 评测语料为 15 文档 / 1399 块阶段1快照（表格题为 1399 + 17 个 D3 表体补块 = 1416 块），**不是生产全库**；指标仅用于同语料 legacy vs chunks 对比。
- 本轮 embedding HTTP 为 0 是因 `.stage1_b2_eval/cache` 已包含阶段1 legacy `text + "\n" + translated` 组合文本向量（与 chunks 新嵌入文本一致）而全部命中缓存；若清空缓存需重新调用免费嵌入模型。
- 译文召回使用 LIKE + 匹配词数启发式（不伪造 bm25），与阶段1 真实 trigram FTS bm25 并非逐分等价；`chunks_fts` 在 300 题上各项均高于 `legacy_fts`，但排序不完全相同。
- 迁移表题块的 `table_number` 字段仍为空（未改迁移脚本/DB），检索层按表题文本计算有效表号用于作用域与返回；后续若迁移/重建重跑 Indexer，表题块会带真实 `table_number`。
- 无表题自动键续表选择「继承根表 `table_number`、保持自动 `table_key` 唯一」：便于表号筛选/优先，但同一表号的根表与续表在 `table_key` 上仍可区分；`table_number_from_key("tbl:{doc}:p{page}:{seq}")` 始终返回 `None`。
- 未接 `/ask`、Agent、MCP、routers、worker、前端；`DualRetrievalService` 语义未改。
- 未实现向量持久化到数据库（仍为外部免费 embedding + 进程内/磁盘缓存，与阶段1一致）。

## 7. 是否可释放给 A 集成

**可释放**：代码、测试、ruff、契约闸、泄漏扫描、受保护文件核对全部通过；实现/测试提交与交付单提交在 `refactor/decouple-w2b1-fix`，已推 `origin` 与 `gitee`（未合并集成分支、未合并/推送 main、未 force-push）。集成时无需改 A/D 测试；W2-B1 的默认开关/后端语义不变（默认 `legacy`），A 集成后可进入 W3-B1 切换评估。
