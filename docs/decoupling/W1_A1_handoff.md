# W1-A1 交付与 B/C/D 开工交接（2026-12-25）

- 状态：**W1-A1 完成，可启动 B/C/D**（A 不另开 B/C/D；由助手逐个传达契约与开工令）
- 分支：`refactor/decouple-integration`
- 基线：`stage1-implementation` @ `2d6c641`
- W1-A1 代码提交：`b001ab0`（共享类型/新表/迁移脚本/契约 v1.1/测试）
- **B/C/D 开工基线**：`refactor/decouple-integration` 最新 HEAD（含本交接提交；见推送后 `git rev-parse refactor/decouple-integration`）
- 契约：`docs/contracts/decoupling-v1.md` **decoupling-v1.1**（§13 负责人已拍板）

## 1. W1-A1 产物清单

| 文件 | 说明 |
|---|---|
| `backend/app/decouple/contracts.py` | 共享类型/枚举/常量：`CONTRACT_VERSION="decoupling-v1.1"`、`SourceLocator`、`Document`、`ParseArtifact`、`ParsePage`、`Table`、`Evidence`、`RetrievalChunk`、`RetrievalChunkRevision`、`TranslationJob/Artifact/Binding`、`RetrievalQuery/Hit/Result`、`IndexOptions/Report`、`EvidenceBuildResult` |
| `backend/app/decouple/parsers/base.py` | `Parser` Protocol（`name/version/parse(document, source_path, options) -> ParseArtifact`）+ `ParserError` |
| `backend/app/decouple/retrieval_service.py` | `RetrievalService` Protocol + `RetrievalServiceFacade` + `configured_backend()`（默认 `legacy`）+ `result_to_legacy_ask()` |
| `backend/app/models.py` | 新增 9 张表：`documents`、`parse_artifacts`、`tables`、`evidence_items`、`retrieval_chunks`、`retrieval_chunk_revisions`、`translation_jobs`、`translation_artifacts`、`translation_bindings` |
| `backend/scripts/migrate_decouple_v1.py` | 默认 dry-run；`--apply` 建表/FTS/迁移；`--rollback --apply` 回滚；写前 `VACUUM INTO` 备份；幂等；旧表只读；`--task-id` 分批 |
| `backend/app/config.py` / `.env.example` | `docwise_decouple_enabled=false`、`docwise_decouple_retrieval_backend=legacy` |
| `backend/tests/test_decouple_w1a1.py` | 5 用例：契约类型、Parser 协议、facade、新表 create_all、迁移 dry-run/apply/幂等/rollback/备份/旧表零改动 |
| `docs/contracts/decoupling-v1.md` | 契约 v1.1（§13 拍板记录 + 变更记录） |

## 2. 迁移副本验证结果（未触碰主库）

- 合成旧库测试：5 passed；旧 `tasks/task_blocks/users` 前后逐行一致；dry-run 不建表；apply 建表+迁移+FTS；二次 apply noop；rollback 预览不删、`--rollback --apply` 删除新表/FTS 且旧表零改动；apply/rollback 各备份一次。
- **真实主库副本**（`D:/新建文件夹/docwise-web项目/.stage1_state/decouple_verify/docwise_copy.db`，由主库只读复制）：
  - dry-run：tasks 55 / documents_est 55 / parse_artifacts_est 48 / evidence_est 7089 / chunks_est 7089 / tables_est 28 / translation_jobs_est 55 / translation_bindings_est 2191
  - apply：documents 55、parse_artifacts 48（7 个非 completed 跳过）、tables 28、evidence 7089、chunks 7089、chunk_revisions 7089、translation_jobs 55、translation_artifacts 55、translation_bindings 2191；`retrieval_chunks_fts` 创建且 `"1.771"` 命中 2
  - 旧表 `tasks`(55)/`task_blocks`(7089)/`task_blocks_fts`(7089) 与 apply 前备份逐行相等（零改动）
  - 二次 apply：`noop=true`、0 新增；rollback 预览/执行通过（新表/FTS 删除，旧表不变）
- 主库 `backend/data/docwise.db` **未执行迁移**（仍为旧表结构 + 阶段1数据）。

## 3. B/C/D 开工基线、分支/worktree 命名与所有权

> 均从 `refactor/decouple-integration` 最新 HEAD 拉任务分支；一任务一分支/worktree；不堆叠、不 force-push 已开 PR 分支；不自行合并集成分支；不合并/不推送 main。

| 组 | 波次1任务 | 分支 | worktree | 独占文件（详见 ownership.md） | 禁止修改 |
|---|---|---|---|---|---|
| **C** | W1-C1 Parser→ParseArtifact 最小实现 | `refactor/decouple-w1c1-parser` | `.decouple_worktrees/w1c1-parser` | `backend/app/decouple/parsers/**`（`base.py` 只读）、`backend/app/services/structured_parser.py`、`backend/app/services/vision_read.py`、`backend/tests/test_decouple_parser*.py`、`docs/decoupling/C_*.md` | `engine/**`、翻译线 OCR、`models.py/db.py/main.py/config.py`、`worker.py`、`routers/**`、`frontend/**`、`parsers/base.py`、两处受保护改动 |
| **B** | W1-B1 EvidenceBuilder+Table+Indexer 最小实现 | `refactor/decouple-w1b1-evidence-indexer` | `.decouple_worktrees/w1b1-evidence` | `backend/app/decouple/evidence_builder.py`、`indexer.py`、`chunk_store.py`、`retrieval_backend.py`、`chunk_edit.py`、`backend/app/services/retrieval.py`（B 独占）、`backend/tests/test_decouple_evidence.py`/`test_decouple_indexer.py`/`test_decouple_retrieval.py`/`test_decouple_chunk_edit.py`、`docs/decoupling/B_*.md` | `models.py/db.py/main.py/config.py`、`routers/**`、`agent/**`、`worker.py`、`frontend/**`、`engine/**`、C 的 parsers、两处受保护改动 |
| **D** | W1-D1 Translation 边界 + legacy 适配器 | `refactor/decouple-w1d1-translation-adapter` | `.decouple_worktrees/w1d1-translation` | `backend/app/decouple/translation.py`、`backend/app/decouple/adapters/**`、`backend/app/routers/decouple.py`（新）、`backend/tests/test_decouple_adapters*.py`、`docs/decoupling/D_*.md` | `frontend/src/style.css`、`engine/**`、`models.py/db.py/main.py/config.py`、`docs/contracts/**`、`frontend/src/mock/contract.js`、B/C 独占文件、两处受保护改动 |

### 3.1 各组验收标准（波次1，默认关闭/legacy，不改旧链路）

- **C（W1-C1）**：
  1. 实现 `Parser` 协议；`parse(document, source_path, options) -> ParseArtifact`，字段符合 `parse_artifact.v1`（pages/markdown/structure/headings/tables/formulas/warnings）。
  2. 最小可用：PyMuPDF 文字层解析 + 结构化 Markdown（页/标题/表题/表体/表头）+ 标题面包屑（heading_path）；OCR/Docling/MinerU/Vision 适配器可复用阶段1服务或占位返回 `unavailable`（不编造）。
  3. 失败返回 `status=unavailable/error` + 中文 `warnings`；不写 Evidence/RetrievalChunk/Table 表；不依赖翻译；不改 `engine/**`/翻译 OCR。
  4. 新增单测（mock/小样本，不批量付费）；`ruff check .` 通过；全量 pytest 不回归；交付单写 `.stage1_coord` 或 `docs/decoupling/C_W1C1_delivery.md`。
- **B（W1-B1）**：
  1. 实现 `EvidenceBuilder`（ParseArtifact+Table → Evidence[]）与 `Indexer`（→ RetrievalChunk[] + revisions + `retrieval_chunks_fts`）；字段符合 `evidence.v1`/`retrieval_chunk.v1`。
  2. 支持表题/表号/表头绑定、表格保护（`table_protected=true`、不硬切、`header_context`）、标题面包屑、父子块字段；幂等；`locked` 不被覆盖；保留 `legacy_block_id`/`legacy_task_id`。
  3. 不接 ask/agent/routers/worker；不改旧默认链路；不改 C 的 parsers/共享文件；单测覆盖绑定/幂等/表保护/父子/面包屑/重建保留 locked；全量回归。
- **D（W1-D1）**：
  1. `translation.py`：TranslationJob/Artifact/Binding 只写 translation 表与产物文件；**不写 Evidence/Chunk/Table/ParseArtifact**；删除/失败翻译不级联证据；单测验证。
  2. `adapters/legacy_adapter.py`：实现 `RetrievalService` 协议，从旧 `task_blocks` 映射 `RetrievalHit`（`legacy_block_id`/`legacy_task_id`、`chunk_key`/`evidence_key` 兼容），不改变旧 `/ask` 行为；单测验证。
  3. 不改 `routers/ask.py`/`worker.py`/前端（W1-D1 只做边界与适配器；切路由留后续波次）；全量回归。
- 共同：DeepSeek 批量 0 次（单条需审批）；免费模型可小样本并记录调用量；Key 不进日志/仓库；受保护两文件不碰；推送各自分支到 origin/gitee；交付单写清 commit SHA/文件清单/接口/测试真实结果/回退/是否可释放。

## 4. W1-A1 回归结果（提交时）

- 后端全量 pytest：**995 passed, 2 warnings**（158.24s）
- 前端 vitest：**64 files / 792 passed**；`vite build` 成功
- ruff（整个 backend，含 scripts）：**All checks passed**
- 契约闸：**90 = 90 = 90**
- 泄漏扫描：**619 文件 / 0 命中**
- 两处受保护改动：sha256 未变（`6eeef0f3…` / `d540f9cc…`），未提交
- 付费调用：**0 次**
