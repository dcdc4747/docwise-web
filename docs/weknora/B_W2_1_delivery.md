# B-W2-1 交付单：Chunker v2 + generation / carry + chunk_store / chunk_edit

- 组别：B 检索证据链
- 分支：`refactor/weknora-retrieval`（worktree `.weknora_worktrees/retrieval`）
- 基线：`refactor/weknora-agent-integration` @ `af07f48367fb6b34fa17f872ff767202cb0838fb`
- 代码提交：
  - `5f1b1456a2d655ceaccd5c169d3971e6ce2ef933`：Chunker v2 / generation / carry / chunk_store / chunk_edit（含 `embedding_cache.py` 基础层，供 chunk_edit reindex 依赖；检索接线与缓存测试见 `B_W2_2_delivery.md` @ `a9ff777f3cea6e30df87cff8a5f688738c0104f0`）
- 契约：`weknora-agent-v2` §3 / §4 / §15.3 / §15.5 / §15.6
- 未合并 `main` / 未并入集成分支；主库未迁移未写入（sha256 `26faf405…` 未变）；默认开关未切；未碰两处受保护改动、`engine/**`、翻译线 OCR。

## 1. 改动文件（仅 B 独占文件）

| 文件 | 说明 |
|---|---|
| `backend/app/decouple/chunker.py`（新增） | Chunker v2 纯函数：节点/保护区/长段切窗/短段合并/表 v2 父块与行组/逻辑键 |
| `backend/app/decouple/generation.py`（新增） | 建代单事务原子激活、失败回滚+failed 审计；`rollback_generation`/`list_generations`；v2→v2 与 g1→v2 只读 carry |
| `backend/app/decouple/chunk_store.py` | v2 列快照/匹配/应用/新行、`chunk_to_contract`/`artifact_to_contract`/`table_to_contract`/`revision_to_contract` v2 字段；`has_v2_schema`/`require_v2_schema`/`has_v1_chunks`/cursor 编解码/expected_revision 校验 |
| `backend/app/decouple/chunk_edit.py` | v2 定位（不要求 `is_current`，v1 保留）、`expected_revision`/`reindex`/`generation` 参数、表格/受保护块 409 语义、修订写 generation、嵌入重算成功 fresh/失败 stale 不抛错；`get_chunk`/`list_chunks`（游标分页）/`list_chunk_revisions` |
| `backend/app/decouple/embedding_cache.py`（新增，W2-2 共用） | canonical 文本、模型版本/缓存键、float32 小端 BLOB、DB 读写、进程内 LRU 退化 |
| `backend/tests/test_weknora_b_helpers.py` | 测试夹具（v2 artifact/建代辅助） |
| `backend/tests/test_weknora_b_chunker.py` | 9 用例 |
| `backend/tests/test_weknora_b_generation.py` | 8 用例 |
| `backend/tests/test_weknora_b_carry.py` | 4 用例 |

未修改：`models.py/contracts.py/config.py/main.py/retrieval_service.py/api.json/conftest.py`、`routers/**`、C parsers、D 脚本/前端、`engine/**`、翻译 OCR。两处受保护改动与主库 `docwise.db` 未触碰。

## 2. 公开签名（供 A 集成 / D 路由 / 测试调用）

### `chunker.py`
- 常量：`CHUNKER_VERSION="weknora-chunker-2.0.0"`, `CHUNK_SIZE_MAX=900`, `CHUNK_SIZE_MIN=120`, `OVERLAP_CHARS=80`, `TABLE_ROW_GROUP_MAX_ROWS=8`, `TABLE_ROW_GROUP_MAX_CHARS=600`, `BREADCRUMB_SEPARATOR=" > "`
- `ChunkerV2.build(document_id, artifact, evidence, tables, options=None, generation="g1", *, chunker_version=CHUNKER_VERSION) -> ChunkerBuildResult(chunks, warnings, stats)`
- `build_chunks_v2(document, artifact, evidence, tables, options=None, *, generation="g1", chunker_version=CHUNKER_VERSION) -> ChunkerBuildResult`
- 纯函数：`chunk_key_v2(...)`, `logical_key_for(...)`, `table_logical_key`, `table_row_logical_key`, `child_window_logical_key`, `fallback_logical_key`, `is_fallback_logical_key`, `split_paragraph_windows(...) -> list[Window]`, `group_table_rows(rows, *, max_rows=8, max_chars=600) -> list[(start,end)]`, `header_context_for(table, tables_by_key)`, `table_body_markdown(table) -> (markdown, warnings)`

### `generation.py`
- `build_generation(db, *, user_id, document_id, parse_artifact_id=None, chunker_version=None, options=None, created_by=None) -> IndexReport`
- `rollback_generation(db, *, document_id, target_generation, user_id=None) -> ChunkGeneration`
- `list_generations(db, *, user_id, document_id) -> list[ChunkGeneration]`
- `allocate_generation_name(db, document_id) -> str`；`GenerationBuildError`

### `chunk_edit.py`（兼容旧签名，新增可选参数）
- `edit_chunk(db, *, user_id, chunk_key, text, note=None, expected_revision=None, reindex=True, generation=None) -> RetrievalChunk`
- `rollback_chunk(db, *, user_id, chunk_key, revision, expected_revision=None, reindex=True, generation=None) -> RetrievalChunk`
- `set_chunk_locked(..., generation=None)` / `archive_chunk` / `restore_chunk` / `get_chunk` / `list_chunk_revisions` / `list_chunks(..., limit=50, cursor=None) -> ChunkListPage`
- 异常：`ChunkNotFoundError`（文档不存在时实例带 `error_code="document_not_found"`）、`ChunkNotEditableError`、`RevisionNotFoundError`、`RollbackError`；空文本抛 `ChunkInvalidRequestError` 且实例带 `error_code="invalid_text"`；其余参数非法 `ChunkInvalidRequestError`；修订冲突 `ChunkRevisionConflictError`；未知代 `ChunkGenerationNotFoundError`；未迁移 `ChunkMigrationRequiredError`

## 3. 实现要点与契约对照

1. **保护区不切断/不改写**：`markdown_doc.protected_regions` 按节点裁剪为局部偏移；切窗边界不落进保护区；保护区从窗口起点横跨上限时整块保留（`protected_region_oversize`）；代码/公式/含保护区段落以原文 Markdown 进入 `chunk.text/markdown`，`protected_kinds` 标注。
2. **父子/面包屑**：`section`（title=`document`、heading=`section`）为父块；超长段落父块（`chunk_level="paragraph"`, 全文）+ 子窗（`chunk_level="child"`, `parent_chunk_key` 指父块），子逻辑键 `lk:{doc}:child:{父逻辑键去前缀}:w{index}`；短段合并仅同章节非保护区、`node_ids`/`evidence_keys` 多值、锚定首块 `evidence_key`；`heading_path` 写入嵌入输入不改 `chunk.text`。
3. **表格 v2/长表**：`table` 父块（`table_protected=true`, `editable=false`, `protected_kinds=["table"]`, `text=header_context+"\n"+权威 markdown`，`has_spans` 强制 HTML 且不使用 GFM 冒充）；行组 `table_row`（8 行/600 字先到先切、至少 1 行、`table_row_start/end` 0 基闭开、带表头前缀、`editable=false`）；跨页续表独立父块，空表头沿 `parent_table_key` 继承，不串表；`table_number` 仅归一化/键推导，不编造。
4. **generation**：`build_generation` 单事务 `building → 写 chunks/revisions → 旧 active→superseded → 新→active → documents.active_generation`；失败整事务回滚、旧代不变，另写 `status="failed"` 审计行；部分唯一索引兜底唯一 active；`rollback_generation` 只翻状态/指针，不删行、不改旧代 `retrieval_chunks.status`（保留可回滚），目标 g1 无 generation 行但有 v1 行时翻回 `active_generation=None`；`stats` 固定 10 键。
5. **carry**：v2→v2 按非兜底 `logical_key` 匹配；g1→v2 只读来源按 `lk:{doc}:{chunk_type}:{evidence_key}` / `lk:{doc}:table:{table_key}` 与 v2 `evidence_key` 辅助匹配（不改 g1 行、不回填 logical_key、跳过 g1 `table_row`）；命中先复制全部旧修订到新 `chunk_key`（改 key/generation，保留修订号/动作/快照/时间），再追加 `action="carry"` 修订（`before_json`=新代上游生成快照、`after_json`=搬运后快照、`note="carried from {旧代}"`），修订号续接且新代 `GET revisions`/`rollback` 可用；`upstream_changed` 按“新代上游文本 hash ≠ 最后编辑前 before_json text / 锁定块自身 text”判定；未匹配写新代孤块（`source_orphaned=true`、`carried_from_generation`、`index_state="stale"`、父键重映射或 null），旧代行永不覆盖/删除。
6. **chunk_edit v2**：编辑/回滚同事务更新 `text/content_hash/revision/修订(generation)/FTS`；`expected_revision` 仅显式传入校验；表格/受保护块 edit/rollback/archive → `ChunkNotEditableError`（lock 允许）；`reindex=true` 同步尝试新向量成功 `index_state="fresh"`、失败/无配置 `stale` 不抛错；`reindex=false` 保持 stale；`chunk_store` 快照/匹配覆盖新 v2 列。

## 4. 真实测试输出（本 worktree 实跑）

```text
$ python -m ruff check .        # 整个 backend
All checks passed!

$ python -m pytest -q tests/test_weknora_b_*.py
43 passed, 1 warning in 6.47s    # chunker 9 + generation 8 + carry 4 + cache 11 + retrieval_v2 11

$ python -m pytest -q           # 全量后端
1391 passed, 2 warnings in 271.05s (0:04:31)  # W1 基线 1348 + 新增 43（--basetemp 项目内临时目录）
```
（同版本两次全量均 1391 passed；最终一次使用项目内 `--basetemp` 取干净摘要。）

## 5. 限制与诚实说明

- g1→v2 按契约不搬运 g1 `table_row`；g1 行 `logical_key` 保持 NULL 不回填。
- 孤块 carry 修订 `before_json=None`（新代无对应上游生成块，不伪造）；旧孤块保留跨代直至用户归档或显式清理脚本。
- 无 v2 结构节点的旧 ParseArtifact 走 `ChunkerV2._build_v2_fallback`（复用 v1 构建 + 映射 v2 字段）并写入 `chunker_v2_fallback_v1_structure` 警告。
- `chunk_edit` 底层函数沿用旧风格不自行 commit（由 `ChunksRetrievalService`/facade 方法或 D 路由会话提交）；`ChunksRetrievalService` 的编辑/管理方法已 commit 并在异常时 rollback。
- `retrieval_service.py`（facade）为 A 独占未改；`result_to_legacy_ask` 新键 `generation/embedding_cache` 待 A 在 W3/集成时补（契约 §7）。
- `embedding_cache.py` 实现落在本提交（因 `chunk_edit` 重索引依赖），接线/统计/测试计入 B-W2-2 交付单。
- 免费模型调用量仅在 W2-2 评测产生；本任务单测全部 mock，无外部调用；DeepSeek 0 次。

## 6. 回退方式

- 代码级回退：`git revert 5f1b145`（或路由层仅回退到 `a9ff777` 前）；默认 `docwise_weknora_v2_enabled=false` 时 `Indexer`/旧检索/旧 `chunk_edit` 路径保持 v1 行为（全量 1348 旧测试通过）。
- 数据侧：未执行主库迁移；`chunk_generations`/新列仅迁移副本或测试临时库存在；回退不删任何旧表数据。
