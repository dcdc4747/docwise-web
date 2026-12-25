# W4-D1 交付单：前端状态/校验/降级展示与编辑回滚兼容

- 状态：**W4-D1 完成，可释放给 A 集成**
- 分支：`refactor/decouple-w4d1-frontend-status`
- worktree：`.decouple_worktrees/w4d1-frontend`
- 基线：`refactor/decouple-integration` @ `9dd7bb690f20abf2d3acdbeb656970122f7e35fd`（含 W3-D2 合并 `eb93aec`、W3-D2 集成记录 `9dd7bb6`）
- 代码+测试提交：**`fe6c9a98339c3db719c8e771f13003746f60df6c`**
- 交付单提交：本文件所在提交（分支 HEAD，紧接 `fe6c9a9`）
- 范围：仅前端（`frontend/src/**` 除受保护 `style.css` + `frontend/tests/**` + 本交付单）；**未改任何后端文件**。

## 1. 文件清单

| 文件 | 变更 | 说明 |
|---|---|---|
| `frontend/src/stage1Status.js` | 修改（+189） | 新增 `VERIFICATION_STATUS`、`normalizeVerification`、`normalizeAskResponse`、`retrievalUsedLabel`、`evidenceStatusLabel`、`normalizeChunkStatuses`；`deriveAnswerStatus` 在 `verification.status === "table_mismatch"` 时返回 `verification_failed`；`deriveRetrievalStatus` 追加 `usedLabel`；`buildAnswerView` 追加 `verification` 与 `chunkStatuses` |
| `frontend/src/components/Stage1AnswerStatus.vue` | 修改（+62） | 仅当响应带真实字段时渲染：表号校验三态块（`data-role="table-verification"`，含真实 `requested_tables`/`cited_tables`/`matched_body_tables`）、检索方式行（`data-role="retrieval-status"`，非降级时展示 `used` 人话）、块状态列表（`data-role="chunk-status"`）；旧响应无这些字段时不渲染任何新块 |
| `frontend/src/stores/useAgent.js` | 修改（+19） | 轮次对象新增 `verification: null`；`applyStage1Fields` 消费可选 `verification`（`retrieval/evidence/chunks` 沿用 W2/W3）；`sendAgent`/`sendAgentStream` 兼容 `sources` 与旧 `source_block_ids`、`answer` 与 `text` 字段名 |
| `frontend/src/stage1.css` | 追加（+86） | 新增 `.st1-verification*`、`.st1-retrieval`、`.st1-chunks*` 样式（全部带 fallback 的 CSS 变量，未改受保护 `style.css`） |
| `frontend/tests/decouple-status-display.test.js`（新） | 新增 15 用例 | 见 §3 |
| `docs/decoupling/D_W4D1_delivery.md` | 新增 | 本交付单 |

**未修改**：`frontend/src/style.css`（受保护）、`frontend/src/mock/contract.js`、`backend/**`（含 `routers/decouple.py`、`api.json`/`api.md`）、`docs/contracts/**`、两处受保护改动。

## 2. 行为与接口

### 2.1 表号校验三态（`verification`）

- `normalizeVerification(input)` 只认后端三态枚举，缺省/非法一律 `null`（旧响应行为不变）：
  - `table_match` → 标签「表格引用已核验」（tone `ok`）；
  - `table_unverified` → 标签「表格归属未核验」（tone `warn`）；
  - `table_mismatch` → 标签「引用校验未通过」（tone `danger`），且回答态 `deriveAnswerStatus` 返回 `kind="verification_failed"`（不再显示成普通「无依据拒答」）。
- 组件只展示响应里真实存在的 `requested_tables` / `cited_tables` / `matched_body_tables`（空数组对应行不渲染）；`table_mismatch` 的答案已由后端替换、`source_block_ids=[]`，前端不重算、不绕过。
- 兼容：`verification` 缺失或 `null` 时不渲染校验块，旧 `/ask`/agent 响应展示不变。

### 2.2 检索状态（`retrieval.used / degraded / fallback_reason`）

- 降级：沿用既有 `retrieval-degraded` 提示（含 `fallback_reason` 人话，新增/既有原因映射沿用 W2/W3）。
- 非降级且 `used` 存在：新增 `retrieval-status` 行，按 `used` 词表显示人话（`fts/legacy_fts/chunk_fts → 词法检索（FTS5）`、`hybrid_rerank/legacy_hybrid_rerank/chunk_hybrid_rerank → 混合检索（重排）`、`hybrid_rrf/legacy_hybrid_rrf/chunk_hybrid_rrf → 混合检索（RRF）`、`full_context → 全文上下文`）；未知 `used` 不编造（不显示）。
- 旧响应无 `retrieval` 字段时仍不显示任何检索状态（`usedLabel=""`）。

### 2.3 可选 `evidence[]` / `chunks[]` 状态展示

- `evidence[]`：沿用既有 `normalizeEvidence`（`evidence > chunks > sources` 优先级，OCR 来源按 `ocr_unverified`，不把未核验吹成已核验）。
- `chunks[]`：`normalizeChunkStatuses` 只取真实字段；`locked` / `editable` / `revision` / `index_state` **仅在响应确实提供时**才带入并展示（缺失不补默认值，不伪造已知状态）；组件展示 `chunk_type`、`page`、`table_number`、`evidence_status` 以及（存在时）`已锁定/未锁定`、`修订 N`、`索引 state`。
- 旧响应无 `chunks` 字段时不渲染块状态列表。

### 2.4 旧字段兼容（`/ask` 与 agent 响应）

- 新增 `normalizeAskResponse(payload)`：把 `/ask` 原始响应映射为轮次形状——`answer → text/answer`、`source_block_ids → sources`（也接受 `sources`）、`mode`、`retrieval`、可选 `verification`/`evidence[]`/`chunks[]`；可选字段缺省时给 `null`/空数组，不伪造。
- `useAgent`：`sendAgent` 接受 `body.sources` 或 `body.source_block_ids`、`body.answer` 或 `body.text`；`sendAgentStream` 的 `final` 帧同样兼容 `source_block_ids`；`applyStage1Fields` 消费可选 `verification`（与 W2/W3 的 `mode/retrieval/evidence/chunks` 一致）。

### 2.5 检索块编辑 / 锁定 / 回滚 UI（按开工令未做假接口）

- 核对结果：`backend/app/routers/decouple.py` 目前只有 `GET /api/decouple/status`，且**未挂载**到 `main.py`（`grep decouple app/main.py` 无 include）；B 的块编辑/回滚能力仅存在于 Python 服务层（`ChunksRetrievalService.edit_chunk/rollback_chunk`、`chunk_edit.py`），**没有任何可调用的 HTTP 路由**。
- 按开工令「仅在后端已有可调用接口时接入；无可用编辑路由时不做假接口」：**未新增编辑/锁定/回滚 UI、未新增/修改后端路由或 `api.json`/`api.md`**；前端只在 `chunks[]` 响应真实提供 `locked/editable/revision/index_state` 时做**只读状态展示**。待 A 后续挂载编辑路由（需同步契约闸）后再接交互。

## 3. 测试真实结果（worktree 内，2026-12-25）

| 项 | 结果 |
|---|---|
| 新增单测 `frontend/tests/decouple-status-display.test.js` | **15 passed**（verification 三态/非法缺省、mismatch 回答态、`normalizeAskResponse` 旧/新字段、`used` 词表与降级、`normalizeChunkStatuses` 只展示真实字段、组件三态/检索/块状态/旧响应不变、`sendAgent`/`sendAgentStream` 可选字段与 `source_block_ids` 兼容、`AgentChat` 集成展示） |
| 前端全量 vitest | **66 files / 815 passed**（基线 65/800 + 新增 1 文件 15 用例） |
| 前端 `vite build` | **成功**（850ms；仅有既有 chunk 体积提示） |
| 后端 | **未改任何后端文件**；`ruff check .` 仍 All checks passed；后端全量以集成基线 1258 passed / 2 warnings 为准 |
| 泄漏扫描 `scripts/scan_secrets.py` | **700 文件 / 0 命中**（含新增测试与交付单；跳过二进制 29） |
| 受保护改动（主仓库工作区） | sha256 未变：`test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…`；本分支 `frontend/src/style.css` 无 diff |
| 模型调用 | **0 次**（未调真实模型/付费模型） |
| 子 Agent | **0 个** |
| 截图/录屏 | 未产出截图/录屏（纯组件 DOM 断言由 vitest 覆盖；未改设计体系/受保护样式）；如需视觉验收可在 A 集成后本地启动查看 |

## 4. 回退方式

- `git revert fe6c9a9`（纯前端新增/扩展 + 测试；无后端、无 schema、无默认开关改动）。
- 旧响应无 `verification/chunks/retrieval` 字段时组件不渲染新块，行为与改动前一致。

## 5. 是否可释放给 A 集成

**是。** 集成注意点：

1. 仅前端 4 个源文件 + 1 个新测试 + 交付单；`style.css`、`mock/contract.js`、`backend/**` 未动，契约闸不受影响。
2. 当前前端提问走 `/api/agent/chat/stream`（W3-D1 已追加可选 `retrieval/evidence/chunks`），`verification` 由 `/ask` 或后续 agent 透传时自动消费展示；`normalizeAskResponse` 可直接用于 `/ask` 响应映射（当前前端未直接调用 `/ask`，故未改请求链路）。
3. 已知限制（如实）：无编辑/锁定/回滚交互（后端无已挂载 HTTP 路由，按令不做假接口）；`/ask` 旧字段 `verification` 仅在后端提供时展示；`chunks[]` 的 `locked/editable/revision/index_state` 仅在响应实际包含时展示。
