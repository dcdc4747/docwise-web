# W2-B1 交付单：chunks 混合检索（FTS5 + Dense + RRF + Rerank）与 dual 对比（2026-12-25）

- 组：B（解耦重构 · 检索证据链）
- 分支：`refactor/decouple-w2b1-chunk-retrieval`
- worktree：`.decouple_worktrees/w2b1-retrieval`
- 开工基线：`refactor/decouple-integration` @ `cc3cc81b4b88464b1f289e1a78d62148710be28f`（契约 `decoupling-v1.1`；W1-A1/B1/C1/D1 已集成）
- 实现提交：`835e40c36cdfb4739c37bb994c68893dafb44d92`
- 交付单提交：本文件所在提交（分支 HEAD）
- 契约：`docs/contracts/decoupling-v1.md`（`decoupling-v1.1`，§7/§9/§10/§13）
- 结论：**可释放给 A 集成**（默认开关关闭/后端 `legacy` 不变；未改旧链路、未改 schema/迁移、未接 ask/agent/routers/worker/前端）

## 1. 交付文件清单（均为 B 独占文件）

| 文件 | 类型 | 说明 |
|---|---|---|
| `backend/app/decouple/retrieval_backend.py` | 改 | `ChunksRetrievalService` 支持 `mode ∈ {auto, hybrid, fts}`：FTS5 + Dense（`embeddings.embed_texts`，bge-m3）+ RRF（k=60）+ Rerank（`embeddings.rerank`，bge-reranker-v2-m3）；降级矩阵、stages、表号筛选/优先、作用域；`DualRetrievalService` 在 stages 追加 `dual_compare` 对比指标 |
| `backend/tests/test_decouple_retrieval.py` | 改 | 保留 W1 5 用例；仅更新 1 处旧断言：开关关闭时 `mode="hybrid"` 按阶段1语义如实 `chunk_fts`（`degraded=false, fallback_reason=None`），不再标 `hybrid_unavailable` |
| `backend/tests/test_decouple_retrieval_hybrid.py` | 新 | 27 个用例：开关/模式语义、成功路径、RRF k=60/平局、embedding/rerank 故障矩阵（错误码/无 Key/异常/HTTP 层）、无命中、作用域、表号优先/过滤、1200 截断、内部异常、dual 对比 |
| `backend/tests/test_decouple_retrieval_e2e.py` | 新 | 1 个 C→B 端到端用例（mock 阶段1 payload）：`parse_document → extract_tables → EvidenceBuilder → Indexer → ChunksRetrievalService.retrieve` |
| `docs/decoupling/B_W2B1_delivery.md` | 新 | 本交付单 |

**未改动**（核对过 `git status`）：`backend/app/services/retrieval.py`（阶段1 混合检索原样保留）、`models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py`、`routers/**`、`agent/**`、`worker.py`、`frontend/**`、`engine/**`、`parsers/**`、`adapters/**`、`translation.py`、`chunk_edit.py`/`chunk_store.py`/`indexer.py`、两处受保护改动（`backend/tests/test_agent_core.py`、`frontend/src/style.css`）、阶段0/1 证据；未改旧表/未删数据/未做迁移/未碰主库。

## 2. 接口与关键口径

```python
# retrieval_backend.py（新增/调整）
class ChunksRetrievalService:
    retrieve(query: RetrievalQuery) -> RetrievalResult
    get_chunks(...) / rebuild_index(...) / edit_chunk(...) / rollback_chunk(...)  # 保留 W1 行为
class DualRetrievalService:
    retrieve(query) -> RetrievalResult  # 返回 legacy 结果；stages 追加 dual_compare
def rrf_fuse(rank_lists: Sequence[Sequence[int]], k: int = 60) -> dict[int, float]
RERANK_DOC_MAX_CHARS = 1200
```

1. **模式与开关语义（与阶段1一致）**：
   - `mode="fts"`：仅 FTS5（不调外部模型），`used="chunk_fts"`、`degraded=false`；
   - `mode="auto"|"hybrid"` 且 `settings.docwise_stage1_hybrid_retrieval` 为 `False`：如实走 `chunk_fts`（`degraded=false`、不调外部模型、stages 仅 `fts`）；
   - 开关为 `True`：FTS5 + Dense + RRF + Rerank；`used ∈ {chunk_hybrid_rerank, chunk_hybrid_rrf, chunk_fts}`。
2. **降级矩阵**：
   - embedding 失败（`embeddings.ProviderCallError` 任意错误码，含无 Key `embedding_config_missing`；或内部异常归一为 `embedding_unavailable`）→ `used="chunk_fts"`, `degraded=true`, `fallback_reason=<embedding 错误码>`, `error=<错误码>`，候选仅 fts 分，stages `[fts, dense(ok=false)]`；
   - rerank 失败（任意 `rerank_*` 错误码 / 内部异常归一 `rerank_unavailable`）→ `used="chunk_hybrid_rrf"`, `degraded=true`, `fallback_reason=<rerank 错误码>`, `error=<错误码>`，按 rrf 降序，stages `[fts, dense, rrf, rerank(ok=false)]`；
   - 无命中/无作用域块：诚实空 `items`、`error=null`；内部异常不抛栈不 500，返回 `degraded=true, fallback_reason="retrieval_error"`、`error` 记原因（不含 Key）。
3. **stages 口径（与阶段1一致）**：`name/ok/n_in/n_out/ms`；`fts` n_out=表号作用域后的 FTS 顺序长度；`dense` n_in=作用域内参与嵌入的块数、n_out=dense top_n；`rrf` n_in=union 数、n_out=min(top_k, len(rrf_order))；`rerank` n_in=union 数、n_out=最终条数。
4. **候选文本/嵌入/重排**：
   - 作用域：当前 `ParseArtifact(is_current)`、文档 `active` 且未归档未删、`user_id` 收口、`document_ids`、`filters(source_channel/evidence_status)`、`chunk_levels`；
   - 嵌入文本：`heading_path` 面包屑（如有）+ `chunk.text`（表块/行块已含 `header_context` 表头补齐）；查询与块向量均 `embeddings.l2_normalize` 后点积（余弦）；
   - 重排文本：表块/行块前置 `[Table {table_number} 表体]`（`header_context` 若未在 text 中则补 `表头: ...`），统一截断 ≤1200 字符；
   - RRF：`score = Σ 1/(k + rank_i)`，`k=settings.docwise_stage1_hybrid_rrf_k`（默认 60）；`dense`/`rrf`/`rerank` 平局按 `(document_id, chunk_key)` 升序；
   - 表号：`query.table_numbers` 或问题抽取（`Table E.5` / `Tab. 2` / `表 1`）；同表号块按 `table → table_row → caption → 其他` 优先并过滤其他表号，非表块保留；hybrid 下 FTS/Dense/RRF/Rerank 四阶段均生效；
   - 字段/flags 保留：`table_body/table_row/table_caption/table_protected/edited/parent_context`，`scores/ranks` 含 `fts/dense/rrf/rerank`（缺失键=未参与）。
5. **`DualRetrievalService.retrieve`**：不改 legacy 结果的 `used/degraded/items` 语义，仅在 `stages` 追加 `dual_compare`（`ok/n_in/n_out/ms` + `legacy_used/legacy_degraded/legacy_fallback_reason/legacy_hits/chunks_used/chunks_degraded/chunks_fallback_reason/chunks_error/chunks_hits/overlap_key_count/overlap_legacy_block_count/overlap_keys`）；legacy 适配器不可用/异常时仍回落 chunks 并标降级，并追加 `dual_compare`。

## 3. 测试真实结果（本机，2026-12-25）

| 项目 | 命令 | 结果 |
|---|---|---|
| 检索相关定向单测 | `pytest tests/test_decouple_retrieval.py tests/test_decouple_retrieval_hybrid.py tests/test_decouple_retrieval_e2e.py -q` | **32 passed**（W1 5 + 新增 hybrid 27 + e2e 1；1 warning：starlette DeprecationWarning） |
| 后端全量 | `pytest -q --basetemp <仓库外 .decouple_w2b_eval/pytest_tmp>` | **1097 passed, 2 warnings**（135.83s；基线 1069 + 新增 28；warnings 与基线同类） |
| ruff（整个 backend，含 scripts） | `python -m ruff check .` | **All checks passed** |
| 契约闸 | `python scripts/check_contract.py` | **通过：锚点 90 = 代码 90 = 声明 90** |
| 泄漏扫描（提交后 tracked） | `python scripts/scan_secrets.py --repo <worktree>` | **660 文件 / 0 命中**（跳过二进制 29；实现提交 `835e40c` 口径 659 文件 / 0 命中，含本交付单 +1） |
| 前端 | 未触碰 `frontend/**`，**未运行** | 以 A 交接基线为准 |
| 受保护两文件 | `backend/tests/test_agent_core.py` / `frontend/src/style.css` | 未触碰、未提交 |
| 付费调用 | DeepSeek | **0 次**（单测与离线评测均未调用） |

### 3.1 新增单测覆盖（`test_decouple_retrieval_hybrid.py`，27 条）

- 开关关闭：`auto`/`hybrid` → `chunk_fts`、`degraded=false`、不调 `embed_texts`/`rerank`；`mode="fts"` 开关开启也不调模型。
- 成功路径：`used=chunk_hybrid_rerank`、stages `[fts,dense,rrf,rerank]`、scores/ranks 正确、rerank 文档含表块前缀且 ≤1200、`embed` 输入含 query+作用域内块（带面包屑）。
- RRF：`rrf_fuse` k=60 公式；`docwise_stage1_hybrid_rrf_k=10` 生效；全平局按 `(document_id, chunk_key)` 升序（双文档）。
- embedding 失败矩阵：4 个 `embedding_*` 错误码 + 内部异常 → `chunk_fts`；无 Key 不发 HTTP → `embedding_config_missing`；HTTP 429 重试（mock sleep，无真实 sleep）→ `embedding_rate_limited`，日志/结果不含 Key。
- rerank 失败矩阵：4 个 `rerank_*` 错误码 + 内部异常 → `chunk_hybrid_rrf`；无 Key 不发 HTTP → `rerank_config_missing`；HTTP 超时重试 → `rerank_timeout`。
- 无命中：其他用户无作用域块 → 空 `items`/`error=null`/stages 全 ok；`fts` 无命中 → 空 `items`。
- 作用域：`document_ids` / `chunk_levels` 限制嵌入候选数量与结果。
- 表号：hybrid 下（故意让 rerank 偏好 E.5）表号 `Table 1` 仍优先并过滤 E.5；显式 `table_numbers=["E.5"]` 同理。
- 1200 截断与表块前缀；内部异常 → 诚实降级空结果不抛栈。
- `DualRetrievalService`：`dual_compare` 含 legacy/chunks 的 used/degraded/hit 数/重叠 key 数与 legacy block 重叠数；legacy 异常回落 chunks 并标 `legacy_adapter_failed`。

### 3.2 C→B 端到端（`test_decouple_retrieval_e2e.py`）

mock 阶段1 payload（不依赖真实 PyMuPDF/网络）：`parse_document`（PyMuPDFParser）→ `extract_tables`（1 个 Table：`tbl:{doc}:1`、表头 Method/Accuracy/Time、2 行）→ `EvidenceBuilder` → `Indexer` 落新表 → `ChunksRetrievalService.retrieve(mode="fts")`：
- 段落命中 `p0_b1`，带 `heading_path=["1. Introduction"]`、page=1、`legacy_task_id=50`；
- 表体命中 `p0_t0`（`table_number="1"`、`table_body`/`table_protected`、文本含表头 `Method | Accuracy | Time` 与行数据）；
- 表行命中挂 `parent_chunk_key`，带 `table_row`/`table_protected` 与表头文本；
- 表题命中 `p0_b2`（`table_caption`、`table_number="1"`）；
- 表号筛选/优先；`get_chunks(include_parent=True)` 展开整表父块（`table_protected=true, header_context="Method | Accuracy | Time"`）；检索 `include_parent=True` 展开父块带 `parent_context` 且不重复计分；其他用户不可见。

## 4. 离线对比评测（仓库外脚本/结果不提交进仓库）

- 脚本：`D:/新建文件夹/docwise-web项目/.decouple_w2b_eval/run_w2b1_eval.py`（仓库外，未提交）
- 结果：`D:/新建文件夹/docwise-web项目/.decouple_w2b_eval/out/w2b1_eval_full_20261225_060230.json`（全量）、`w2b1_eval_probe_20261225_060152.json`（探针）、`per_query_*_full_20261225_060230.jsonl`、`table_recheck_full_20261225_060230.json`
- 评测库（均仓库外，不碰主库 `backend/data/docwise.db`）：
  - `eval_db_1399.db`：复制 `.stage1_state/eval_db_a_full_20261225_002106.db`（15 文档 / 1399 块，Task/TaskBlock + `task_blocks_fts`），再跑 `backend/scripts/migrate_decouple_v1.py --apply` → 15 documents / 15 parse_artifacts / 0 tables / 1399 evidence / 1399 chunks / 744 translation_bindings；旧表只读；
  - `eval_db_tables.db`：`eval_db_1399` 副本 + 从主库 task 50（D3）**只读**读取的 17 个 `layout.table_id` 表体块（`p12_b9001`、`p20_b9001..9004`、`p21_b9001..9004`、`p22_b9001..9004`、`p23_b9001..9004`）→ 15 文档 / 1416 块 / 14 tables / 1416 chunks；再跑迁移。
  - **说明**：1399 块快照不含 D3 表体补块（`table_recheck_d3.json` 的 `expected_body` 均来自主库 D3 表体补块），因此 300 条页级金标在 1399 块库上评测（与阶段1同语料），26 条表格题在 1416 块库上评测（同一迁移/同一 legacy+chunks 对比）。**语料为 15 文档实验语料，非生产全库。**
- 免费模型调用：SiliconFlow `BAAI/bge-m3` + `BAAI/bge-reranker-v2-m3`（免费）；Key 只从主仓 `backend/.env` 只读进环境变量，不打印/不落盘；`DOCWISE_STAGE1_HYBRID_CACHE_DIR=.stage1_b2_eval/cache` 复用阶段1磁盘缓存。
  - 全量运行 `usage_final`：embedding HTTP **0**（探针阶段已把 chunks 原文向量预热进缓存）、`embedding_cache_hits=163620`、`embedding_cache_misses=0`；rerank HTTP **652**（300 legacy + 300 chunks + 26+26 表格题）、`rerank_tokens=1,209,288`、重试 0；
  - 探针运行（`--probe 3`）`usage_final`：embedding HTTP **26**（781 misses，含 744 个含译文块的原文向量与表格题新块）、`embedding_tokens=81,198`；rerank HTTP **58**、`rerank_tokens=100,792`；
  - 两轮合计（探针 + 全量）：embedding HTTP **26** 次 / rerank HTTP **710** 次；**DeepSeek 0 次**。

### 4.1 300 条页级金标（`eval_db_1399`，页级金标，top_k=8，workers=3）

| 阶段 | R@1 | R@3 | R@5 | R@8 | MRR@5 | nDCG@5 | 降级率 | used |
|---|---|---|---|---|---|---|---|---|
| legacy_fts | 0.4456 | 0.7239 | 0.7878 | 0.8328 | 0.6248 | 0.6568 | 0.0 | legacy_fts 300 |
| chunks_fts | 0.3533 | 0.6389 | 0.6933 | 0.7183 | 0.5290 | 0.5603 | 0.0 | chunk_fts 300 |
| legacy_auto_rrf（强制 rerank 失败） | 0.6272 | 0.8544 | 0.9194 | 0.9328 | 0.7821 | 0.8086 | 1.0（强制） | legacy_hybrid_rrf 300 |
| chunks_auto_rrf（强制 rerank 失败） | 0.5850 | 0.8367 | 0.9089 | 0.9222 | 0.7462 | 0.7783 | 1.0（强制） | chunk_hybrid_rrf 300 |
| legacy_auto（真实 hybrid_rerank） | 0.7317 | 0.8900 | 0.9339 | 0.9506 | 0.8496 | 0.8619 | 0.0 | legacy_hybrid_rerank 300 |
| chunks_auto（真实 hybrid_rerank） | 0.6933 | 0.8733 | 0.9322 | 0.9422 | 0.8235 | 0.8423 | 0.0 | chunk_hybrid_rerank 300 |

- 耗时（per-query）：`legacy_auto` avg 361.88ms / p95 574.54ms / total 108.56s（phase 36.28s）；`chunks_auto` avg 336.75ms / p95 511.20ms / total 101.03s（phase 33.79s）；`legacy_fts` avg 11.87ms；`chunks_fts` avg 4.56ms。
- 降级率说明：`*_auto_rrf` 行为是评测脚本**强制** `embeddings.rerank` 抛 `rerank_unavailable` 以采集 RRF 顺序（降级率 1.0 属预期，不是外部服务故障）；真实 `*_auto` 两后端降级率均 **0.0**（300/300 均达到 hybrid_rerank）。

### 4.2 26 条表格题（`eval_db_tables`，真实 hybrid_rerank）

| 系统 | expected_in_top8 | expected_in_top2 | rank 分布 | mean rank | 串表污染行 | 降级率 | 耗时 |
|---|---|---|---|---|---|---|---|
| legacy_auto | 26 / 26 | 26 / 26 | 1×25、2×1 | 1.04 | 0 | 0.0 | avg 354.45ms / p95 775.49ms / total 9.22s |
| chunks_auto | 26 / 26 | 26 / 26 | 1×26 | 1.00 | 0 | 0.0 | avg 366.52ms / p95 689.95ms / total 9.53s |

- 串表污染 `other_table_bodies`：命中 top8 中 `chunk_type="table"`/`table_body` 且 `table_number` 非空且 ≠ 请求表号的块数；两系统均为 0。

### 4.3 指标差异如实说明

- `chunks_auto` 300 题略低于 `legacy_auto`（R@5 0.9322 vs 0.9339；MRR@5 0.8235 vs 0.8496；R@1 0.6933 vs 0.7317）：迁移后 `RetrievalChunk.text` 仅原文（译文在 `TranslationBinding` 只读视图，未进入 chunks 检索文本），而 legacy 阶段1 组合文本为 `text + "\n" + translated`；chunks 重排/嵌入文本不含译文是主因。是否在后续波次把译文纳入 chunks 检索文本需 A 决定（不改契约字段，属行为增强）。
- `chunks_fts` 300 题低于 `legacy_fts`（R@5 0.6933 vs 0.7878）：chunks FTS 沿用 W1 `_query_tokens`（trigram + 短 CJK LIKE 兜底）词法口径，legacy 走 `fts_hits_for_task`；本波次未改 FTS 口径。
- 表格题 chunks 26/26 排第 1（表号匹配块优先前置 + 表体块保护），legacy 25 个第 1、1 个第 2；两系统均无串表污染。

## 5. 回退方式

- 代码级：`git revert 835e40c36cdfb4739c37bb994c68893dafb44d92`（实现提交）；如已集成，再 `git revert <本交付单提交>`。本任务只改 B 独占文件，无 schema/迁移/旧链路改动，`services/retrieval.py` 原样未改。
- 运行时：默认 `DOCWISE_DECOUPLE_ENABLED=false`、`DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`；即使切 `chunks`，也可用 `settings.docwise_stage1_hybrid_retrieval=false` 或 `mode="fts"` 回到纯 FTS5（不调外部模型）。
- 数据级：未触碰主库与任何旧表；评测临时库与脚本均在仓库外 `.decouple_w2b_eval/`；如 A 需要清理可删除该目录（不在仓库内）。

## 6. 限制与遗留（如实说明）

- 单测全部 mock 外部模型（不真实发外网/不真实 sleep）；离线评测使用真实免费模型（bge-m3 / bge-reranker-v2-m3），无 DeepSeek 调用。
- 评测语料为 15 文档 / 1399 块阶段1快照（表格题为 1399 + 17 个 D3 表体补块 = 1416 块），**不是生产全库**；指标仅用于同语料 legacy vs chunks 对比。
- 1399 块快照缺 D3 表体补块，故表格题未在 1399 块库上评测（该库 `expected_body` 不存在）；已在 JSON 的 `db_tables.note` 与 `tables_26_note` 注明。
- chunks 检索文本不含译文（见 §4.3），`chunks_fts` 词法口径沿用 W1（见 §4.3）；两者均未在本波次改契约或旧链路，留待 A 决定是否后续增强。
- 表格行拆分为 `table_row` 仅对结构化解析产物（`Table.rows` 非空）生效；旧迁移表 `rows=[]` 时保持整表保护块（沿用 W1 口径）。
- 未接 `/ask`、Agent、MCP、routers、worker、前端；`DualRetrievalService` 的 `dual_compare` 仅追加在 `stages`（`n_in/n_out` 沿用兼容字段，另加对比字段），不改变 legacy 结果语义。
- 未实现向量持久化到数据库（仍为外部免费 embedding + 进程内 LRU/可选磁盘缓存，与阶段1一致）。

## 7. 是否可释放给 A 集成

**可释放**：代码、测试、ruff、契约闸、泄漏扫描、受保护文件核对全部通过；分支已推 `origin` 与 `gitee`（未合并集成分支、未合并/推送 main、未 force-push）。集成时注意 `backend/tests/test_decouple_retrieval.py` 的 1 处旧断言更新（开关关闭 `mode="hybrid"` 如实 `chunk_fts`、`degraded=false`，与阶段1语义一致）。
