# 解耦重构 · 文件所有权表与分支登记（波次0）

- 日期：2026-12-25
- 基线：`stage1-implementation` @ `2d6c641`
- 集成目标分支：`refactor/decouple-integration`（A 唯一集成目标）
- 集成 worktree：`D:/新建文件夹/docwise-web项目/.decouple_worktrees/integration`
- 规则：**每个文件同一时间只有一个写入所有者**；`models.py` / `db.py` / `main.py` / `config.py` / 公共契约 / `conftest.py` / `backend/.contract/api.json` / `docs/contracts/**` 只由 A 修改；跨组共享由 A 裁决。
- 全局子 Agent 上限 **4**；分组上限 B≤2、C≤1、D≤1；A 不启动子 Agent；**波次0 不通知 B/C/D 开工**。

## 1. 分支与 worktree 规划（波次0 只建集成分支）

| 组 | 分支（规划） | worktree（规划） | 状态 |
|---|---|---|---|
| A | `refactor/decouple-integration` | `.decouple_worktrees/integration` | **已建（波次0）** |
| B | `refactor/decouple-b-*`（任务分支） | `.decouple_worktrees/b-*` | 未启动（待波次1开工令） |
| C | `refactor/decouple-c-*` | `.decouple_worktrees/c-*` | 未启动 |
| D | `refactor/decouple-d-*` | `.decouple_worktrees/d-*` | 未启动 |

> 任务分支从 `refactor/decouple-integration` 拉出，一任务一分支，不堆叠、不 force-push 已开 PR 分支；B/C/D 不得自行合并到集成分支。

## 2. 文件所有权表

| 模块/边界 | 负责组 | 可修改文件/目录（独占） | 禁止修改 | 依赖契约版本 |
|---|---|---|---|---|
| 契约/共享类型/迁移/集成 | **A** | `docs/contracts/decoupling-v1.md`、`docs/decoupling/**`、`backend/app/models.py`、`backend/app/db.py`、`backend/app/main.py`、`backend/app/config.py`、`backend/app/decouple/__init__.py`、`backend/app/decouple/contracts.py`、`backend/app/decouple/retrieval_service.py`（facade）、`backend/scripts/migrate_decouple_v1.py`、`backend/tests/conftest.py`、`backend/tests/test_decouple_contract.py`、`backend/.contract/api.json`、`docs/contracts/api.md`、`docs/contracts/data-model.md`、`.env.example` | `engine/**`、两处受保护改动、`docs/stage0/**`、`docs/stage1/**`（只读引用） | decoupling-v1.0 |
| Parser / ParseArtifact（含 Markdown/标题/表题/表体/表头） | **C** | `backend/app/decouple/parsers/**`（`base.py` 之外的实现：`pymupdf_parser.py`、`ocr_parser.py`、`docling_parser.py`、`mineru_parser.py`、`vision_parser.py`、`table_extractor.py`、`markdown_builder.py`）、`backend/app/services/structured_parser.py`、`backend/app/services/vision_read.py`、`backend/tests/test_decouple_parser*.py`、`docs/decoupling/C_*.md` | `engine/**`、翻译线 OCR、`models.py/db.py/main.py/config.py`、`worker.py`、`routers/**`、`frontend/**`、`backend/app/decouple/parsers/base.py`（A 冻结协议） | decoupling-v1.0 |
| EvidenceBuilder / Indexer / RetrievalChunk / 混合检索后端 | **B** | `backend/app/decouple/evidence_builder.py`、`backend/app/decouple/indexer.py`、`backend/app/decouple/chunk_store.py`、`backend/app/decouple/retrieval_backend.py`、`backend/app/decouple/chunk_edit.py`、`backend/app/services/retrieval.py`（新后端适配，B 独占）、`backend/tests/test_decouple_evidence.py`、`test_decouple_indexer.py`、`test_decouple_retrieval.py`、`test_decouple_chunk_edit.py`、`docs/decoupling/B_*.md` | `models.py/db.py/main.py/config.py`、`routers/**`、`agent/**`、`worker.py`、`frontend/**`、`engine/**`、C 的 parsers | decoupling-v1.0 |
| Translation 边界 / API/Agent/前端适配 | **D** | `backend/app/decouple/translation.py`、`backend/app/decouple/adapters/**`（`legacy_adapter.py`、`api_adapter.py`、`agent_adapter.py`）、`backend/app/routers/decouple.py`（新）、`frontend/src/**`（**除 `style.css`**）、`frontend/tests/**`、`backend/tests/test_decouple_adapters*.py`、`docs/decoupling/D_*.md` | `frontend/src/style.css`（受保护）、`engine/**`、`models.py/db.py/main.py/config.py`、`docs/contracts/**`、`frontend/src/mock/contract.js`（A 维护）、B/C 独占文件 | decoupling-v1.0 |
| 现有 routers/worker 的切换修改 | **A（默认）/ 授权单写者** | `backend/app/routers/ask.py`、`backend/app/routers/tasks.py`、`backend/app/routers/materials.py`、`backend/app/routers/block_events.py`、`backend/app/worker.py`、`backend/app/agent/packs/**` | 未获 A 书面委派不得改；改动必须单写者 + A review | decoupling-v1.0 |

### 2.1 共享/交叉点裁决

- `backend/app/decouple/contracts.py`、`retrieval_service.py`（facade）、`parsers/base.py`：**A 冻结协议**，B/C/D 只实现/调用，不改协议；需变更提 proposal 给 A。
- `backend/app/services/retrieval.py`：阶段1 B2 产物；解耦期**B 独占**做新后端适配，A review；D 不直接改。
- `backend/app/routers/ask.py`：默认 A 改（或 A 书面委派 D/B 单写者）；`verification`/`retrieval` 等既有字段语义不得回退。
- `backend/app/worker.py`：默认 A 改；翻译边界适配由 D 提供 `translation.py`，A 接线；`engine/**` 任何组不得改。
- `frontend/src/mock/contract.js`：A 维护；D 提需求。
- 测试公共夹具 `backend/tests/conftest.py`：A 独占。
- 两处受保护改动：任何组不得触碰（不 reset/checkout/stash/格式化/提交）。

## 3. 红线（所有组适用）

1. 不合并 `main`；不 force-push 已开 PR 分支；不删/改阶段0/阶段1证据。
2. 不改 `engine/**`、翻译线 OCR（`scripts/ocr_blocks.py`、`scripts/translate_blocks.py`）；问答线独立 OCR 可移除/替换但需 A 批准。
3. Key 不进仓库/日志/测试/提示词；`.env` 不复制进 worktree；日志脱敏保持开。
4. DeepSeek 仅 `deepseek-flash`；批量调用先报数等负责人批准；免费模型（bge-m3/bge-reranker-v2-m3/glm-4v-flash）可小样本但记录调用量、限速隔离。
5. 不绕过引用校验/数字绑定/拒答逻辑；不把未完成伪装完成。
6. 每个任务独立开关、独立测试、独立回退；默认关闭/legacy 兜底。
