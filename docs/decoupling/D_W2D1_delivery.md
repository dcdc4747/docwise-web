# W2-D1 交付单：API/Agent/前端兼容适配（dual 读，默认 legacy 不变）

- 状态：**W2-D1 完成，可释放给 A 集成**
- 分支：`refactor/decouple-w2d1-api-agent-frontend`
- worktree：`.decouple_worktrees/w2d1-api-frontend`
- 基线：`refactor/decouple-integration` @ `cc3cc81b4b88464b1f289e1a78d62148710be28f`（契约 decoupling-v1.1；W1-A1/B1/C1/D1 已集成）
- 代码+测试提交：**`57afaae6626a52256700c54fb6c067e7834a2927`**
- 交付单提交：本文件所在提交（分支 HEAD，紧接 `57afaae`）
- 默认开关：`DOCWISE_DECOUPLE_ENABLED=false`、`DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`（旧链路默认完全不变）

## 1. 文件清单（均在 D 独占范围内）

| 文件 | 变更 | 说明 |
|---|---|---|
| `backend/app/decouple/adapters/api_adapter.py`（新） | 新增 | `RetrievalResult` → 旧 `/ask` 兼容映射：`used` 词表回映射（`legacy_hybrid_rerank→hybrid_rerank` 等）、`ask_mode`、`hits_to_ask_items`（legacy 命中优先译文 + 表体标注，与旧路径等价）、`hits_to_evidence`/`hits_to_chunks`/`ask_append_payload`、`table_verification_info`、`resolve_document_id` |
| `backend/app/decouple/adapters/agent_adapter.py`（新） | 新增 | Agent 工具适配：`search_library`（→`RetrievalService.retrieve(mode="fts")`，旧形状 `task_id/filename/block_id/snippet`）、`read_blocks`（→块视图：legacy `list_chunks` / chunks 后端 `get_chunks`，旧形状 `block_id/text`） |
| `backend/app/decouple/adapters/legacy_adapter.py` | 追加 | 新增 `list_chunks(user_id, document_id)`（只读列出某文档块视图，供 `read_blocks` 使用；不改原有协议方法） |
| `backend/app/routers/ask.py` | 修改（授权单写） | 仅做兼容/只追加接线：`_finish_ask` 支持 `append`；抽出 `_ask_fts_legacy`（原逻辑原样搬迁）；新增 `_ask_decoupled`（经 `get_retrieval_service()` facade，异常/降级回落旧 FTS，不 500）；`DOCWISE_DECOUPLE_ENABLED=false` 时仍走原 `_ask_hybrid` / `_ask_fts_legacy`，行为与现网一致 |
| `backend/app/agent/packs/library.py` | 修改 | 仅 `search_library` / `read_blocks` 两个 handler 改走 `agent_adapter`（→`RetrievalService`）；ToolSpec schema/描述/预算逻辑不变 |
| `frontend/src/stage1Status.js` | 修改 | 消费可选 `chunks[]`：`normalizeEvidence` 优先级 `evidence[] > chunks[] > sources[]`（旧路径保留）；新增 `normalizeChunks`；`buildAnswerView` 增加 `chunks` 摘要；降级文案识别 `legacy_*/chunk_*` 新 `used` 与新增 `fallback_reason` |
| `frontend/src/stores/useAgent.js` | 修改 | 轮次对象新增可选 `chunks: []`，`applyStage1Fields` 消费响应里的可选 `chunks[]`（缺省保持空数组，不伪造） |
| `backend/tests/test_decouple_adapters_api.py`（新） | 新增 | 12 用例：映射纯函数、关闭开关旧响应、legacy FTS/hybrid、chunks 后端、dual 影子 `dual_compare`、异常/降级回落、表号校验不绕过、facade 选型 |
| `backend/tests/test_decouple_adapters_agent.py`（新） | 新增 | 8 用例（6 函数含 1 个参数化）：search/read 与旧 `search_blocks`/`blocks_of` 输出等价、归属隔离、chunks 后端、library pack 调用、`list_chunks`、非法参数 |
| `frontend/tests/stage1-chunks.test.js`（新） | 新增 | 7 用例：chunks 推导出处、`legacy_block_id` 优先、evidence/chunks/sources 优先级、`normalizeChunks`、降级文案、`sendAgent` 消费可选字段与缺省兼容 |

**未修改**：`models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py/parsers/**`、`worker.py`、`engine/**`、`frontend/src/style.css`、`frontend/src/mock/contract.js`、`routers/decouple.py`（未挂载）、其他 packs、B/C 独占文件、两处受保护改动。

## 2. 接口与行为

### 2.1 `/ask`（`POST /api/tasks/{task_id}/ask`）

- **`DOCWISE_DECOUPLE_ENABLED=false`（默认）**：代码路径与现网一致（`full_context` → 旧 `_ask_hybrid` / `_ask_fts_legacy`），响应字段与旧完全一致，不追加新字段。
- **开启后（`_ask_decoupled`）**：
  - 经 `get_retrieval_service()` facade 检索（`document_ids=[resolve_document_id(db, task_id)]`：已迁移走 `documents.legacy_task_id`，未迁移按同号兼容）；`stage1_hybrid_retrieval` 开 → `mode="auto"`，关 → `mode="fts"`。
  - 旧字段语义不变：`answer` / `source_block_ids`（仍只保留本任务/命中集合内真实存在的出处）/ `mode`（`hybrid` 仅当命中混合排序，否则 `fts`）/ `retrieval`（仅混合开关开启时出现，6 键形状不变，`used` 映射回旧词表 `hybrid_rerank/hybrid_rrf/fts`）/ `verification`（表号校验逻辑不变，chunk 命中信息并入校验字典，不绕过）。
  - **只追加**可选 `evidence[]` 与 `chunks[]`（仅当命中非空时出现）：
    - `evidence[]`：`block_id`（`legacy_block_id` 优先，否则 `chunk_key`）、`legacy_block_id`、`chunk_key`、`evidence_key`、`page`、`source`/`source_channel`、`evidence_status`、`table_key`、`table_number`、`chunk_type`、`heading_path`；
    - `chunks[]`：`chunk_key`、`chunk_id`、`document_id`、`legacy_task_id`、`legacy_block_id`、`evidence_key`、`chunk_type`、`chunk_level`、`parent_chunk_key`、`page`、`table_key`、`table_number`、`heading_path`、`text`、`markdown`、`revision`、`source_locator`、`source_channel`、`evidence_status`、`flags`；**不含内部原始分**（`scores/ranks` 不追加，与旧 `retrieval` 不暴露分数的口径一致）。
  - **dual 影子读**：`backend=dual` 时 `DualRetrievalService` 在 `retrieval.stages` 追加 `dual_compare`（`n_in`=legacy 命中数、`n_out`=chunks 命中数、`ok`），旧字段形状不变；返回仍以 legacy 结果为主。
  - **降级不 500**：facade 构造/检索抛异常 → 混合开走 `_ask_hybrid_fallback`（`retrieval.degraded=true, fallback_reason="decouple_retrieval_unavailable"`），混合关走 `_ask_fts_legacy`；适配器把异常收敛为 `degraded` 空结果时同样回落旧 FTS（`fallback_reason` 透传如 `legacy_adapter_error`）。
  - **legacy 后端等价**：旧块命中时上下文文本仍取 `translated or text` 并做表体标注（与旧 `_ask_hybrid` 一致）；`chunks` 后端命中用检索文本（表体块前置 `【Table X 表体】`）。
- **未覆盖（如实声明）**：`full_context` 路径不调用 `RetrievalService`，不追加 `evidence/chunks`（保持现网响应不变）；`/api/agent/chat*` 响应未接 `retrieval/evidence/chunks`（`runtime.py` 不在本任务独占范围，留 W3）。

### 2.2 Agent（`packs/library.py` → `agent_adapter`）

- `search_library`：`RetrievalQuery(mode="fts", top_k=limit, document_ids=[task_id] if task_id else [])` 经 `get_retrieval_service()`；输出仍为旧形状 `[{task_id, filename, block_id, snippet}]`（`snippet` 优先旧块译文，与旧 `search_blocks` 等价；`legacy_block_id` 缺失时用 `chunk_key`）。
- `read_blocks`：经块视图读取（legacy 后端 `LegacyRetrievalService.list_chunks`；chunks 后端从 `retrieval_chunks` 只读发现 `chunk_key` 后 `get_chunks`），输出仍为 `[{block_id, text}]`（旧块命中优先译文，与旧 `blocks_of` 等价；`block_ids` 同时接受旧块号与 `chunk_key`）。
- 默认 `legacy` 输出与旧 `search_blocks`/`blocks_of` 逐项一致（单测直接对比）；范围口径按契约排除归档/回收站（旧 `blocks_of` 对归档文献可读，属唯一有意收紧，已在限制中说明）。
- MCP `search_library`/`read_blocks` 复用同一 library pack，自动走新适配（schema 与预算逻辑未改）。
- **W3 迁移清单（仍直读旧表/旧服务的 packs，本任务未改）**：`packs/cite.py`（`search_blocks`）、`packs/figures.py`（`TaskBlock`）、`packs/materials.py`（`TaskBlock`）、`packs/outline.py`（`TaskBlock`）、`packs/translate.py`（`TaskBlock`）；`/api/agent/chat*` 的 `retrieval/evidence/chunks` 透传；`routers/decouple.py` 挂载（需 A 改 `main.py` + `api.json`/`api.md`）。

### 2.3 前端

- `stage1Status.normalizeEvidence`：`evidence[] > chunks[] > sources[]`（旧兼容路径原样保留；`chunks[]` 无 `legacy_block_id` 时用 `chunk_key`，不编造页码/状态）。
- `stage1Status.normalizeChunks` / `buildAnswerView().chunks`：只读摘要（`chunkKey/blockId/chunkType/page/tableNumber/headingPath/evidenceStatus`）。
- `useAgent`：`sendAgent` / `sendAgentStream` 轮次对象带 `chunks: []`，响应给了可选 `chunks[]` 就消费，没给保持空数组。
- 降级文案新增 `hybrid_unavailable/retrieval_error/decouple_retrieval_unavailable/legacy_adapter_error/legacy_adapter_failed/legacy_library_scope_fts_only`，并识别 `*_hybrid_rrf`。
- 未改 `style.css`、未改 `mock/contract.js`、未新增视觉样式。

## 3. 测试真实结果（worktree 内，2026-12-25）

| 项 | 结果 |
|---|---|
| 新增单测（后端 2 文件） | **20 passed**（api 12 + agent 8） |
| D 组全部单测（W1 20 + W2 20） | **40 passed** |
| 既有 ask/agent/MCP 定向回归 | **121 passed**（test_ask/ask_provider_error/hybrid_retrieval/table_binding/agent_core/agent_read_budget/mcp_*） |
| 后端全量 pytest | **1089 passed, 2 warnings**（122.71s；基线 1069 + 新增 20） |
| 前端 vitest | **65 files / 799 passed**（基线 64/792 + 新增 1 文件 7 用例） |
| 前端 `vite build` | **成功**（902ms；仅有既有 chunk 体积提示） |
| ruff（整个 `backend/`） | **All checks passed!** |
| 契约闸 `scripts/check_contract.py` | **通过：锚点 90 / 待实现 0 / 代码 90 = 声明 90**（未新增端点） |
| 泄漏扫描 `scripts/scan_secrets.py` | **658 文件 / 0 命中**（含新增交付单与测试；跳过二进制 29） |
| 两处受保护改动（主仓库工作区） | sha256 未变：`test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…`，仍未提交 |
| 付费 DeepSeek 调用 | **0 次** |
| 免费模型调用 | **0 次**（全部离线本地/mock，嵌入/重排用确定性假实现） |
| 子 Agent | **0 个** |
| 主库 | 未连接、未迁移、未写入 |

## 4. 回退方式

- 默认开关关闭，本任务改动不影响现网；回退提交：`git revert 57afaae`（或丢弃本分支）。
- 运行期兜底：`DOCWISE_DECOUPLE_ENABLED=false` 或 `DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`；无 schema 变更、无数据迁移。
- `/ask` 追加字段是可选字段，旧调用方忽略即可；前端在无 `evidence/chunks` 时走原 `sources` 兼容路径。

## 5. 是否可释放给 A 集成

**是。** 集成注意点：

1. `ask.py` 为 A 授权本任务单写，改动集中在兼容接线；`DOCWISE_DECOUPLE_ENABLED=false` 时所有既有 ask 测试逐条通过（121 定向 + 全量 1089）。
2. `DualRetrievalService` 对比阶段依赖 B 的 `retrieval_backend.py`（本任务未改）；当前 W1-B1 chunks 后端为 FTS-only，dual 的 `dual_compare.n_out` 在未迁移库上为 0，W2-B1 接 embedding/rerank 后自动有值。
3. 已知限制（如实）：`full_context` 与 `/api/agent/chat*` 不追加 `evidence/chunks`；未迁移时 chunks 后端要求 `document_id`（`/ask` 已按 `legacy_task_id` 映射）；`read_blocks` 排除归档文献（与旧 `blocks_of` 的唯一口径差）；未迁移 packs 清单见 §2.2；`routers/decouple.py` 未挂载。
4. 后续 W3 建议：worker/翻译边界接 `TranslationBoundary`、剩余 5 个 packs 切 `RetrievalService`、`/api/agent/chat*` 透传可选字段、chunks 后端补 hybrid 后做 dual 影子对比指标。
