# 解耦重构波次0 · 源码盘点与环境基线

- 日期：2026-12-25
- 执行：A（总集成与调度）
- 基线：`stage1-implementation` @ `2d6c641`（HEAD）
- 集成分支 / worktree：`refactor/decouple-integration` / `D:/新建文件夹/docwise-web项目/.decouple_worktrees/integration`
- 约束：未合并 `main`；两处未提交改动原样保留；未改业务代码；未通知 B/C/D 开工。

## 1. 仓库与受保护改动

- 主工作树 `docwise-web/` 在 `stage1-implementation` @ `2d6c641`；未提交改动仅：
  - `backend/tests/test_agent_core.py`（sha256 `6eeef0f3…`）
  - `frontend/src/style.css`（sha256 `d540f9cc…`）
- 新 worktree 干净（不含上述未提交改动）；未触碰、未提交、未 stash/reset。
- 本地 `main` = `914b521`；`origin/main` 当前为 `e455266`（非 A 推送；本轮不合并/不推送 main）。

## 2. 后端源码盘点（23 张 ORM 表、90 个 API 锚点）

### 2.1 数据模型（`backend/app/models.py`，23 张表）

- 文档/翻译任务混合体：`tasks`（filename/original_path/translated_path/dual_translated_path/status/progress/text_source/tier/regions/structure/reading_status/archived_at/deleted_at）、`task_history`、`task_understanding`
- 块/译文/证据混合体：`task_blocks`（`block_id/text/status/translated/error/layout`）——当前同时承担：翻译产物、段落精读、FTS 索引源、问答/Agent 检索源、素材/图注/引用来源
- 账号：`users`、`auth_sessions`、`auth_tickets`
- 知识组织：`collections`、`task_collections`、`tags`、`task_tags`、`smart_collections`
- 素材/写作：`materials`（快照：text_quote/translated_quote/page/source_name/task_id/block_id）、`drafts`、`draft_versions`、`citations`、`check_runs`
- 台账/埋点/记忆：`memory_events`、`block_edits`（写回 task_blocks.translated）、`block_exposures`、`memory_items`
- 偏好/模型配置：`user_prefs`、`user_llm_configs`

### 2.2 路由（`backend/app/routers/*.py`，90 个 `/api` 端点）

`admin` / `agent` / `ask` / `auth` / `bibliography` / `block_events` / `check` / `collections` / `connectors` / `draft_export` / `drafts` / `ledger` / `materials` / `me` / `memory` / `smart_collections` / `tags` / `tasks` / `vision`。

关键耦合：
- `routers/ask.py` 直接 `select(TaskBlock)` 构建全量上下文、调用 `_fts_search`（SQL 查 `task_blocks_fts`）、调用 `services/retrieval.retrieve`、做表号校验与引用过滤。
- `routers/tasks.py::_serialize_block` 直接读 `TaskBlock.layout` 推导 `source/evidence_status`；`GET /api/tasks/{id}` 返回 `blocks[]` 给前端段落精读/PDF 高亮。
- `routers/materials.py` 从 `TaskBlock` 深拷贝快照（`text_quote/translated_quote/page/source_name`），`page` 从 `block_id` 推导。
- `routers/block_events.py` 的译文修改直接写回 `task_blocks.translated`；块曝光/编辑都挂 `task_id + block_id`。

### 2.3 服务层（`backend/app/services/`）

- `search.py`：FTS5（trigram）+ 短 CJK LIKE，查 `task_blocks` / `task_blocks_fts`，按 `user_id` 收口、排除归档/回收站。
- `retrieval.py`：B2 混合检索（FTS5 + bge-m3 Dense + RRF + bge-reranker-v2-m3），直接 `select(TaskBlock)`，含表号筛选/表题绑定/降级矩阵。
- `evidence_coverage.py`：B1 文字层回填 + 表格绑定（`layout.table_id/table_label/table_caption/table_caption_block_id/table_header`）；写 `task_blocks`，供 `worker.py` 调用。
- `structured_parser.py`：C1 可选解析（PyMuPDF/Docling/MinerU）→ `ParseResult`（pages/blocks/tables/formulas/headings/references/warnings）；**未落库、未接问答**。
- `vision_read.py`：C2 受控视觉补读（glm-4v-flash）→ `VisionResult`；跨核验读取 `task_blocks`/PDF 页面文字；**未接问答**。
- `embeddings.py`：SiliconFlow embed/rerank 客户端、缓存/重试/熔断。
- `docx_styles.py` / `draft_export.py`：写作导出，非本次核心边界。

### 2.4 引擎与翻译（`backend/app/engine/` + `backend/app/worker.py`）

- `engine/base.py`：`TranslateRequest` / `BlockStatus`（block_id/text/status/translated/error/layout）/ `TranslationResult`（blocks/status/progress/mode/regions/structure/translated_path/dual_path）/ `TranslationEngine.translate`。
- `engine/open_source.py`：调用 `engine/run_translation.py` 子进程，产出 mono/dual PDF + `result.json`；`native.py` 中文取字；`medium.py` 中档；`registry.py` 选择引擎。
- `worker.py`：单进程串行任务队列；`_run_engine` 调引擎；`_persist_result` **把引擎 blocks 直接写 `task_blocks`**，并写 `tasks` 状态/路径/regions/structure/text_source；随后触发 B1 `apply_backfill_blocks`。
- 结论：当前 `task_blocks` 是「翻译产物 + 证据/检索源」的同一张表；翻译 worker 是证据生命周期的上游。

### 2.5 Agent（`backend/app/agent/`，18 packs / 2 scenes）

- `packs/library.py`（search_library/read_blocks）、`figures.py`、`materials.py`、`outline.py`、`cite.py`、`translate.py` 等直接读 `TaskBlock`/`task_blocks`（grep 命中 6 个 pack）。
- `mcp/policy.py` 只读白名单复用 `search_library`/`read_blocks`。
- `agent/contracts.py`：`ToolContext/ToolResult/ToolSpec/Pack/Scene`（与框架无关 ABI）。
- 影响：Agent 工具也需逐步改走统一 `RetrievalService`，不能各自查 `task_blocks`。

### 2.6 测试（`backend/tests/`，93 个测试文件）

覆盖：鉴权/任务/上传/引擎/问答/检索/证据回填/表格绑定/解析/视觉/Agent packs/素材/写作/检查/记忆/台账/安全/MCP/Zotero/契约闸/迁移一致性等。

## 3. 前端盘点（`frontend/src/`）

- 入口 `main.js`（`style.css` + `stage1.css`）；路由/视图：`LibraryView`、`ReadView`、`ReadHomeView`、`MaterialsView`、`WriteView`、`MeView`、`ProcessView`、`CollectionsView`、`TagsView`、`MemoryView`、`TrashView`。
- API 消费：`api.js`/`auth.js`/`authFetch`；`useReader.js` 读 `/api/tasks/{id}`（blocks/layout/source/evidence_status）、`/reading-position`、`/events`、`/files/{kind}`、`/understanding`、`/block-edits`；`useAgent.js` 走 `/api/agent/scenes|config|chat|chat/stream`；`useTasks.js` 走 `/api/tasks` 列表；`useMaterials/useKnowledge/useWrite` 等走素材/集合/标签/草稿/检查/台账接口。
- `mock/contract.js`：前端契约 mock（A 维护）。
- 与解耦相关：段落精读/出处芯片/PDF 高亮依赖 `blocks[].block_id` 与 `layout/source/evidence_status`；素材卡依赖 `task_id/block_id/page/source_name`；后续需兼容适配层（保留 `block_id` 别名或新 `chunk_key/evidence_key` 字段）。

## 4. 基线测试（新 worktree，未调用付费接口）

| 检查 | 结果 |
|---|---|
| `ruff check .`（整个 backend，含 scripts） | **All checks passed** |
| `scripts/check_contract.py` | **通过：锚点 90 = 代码 90 = 声明 90** |
| 后端全量 pytest | **990 passed, 2 warnings**（166.70s） |
| 前端 vitest | **64 files / 792 passed** |
| 前端 `vite build` | **成功**（仅既有 chunk 体积提示） |
| 付费调用 | **0 次**（单测全部 mock；无 DeepSeek/SiliconFlow/智谱调用） |

## 5. 盘点结论（解耦切入点）

1. **核心耦合**：`task_blocks` 一表四用（翻译产物 / 证据 / 检索块 / 前端段落），`tasks` 一表两用（文档身份 / 翻译任务状态）；翻译 worker 直接生产证据；问答/Agent/素材/视觉均直读 `task_blocks`。
2. **已有可复用资产**：B1 表题绑定与回填、B2 混合检索与降级矩阵、C1 `ParseResult`（pages/tables/formulas/headings/markdown 基础）、C2 视觉结果与证据状态、D4 Provider 统一层、D3 脱敏/扫描、`blocktypes.py` 块分级、FTS5 基础设施。
3. **解耦方向**：新增独立 `Document / ParseArtifact / Table / Evidence / RetrievalChunk / Translation` 边界；统一 `RetrievalService`；翻译退出证据生命周期；旧 `tasks/task_blocks` 保留为兼容层，分阶段双写/双读后切换。
4. **扩展点**：结构化 Markdown ParseArtifact、表格保护与表头补齐、标题面包屑、父子块、可编辑可回滚 RetrievalChunk（详见 `docs/contracts/decoupling-v1.md`）。
