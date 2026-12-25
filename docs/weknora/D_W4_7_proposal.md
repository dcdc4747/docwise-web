# D-W4.7 Proposal：W4.7 诊断展示字段盘点与缺失字段申请（待 A 裁决）

- 提案编号：**D-W4.7-P1**；提出方：D（平台配套）；日期：2026-12-26
- 基线：`refactor/weknora-agent-integration` @ `01b55044e923cc97734f6a6c362d51501291d5b1`（W4.6 最终交付单 HEAD；候选代码 `be72a7e585801ab19bf4c8972d85c56921a7eb3c`）
- 状态：**待 A 裁决**；本提案只做只读盘点与字段申请，**未改后端 / 共享契约 / ask.py / llm.py / 模型 / style.css**；本波前端只用**现有字段**做可推导展示，缺失项如实显示"未返回"，不伪造
- 关联交付：`docs/weknora/D_W4_7_delivery.md`

## 1. 只读盘点（现有诊断 UI 与字段）

### 1.1 关键链路差异：产品 UI 走 Agent 链路，结构化字段只在 `/ask`

| 链路 | 入口 | 现有诊断字段 |
|---|---|---|
| **产品问答 UI（主链路）** | `useAsk.submitAsk → sendAgentStream → POST /api/agent/chat/stream`（`frontend/src/stores/useAsk.js:125-136`、`useAgent.js`）；`AgentChat.vue:355` 挂载 `AskDiagnostics` | `answer/sources/dropped_sources/steps/usage/notes` + 解耦开启时可选 `retrieval/evidence/chunks`（`backend/app/routers/agent.py:184-203`、`runtime.py:619-639`）。**不返回** `answer_status / claims / citation_check / json_status / request_count / qa_trace_id / qa_trace` |
| **`/ask`（评测 / 结构化链路）** | `POST /api/tasks/{task_id}/ask`（`backend/app/routers/ask.py:1026`） | 旧字段 `answer/source_block_ids/mode/retrieval/verification/evidence/chunks` + W4.6 §19.6 `answer_status/claims/citation_check/json_status/request_count/qa_trace_id`；`debug=true` 时内联 `qa_trace`（`ask.py:285-299,586-593`、`qa_trace.py:147-151`） |

**结论**：W4.6-1 前端消费的冻结字段在 `/ask` 已实现，但产品 UI 实际调用的 Agent 链路未透出，因此当前产品诊断区里这些项会显示"未返回"。W4.7 五项诊断（尤其拒答原因、证据分级、unresolved、补召回差异）要真正出现在产品界面，**必须由 A 裁决是否在 Agent 链路透出**（见 P0），否则只能停留在 `/ask`/debug trace 场景。

### 1.2 现有字段（与 W4.7 五项相关）

| 来源 | 字段 | 位置 |
|---|---|---|
| `/ask` 顶层 | `answer_status`（`answered/partial/insufficient_evidence/no_hit/error`）、`claims[]`（`claim_id/text/source_block_ids/support/reason/matched_numbers/missing_numbers/matched_terms`）、`citation_check{status,claims,table_verification,dropped_source_ids}`、`json_status`（`ok/repaired/failed`）、`request_count`、`qa_trace_id` | `ask.py:586-593`、`answer_validation.py:165-267` |
| `answer_status` 推导 | `json_status=failed`→`error`；模型 `insufficient_evidence=true`→`insufficient_evidence`；空答案→`error`；claims 空→`insufficient_evidence`；supported 但无有效顶层来源且文本像拒答→`insufficient_evidence`；refusal-like + unsupported + 无来源→`insufficient_evidence`；其余→`partial` | `answer_validation.py:238-255`；模型布尔只留在内部（`llm.py:439`），顶层不返回 |
| `claims[].support/reason` | support：`supported/weak/unsupported`；reason：`no_valid_source/quoted_text_not_in_source/no_term_overlap/number_not_in_source/supported/table_mismatch` | `answer_validation.py:108-158,216-227,288-289` |
| `evidence[]/chunks[]` | `evidence_status`：`verified_text/verified_cross_modal/visual_only/ocr_unverified/conflict/unverified`；`chunk_type`、`evidence_key`、`table_key/table_number`、`parent_chunk_key` 等 | `api_adapter.py:216-260`、`contracts.py:61-67` |
| `retrieval` | `requested/used/degraded/fallback_reason/stages/error` + v2 `generation/chunker_version/embedding_cache/context_expanded`；`stages[]` 仅 `name/ok/n_in/n_out/ms`（dense/dual_compare 有附加） | `api_adapter.py:87-106`、`retrieval_backend.py:316-323` |
| `qa_trace`（仅 `debug=true` 或 trace 落盘） | `query_analysis{normalized,language,intent,table_refs,figure_refs,formula_refs,numbers,units,terms,focus_block_ids,is_continuation}`；`retrieval.candidates[]`（仅最终 top-k，含 scores/ranks）；`context_pack{stats,blocks[{source_id,role,chars,truncated,relation,reasons}],excluded,context_sha256,context_text}`；`model{json_mode,repair_attempts,request_count,json_status,raw_output,provider_error}`；`answer{text,status,claims}`；`error_code` | `qa_trace.py:76-123`、`ask.py:445-473`、`context_packer.py:18-29,712-763` |
| 拒答/补召回内部实现 | 无 `refusal_reason`；无"拒答后补召回"机制。仅有 JSON 修复重试（`llm.py:286-293`）与检索内部 `_reference_supplement_ids`（图表题注补充候选，并入 `fts` 阶段 `n_out`，无独立字段/阶段，非拒答触发） | `retrieval_backend.py:549-560,1524-1538` |
| `no_hit` 路径 | `_no_hit_structured()` 返回 `answer_status=no_hit/claims=[]/citation_check{status:no_claim}/json_status=null/request_count=0/qa_trace_id=null`；**即使 `debug=true` 也不返回 `qa_trace`** | `ask.py:476-489,673,695,788,853,995` |
| 前端现有诊断 | `askDiagnostics.js`：`normalizeDiagnostics` 已归一 query / retrieval / stages / rerank / candidates / 重建上下文 / 来源 ID / claims（support+reason+counts）/ citation_check / answer_status / json_status / request_count / qa_trace_id / errors / 原始 JSON；`AskDiagnostics.vue` 默认折叠（`data-role="diag-*"`）；`useAgent.js:358-387` 只收 6 个 §19.6 字段（不存 `qa_trace`） | `frontend/src/askDiagnostics.js`、`components/AskDiagnostics.vue`、`stores/useAgent.js`、`stage1Status.js:96-134` |

### 1.3 五项诊断：现有来源与缺口

| W4.7 诊断项 | 现有可用字段 | 缺口 | 本波前端做法 |
|---|---|---|---|
| **1. 拒答原因** | 顶层 `answer_status`；`claims[].support/reason`；`citation_check.status`；`json_status`；`request_count`；`retrieval.degraded/error` | **缺权威细分原因**：模型 `insufficient_evidence` 布尔、`claims` 为空 / 全 unsupported / 模型声明 / 补召回后仍不足 / 表号冲突等未区分；无 `refusal_reason` | 用现有字段**推导**并标注"推导，非后端权威枚举"（`no_hit / structured_error / no_valid_claim / claims_unsupported / model_insufficient / partial / not_refusal / unknown`） |
| **2. 证据等级** | `evidence[].evidence_status`、`chunks[].evidence_status`（文字/交叉/视觉/OCR/冲突/未核验）；`claims[].support`；`chunk_type` | **缺上下文角色分级**（`focus/direct/relation/parent/neighbor` 与 `relation` 类型、`excluded.reason`）只在 `qa_trace.context_pack`；响应无 `evidence_grades`/grade 字段；无 W4.7 证据等级枚举 | 展示现有 `evidence_status` 分布 + 逐候选状态（已有）；角色/证据分级明确显示"未返回（待 A 冻结 P2）" |
| **3. 有效 claims** | `claims[]`（`support/reason/source_block_ids`）；`citation_check.claims/status/dropped_source_ids`；顶层 `source_block_ids` | 缺"丢弃原因"与显式 `valid_claim_ids`；顶层来源与 claim 引用无聚合关系（`source_block_ids` 仅过滤后模型顶层字段，`ask.py:551-554,1002-1006`） | 以 `support=supported` 为有效 claims，汇总有效/弱/不支持条数与有效来源 ID，并标出不在候选列表的来源；缺 claims 显示"未返回" |
| **4. unresolved** | 仅 `qa_trace.query_analysis`（`table_refs/figure_refs/formula_refs/terms/is_continuation`）与 `context_pack.excluded`（`duplicate_source/duplicate_text/parent_covered_by_child/parent_limit/relation_not_found/relation_limit/budget_exhausted/budget_truncate/source_not_in_task/unknown_source`） | 响应无 `unresolved`；**无"查询要素是否被证据覆盖"的判定**（表号/图号/公式号是否命中、子问题是否解决）；trace 仅 debug 可见 | 显示"未返回（需后端 unresolved 字段）"，不猜测 |
| **5. 补召回前后差异** | 无 | **完全缺失**：目前没有拒答后补召回机制；检索内部 `_reference_supplement_ids` 只并入 `fts` 阶段 `n_out`，无前后计数/新增来源/触发条件；无阶段记录 | 显示"未返回（需后端补召回前后字段）"，不猜测 |

## 2. 缺失字段 Proposal（字段名 / 类型 / 默认值 / 用途 / 兼容性）

> 均为**可选追加字段**：缺省/旧响应保持现状（不返回或 `null`/空数组），旧字段形状与语义不变；**未获 A 冻结前 D 不接入**。落点均在 A 独占文件（`ask.py`/`answer_validation.py`/`qa_trace.py`/`routers/agent.py`），D 只做前端消费与测试。

| # | 字段名（建议落点） | 类型 | 默认值 / 缺省 | 用途 | 兼容性 / 备注 |
|---|---|---|---|---|---|
| **P0（链路缺口，优先裁决）** | 在 `/api/agent/chat` 响应与 `/chat/stream` 的 `final` 事件追加：现有 §19.6 字段（`answer_status/claims/citation_check/json_status/request_count/qa_trace_id`）+ 下述 P1–P5 | 同 `/ask` | 省略（旧客户端忽略） | 产品 UI 实际走 Agent 链路；不透出则诊断区恒为"未返回"。请 A 裁决：① Agent 链路透出结构化字段；或② 产品问答切到 `/ask` 解耦链路；或③ 明确诊断 UI 仅面向 `/ask`/debug 场景 | 纯追加；不改 `answer/sources/steps` 旧字段；需 A 决定 agent 是否也产出 claims/校验（当前 Agent 链路不走 `answer_validation`，见 `runtime.py`） |
| **P1** | `refusal_reason`（`/ask` 顶层；agent 透出时同） | `string\|null`，枚举建议：`none`（非拒答）/`no_hit`/`model_insufficient`/`no_valid_claim`/`claims_unsupported`/`recall_exhausted`/`structured_error`/`table_mismatch` | `null`（省略） | 权威拒答原因，替代前端从 `answer_status`+`claims` 反推；`no_hit`/`error` 路径同样返回 | 纯追加；与 `answer_status` 一致（`answered/partial`→`none`）；`no_hit` 路径 `_no_hit_structured()` 需同步补键（`ask.py:476-489`） |
| **P2** | `evidence_grades`（`/ask` 顶层；可选同时给 `evidence[].grade`） | `list[object]`：`[{source_id: str, grade: "focus"\|"direct"\|"relation"\|"parent"\|"neighbor", relation: str\|null, chars: int, truncated: bool, reasons: [str]}]`；或 `evidence_grade_summary: {focus:int,direct:int,relation:int,parent:int,neighbor:int}` | `[]` / 省略 | 展示证据分级与上下文角色（来自 `ContextPack.blocks`，`context_packer.py:712-763`），让"证据等级"不只在 debug trace 可见 | 纯追加；只给摘要与角色，不重复全文（全文在 `chunks[]`）；建议限长（块数 ≤ 上下文块数）；需 A 冻结等级枚举（是否就是 ContextPack role 或另有 A/B/C 分级） |
| **P3** | `valid_claim_ids: [str]` + `citation_check.dropped: [{source_id, reason, from}]` | `list[str]` / `list[object]`；`dropped` 元素 `reason` 建议 `not_in_context/unknown_source`、`from` 建议 `top/claim:<claim_id>` | `[]` / 省略 | 显式有效 claims 列表（W4.7 部分回答/引用先行后最终生效的 claim）；丢弃来源带原因，便于定位"有效 claims 为何变少" | 纯追加；`claims[]` 形状不变；`citation_check` 旧键不变；D 在缺 `valid_claim_ids` 时回退 `support==supported` |
| **P4** | `unresolved`（`/ask` 顶层） | `list[object]`：`[{kind: "table"\|"figure"\|"formula"\|"term"\|"subquestion"\|"other", value: str, reason: str}]` | `[]` / 省略 | 展示查询要素/子问题未解决项（如 `query_analysis.table_refs` 未在证据/上下文命中、`excluded` 关键块、模型声明未答部分）；由 A 在已有 `qa` 与 `pack` 处聚合（`ask.py:559-584`） | 纯追加；`value` 需截断/脱敏；枚举与判定口径由 A 冻结；无则前端显示"未返回" |
| **P5** | `supplemental_recall`（`/ask` 顶层） | `object\|null`：`{attempted: bool, trigger: str\|null, before: {hits: int, source_ids: [str], context_chars: int}, after: {hits: int, source_ids: [str], added_source_ids: [str], context_chars: int}, outcome: "added"\|"no_change"\|"failed"\|"skipped", reason: str\|null}` | `null` / 省略 | 展示拒答前补召回的前后差异（触发条件、前后命中数、新增来源、结果）；同时建议在 `qa_trace` 追加同名字段便于逐题诊断 | 纯追加；与 W4.7 补召回实现绑定（A/B 定落点：`_run_answer` 或 `_ask_decoupled` `ask.py:1007-1023`）；`source_ids` 可限长/只给新增；无补召回时 `attempted=false` 或省略 |
| **P6（可选低优先）** | `no_hit` 路径 `qa_trace` 内联 + `qa_trace.retrieval.candidates` 支持 rerank 前候选池 | 同 `qa_trace` | `null` / 省略 | `no_hit` 时 `debug=true` 目前不返回 `qa_trace`（`ask.py:673,695,788,853,995`），诊断看不到"为何无命中"；候选池可区分"未召回"与"召回后被过滤" | 仅 debug/trace；不影响常规响应；按需裁决 |

**建议 A 优先裁决顺序**：P0（链路缺口，决定 W4.7 诊断能否在产品 UI 可见）→ P1（拒答原因）→ P5（补召回前后，与 W4.7 主改动绑定）→ P4（unresolved）→ P2（证据分级）→ P3（有效 claims 明细）→ P6（可选）。

## 3. 本波已实现（只用现有字段，前端独占范围）

- `frontend/src/askDiagnostics.js`：
  - 新增 `REFUSAL_REASON_LABELS` 与 `deriveRefusalReason()`：按 `answer_status` + `claims` + `json_status` + `request_count` + `retrieval.degraded/error` 推导拒答原因，明确 `derived: true`，不冒充后端权威枚举。
  - `normalizeDiagnostics` 新增 `w47` 视图：`refusal`（推导）、`evidenceGrades`（现有 `evidence_status` 分布 + 缺失计数 + 说明）、`validClaims`（`support=supported` 为有效；计数/来源 ID/是否在候选列表）、`unresolved`（缺失如实）、`supplementalRecall`（缺失如实）、`note`。
  - 既有字段与 `w47` 全部只读消费，不改旧字段形状；`qa_trace` 全文仍不进入 UI/诊断 raw。
- `frontend/src/components/AskDiagnostics.vue`：新增「W4.7 拒答原因 / 证据等级 / 有效 claims / unresolved / 补召回」折叠区块（`data-role="diag-w47"` 及子项 `diag-refusal-reason`/`diag-refusal-detail`/`diag-evidence-grades`/`diag-evidence-grade-note`/`diag-valid-claims`/`diag-valid-claim`/`diag-valid-claim-sources`/`diag-unresolved`/`diag-supplemental-recall`/`diag-w47-note`）；保持默认折叠与既有 `.dw` 变量、scoped 样式，未改 `style.css`。
- `frontend/tests/ask-w47-diagnostics.test.js`：11 个用例（拒答原因 8 分支、证据分布/缺失计数、有效 claims 计数与未知来源、缺失不伪造、组件折叠与渲染）。
- 未改：后端、`ask.py`、`llm.py`、共享契约、`api.json`、`main.py`、`config.py`、`style.css`、B/C 文件、`engine/**`、翻译 OCR；未调 DeepSeek、未批量问答。

## 4. 待 A 冻结后 D 的后续动作

1. A 对 P0–P6 裁决并冻结字段/枚举后，D 在授权前端文件接入 `refusal_reason`、`evidence_grades`、`valid_claim_ids`/`dropped`、`unresolved`、`supplemental_recall` 展示与测试（不自行改后端/共享契约）。
2. 若 P0 选择"Agent 链路透出"，需 A 在 `routers/agent.py`/`runtime.py` 落地；D 仅更新前端消费与字段来源清单。
3. 待 W4.7 候选版本冻结后，D 补最终集成验收（前端全量 + build + 截图证据）。
