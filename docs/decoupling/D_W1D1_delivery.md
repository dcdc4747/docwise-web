# W1-D1 交付单：Translation 边界 + legacy 检索适配器（D 组，2026-12-25）

- 状态：**W1-D1 完成，可释放给 A 集成**
- 分支：`refactor/decouple-w1d1-translation-adapter`
- worktree：`.decouple_worktrees/w1d1-translation`
- 基线：`refactor/decouple-integration` @ `daaeb4c5b91ee0c723372da6225d057cd0a37b2b`（含契约 v1.1 / W1-A1 代码 `b001ab0`）
- 代码+测试提交：**`ac924150bcee241582f48304476e44caa72d348c`**
- 交付单提交：本文件所在提交（分支 HEAD，紧接 `ac92415`）
- 契约：`docs/contracts/decoupling-v1.md`（decoupling-v1.1）
- 默认开关：`DOCWISE_DECOUPLE_ENABLED=false`、`DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`（旧链路未改）

## 1. 文件清单（均在 D 独占范围内）

| 文件 | 说明 |
|---|---|
| `backend/app/decouple/translation.py` | **Translation 边界**：`TranslationBoundary`（Job/Artifact/Binding + 产物文件 + 引擎结果包装）。只写 `translation_jobs/translation_artifacts/translation_bindings` 与本边界产物目录，不写证据/检索块/表/解析产物，不触碰 `tasks/task_blocks` |
| `backend/app/decouple/adapters/__init__.py` | 适配层包入口（导出 `LegacyRetrievalService`） |
| `backend/app/decouple/adapters/legacy_adapter.py` | **legacy 适配器**：`LegacyRetrievalService` 实现 `RetrievalService` 协议，只读旧 `tasks/task_blocks/task_blocks_fts` → `RetrievalHit/RetrievalChunk/RetrievalResult` |
| `backend/app/routers/decouple.py`（新） | 只读状态路由 `GET /api/decouple/status`（契约版本/开关生效值；**尚未挂载 `main.py`**，由 A 决定） |
| `backend/tests/test_decouple_adapters_translation.py` | 8 用例：只写 translation 表与产物文件、失败不级联、删除不级联/越界文件不删、引擎结果状态映射、错误码、幂等、契约类型 |
| `backend/tests/test_decouple_adapters_legacy.py` | 10 用例：协议实现与映射、归属/回收站/归档过滤、全库范围、表号筛选、get_chunks、迁移后 document_id/artifact、与迁移脚本键口径一致、不支持操作如实报错、空查询/过滤、hybrid 结果映射、facade 与异常降级 |
| `backend/tests/test_decouple_adapters_router.py` | 2 用例：状态路由默认 legacy / 开关生效值 |

**未修改**：`routers/ask.py`、`worker.py`、前端、`models.py/db.py/main.py/config.py`、`docs/contracts/**`、`services/retrieval.py`、`engine/**`、B/C 独占文件、两处受保护改动。

## 2. 接口

### 2.1 `TranslationBoundary`（`app.decouple.translation`）

构造：`TranslationBoundary(session_factory=None, *, artifact_root=None)`；默认产物根 `storage.OUTPUTS_DIR/translations`。

| 方法 | 行为 |
|---|---|
| `create_job(*, document_id, legacy_task_id=None, tier="fast", source_lang=None, target_lang=None, engine="") -> contracts.TranslationJob` | 校验 Document 存在；`legacy_task_id` 已存在时幂等返回 |
| `get_job / list_jobs(document_id=None)` | 只读 |
| `mark_running(job_id)` / `update_progress(job_id, progress)` | 状态/进度（0–100） |
| `complete_job(job_id, *, translated_path, dual_path, translated_markdown, source_sha256, parse_artifact_id=None, bindings=None) -> contracts.TranslationArtifact` | 置 completed + 建产物 + 可选绑定；不写证据表 |
| `fail_job(job_id, error)` / `cancel_job(job_id, reason)` | 只改 `translation_jobs` 一行 |
| `build_request(document_id, *, source_path=None, terms_path=None, output_dir=None, tier="fast") -> TranslateRequest` | 从 Document 构造引擎请求（只读） |
| `record_engine_result(job_id, result, *, translated_markdown=None, source_sha256=None)` | 包装 `TranslationResult`：completed→产物、failed/cancelled→状态、其余→进度；`result.blocks` **不落库** |
| `write_artifact_file(job_id, filename, content, *, kind="mono") -> str` | 写 `<root>/job_{id}/<filename>`，拒绝路径穿越 |
| `get_artifact / list_artifacts` | 只读 |
| `bind_translation(*, translation_artifact_id, evidence_key, translated_text, status="ok")` | upsert 绑定（`ok/missing/conflict`）；不改 Evidence |
| `list_bindings(translation_artifact_id)` / `translated_text_for(evidence_key, *, document_id=None)` | 只读译文视图 |
| `delete_artifact(artifact_id, *, delete_files=True)` / `delete_job(job_id, *, delete_files=True)` | **只删** translation 三表对应行 + 本边界产物目录内的文件（越界路径拒绝删除）；不级联任何 Document/ParseArtifact/Table/Evidence/RetrievalChunk，也不触碰 `tasks/task_blocks` |
| 错误：`TranslationBoundaryError(code, message)` | `document_not_found / source_missing / job_not_found / artifact_not_found / invalid_filename / invalid_binding / invalid_binding_status` |

### 2.2 `LegacyRetrievalService`（`app.decouple.adapters.legacy_adapter`）

实现 `RetrievalService` 协议（`isinstance(..., RetrievalService) == True`），只读旧表：

- `retrieve(query: RetrievalQuery) -> RetrievalResult`
  - `document_ids` 给定时按篇（旧 task）检索；`document_id` 优先经 `documents.legacy_task_id` 映射，**未迁移时按同号兼容**（`document_id == legacy_task_id`，如实不编造）。
  - `document_ids` 为空 = 全库 FTS（等价旧 `search_blocks` 范围），`used="legacy_fts"`；`mode="hybrid"` 时全库只做 FTS 并如实 `degraded=True, fallback_reason="legacy_library_scope_fts_only"`。
  - 按篇 `mode in ("auto","hybrid")` 且阶段1混合检索开关开启时，惰性委托旧 `services.retrieval.retrieve` 并映射为 `legacy_hybrid_rerank / legacy_hybrid_rrf / legacy_fts`；不可用/异常时降级 FTS 并标 `degraded=True`。
  - 按 `user_id` 收口，排除 `deleted_at`/`archived_at` 非空的文献；支持 `filters.source_channel/evidence_status` 与 `table_numbers`（显式/问题抽取）表号筛选。
  - 映射字段：`legacy_block_id=旧 block_id`、`legacy_task_id=旧 tasks.id`、`evidence_key=ev:{document_id}:{block_id}`、`chunk_key=chk:{document_id}:{chunk_type}:{page|na}:{ordinal}:{hash8}`（与迁移脚本同口径）、`table_key/table_number/page/chunk_type/chunk_level/source_locator/source_channel/evidence_status/scores/ranks/flags`。
  - 异常不抛栈：返回 `degraded=True, fallback_reason="legacy_adapter_error"` 的空结果。
- `get_chunks(*, user_id, chunk_keys, include_parent=False) -> list[RetrievalChunk]`：按 `chunk_key` 返回只读块视图（未迁移时 `parse_artifact_id=0` 占位；已迁移取当前 ParseArtifact id）。
- `rebuild_index(...)`：返回 `IndexReport(errors=[...])`（legacy 只读，如实不支持，不伪装）。
- `edit_chunk / rollback_chunk`：抛 `NotImplementedError`（编辑/回滚需切 chunks 后端）。

### 2.3 路由（未挂载）

`GET /api/decouple/status` → `{contract_version, schema_versions, enabled, retrieval_backend_configured, retrieval_backend_effective}`。只读、无鉴权、无敏感信息。挂载与否由 A 在后续波次决定（挂载前不改变现有 API 契约，契约闸仍 90=90=90）。

## 3. 测试真实结果（worktree 内，2026-12-25）

| 项 | 结果 |
|---|---|
| 新增单测（3 文件） | **20 passed, 1 warning**（2.73s；warning 为 starlette TestClient 既有 DeprecationWarning） |
| 后端全量 pytest | **1015 passed, 2 warnings**（186.43s；基线 995 + 新增 20） |
| ruff（整个 `backend/`，含 `scripts/`） | **All checks passed!** |
| 契约闸 `scripts/check_contract.py` | **通过：锚点 90 / 待实现 0 / 代码 90 = 声明 90** |
| 泄漏扫描 `scripts/scan_secrets.py` | **627 文件 / 0 命中** |
| 前端 | 未触碰任何前端文件，未重跑 vitest/build（由 A 集成时统一回归） |
| 两处受保护改动（主仓库工作区） | sha256 未变：`test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…`，仍未提交 |
| 付费 DeepSeek 调用 | **0 次** |
| 免费模型调用 | **0 次**（全部单测为离线本地/mock） |
| 子 Agent | **0 个**（本对话未启动） |
| 主库 | 未连接、未迁移、未写入 |

新增测试覆盖要点：
1. 翻译边界写入后 `documents/parse_artifacts/tables/evidence_items/retrieval_chunks/retrieval_chunk_revisions/tasks/task_blocks` 行数逐表不变；产物文件只落在边界目录。
2. 失败/取消翻译不改证据状态与文本；`record_engine_result` 的 `blocks` 不落 `task_blocks`。
3. `delete_job`/`delete_artifact` 只删 translation 三表与边界目录内文件；记录为产物路径的目录外文件拒绝删除；证据/文档/解析产物/表/检索块零改动。
4. legacy 适配器与迁移脚本同一份旧数据：`chunk_key/evidence_key/text/chunk_type/table_key/table_protected/header_context/page/channel/status` 逐项一致。
5. 归属隔离（他人/归档/回收站不可见）、全库范围、表号筛选、`result_to_legacy_ask` 兼容、异常降级、不支持操作如实报错。

## 4. 回退方式

- 本任务**全部为新增文件**，未改旧链路/旧表/旧路由/`main.py`/前端；默认开关关闭且检索后端 `legacy`，不合并即零影响。
- 合并后如需回退：`git revert ac92415`（或丢弃本分支）即可，无数据迁移、无 schema 变更、无主库改动。
- 运行期兜底：`DOCWISE_DECOUPLE_ENABLED=false` 或 `DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy` 即回到旧链路（当前 `routers/ask.py` 与 `worker.py` 尚未接入，任何开关都不会改变现网行为）。

## 5. 是否可释放给 A 集成

**是。** 集成注意点：

1. `routers/decouple.py` 未挂载；如 A 决定挂载，需同步更新 `backend/.contract/api.json` 与 `docs/contracts/api.md`（契约闸会校验端点数量）。
2. `LegacyRetrievalService` 在 `mode=auto/hybrid` 时会惰性调用 `app.services.retrieval.retrieve(db, user_id, task_id, query, limit, requested)`（B 独占文件）；若 B 后续改动该函数签名，适配器会捕获异常并降级为 FTS（`degraded=True`），不会 500；建议 A 在集成时确认签名仍兼容。
3. 后续波次（W3-D1）接 worker/ask 时：worker 用 `TranslationBoundary` 只写 translation 表与产物；`/ask` 用 `get_retrieval_service()`（默认 legacy → `LegacyRetrievalService`）。
4. 已知边界（如实）：legacy 全库范围只做 FTS；`get_chunks` 未迁移时 `parse_artifact_id=0` 占位；legacy 不支持 `rebuild_index/edit_chunk/rollback_chunk`；表题块 `table_number` 由表题文字补齐（相对迁移脚本为追加字段，`table_key` 仍为空，`chunk_key/evidence_key` 与迁移完全一致）。
