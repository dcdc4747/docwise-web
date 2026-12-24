# W1-B1 交付单：EvidenceBuilder + Table 绑定 + Indexer 最小实现（2026-12-25）

- 组：B（解耦重构 · 检索证据链）
- 分支：`refactor/decouple-w1b1-evidence-indexer`
- worktree：`.decouple_worktrees/w1b1-evidence`
- 开工基线：`refactor/decouple-integration` @ `daaeb4c5b91ee0c723372da6225d057cd0a37b2b`（契约 `decoupling-v1.1`）
- 代码提交：`7acfe8308db747c3da9bcaff3328ef9200ccc918`
- 交付单提交：本文件所在提交（分支 HEAD）
- 契约：`docs/contracts/decoupling-v1.md`（`decoupling-v1.1`，§13 拍板口径）
- 结论：**可释放给 A 集成**（默认关闭 / legacy，不改旧链路，不接 ask/agent/routers/worker）

## 1. 交付文件清单（均为 B 独占文件）

| 文件 | 说明 |
|---|---|
| `backend/app/decouple/evidence_builder.py` | `EvidenceBuilder`：ParseArtifact + Table → `Evidence[]`；表题/表号/表头绑定、标题面包屑、父子证据、OCR 状态口径、`evidence.v1` 字段 |
| `backend/app/decouple/chunk_store.py` | ORM↔契约转换；`persist_evidence`（Evidence/Table 幂等、版本化）；`persist_chunks`（Chunk 幂等、revision、locked 保护、软归档旧块）；`ensure_retrieval_fts`/`rebuild_fts` |
| `backend/app/decouple/indexer.py` | `Indexer` 协议实现 + `build_chunks` 纯函数：父子块（document→section→paragraph/table→table_row）、标题面包屑、表格保护（整表一块、不硬切、`table_protected=true`）、表头补齐（`header_context`） |
| `backend/app/decouple/retrieval_backend.py` | `ChunksRetrievalService`（`RetrievalService` 协议，波次1 为 FTS-only 最小实现）+ `DualRetrievalService` 最小双读骨架 |
| `backend/app/decouple/chunk_edit.py` | `edit_chunk` / `rollback_chunk` / `set_chunk_locked`；权限收口、表格块不可编辑、revision append-only |
| `backend/tests/test_decouple_evidence.py` | 5 用例：表题/表号/表头绑定、多表就近绑定、面包屑/父子、OCR/失败产物、幂等与证据版本化 |
| `backend/tests/test_decouple_indexer.py` | 4 用例：父子块/面包屑/表格保护/表头补齐、幂等落库+FTS 可检索、重建保留 locked/用户编辑、跨 ParseArtifact 重建保留 locked |
| `backend/tests/test_decouple_retrieval.py` | 5 用例：FTS 命中字段、用户/归档收口、表号优先与过滤、模式降级与空结果、`get_chunks(include_parent)`、dual 行为 |
| `backend/tests/test_decouple_chunk_edit.py` | 4 用例：编辑写 revision+FTS 更新、表格块不可编辑/越权、回滚恢复与历史保留、锁定开关 |
| `docs/decoupling/B_W1B1_delivery.md` | 本交付单 |

**未改动**（按要求）：`backend/app/services/retrieval.py`（B 独占但本波次不需要改，旧检索链路原样保留）、`models.py/db.py/main.py/config.py`、`routers/**`、`agent/**`、`worker.py`、`frontend/**`、`engine/**`、C 的 parsers、`contracts.py`/`retrieval_service.py`/`parsers/base.py`/`conftest.py`、`frontend/src/mock/contract.js`、阶段0/1证据。

## 2. 对外接口

```python
# evidence_builder.py
class EvidenceBuilder:
    name = "evidence-builder"; version = "evidence-builder-1.0.0"
    def build(self, artifact, tables) -> EvidenceBuildResult  # {evidence, tables, warnings}
def looks_like_table_caption(text) -> bool

# indexer.py
def build_chunks(document, artifact, evidence, tables, options=None)
    -> tuple[list[RetrievalChunk], list[str]]
class Indexer:
    name = "chunk-indexer"; version = "chunk-indexer-1.0.0"
    def __init__(self, db: Session | None = None)
    def index(self, document, artifact, evidence, tables, options=None) -> IndexReport

# chunk_store.py
def ensure_retrieval_fts(db) -> bool
def rebuild_fts(db) -> None
def persist_evidence(db, *, document_id, parse_artifact_id, result) -> dict[str, int]
def persist_chunks(db, *, document_id, parse_artifact_id, chunks, options=None) -> IndexReport
def chunk_to_contract / evidence_to_contract / table_to_contract / document_to_contract / artifact_to_contract
def snapshot_chunk(obj) -> dict

# chunk_edit.py
def edit_chunk(db, *, user_id, chunk_key, text, note=None) -> RetrievalChunk
def rollback_chunk(db, *, user_id, chunk_key, revision) -> RetrievalChunk
def set_chunk_locked(db, *, user_id, chunk_key, locked) -> RetrievalChunk
异常：ChunkNotFoundError / ChunkNotEditableError / RevisionNotFoundError / RollbackError

# retrieval_backend.py
class ChunksRetrievalService:  # 实现 RetrievalService 协议
    retrieve(query) / get_chunks(...) / rebuild_index(...) / edit_chunk(...) / rollback_chunk(...)
class DualRetrievalService:
    retrieve(query) / get_chunks(...) / rebuild_index(...) / edit_chunk(...) / rollback_chunk(...)
```

## 3. 关键口径与行为

1. **字段契约**：Evidence 为 `evidence.v1`（`evidence_key`、`legacy_block_id`、`source_locator`、`table_key/table_number`、`heading_path`、`parent_evidence_key`、`source_channel`、`evidence_status`）；Chunk 为 `retrieval_chunk.v1`（父子、`child_chunk_keys`、`header_context`、`table_protected`、`editable`、`locked`、`revision`、`content_hash`、`index_state`）。
2. **表绑定**：`caption_block_id`/`caption_evidence_key`/同号表题块优先；表体按显式 `block.table_key` → 同页唯一表 → 同页最近表（上方优先、下方其次，750pt 内）；无 Table 对象的表题块生成最小诚实 Table（`rows=[]`、`header_rows=[]`）。
3. **表头**：优先用 Table.header_rows；缺失时仅在表体文本像表体（≥3 个独立数字）时用阶段1 `table_header_of` 推导；仍无则 `header_rows=[]` 并在 warnings 诚实说明「缺少表头（未编造）」，不伪造 rows。
4. **表格保护**：同一 `table_key` 的表体 Evidence 合并为一个 `chunk_type="table"` 块（`table_protected=true`、`editable=false`，不按字数硬切）；`Table.rows` 非空时按行拆 `table_row` 子块挂 `parent_chunk_key`，每个行块文本前置 `header_context`；关闭 `table_protection` 时不拆行、`table_protected=false`。
5. **面包屑/父子**：Evidence `heading_path` 由 `structure.headings`/解析器块/标题堆栈得出（题名不计入面包屑）；Chunk 层 `title→section(document)`、`heading→section`、段落/表/图注挂到最近 section；表行挂到整表块。
6. **幂等**：Evidence 按 `(document_id, parse_artifact_id, evidence_key)` 去重，文本变化同 artifact 生成新 `version` 并归档旧行；跨 ParseArtifact 同 `evidence_key` 版本号递增、`supersedes_id` 指向上一版、旧版本保留。Chunk 按 `(parse_artifact_id, chunk_key)` 去重，重复索引 `skipped_unchanged` 且不新增 revision。
7. **locked / 用户编辑保护**：`locked=true` 或 `revision>1`（`preserve_edits=true`）的块重建时不覆盖文本；上游变化时 `index_state="stale"` 并在 `IndexReport.errors` 追加 `locked_conflict:<chunk_key>`。跨 ParseArtifact 重建时把同 `chunk_key` 的 locked/编辑块文本带入新 artifact 的当前块（`locked=true`、必要时 `stale`），旧 artifact 块保留不删。
8. **检索收口**：仅返回当前 ParseArtifact（`is_current=1`）且文档 `active`、未归档/未删、块 `active` 的块；按 `user_id` 过滤；表号问题优先返回同表号块（table→table_row→caption）并过滤同页其他表号，非表块保留；`mode="hybrid"` 在波次1 如实降级为 `chunk_fts`（`degraded=true, fallback_reason="hybrid_unavailable"`）。
9. **FTS**：`retrieval_chunks_fts` 外部内容表（content=`retrieval_chunks`, rowid=`chunk_id`, tokenize=`trigram`）+ 三个触发器，DDL 与 `scripts/migrate_decouple_v1.py` 同构；`chunk_store.ensure_retrieval_fts` 幂等建表/建触发器，不 DROP 已有数据。
10. **旧链路**：未改 `services/retrieval.py`、未接 `ask/agent/routers/worker`；配置默认仍 `docwise_decouple_enabled=false`、`docwise_decouple_retrieval_backend=legacy`。

## 4. 测试真实结果（本机，2026-12-25）

| 项目 | 命令 | 结果 |
|---|---|---|
| 新增单测 | `pytest tests/test_decouple_evidence.py tests/test_decouple_indexer.py tests/test_decouple_retrieval.py tests/test_decouple_chunk_edit.py -q` | **17 passed** |
| 后端全量 | `pytest -q` | **1012 passed, 2 warnings**（226.70s；基线 995 + 新增 17；warnings 与基线同类） |
| ruff（整个 backend，含 scripts） | `ruff check .` | **All checks passed** |
| 契约闸 | `python scripts/check_contract.py` | **通过：90 = 90 = 90** |
| 泄漏扫描 | `python scripts/scan_secrets.py --repo <worktree>` | **636 文件 / 0 命中**（跳过二进制 29） |
| 前端 | 未触碰 `frontend/**`，**未运行** vitest/build | 以 A 交接基线为准（64 files / 792 passed；`vite build` 成功） |
| 受保护两文件 | 主工作区 `backend/tests/test_agent_core.py` / `frontend/src/style.css` sha256 | `6eeef0f3…` / `d540f9cc…`，未变、未提交 |
| 付费调用 | DeepSeek / 外部模型 | **0 次**（无网络调用、无免费模型调用） |

## 5. 回退方式

- 代码级：本任务只新增 B 独占文件，无 schema/迁移/旧链路改动；回退即 `git revert 7acfe8308db747c3da9bcaff3328ef9200ccc918`（或丢弃分支）。
- 运行时：默认开关关闭且后端 `legacy`，集成后不影响现网；如已手动打开 `chunks`，切回 `docwise_decouple_enabled=false` / `docwise_decouple_retrieval_backend=legacy` 即回旧链路。
- 数据级：本波次未触碰主库与任何旧表；仅在测试临时库/显式调用 `Indexer(db=...)` 的库中创建 `retrieval_chunks_fts` 与新表数据；如需清理按迁移脚本 `--rollback --apply` 流程（由 A 执行，不在本组范围）。

## 6. 限制与后续（如实说明）

- 波次1 检索后端为 **FTS-only**，未接 bge-m3 embedding / bge-reranker（属 W2-B1）；`DualRetrievalService` 仅最小双读骨架（legacy 适配器未合并时回落 chunks 并标降级）。
- `Indexer` 协议方法在 `db=None` 时只做纯构建（返回 `chunks`，不落库）；落库/重建通过 `Indexer(db=session)` 或 `ChunksRetrievalService.rebuild_index`。
- 跨 ParseArtifact 的 locked 冲突记录在 `IndexReport.errors`（`locked_conflict:<chunk_key>`），未新增契约字段。
- 未实现锁定的独立审计事件（`memory_events`）；锁定状态目前落在 `retrieval_chunks.locked`。
- 表格行拆分为 `table_row` 仅在 `Table.rows` 有结构化数据时发生；旧迁移表 `rows=[]` 时保持整表保护块、不伪造行结构。
