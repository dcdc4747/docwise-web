# B-W2-2 交付单：Embedding 持久化缓存 + 检索后端 v2（代隔离/父子上下文/管理方法）

- 组别：B 检索证据链
- 分支：`refactor/weknora-retrieval`（worktree `.weknora_worktrees/retrieval`）
- 基线：`refactor/weknora-agent-integration` @ `af07f48367fb6b34fa17f872ff767202cb0838fb`
- 代码提交：`a9ff777f3cea6e30df87cff8a5f688738c0104f0`（检索/缓存接线 + 测试；`embedding_cache.py` 实现随 `5f1b1456a2d655ceaccd5c169d3971e6ce2ef933` 提交，因 `chunk_edit` 重索引依赖）
- 契约：`weknora-agent-v2` §5 / §6 / §7 / §15.4 / §15.6
- 未合并 `main` / 未并入集成分支；主库未迁移未写入（sha256 `26faf405…` 未变）；默认开关保持 `false + legacy`；两处受保护改动/`engine/**`/翻译 OCR 未碰。

## 1. 改动文件（仅 B 独占文件）

| 文件 | 说明 |
|---|---|
| `backend/app/decouple/retrieval_backend.py` | 代隔离作用域（去 `is_current` 强制，v1/v2 分支）、dense 嵌入缓存编排与六键统计、`scope`/`dense` 缓存字段/`parent_expand` 阶段、命中父字段与 flags、`result.generation/chunker_version/context_expanded`、`ChunkAdminService` 9 方法、`DualRetrievalService` 转发；`rebuild_index` 在 v2 开关开启时走建代 |
| `backend/app/decouple/embedding_cache.py` | canonical 归一化/哈希/模型版本/缓存键、float32 LE pack/unpack 与校验、`table_available`、`load_vectors`、`store_vectors`（冲突安全 + hit_count best-effort）、进程内 LRU、`cache_stats` 六键 |
| `backend/app/services/embeddings.py` | 仅 `clear_embedding_cache()` 追加清理 v2 内存 LRU；`embed_texts`/`rerank` 签名与降级矩阵未改 |
| `backend/app/decouple/adapters/agent_adapter.py` | `_discover_chunk_keys` 按 active generation 收口（v2 不要求 `is_current`）；`_load_document_chunks` 兼容 `ChunkListPage` 分页逐页取全；非本人 `ChunkNotFoundError` 返回 `[]`（保持旧行为） |
| `backend/app/decouple/evidence_builder.py` | `_default_channel` 补 `"docx" → SourceChannel.DOCX`（§15.1） |
| `backend/tests/test_weknora_b_cache.py` | 11 用例（规范化/键公式/float32/读写/命中不发 HTTP/坏行修复/版本隔离/失败不缓存/表缺失退化/fts 不嵌入/rerank 失败 query 一次） |
| `backend/tests/test_weknora_b_retrieval_v2.py` | 11 用例（代隔离/显式代/回滚/legacy fallback/非 current artifact/父子上下文/表行父块/truncate/flags/混合代/管理方法与编辑/服务建代/Agent） |
| `backend/tests/test_decouple_retrieval_hybrid.py` | 仅 1 处旧断言适配：同一用例第二次检索前清空持久缓存以继续验证作用域收窄（未删断言；旧 21 用例仍全过） |

## 2. 公开签名与行为

### `embedding_cache.py`
- `canonical_text(text)` = NFC + `\r\n`/`\r`→`\n` + `strip`（内部空白不动）；`text_sha256`；`canonical_sha256`
- `model_version_for(model, input_version=None)` → `f"{model}@{settings.docwise_embedding_input_version}"`（默认 `embed-input-v2`）
- `cache_key_for(model, model_version, text_sha256)`（复用 `contracts.embedding_cache_key`）
- `embed_input_text(*, text, heading_path=None, translation=None, separator=" > ")`（面包屑+正文+译文，与 `_embed_text` 同口径）
- `pack_vector(vec) -> (dim, float32 LE blob)`；`unpack_vector(blob, dim) -> list[float] | None`（`dim>0`、`len==dim*4`、有限值）
- `table_available(db)`（sqlite_master 探测，不 DDL）；`load_vectors(db, *, model, model_version, text_hashes)`；`store_vectors(db, *, model, model_version, entries, hit_keys=None) -> bool`（`ON CONFLICT(model, model_version, text_sha256)` 更新向量/维度修复坏行；失败 warn 返回 False；独立会话调用由编排层负责）
- `mem_get/mem_put/clear_memory_cache`（退化 LRU）；`cache_stats(...)` 固定六键。

### `ChunksRetrievalService`（实现 `ChunkAdminService` 冻结签名）
- `list_chunks(*, user_id, document_id, generation=None, chunk_type=None, status=None, page=None, limit=50, cursor=None) -> ChunkListPage`（`ordinal ASC, chunk_id ASC`；cursor=base64url(`ordinal:chunk_id`)；limit 1–200；默认代 active_generation → g1（有 v1 行）→ null；`ChunkNotFoundError.error_code="document_not_found"` 用于文档不存在/非本人）
- `get_chunk(*, user_id, chunk_key, generation=None)`；`list_chunk_revisions(*, user_id, chunk_key, limit=200)`（revision 倒序）
- `set_chunk_locked` / `archive_chunk` / `restore_chunk`（`generation=None`）；`list_generations(*, user_id, document_id)`；`build_generation(*, user_id, document_id, parse_artifact_id=None, chunker_version=None)`（开关未开抛 `FeatureDisabledError`）；`rollback_generation(*, user_id, document_id, generation) -> ChunkGeneration`
- `edit_chunk/rollback_chunk` 接受并透传 `expected_revision/reindex/generation`；`DualRetrievalService` 同名转发（`ChunksRetrievalService` 异常原样抛出）；legacy 后端缺失方法由 facade 抛 `ChunkAdminUnavailableError`

### 检索语义
- **代隔离**：`chunks` 后端作用域 `rc.generation = COALESCE(d.active_generation,'g1')`，并在 active_generation 无 active 块且 `allow_legacy_fallback=true` 时回退 g1；`allow_legacy_fallback=false` 仅 active 代；`query.generation` 显式按该代；v2 块不要求 `ParseArtifact.is_current`，v1 块仍要求 `is_current`；`get_chunks`/父子查询/agent 发现同步遵守。
- **embedding cache**：不额外受 `docwise_weknora_v2_enabled` 门控（dense 阶段且表存在即用）；表缺失/异常退化进程内 LRU 且 `persisted=false`；候选按 `(model, model_version, text_sha256)` 查 DB，miss 去重后与 query 合并**一次** `embed_texts`；query 只进入一次（全命中则零嵌入调用）；坏行按 miss 并写回修复；失败不缓存；写失败仅 warn。`RetrievalResult.embedding_cache` / `stages[dense]` 固定六键：`persisted, query_embed_calls, candidate_total, cache_hits, cache_misses, embedded_texts`（`query_embed_calls=1` 表示 dense 阶段 query 解析步骤一次，命中缓存亦为 1；`embedded_texts` 为去重候选文本实际送入数量，不含 query，全命中为 0）。
- **父子上下文**：`include_parent=true` 且命中为 v2 块时，每条 hit 附 `parent_text/parent_heading_path/parent_page/parent_truncated`（`max_parent_chars=4000`，超限按句末截断，无句末硬截），flag `parent_expanded`，不再把父块塞成额外 hit；`context_expanded` = 实际附上非空 `parent_text` 的 hit 数；表行父块为整表块且 `table_key/table_number` 保留；旧 v1 块保持 v1 展开行为（旧测试零回归）；阶段新增 `scope`（v2 上下文）、`parent_expand`（v2 父上下文）与 dense 缓存字段。
- **结果字段**：所有命中同代同版本时填 `result.generation/chunker_version`；混合不同代/版本或缺失时为 `None`（每条 hit 自带真实值）；flags 追加 `carried_edit`/`carried_locked`/`orphaned_edit`/`upstream_changed`/`parent_expanded`，旧 flags 未改名。
- **编辑重索引**：`reindex=true` 同步尝试单文本向量并写缓存成功 → `index_state="fresh"`；嵌入不可用/无配置/表缺失/写失败 → `index_state="stale"`（不抛错，D 映射 `embedding_status="deferred"`、`synced=true`）；`reindex=false` 不调用嵌入、保持 stale（D 映射 `skipped`）；`expected_revision` 仅显式传入时校验，不匹配 `ChunkRevisionConflictError`。

## 3. 评测（同语料同脚本口径，仓库外 `.bv2_eval/`）

- 数据准备：复制 `.decouple_w4a1_eval/eval_db_1399_w4a1.db` / `eval_db_tables_w4a1.db` 到仓库外 `.bv2_eval/eval_db_1399_bv2.db` / `eval_db_tables_bv2.db`；用 `.bv2_eval/v2_migrate_eval.py` 应用 v2 schema：新增 21 列、3 张新表（`chunk_generations`/`embedding_cache`/`vision_ingest_jobs`）、4 个索引（含部分唯一索引 `uq_chunk_generations_doc_active`）；对账旧表计数：`documents 15 / parse_artifacts 15 / retrieval_chunks 1399→保留 / revisions 1399` 与表格库 `retrieval_chunks 1416`，`PRAGMA integrity_check=ok`，旧表数据零改动；**主库只读未写**。
- 评测脚本：`.bv2_eval/run_bv2_eval.py`（复制 `.decouple_w4a1_eval/run_w4a1_eval.py` 并仅改路径/CWD + 记录 `embedding_cache`/`generation` 字段；导入代码指向 `refactor/weknora-retrieval` worktree）。Key 仅从主仓 `backend/.env` 进程内读取；环境 HTTP 代理（`127.0.0.1:10808` 返回 502）会导致 rerank `rerank_unavailable` 降级；最终有效运行使用直连（`env -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY`）。注意：评测语料 `parse_artifacts` 为 v1 解析（无 `markdown_doc/nodes`），本次 R@5 验证走 `active_generation=NULL → g1` 回退行（验证新缓存/后端/父块/统计链路），Chunker v2 真实产物链路由 43 个单测覆盖验证；未用 DeepSeek（0 次）。

### 3.1 300 题页级金标（`chunks_auto`，hybrid + rerank）

| 指标 | 数值 |
|---|---|
| `chunks_auto` used | `chunk_hybrid_rerank` × 300，`degraded_rate=0.0` |
| 页级 R@5 | **0.9472**（门槛 ≥0.9472，达标；与 W4 基线持平） |
| R@1 / R@3 / R@8 | 0.7467 / 0.9067 / 0.9522 |
| MRR@5 / nDCG@5 | 0.8652 / 0.8770 |
| 对照 `legacy_auto` R@5 | 0.9339（`legacy_hybrid_rerank`×300，degraded 0.0） |
| 对照 `chunks_fts` / `legacy_fts` R@5 | 0.8228 / 0.7878 |
| `chunks_auto_rrf`（强制 rerank 失败→RRF） | 0.9311（与 W4 基线一致，`chunk_hybrid_rrf`×300） |

### 3.2 26 条表格题（`eval_db_tables` v2 副本）

| 指标 | chunks_auto | legacy_auto |
|---|---|---|
| `expected_in_top8` | **26/26** | 26/26 |
| `expected_in_top2` | **26/26** | 26/26 |
| mean_rank / rank_counts | **1.0**（rank1×26） | 1.04（rank1×25，rank2×1） |
| **串表污染行 / 污染项** | **0 / 0** | 0 / 0 |
| degraded_rate | **0.0** | 0.0 |
| used | `chunk_hybrid_rerank`×26 | `legacy_hybrid_rerank`×26 |

### 3.3 embedding cache 统计（同评测）

- `chunks_auto`（300 题，前序 rrf 阶段已填充 DB 缓存）：`persisted_all=true`；`candidate_total_sum=37835`；`cache_hits_sum=37835`；`cache_misses_sum=0`；`embedded_texts_sum=0`；`query_embed_calls_sum=300`；`queries_with_query_embed_once=300`（**同批二次检索候选全命中、候选嵌入 0 次、query 每查询恰 1 次**）。
- `chunks_auto_rrf`（300 题，缓存冷启动阶段）：`candidate_total_sum=37835`；`cache_hits_sum=34372`；`cache_misses_sum=3463`；`embedded_texts_sum=3370`（去重后）；`query_embed_calls_sum=300`，`persisted_all=true`。
- 表格 26 题 `chunks_auto`：`persisted_all=true`；`candidate_total_sum=4680`；`cache_hits_sum=4140`；`cache_misses_sum=540`；`embedded_texts_sum=540`；`query_embed_calls_sum=26`。
- 结果文件：`D:/新建文件夹/docwise-web项目/.bv2_eval/out/w4a1_eval_bv2ok_20261225_205155.json`（仓库外，未提交）。

### 3.4 免费模型调用量（`usage_final`；DeepSeek **0**）

| 模型 | 调用 | tokens | 说明 |
|---|---|---|---|
| bge-m3（embedding） | HTTP 3 次 / 3 calls | 201 | 评测前置磁盘缓存命中 86885 次；DB 缓存首次冷启动 miss 3 条触发 HTTP |
| bge-reranker-v2-m3（rerank） | HTTP 652 次 / 652 calls | 1,506,564 | 300 legacy + 300 chunks + 26 表格 ×2 系统；无重试 |
| deepseek-flash / glm-4v-flash | 0 | 0 | DeepSeek 0 次；视觉模型 0 次 |

## 4. 真实测试输出

```text
$ python -m ruff check .        # 整个 backend
All checks passed!

$ python -m pytest -q tests/test_weknora_b_*.py
43 passed, 1 warning in 6.47s

$ python -m pytest -q           # 全量后端
1391 passed, 2 warnings in 271.05s (0:04:31)
```

## 5. 限制与未完成/待集成

- `retrieval_service.py` 为 A 独占未改：`result_to_legacy_ask` 追加 `generation/embedding_cache` 新键（契约 §7）由 A 在集成/W3 落地；facade 管理方法已由 A 冻结并已被 `ChunksRetrievalService`/`Dual` 实现。
- D 路由需注意：`ChunkNotFoundError` 实例 `.error_code` 可能是 `document_not_found` 或 `chunk_not_found`；空文本 `ChunkInvalidRequestError.error_code="invalid_text"`；reindex 响应三态由返回块 `index_state` + 请求 `reindex` 推导（`reindex=false→skipped`；`reindex=true 且 fresh→ready`；否则 `deferred`，`synced=true`）。
- 评测 R@5 在 v2 schema 迁移副本的 g1 回退行上完成（语料无 v2 结构节点）；Chunker v2 真实节点/保护区/表 v2 链路由单测与 helper 构造的 v2 artifact 验证，未用真实 PDF 重建 15 文档 v2 代。
- 旧测试适配 1 处：`test_decouple_retrieval_hybrid.py::test_dense_respects_scope_document_ids_and_chunk_levels` 第二次检索前清空持久缓存（保留原断言与作用域验证意图），因新契约要求缓存命中不再重复嵌入。
- 默认表行组参数保持 `8 行 / 600 字`，未调参；表格 26/26 与串表 0 达标。
- `DualRetrievalService` 仍以 legacy 结果为对外返回并在 `stages` 追加 `dual_compare`（未返回 chunks 的 embedding_cache，属既有契约）。

## 6. 回退方式

- 代码回退：`git revert a9ff777`（检索/缓存接线）与 `git revert 5f1b145`（如整体回退 W2-B）；默认开关 `false + legacy` 下旧链路与 1348 旧测试不受影响。
- 运行期回退：保持 `docwise_decouple_enabled=false`/`docwise_weknora_v2_enabled=false`；不迁移主库；已建 generation 仅用 `rollback_generation` 翻指针；不删任何表/行。
- 评测脚本/副本/输出均在仓库外 `.bv2_eval/`，不随分支提交；主库与受保护文件哈希未变。
