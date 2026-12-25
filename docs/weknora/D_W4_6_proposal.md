# D-W4.6 Proposal：问答诊断字段盘点与缺失字段申请（待 A 裁决）

- 提案编号：**D-W4.6-P1**；提出方：D（平台配套）；日期：2026-12-26
- 基线：`refactor/weknora-agent-integration` @ `16ad02343279bb63bd90078748aa168f58e2ce90`
- 状态：**待 A 裁决**；本提案只做字段盘点与申请，**未改任何后端/共享契约/模型/前端字段契约**；当前已实现的诊断 UI 只用**现有字段**，缺失项如实显示"未返回"，未伪造数据
- 关联交付：`docs/weknora/D_W4_6_delivery.md`

## 1. 现有诊断字段与页面能力盘点（只读）

### 1.1 后端现有字段

| 来源 | 现有字段 | 说明 / 位置 |
|---|---|---|
| `POST /api/tasks/{task_id}/ask` | 顶层 `answer` / `source_block_ids` / `mode`；可选 `retrieval`、`verification`、`evidence[]`、`chunks[]` | `app/routers/ask.py:266-273`；**无** `sources`、`answer_status`、`question` 回显；非解耦/全文路径可能没有 `retrieval` |
| `retrieval` | `requested` / `used` / `degraded` / `fallback_reason` / `stages` / `error`；解耦 v2 追加 `generation` / `chunker_version` / `embedding_cache` / `context_expanded` | `ask.py:276-291`；`api_adapter.py:87-106`（旧 6 键语义不变，v2 四键可选） |
| `stages[]` | `name` / `ok` / `n_in` / `n_out` / `ms`；chunks 后端 `dense` 追加 `cache_hits/cache_misses/query_embed_calls`；`dual_compare` 追加 `legacy_used/legacy_degraded/legacy_fallback_reason/legacy_hits/chunks_used/chunks_degraded/chunks_fallback_reason/chunks_error/chunks_hits/overlap_key_count/overlap_legacy_block_count/overlap_keys[:20]` | `retrieval_backend.py:244-251,1623-1635,2256-2321`；legacy `services/retrieval.py` 只有基础 5 键 |
| `evidence[]` | `block_id` / `legacy_block_id` / `chunk_key` / `evidence_key` / `page` / `source` / `source_channel` / `evidence_status` / `table_key` / `table_number` / `chunk_type` / `heading_path` + v2 附加（`generation/chunker_version/logical_key/node_id/protected_kinds/parent_*`） | `api_adapter.py:216-233`；**无 `text/markdown/scores/ranks/source_locator`** |
| `chunks[]` | `chunk_key` / `chunk_id` / `document_id` / `legacy_task_id` / `legacy_block_id` / `evidence_key` / `chunk_type` / `chunk_level` / `parent_chunk_key` / `page` / `table_key` / `table_number` / `heading_path` / `text` / `markdown` / `revision` / `source_locator` / `source_channel` / `evidence_status` / `flags` + v2 附加（含 `parent_text/parent_truncated` 等） | `api_adapter.py:236-260`；**无 `scores/ranks`**（适配层注释明确"不含内部原始分" `api_adapter.py:8`；内部 `RetrievalHit.scores/ranks` 已算：`contracts.py:730-731`、`retrieval_backend.py:1749-1753`） |
| `verification` | 三态 `table_match` / `table_unverified` / `table_mismatch` + `requested_tables/cited_tables/matched_body_tables` | `ask.py:253-257`；`decouple/citation_check.py` |
| `POST /api/agent/chat` 与 `/chat/stream` | `answer` / `sources` / `dropped_sources` / `revisions` / `ops` / `claim_without_write` / `draft_changed` / `steps` / `usage{requests,tool_calls,input_tokens,output_tokens}` / `scene` / `model` / `config_source`；可选追加 `retrieval` / `evidence` / `chunks` | `app/routers/agent.py:184-203`；`runtime.py:391-400,619-639`；`retrieval/evidence/chunks` 仅在 `docwise_decouple_enabled=true` 且本轮调过检索/读块时追加（`runtime.py:301-310`、`api_adapter.py:324-360`） |
| Agent `steps[]` | `tool_call{kind,name,args}`、`tool_result{kind,name,ok,excerpt≤1200}` | `runtime.py:226-260`；工具异常转 `ok:false` |
| 台账 `GET /api/me/ledger` | `memory_events` 行 `id/task_id/layer/stage/actor/tool/summary/payload/created_at`；ask 的 `payload` 仅 `question/answer/source_block_ids/called_model` | `app/routers/me.py:216-240`、`app/ledger.py:129-134`；无 retrieval/evidence/error |
| 状态接口 | `GET /api/decouple/status`（contract/schema/开关/后端）；`GET /api/health`（checks/features，含 `stage1_hybrid_retrieval`、`stage1_deepseek_json_repair`） | `app/routers/decouple.py:18-32`、`app/main.py:338-388` |
| JSON 解析/修复 | 仅内部逻辑：`_chat_json` 坏 JSON 重试一次（开关 `docwise_stage1_deepseek_json_repair`），失败抛 `ProviderBadResponseError`；**响应不返回解析/修复/schema 状态** | `app/llm.py:177-197`；`app/main.py:381-382` 仅暴露开关 |

### 1.2 前端已有消费与页面能力

- `frontend/src/stage1Status.js`：`normalizeAskResponse` / `normalizeVerification` / `normalizeEvidence` / `normalizeChunks` / `normalizeChunkStatuses` / `deriveAnswerStatus` / `deriveRetrievalStatus` / `fallbackDetail` / `evidenceStatusLabel`；已消费 `mode`、`retrieval`（used/degraded/fallback_reason）、`sources/source_block_ids`、`verification`、`evidence[]`、`chunks[]`、`answer_status`（若返回）。
- `frontend/src/stores/useAgent.js:345-358`：`applyStage1Fields` 已把 `mode/retrieval/verification/evidence/chunks/answer_status` 挂到每轮 turn；turn 还保存 `question`、`steps`、`sources`、`dropped`、`usage`、`notes`、`error`、`thinking`。
- `frontend/src/components/Stage1AnswerStatus.vue`：展示答案态、表格引用校验三态、检索降级/used、证据页码/状态、chunk 状态；**不展示 stages 明细、缓存统计、候选列表、逐条错误**。
- `frontend/src/components/AgentChat.vue`：已有"对话 / 轨迹"双页、"详情"折叠、工具步骤/结果卡片/矩阵、`sources/dropped` 计数；**本轮新增 `AskDiagnostics` 折叠区（默认收起，不抢答案主线）**。
- `frontend/src/views/ProcessView.vue`：台账逐条 + payload JSON 下钻（可复用风格；本波不改）。
- `GET /api/decouple/status` 前端目前未调用；`/api/health.features` 由 `useStage1.js` 读取。

### 1.3 七项诊断信息：现有来源与缺口

| 诊断项 | 现有字段来源 | 缺口（是否需要 proposal） |
|---|---|---|
| **query** | 前端 `turn.question`（`useAgent` 发送时记录）；台账 `payload.question`；agent `steps[].args` 中间接含 `search_library.query` | 后端响应顶层不回显 query；UI 已能用 `turn.question` 展示。**可选**：如导出/跨端需要再申请 `query` 回显（低优先） |
| **候选（candidate pool）** | `retrieval.stages[]` 的 `n_in/n_out`（fts/dense/rrf/rerank/parent_expand）；最终 top-k `chunks[]`/`evidence[]`；`sources`/`dropped_sources` | **缺**：进入 rerank 前的候选池列表、逐候选 `fts_rank/dense_rank/rrf_rank/rrf_score/rerank_rank/rerank_score/final_rank`（内部已算但适配层剥离）。当前 UI 展示阶段计数 + 最终候选列表 |
| **rerank** | `stages` 中 `rerank{ok,n_in,n_out,ms}`；`retrieval.used`（`hybrid_rerank`/`hybrid_rrf`） | **缺**：逐候选 rerank 分数/名次；当前 UI 展示阶段统计 + 最终返回顺序，并明确标注逐条分数未返回 |
| **最终上下文** | `chunks[].text` / `markdown` / `parent_text` + `retrieval.context_expanded`；`hits_to_ask_items` 内部组装（`ask.py` 传给模型） | **缺**：模型实际收到的完整 context/prompt（含锚点、表体标注、父块截断、focus 注入、agent 工具上下文）。当前 UI 按契约 §16.2 用 `text/parent_text` **重建预览**并明确标注"重建≠实际 prompt" |
| **来源 ID** | agent `sources`/`dropped_sources`；ask `source_block_ids`；`chunks[]/evidence[]` 的 `legacy_block_id/block_id/chunk_key/evidence_key`；`verification` 表号 | 基本具备；ask 顶层没有 `sources` 别名（仅 `source_block_ids`），前端已兼容；无需新字段 |
| **JSON 状态** | `verification`（表格引用校验三态）、`turn.answerStatus`（前端支持 `answer_status`，但当前后端 `/ask`、`/agent/chat*` 未返回）、`stages[].ok`、`/api/health.features.stage1_deepseek_json_repair`（仅开关） | **缺**：模型输出 JSON 的解析/修复/schema 校验状态（`ok`/`repaired`/`invalid`、错误码/原因、是否重试）；当前 UI 展示已有校验状态并如实提示未返回 |
| **错误信息** | `turn.error`（HTTP/SSE）、`retrieval.error`、`retrieval.fallback_reason`、`stages[].ok=false`、`steps[].ok=false`、`verification=table_mismatch` | **缺**：阶段级 `error_code`/错误明细（目前只有全局 fallback_reason）、agent 非流式异常兜底（`agent.py` 未统一捕获）、顶层错误码枚举；当前 UI 汇总展示已有错误 |

## 2. 缺失字段 Proposal（字段名 / 类型 / 默认值 / 用途 / 兼容性）

> 以下均为**可选追加字段**：缺省/旧响应保持现状（不返回或 null/空数组），旧字段语义与形状不变；**未获 A 批准前不接入后端，也不在前端依赖**。当前 `AskDiagnostics` 已按"存在则优先消费、缺失则如实显示未返回"做前向兼容（不视为契约变更）。

| # | 字段名（建议落点） | 类型 | 默认值 / 缺省 | 用途 | 兼容性 / 备注 |
|---|---|---|---|---|---|
| P1 | `retrieval.trace_id`（`/ask` 的 `retrieval`） | `string` | `""`（或省略） | 把问答响应与后端日志/评测 trace 对齐；`RetrievalResult.trace_id` 已有（`contracts.py:757`），仅适配层未透出 | 纯追加；旧响应无该键；需 A 批准 |
| P2 | `retrieval.candidates`（`/ask`） | `list[object]`，元素：`chunk_key: str`、`source_id: str`、`chunk_type: str`、`page: int\|null`、`fts_rank: int\|null`、`dense_rank: int\|null`、`rrf_rank: int\|null`、`rrf_score: float\|null`、`rerank_score: float\|null`、`rerank_rank: int\|null`、`final_rank: int\|null`、`flags: list[str]` | `[]`（或省略） | 展示候选池与逐候选 rerank/融合排名；只暴露排名/分数与身份，不含全文（全文仍在 `chunks[]`） | 纯追加；需决定是否开放内部原始分（当前 `api_adapter.py:8` 明确不暴露）；建议限长（union 候选数）与 A 定字段白名单 |
| P3 | `context`（顶层，`/ask` 与 `/api/agent/chat*` 通用）或 `retrieval.context` | `object`：`{items: [{source_id: str, text: str, chars: int, truncated: bool}], total_chars: int}` | `null`（或省略） | 展示模型实际收到的最终上下文（与重建预览区分）；agent 路径可用于工具上下文摘要 | 纯追加；涉及 payload 体积与文档文本重复（`chunks[]` 已含文本），建议 A 决定是否只给 `source_id/chars/truncated` 摘要或完整 `text`、是否截断；**需 A 冻结落点与字段** |
| P4 | `json_status`（顶层，`/ask` 与 `/api/agent/chat*` 通用） | `object`：`{status: "ok"\|"repaired"\|"invalid"\|"not_applicable"\|"unknown", repaired: bool, error_code: str\|null, error: str\|null}` | `null`（或省略） | 展示模型输出 JSON 解析/修复/schema 校验状态；来源 `llm.py:_chat_json` 内部 | 纯追加；`error` 需脱敏/截断；不改变 `answer` 行为；需 A 批准（`/ask` 与 agent 路径是否都接） |
| P5 | `stages[*].error_code` / `stages[*].error` | `string\|null` | `null`（或省略） | 阶段级失败原因（如 dense `embedding_timeout`、rerank `rerank_unavailable`），替代只能看全局 `fallback_reason` | 纯追加；现有 `stages` 5 键不变；需 A 批准 |
| P6（可选低优先） | `query`（顶层 `/ask` 响应） | `string` | `""`（或省略） | 响应自包含回显 query，便于导出/跨端诊断（当前前端已有 `turn.question`，非阻塞） | 纯追加；需 A 批准；不返回也不影响当前 UI |
| P7（可选） | `answer_status`（顶层 `/ask`、`/api/agent/chat*`） | `string\|null`（建议枚举：`answered`/`refused_no_evidence`/`verification_failed`/`error` 等，A 定稿） | `null`（或省略） | 前端 `useAgent.applyStage1Fields` 已有消费钩子（`payload.answer_status`），当前后端未返回；结构化表达"答案态" | 纯追加；枚举与语义需 A 冻结，避免与 `verification` 重复冲突 |

**建议 A 优先裁决**：P2（候选池/逐候选 rerank）、P3（最终上下文落点/脱敏/体积）、P4（JSON 状态）、P5（阶段错误码）；P1/P6/P7 可选低优先。所有字段待 A 冻结契约（§18 补记）后，D 再按授权接入前端展示（后端改动属 A/B 文件，D 只做前端消费与测试）。

## 3. 本波已实现（只用现有字段）

- `frontend/src/askDiagnostics.js`：纯函数归一化（`normalizeDiagnostics` / `normalizeStages` / `normalizeCandidate` / `composeContextText` / `prettyDiagnosticsJson`），只用现有字段；对 P2/P3/P4 未来字段做前向兼容（存在则展示，缺省不伪造）。
- `frontend/src/components/AskDiagnostics.vue`：默认折叠的诊断区（`<details>`），展示查询/检索状态/阶段表/重排/候选与重建上下文/来源 ID/JSON·结构化状态/错误/原始诊断 JSON；沿用 `.dw` 设计变量与紧凑 scoped 样式，不改 `style.css`。
- `frontend/src/components/AgentChat.vue`：在助手轮次挂载诊断折叠区（最小 +3 行），不抢答案主线。

## 4. 待 A 裁决后 D 的后续动作

1. A 批准/冻结 P1–P7 后，D 在授权前端文件接入对应字段展示与测试（不自行改后端/共享契约）。
2. 若 A 要求后端透出，由 A/B 在其授权文件实现；D 仅提交前端适配与字段来源清单更新。
