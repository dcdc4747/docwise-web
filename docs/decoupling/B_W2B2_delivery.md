# W2-B2 交付单：检索块编辑 / 回滚 / 重建保护与 FTS 同步（2026-12-25）

- 组：B（解耦重构 · 检索证据链）
- 分支：`refactor/decouple-w2b2-chunk-edit`
- worktree：`.decouple_worktrees/w2b2-chunk-edit`
- 开工基线：`refactor/decouple-integration` @ `cc3cc81b4b88464b1f289e1a78d62148710be28f`（契约 `decoupling-v1.1`）
- 代码/测试提交：`0773ef0de6edf1ee43c68f0a3dbeec5d5f985dec`
- 交付单提交：本文件所在提交（分支 HEAD）
- 结论：**可释放给 A 集成**（仅改 B 独占文件；未改旧表/旧链路/契约/迁移脚本/前端；未调用任何外部模型）

## 1. 交付文件清单（均为 B 独占文件）

| 文件 | 说明 |
|---|---|
| `backend/app/decouple/chunk_edit.py` | 权限收口（`user_id` + 文档 active/未归档/未删 + 当前 ParseArtifact）；`edit_chunk`/`rollback_chunk` 拒绝表格块/`table_row`/已归档块；回滚校验目标快照 `text`；新增 `archive_chunk`/`restore_chunk` 软删恢复（不硬删、不改历史） |
| `backend/app/decouple/chunk_store.py` | revision 全局递增拆分（`_initial_revision` 新建 / `_next_revision` 恒递增，跨 ParseArtifact 不撞 `(chunk_key, revision)` 唯一键）；`_is_user_edited` 以最近 edit/rollback 快照 hash 判定用户编辑（区分跨版本 revision 递增/被覆盖）；跨版本保留 locked/编辑块且不强制 `locked=true`；冲突判定覆盖 text/markdown/heading_path/header_context/content_hash；旧块软归档覆盖同文档全部 ParseArtifact；FTS 触发器缺失时自动 `rebuild` 对齐索引 |
| `backend/tests/test_decouple_chunk_edit_w2.py` | 8 用例：权限/文档归档删除/块归档、表格父块与 table_row、编辑 hash/时间戳/revision/FTS、回滚字段与 FTS 与四类异常、markdown/header_context 恢复、软归档/恢复与检索收口、锁定权限、`rebuild_index` 权限 |
| `backend/tests/test_decouple_indexer_w2.py` | 7 用例：同 artifact 重建保留 locked+编辑、`preserve_edits=false` 仅 locked 硬保护且编辑块被覆盖后不再受保护、跨 artifact 保留 locked+编辑且 revision 全局唯一、跨 artifact `preserve_edits=false`、跨/同 artifact 旧块软归档且 locked/编辑不归档、index_state 全状态与 FTS 编辑/重建/回滚/rebuild_fts/删除触发器同步 |
| `docs/decoupling/B_W2B2_delivery.md` | 本交付单 |

**未改动**：`retrieval_backend.py`、`evidence_builder.py`、`retrieval_service.py`、`contracts.py`、`models.py/db.py/main.py/config.py/conftest.py`、`parsers/**`、`routers/**`、`agent/**`、`worker.py`、`frontend/**`、`engine/**`、`translation.py`、`adapters/**`、`backend/tests/test_agent_core.py`、`frontend/src/style.css`、迁移脚本、旧表/主库。

## 2. 对外接口

- 向后兼容 W1-B1：`edit_chunk` / `rollback_chunk` / `set_chunk_locked` 签名、异常类型、返回契约对象不变。
- 新增（`chunk_edit.py`，不要求改 `RetrievalService` 协议）：
  - `archive_chunk(db, *, user_id, chunk_key) -> RetrievalChunk`（`status="archived", index_state="stale"`，软删不硬删）
  - `restore_chunk(db, *, user_id, chunk_key) -> RetrievalChunk`（`status="active", index_state="stale"`）
- 异常：`ChunkNotFoundError`（非本人/不存在/文档归档或删除/非当前 ParseArtifact）、`ChunkNotEditableError`（表格父块、`table_row`、已归档块）、`RevisionNotFoundError`（目标修订不存在）、`RollbackError`（回滚到当前或未来修订、快照缺 `text`）。

## 3. 关键口径与行为

1. **权限**：`edit_chunk`/`rollback_chunk`/`set_chunk_locked`/`archive_chunk`/`restore_chunk` 均按 `Document.user_id` + `status="active"` + `archived_at/deleted_at IS NULL` + `ParseArtifact.is_current=1` 收口；非本人/不存在统一 `ChunkNotFoundError`（不暴露存在性）。`rebuild_index` 权限沿用 `retrieval_backend` 的文档归属收口（已测试）。
2. **表格保护**：表格父块与 `table_row` 子块 `editable=false`，编辑与回滚均抛 `ChunkNotEditableError`；表格修正走 ParseArtifact 新版本。
3. **revision append-only**：create/edit/rollback/rebuild 均写 `RetrievalChunkRevision`；新块用 `_initial_revision`（无历史=1，否则 max+1），编辑/回滚/重建用 `_next_revision`（`max(历史最大, 当前行) + 1`），跨 ParseArtifact 同 `chunk_key` 全局递增不撞唯一键；不删改历史。
4. **回滚**：只能回滚到更早且存在的修订；恢复 `text`，快照存在时恢复 `markdown`/`heading_path`/`header_context`，重算 `content_hash=sha256(text)`，`revision` 递增、`index_state="stale"`。快照缺 `text`（或为 null）抛 `RollbackError`。
5. **locked / 用户编辑保护**：
   - 同 ParseArtifact 重建：`locked` 或（`preserve_edits=true` 且当前内容来自用户编辑/回滚）的块不覆盖文本；上游变化时 `index_state="stale"` 并记录 `locked_conflict:<chunk_key>`（`IndexReport.errors`，未新增契约字段）。
   - 跨 ParseArtifact 重建：按同 `chunk_key` 找回 `locked`（硬约束，始终保护）与 `preserve_edits=true` 时的用户编辑块；保留原 `locked` 状态（不把仅编辑未锁定的块强行置 locked）；上游变化同样标 `stale` + 冲突记录；旧 artifact 行保留不删。
   - `preserve_edits=false`：`locked` 仍保护；非 locked 用户编辑块按设计被上游覆盖（写 `rebuild` revision，`index_state="fresh"`），覆盖后不再视为用户编辑（后续 `preserve_edits=true` 不会误保护）。
6. **用户编辑判定**：以最近一次 `edit`/`rollback` 快照的 `content_hash` 是否等于当前行 `content_hash` 判定，避免把跨版本全局 revision 递增或系统重建误判为用户编辑。
7. **index_state**：新块 `fresh`；编辑/回滚 `stale`；重建内容未变 `fresh`；上游变化被 locked/编辑保护 `stale`；旧块不在新构建中且未锁定/未用户编辑 → 软归档 `status="archived", index_state="stale"`（不硬删，覆盖同文档全部 ParseArtifact）；`locked`/用户编辑旧块不被归档。
8. **FTS**：`ensure_retrieval_fts` 建表/触发器与迁移脚本 DDL 同构；若触发器缺失（如主表重建导致触发器被级联删除）或新建表时主表已有数据，自动 `rebuild` 对齐；编辑/回滚/重建更新/删除触发器与 `rebuild_fts` 结果一致（测试覆盖 MATCH 新旧文本切换、回滚恢复、rebuild_fts、直接 DELETE 后不再命中）。

## 4. 测试真实结果（本机 worktree，2026-12-25）

| 项目 | 命令 | 结果 |
|---|---|---|
| 新增 W2 单测 | `pytest tests/test_decouple_chunk_edit_w2.py tests/test_decouple_indexer_w2.py -q` | **15 passed**（8 + 7） |
| 全部解耦测试（含 W1 17 用例） | `pytest tests/test_decouple_*.py -q` | **94 passed** |
| 后端全量 | `pytest -q`（`--basetemp` 指向仓库外 `.decouple_w2b2_eval/pytest_tmp_full`） | **1084 passed, 2 warnings**（基线 1069 + 新增 15；144s；warnings 与基线同类） |
| ruff（整个 backend，含 scripts） | `python -m ruff check .` | **All checks passed!** |
| 契约闸 | `python scripts/check_contract.py` | **通过：90 = 90 = 90**（待实现 0） |
| 泄漏扫描 | `python backend/scripts/scan_secrets.py --repo <worktree>` | **660 文件 / 0 命中**（跳过二进制 29） |
| 前端 | 未触碰 `frontend/**`，未运行 | — |
| 付费调用 | DeepSeek / 外部模型 | **0 次** |

## 5. 回退方式

- 代码级：`git revert 0773ef0de6edf1ee43c68f0a3dbeec5d5f985dec`（或丢弃分支）；仅改 B 独占文件，无 schema/迁移/旧表/旧链路/契约改动。
- 运行时：默认 `DOCWISE_DECOUPLE_ENABLED=false`、`DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`；集成后不影响现网。
- 数据级：未触碰主库与旧表；测试均用临时库；新增 `archive_chunk`/`restore_chunk` 仅改 `status/index_state`，无硬删。

## 6. 限制与后续（如实说明）

- 新增 `archive_chunk`/`restore_chunk` 为 `chunk_edit` 直接接口，未挂到 `RetrievalService` 协议/路由（按任务不要求改 `retrieval_backend.py`）。
- `archive_chunk`/`restore_chunk` 不写 `RetrievalChunkRevision`（契约 action 枚举仅 `create/edit/rollback/rebuild`），历史保留不变；如后续需要审计可在契约扩展 action 后补。
- 权限查询限定当前 ParseArtifact（与 `get_chunks`/检索口径一致）；历史 ParseArtifact 块不可直接编辑/回滚，需先回滚/重建当前版本。
- FTS 仍为 trigram FTS5；embedding/rerank 属 W2-B1，本波次未触碰。
- 跨 ParseArtifact 的冲突记录仍在 `IndexReport.errors`（`locked_conflict:<chunk_key>`），未新增契约字段。
