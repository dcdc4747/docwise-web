# A-W1-0 交付单：v2 共享契约 / 模型 / 配置增量落地

- 日期：2026-12-25
- 分支：`refactor/weknora-agent-integration`（集成分支）
- 实现提交：`a6253d1fe7332ba33f63a1357dfaa4a5498fca20`（本交付单为随后独立提交）
- 依据：`docs/weknora/W1_kickoff_draft.md` §1、`docs/contracts/weknora-agent-v2.md`

## 1. 改动文件

| 文件 | 改动 |
|---|---|
| `backend/app/decouple/contracts.py` | `CONTRACT_VERSION = "weknora-v2.0"`（新增别名 `WEKNORA_CONTRACT_VERSION`）；`SCHEMA_VERSIONS` 保留 v1 键原值并追加 v2 键（`markdown_doc`、`parse_artifact_v2`、`table_v2`、`retrieval_chunk_v2`、`retrieval_result_v2`、`chunk_generation`、`embedding_cache`、`vision_ingest_job`）；常量 `EMBEDDING_INPUT_VERSION="embed-input-v2"` / `CHUNKER_VERSION_V1` / `CHUNKER_VERSION_V2` / `DEFAULT_GENERATION_V1="g1"`；新枚举 `StructureNodeType / ProtectedRegionKind / TableRenderFormat / ChunkGenerationStatus / IndexState / ChunkRevisionAction / VisionJobStatus / VisionErrorCode` 及注册表；新 dataclass `StructureNode / ProtectedRegion / MarkdownDoc / TableCellSpan / ChunkGeneration / EmbeddingCacheEntry / VisionRegion / VisionIngestJob`；辅助函数 `embedding_model_version()` / `embedding_cache_key()`；对既有 `ParseArtifact / Table / RetrievalChunk / RetrievalChunkRevision / RetrievalQuery / RetrievalHit / RetrievalResult / IndexOptions / IndexReport` **只追加带默认值字段**（`ParseArtifact/Table/RetrievalChunk` 的 `schema_version` 默认仍为 v1；`RetrievalResult.schema_version` 默认 `retrieval_result.v2`） |
| `backend/app/models.py` | 新表 `chunk_generations`（含部分唯一索引 `uq_chunk_generations_doc_active`：同文档至多一个 `status='active'`）、`embedding_cache`（PK `cache_key`，唯一 `(model, model_version, text_sha256)`，`vector` LargeBinary）、`vision_ingest_jobs`（唯一 `(document_id, idempotency_key)`）；追加列：`documents.active_generation`、`parse_artifacts.markdown_doc/parser_supports`、`tables.has_spans/render_format/gfm_markdown/html_markdown/cell_spans/header_row_count/caption_text`、`retrieval_chunks.generation/chunker_version/logical_key/node_ids/protected_kinds/table_row_start/table_row_end/carried_from_generation/upstream_changed/source_orphaned` + 两个索引 |
| `backend/app/config.py` | 追加 `docwise_weknora_v2_enabled=False`、`docwise_weknora_vision_worker_enabled=False`、`docwise_weknora_chunker_version="weknora-chunker-2.0.0"`、`docwise_embedding_input_version="embed-input-v2"`；`docwise_decouple_enabled=False` / `..._retrieval_backend="legacy"` 未动 |
| `backend/.env.example` | 追加对应 4 行注释示例（无真实 Key） |
| `backend/tests/test_weknora_contract_v2.py` | 新增 10 个测试：版本/追加键、枚举、新类型序列化、缓存键、旧对象默认不变、建表与列、generation 部分唯一索引/默认值、embedding 唯一键、vision 幂等键、开关默认关闭 |
| `backend/tests/test_decouple_adapters_legacy.py` / `test_decouple_adapters_router.py` / `test_decouple_w1a1.py` | 仅把 5 处硬编码版本断言 `"decoupling-v1.1"` 更新为 `"weknora-v2.0"`（契约版本号升级；行为未变）。集成提示：D/B 后续拉到本提交时以新版本号为准 |
| `docs/contracts/weknora-agent-v2.md` | §0 补充落地口径：`SCHEMA_VERSIONS` 保留 v1 键原值、v2 以追加键提供（避免改动 v1 默认行为的测试面） |

## 2. 验证（实测命令与输出）

| 检查 | 命令 | 结果 |
|---|---|---|
| 新增契约测试 | `python -m pytest -q tests/test_weknora_contract_v2.py` | **10 passed**（2.72s） |
| 关键解耦回归子集 | `pytest tests/test_decouple_w1a1.py tests/test_decouple_adapters_router.py tests/test_decouple_adapters_legacy.py tests/test_decouple_parser*.py tests/test_decouple_chunk_edit.py tests/test_decouple_evidence.py tests/test_decouple_indexer*.py` | **151 passed**（11.46s） |
| 后端全量 | `python -m pytest -q`（集成 worktree） | **1288 passed, 2 warnings**（211.36s；原 1278 + 新 10） |
| ruff | `python -m ruff check .`（整个 backend，含 scripts） | **All checks passed!** |
| 契约闸 | `python scripts/check_contract.py` | **通过：90 = 90 = 90**（本波未加路由） |
| 泄漏扫描 | `python scripts/scan_secrets.py --repo <集成 worktree>` | **711 文件 / 0 命中** |
| 受保护改动 | `sha256sum -c .stage1_state/protected_files.sha256`（主仓） | `test_agent_core.py` OK、`style.css` OK |
| 主库 | `sha256sum docwise-web/backend/data/docwise.db` | `26faf405…` 未变（未迁移、未写） |
| 模型调用 | — | DeepSeek **0 次**；免费模型 **0 次** |

## 3. 说明与限制

- **只追加**：v1 默认值/行为不变（`ParseArtifact/Table/RetrievalChunk` 默认 `schema_version` 仍为 v1；v2 生产者须显式写 v2）。新增列在 ORM 中已映射，**未迁移的旧库不能直接跑新代码查询**：必须按 §11 先由 `migrate_weknora_v2.py`（D，W3 交付）建列/表后才启用；W2 评测副本亦需先应用 v2 迁移。
- `IndexOptions` 无 `to_dict()`（既有设计），测试直接断言属性；未新增方法，避免改旧行为。
- 新增表当前仅在测试用 `Base.metadata.create_all` 可见；生产库/主库未建。
- 版本断言更新触及 D 两个测试文件（`test_decouple_adapters_*.py`），仅版本字符串替换；D 若在 W1/W2 编辑同文件需基于最新集成分支避免冲突。

## 4. 给 C 的开工信号

**共享字段已落地（commit `a6253d1`），C 可全面开工 W1（Markdown v2 / Table v2 / DOCX Parser）**。C 必须基于该提交（或从它拉出的 `refactor/weknora-parser`）开发，直接使用 `contracts.py` 中 `StructureNode / ProtectedRegion / MarkdownDoc / TableCellSpan / StructureNodeType / ProtectedRegionKind / TableRenderFormat` 以及 `models.py` 追加列；不得再改 `contracts.py/models.py/config.py`，缺字段提 proposal。
