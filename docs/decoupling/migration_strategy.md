# 解耦重构 · 迁移策略（波次0 草案 v1.0）

- 依据契约：`docs/contracts/decoupling-v1.md`（`decoupling-v1.1`）
- 原则：**不破坏现网、双写/双读、可回退、可对账、可重跑**；波次0 只定义策略，不改业务代码/不建新表。

## 1. 迁移目标

从当前：
```
tasks（文档+翻译） → task_blocks（译文+证据+检索源） → task_blocks_fts / retrieval.py / ask.py / agent packs / materials / vision
```
迁移到：
```
documents → parse_artifacts → tables / evidence_items → retrieval_chunks（+ revisions）
                              ↘ retrieval_chunks_fts / RetrievalService（统一）
documents → translation_jobs → translation_artifacts（+ translation_bindings 可选）
```
旧 `tasks` / `task_blocks` / `task_blocks_fts` 保留为兼容层，**不删除、不重命名、不原地改语义**。

## 2. 新表（逻辑清单，实际 DDL 由 A 在波次1 落 `models.py` + 迁移脚本）

| 表 | 说明 | 关键约束 |
|---|---|---|
| `documents` | 文档身份 | `legacy_task_id` unique nullable；`user_id` index；`archived_at/deleted_at` |
| `parse_artifacts` | 不可变解析产物 | `(document_id, version)` unique；`is_current` 每文档最多 1 个；`parent_artifact_id` |
| `tables` | 独立表格 | `table_key` 每 artifact unique；`table_number` index；`parent_table_key` |
| `evidence_items` | 证据 | `(document_id, evidence_key, version)` unique；`parse_artifact_id` index；`table_key` |
| `retrieval_chunks` | 检索块 | `chunk_key` 每 artifact unique；`parent_chunk_key` index；`revision`；`locked/editable` |
| `retrieval_chunk_revisions` | 块修订历史 | `(chunk_key, revision)` unique；append-only |
| `translation_jobs` | 翻译任务（旁路） | `legacy_task_id` unique nullable；`document_id` index |
| `translation_artifacts` | 翻译产物 | `translation_job_id`；`document_id` |
| `translation_bindings` | 译文视图绑定（可选） | `(translation_artifact_id, evidence_key)` unique |
| `retrieval_chunks_fts` | 新 FTS5 | 外部内容表 `content='retrieval_chunks'`, rowid=`chunk_id`, tokenize=`trigram`；insert/update/delete 触发器 |

- 迁移脚本命名：`backend/scripts/migrate_decouple_v1.py`（默认 dry-run；`--apply` 才写；幂等；`_migration_marker`；写前 `VACUUM INTO` 备份；`--rollback` 可回滚新增表/数据）。
- 双路径一致：`Base.metadata.create_all`（新库）与迁移/`_ensure_schema`（老库）字段一致，新增测试断言 `PRAGMA table_info` 一致（沿用 `test_migration_v2_schema.py` 口径）。
- 不碰 `backend/data/` 真实数据文件本身；只通过脚本改库中行；备份放 `backend/data/backups/` 或指定 `--backup-dir`。

## 3. 旧数据映射（legacy → v1）

1. `tasks` → `documents`：`legacy_task_id=tasks.id`；`filename/source_path/source_lang/target_lang/archived_at/deleted_at`；`source_sha256` 能算则算，否则 `null`；`status` 由 `deleted_at/archived_at` 推导（active/archived/trashed）。
2. `tasks` 翻译字段 → `translation_jobs`/`translation_artifacts`：`legacy_task_id`；`tier/status/progress/error/translated_path/dual_path`；**不写 Evidence**。
3. `task_blocks` → `parse_artifacts` v1：每任务一个 `parser="legacy-task-blocks"`, `mode="legacy"`, `status="ok"`；按 `block_id` 页序分组 pages；`markdown=null`（不伪造）；`structure` 取 `tasks.structure`；`source_sha256` 记录。
4. `task_blocks` → `evidence_items`：`evidence_key=ev:{document_id}:{block_id}`、`legacy_block_id=block_id`；`text=block.text`；`translated_text=block.translated`；`source_channel` 由 `layout.source` → `tasks.text_source` → `engine` 推导（沿用阶段1 §1.4）；`evidence_status` 默认 `unverified`（OCR 为 `ocr_unverified`）；`table_key/table_number` 取 B1 绑定（`layout.table_id` / 表题块）。
5. B1 表格绑定 + 表题块 → `tables`：`table_key=tbl:{document_id}:{table_number}`；`table_number`/`caption`/`caption_block_id`/`header_rows`（B1 `table_header` 尽力拆分为 1 行；拆不出 `header_rows=[]`）、`raw_text=表体原文`、`rows=[]`（不伪造结构）、`quality.trust="legacy_unstructured"`。
6. `task_blocks` → `retrieval_chunks`：一证据一 `paragraph` 块；带 `table_number` 的表体块额外生成 `chunk_type="table"`, `table_protected=true`, `header_context=table_header` 的块（或把 paragraph 升级为 table 块，二选一由 B 在波次1 设计并测试）；`heading_path` 从 `tasks.structure.headings` 匹配；`legacy_block_id` 保留；`editable=true, locked=false, revision=1`。
7. `task_blocks_fts` → `retrieval_chunks_fts`：全量 rebuild；旧表保留回退；迁移期不删旧 FTS。
8. `materials` / `citations` / `block_edits` / `block_exposures`：**不改表**；迁移期通过 `legacy_block_id`/`legacy_task_id` 映射；`block_edits` 仍写回 `task_blocks.translated`（旧视图），直到切换完成后改为写 `evidence.translated_text`/TranslationBinding（另立迁移）。
9. 已归档/回收站/非 completed 任务：迁移 `documents` 保留状态；非 completed 不生成 Evidence/Chunk（避免把未完成伪装成内容）；OCR 任务正常迁移（`ocr_unverified`）。
10. 备份与核对：迁移前后核对 `tasks` 数、`task_blocks` 数、`translated` 字符数、归档/删除数；新旧块映射覆盖率报告；不修改旧表数据。

## 4. 分阶段执行（与波次计划对应）

| 阶段 | 内容 | 写入 | 读路径 | 开关/回退 |
|---|---|---|---|---|
| **Phase 0（波次0）** | 契约 v1、盘点、所有权、迁移策略、基线测试 | 无业务代码 | 不变 | — |
| **Phase 1（波次1）** | 新表/模型/迁移脚本骨架；Parser→ParseArtifact 最小实现；EvidenceBuilder/Indexer 最小实现；Translation 边界骨架；legacy 适配器 | 新表只在新链路写（默认关） | 旧链路不变 | `DOCWISE_DECOUPLE_ENABLED=false` |
| **Phase 2（波次2）** | `RetrievalService` 新后端（chunks）+ 表保护/表头补齐/面包屑/父子块；双读对比（legacy vs chunks） | 新表写 + 可选双写 | `legacy`（默认）或 `dual`（影子读） | `DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy\|dual\|chunks` |
| **Phase 3（波次3）** | 旧数据迁移 apply（副本验证→主库备份→apply）；ask/agent/MCP 切 `RetrievalService`；翻译退出证据生命周期（worker 不再写证据/或写 translation 表） | 新表为权威；旧表只读兼容/翻译产物 | `chunks` 主 + `legacy` 兜底 | 开关可回 `legacy`；迁移脚本 `--rollback` |
| **Phase 4（波次4）** | 可编辑/回滚块、前端适配、最终回归/验收/回滚演练；旧表保留只读或按负责人决定清理 | 新表 + revisions | `chunks` | 全量回退方案保留 |

### 4.1 双写/双读规则

- 双写：仅在 Phase 1-2 显式开启时，Parser/EvidenceBuilder/Indexer 从源 PDF/旧 task_blocks 生成新表；**不要求**旧 worker 改写入；不得双写导致两份权威冲突（新表只写新链路，旧表继续旧链路）。
- 双读：`dual` 模式下 `RetrievalService` 同时跑 legacy 与 chunks 两后端，只返回 legacy 结果，记录对比指标（hit 重合、缺失、耗时、错误）；**不调用 DeepSeek 批量**。
- 切换门槛：离线评测（现有 300 条 + 表格题 26 条）chunks 不低于 legacy 基线；零回归；可回退。
- 回退：`DOCWISE_DECOUPLE_ENABLED=false` / `..._RETRIEVAL_BACKEND=legacy` 立即回旧链路；新表保留可重建；迁移脚本 `--rollback` 清新增表/数据（先备份）。
- 迁移脚本必须支持 `--dry-run`（默认）、`--apply`、`--task-id`（分批）、`--rollback`、`--backup-dir`；输出 JSON 计数（scanned/migrated/skipped/errors）。

## 5. 兼容期约束

- 旧 API `/api/tasks/{id}` 的 `blocks[]`、`/api/tasks/{id}/ask` 的 `answer/source_block_ids/mode/retrieval/verification`、`/api/materials` 快照字段、`/api/block-edits` 行为在 Phase 1-3 必须保持；新字段只追加。
- 旧 `block_id` 作为 `legacy_block_id` 别名保留；新 `evidence_key/chunk_key` 只追加。
- `materials` 快照不依赖新表；源文档删除后仍保留快照（既有判据不破）。
- 翻译线 `engine/**`、OCR 不改；翻译任务删除不删除证据；旧 `task_blocks.translated` 在切换前仍是展示译文来源。
- 归档/回收站：新检索默认排除 archived/deleted；与旧 `search_blocks`/`retrieve` 口径一致。
- 所有新表/新代码默认开关关闭或 `legacy` 后端；验收通过后由 A 在集成提交中逐级打开并记录。

## 6. 验证与对账清单

1. 迁移副本：`tasks` 数、`task_blocks` 数、`translated` 总字符、归档/删除状态前后一致；旧表零改动（逐主键对比）。
2. 映射覆盖率：documents / parse_artifacts / evidence / tables / chunks 计数与预期；无法迁移项原因清单（非 completed、无 PDF、OCR 等）。
3. 检索对比：legacy vs chunks 在 300 条检索评测与 26 条 D3 表格题上的 R@5/MRR/nDCG、表格串表污染、降级率、耗时。
4. 回归：后端全量 pytest、前端 vitest+build、契约闸、ruff、泄漏扫描；受保护改动哈希核对。
5. 回滚演练：开关回 legacy；迁移 `--rollback`；旧 API 行为不变。
6. 不做：不批量调用 DeepSeek；不删除旧表/旧数据；不合并 main。
