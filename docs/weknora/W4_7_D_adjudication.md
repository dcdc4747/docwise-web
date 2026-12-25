# W4.7 D Proposal 裁决与冻结字段表（A 总集成，2026-12-26）

- 裁决对象：D-W4.7-P1 `docs/weknora/D_W4_7_proposal.md`（P0–P6）+ `D_W4_7_delivery.md`
- D 交付提交（只读核对，分支 `refactor/weknora-platform`，已推 origin+gitee）：`79ab87a`（feat askDiagnostics/AskDiagnostics）、`f4b0670`（test 11 用例）、`6300943`（docs proposal+delivery）
- A 基线：`feat/weknora-w47-a` @ `fac903e`（代码 `115806e`）；集成顺序仍 C→B→A→D，D 本波改动未合入
- 外部调用：**DeepSeek 0 / 免费模型 0**；子 Agent 0

## 1. 只读核对结论（D 交付 vs A 的 W4.7 契约追加）

| 项 | 核对结果 |
|---|---|
| D 三提交内容 | 仅前端 `frontend/src/askDiagnostics.js`、`frontend/src/components/AskDiagnostics.vue`、`frontend/tests/ask-w47-diagnostics.test.js` + `docs/weknora/D_W4_7_*`；未改后端/共享契约/`style.css`/`api.json`/B/C 文件，与 D 交付单一致 |
| D 基线 | D 基于 `01b5504`（W4.6 交付单）；**未包含 A-W4.7-1（`115806e`）**，因此 D 提案中“无补召回机制 / 无 refusal_reason / 无 evidence_level”描述基于旧基线，需以本裁决冻结版为准 |
| 命名冲突 1 | D P5 用 `supplemental_recall`；A-W4.7-1 已在 trace 落 `supplementary_recall`。**裁决：统一 `supplementary_recall`**（D 改读此名），形状按本文件 §3 |
| 命名冲突 2 | D P2 用 `evidence_grades` 表示上下文角色（focus/direct/…），而 W4.7 开工令的“证据分级强/弱/无”已由 A 落为 `evidence_level`（strong/weak/none）。**裁决：拆分**——`evidence_level` 只表支持强度；上下文角色改名 `context_roles` + `context_role_summary`（D 改读），避免同名异义 |
| 语义冲突 | D P5 描述“拒答前/拒答后补召回”；A-W4.7-1 实现为**作答前**一次受限补召回（缺显式表/图/公式证据或重复块挤占触发），不改变“作答前”口径；D 文案与 UI 需改为“作答前补召回（补充召回）” |
| 一致性 | D 提出的 `refusal_reason`、`valid_claim_ids`、`citation_check.dropped`、`unresolved`、Agent 链路透出方向与 A 的 W4.7 方向一致；A 已在 `feat/weknora-w47-a` 补齐/冻结并实现 P0 |

## 2. P0–P6 逐项裁决

| 项 | 裁决 | 理由与落地 |
|---|---|---|
| **P0 Agent 链路字段透出** | **采纳方案①：Agent 链路透出结构化诊断投影**（不切产品到 `/ask`，也不限定仅 `/ask`） | 产品主链路 `useAsk→sendAgentStream→/api/agent/chat/stream` 必须能看到诊断，否则 W4.7 诊断只在 `/ask` 可用。Agent 链路是 pydantic_ai 工具调用，不产出 claims/上下文包，故由 A 在 `routers/agent.py` + `agent/runtime.py` 做**确定性、如实的投影**（`answer_status/refusal_reason/claims=[]/claims_available=false/valid_claim_ids=[]/citation_check(no_claim+dropped)/json_status="ok"/request_count=usage.requests/qa_trace_id=null/evidence_level=null/context_roles=null/supplementary_recall=skipped` 等，见 §3）；旧字段 `answer/sources/steps/usage/...` 不变。已评估 ownership：B/C/D 分支均未改这两文件，已在 `W4_7_ownership_amendment.md` 追加 A 独占（仅纯追加字段），离线实现+测试完成 |
| **P1 `refusal_reason`** | **采纳**（枚举按 §3 冻结） | 权威枚举替代前端反推；`/ask`、`/agent/chat`、`/chat/stream final` 均返回；`no_hit`/`error` 路径同步补键。`recall_exhausted` 仅在补召回 `attempted=true` 且 `outcome in (no_change, failed)` 且仍 `insufficient_evidence` 时给出 |
| **P2 证据分级** | **采纳但改名拆分**：`context_roles` + `context_role_summary`；`evidence[].grade` **延期** | `evidence_grades` 与 W4.7 `evidence_level` 同名异义，冻结为：`evidence_level`（strong/weak/none，支持强度）+ `context_roles`（focus/direct/relation/parent/neighbor，上下文角色，来自 ContextPack.blocks）。`evidence[]` 行结构暂不加字段（避免改既有 evidence 形状）；Agent 链路无 ContextPack → `context_roles=null`、`context_role_summary=null`，D 用现有 `evidence_status` 展示 |
| **P3 `valid_claim_ids` + `citation_check.dropped`** | **采纳** | `valid_claim_ids` = `evidence_level in {strong,weak}` 且 `source_block_ids` 非空的 claim_id；`citation_check.dropped` = `[{source_id, reason:"not_in_context", from:"top"|"claim:<claim_id>"}]`；旧 `dropped_source_ids` 保留；Agent 链路 `valid_claim_ids=[]`、`claims_available=false`、`dropped` 来自 `dropped_sources`（`from:"top"`） |
| **P4 `unresolved`** | **采纳**（枚举/上限按 §3） | `[{kind, value, reason}]`；`kind ∈ table/figure/formula/subquestion/other`；`reason ∈ ref_not_in_context/model_unresolved`；由 A 在 `_run_answer` 聚合：显式引用未在上下文命中 + 模型 `unresolved_parts`；`value` 截断 ≤160、最多 10 条；Agent 链路只做显式引用缺失判定（基于收集到的块文本） |
| **P5 `supplementary_recall`** | **采纳（改名 `supplementary_recall`）** | 形状按 §3（D 的 `attempted/trigger/before/after/outcome/reason`），`/ask` 顶层 + `qa_trace` 同形；`trigger ∈ missing_explicit_refs / duplicate_crowding / missing_explicit_refs+duplicate_crowding / null`；`outcome ∈ added/no_change/failed/skipped`；Agent 链路固定 `{attempted:false, outcome:"skipped", reason:"not_supported_in_agent_chain"}` |
| **P6 no_hit `qa_trace` 内联 + rerank 前候选池** | **延期** | 不影响 W4.7 诊断验收：no_hit 路径已有 `answer_status=no_hit/refusal_reason=no_hit` 与 `_no_hit_structured`；rerank 前候选池会扩 `qa_trace.retrieval` 契约并涉及 B 侧检索输出，留待后续单独立项；本波不要求 D 接入 |

## 3. 冻结字段表（W4.7 共享字段，D 只按此表接入）

约定：所有字段**只追加**；缺失语义：`null` = 该链路不产出/不可用，`[]` = 已计算但为空，`""` = 无内容。旧字段（`answer/source_block_ids/claims/citation_check.status/json_status/request_count/qa_trace_id` 等）形状不变。

| 字段 | 类型 | 缺失/默认语义 | `/ask` 来源 | `/agent/chat` 与 `/chat/stream` final 来源 | `qa_trace` |
|---|---|---|---|---|---|
| `answer_status` | `answered\|partial\|insufficient_evidence\|no_hit\|error` | 必有 | `answer_validation.validate_answer` | Agent 投影：answer 空→error；verified sources 非空→answered；否则→insufficient_evidence | `answer.status` |
| `refusal_reason` | `none\|no_hit\|model_insufficient\|no_valid_claim\|claims_unsupported\|recall_exhausted\|structured_error\|table_mismatch` | 必有（no_hit 路径为 `no_hit`） | 校验推导 + 补召回耗尽/表号冲突覆盖 | Agent 投影：error→structured_error；answered→none；无来源且有收集块→model_insufficient；无来源且无收集块→no_hit | `answer.refusal_reason` |
| `claims` | `list[claim]`（旧形状 + `evidence_level`/`term_coverage`） | 必有（Agent 为 `[]`） | `validate_answer` | Agent 固定 `[]` | `answer.claims` |
| `claims_available` | `bool` | 必有 | `true` | `false`（Agent 链路不产出结构化 claims） | — |
| `valid_claim_ids` | `list[str]` | 必有（可空） | `evidence_level∈{strong,weak}` 且来源非空 | `[]` | `answer.valid_claim_ids` |
| `evidence_level` | `strong\|weak\|none\|null` | `/ask` 必有三态；Agent 为 `null`（无 claim 级校验） | 顶层/claims 聚合 | `null` | `answer.evidence_level` |
| `inference_only` | `bool` | 必有 | 仅弱支持→`true` | `false` | `answer.inference_only` |
| `supporting_excerpt` | `str` | 无则 `""` | 模型输出（≤180 字） | `""` | `answer.supporting_excerpt` |
| `unresolved_parts` | `list[str]` | 无则 `[]` | 模型输出 | `[]` | `answer.unresolved_parts` |
| `question_parts` | `list[{part,status,source_block_ids}]` | 无则 `[]` | 模型输出（status∈answered/partial/unresolved） | `[]` | `answer.question_parts` |
| `unresolved` | `list[{kind,value,reason}]` | 无则 `[]`；≤10 条、value≤160 | 显式引用缺失 + `unresolved_parts` | 显式引用缺失（基于收集块文本） | `answer.unresolved` |
| `context_roles` | `list[{source_id,role,relation,chars,truncated,reasons}] \| null` | `/ask` 必有（可空 list）；Agent 为 `null` | `ContextPack.blocks` | `null` | `context_roles` |
| `context_role_summary` | `{focus,direct,relation,parent,neighbor:int} \| null` | `/ask` 必有；Agent 为 `null` | `context_roles` 计数 | `null` | —（可由 blocks 算） |
| `citation_check` | `{status,claims,table_verification,dropped_source_ids,dropped}` | 必有；旧键不变 | `validate_answer` + 表号校验 | `status="no_claim"`，`claims=[]`，`dropped` 来自 `dropped_sources` | `citation_check` |
| `citation_check.dropped` | `list[{source_id,reason,from}]` | 无则 `[]`；`reason="not_in_context"`；`from="top"\|"claim:<id>"` | 校验丢弃明细 | `from="top"`（未在工具结果中出现） | 同 |
| `supplementary_recall` | `{attempted,trigger,before,after,outcome,reason}` | 必有；`skipped` 时 before/after 计数为 0/空 | 作答前一次受限补召回 | `{attempted:false,trigger:null,before/after 空,outcome:"skipped",reason:"not_supported_in_agent_chain"}` | 同形 |
| `json_status` | `ok\|repaired\|failed\|null` | no_hit 为 `null` | JSON mode 结果 | `"ok"`（pydantic 结构化输出成功） | `model.json_status` |
| `request_count` | `int` | 必有 | 本次问答模型 POST 数（含 repair） | `usage.requests`（Agent 模型请求数） | `model.request_count` |
| `qa_trace_id` | `str\|null` | 无则 `null` | trace id | `null`（Agent 链路不生成 /ask trace） | `trace_id` |

`supplementary_recall` 子结构（冻结）：

```json
{
  "attempted": true,
  "trigger": "missing_explicit_refs | duplicate_crowding | missing_explicit_refs+duplicate_crowding | null",
  "before": {"hits": 8, "source_ids": ["..."], "context_chars": 6000},
  "after": {"hits": 9, "source_ids": ["..."], "added_source_ids": ["t1"], "context_chars": 6800},
  "outcome": "added | no_change | failed | skipped",
  "reason": null
}
```

## 4. A 侧实现与测试（`feat/weknora-w47-a`）

- `backend/app/decouple/answer_validation.py`：新增 `refusal_reason`/`claims_available`/`valid_claim_ids`/`citation_check.dropped`；`insufficient_evidence=true` 且无模型 claims 时不再自动造 claim（使 `model_insufficient` 可判定）；新增 `build_agent_diagnostics`（Agent 投影）。
- `backend/app/routers/ask.py`：`supplementary_recall` 改为冻结形状；顶层响应追加 `refusal_reason/claims_available/valid_claim_ids/unresolved/context_roles/context_role_summary/supplementary_recall`；`recall_exhausted` 覆盖；`_no_hit_structured` 补齐冻结键。
- `backend/app/decouple/qa_trace.py`：trace 追加 `answer.refusal_reason/valid_claim_ids/unresolved`、`context_roles`、冻结形 `supplementary_recall`。
- `backend/app/agent/runtime.py` + `backend/app/routers/agent.py`：P0 Agent 链路透出（`run_scene` 返回与 `stream_scene` final 事件追加诊断投影；`/api/agent/chat` 透传 `_AGENT_DIAG_KEYS`）；不改 Agent 场景/工具/旧字段。
- 测试：`tests/test_weknora_a_w4_7_qa.py` 增补（refusal_reason/dropped/valid_claim_ids、Agent 投影、Agent 路由透出、补召回冻结形状）；全量结果见 `A_W4_7_D_delivery.md`。

## 5. 给 D 的最终接入指令（要点，原文口径）

1. **只改 D 授权前端文件**（`frontend/src/askDiagnostics.js`、`components/AskDiagnostics.vue`、`frontend/tests/ask-w47-diagnostics.test.js`、D 文档）；不改后端/共享契约/`api.json`/`style.css`/B/C 文件。
2. **P0**：产品 Agent 链路（`/api/agent/chat` 与 `/chat/stream` 的 `final`）已由 A 透出结构化诊断字段；D 直接消费顶层字段，不再把 `answer_status/claims/citation_check/json_status/request_count/qa_trace_id` 当“未返回”。Agent 链路 `claims=[]`、`claims_available=false`、`valid_claim_ids=[]`、`evidence_level=null`、`context_roles=null`、`context_role_summary=null`、`qa_trace_id=null`、`supplementary_recall.outcome="skipped"` 属如实语义：UI 应显示“Agent 链路不产出结构化 claims / 上下文角色 / 补召回（仅 /ask 提供）”，不要显示成 0 条或伪造推导。
3. **P1**：优先展示后端 `refusal_reason`（8 枚举 + `none`），仅在字段缺失（旧响应）时保留现有前端推导并标 `derived:true`。
4. **P2**：证据强度读 `evidence_level`（`strong/weak/none`，claim 级 `claims[].evidence_level`）；上下文角色读 `context_roles` + `context_role_summary`（`focus/direct/relation/parent/neighbor`）；`evidence_grades` 名称废弃；`evidence[].grade` 本波不做。
5. **P3**：有效 claims 读 `valid_claim_ids`（强/弱支持且来源非空），不要再用 `support==supported` 自行推断；`citation_check.dropped` 展示 `{source_id,reason,from}`；旧 `dropped_source_ids` 兼容保留。
6. **P4**：`unresolved` 按 `[{kind,value,reason}]` 展示（`kind∈table/figure/formula/subquestion/other`，`reason∈ref_not_in_context/model_unresolved`）；无则显示“无未解决项”，字段缺失才显示“未返回”。
7. **P5**：字段名统一 **`supplementary_recall`**（不是 `supplemental_recall`），按冻结子结构展示 `attempted/trigger/before/after/outcome/reason`；文案改为“作答前补召回（补充召回）”；Agent 链路 `skipped/not_supported_in_agent_chain` 如实展示。
8. **P6**：延期，本波不接入。
9. **测试**：更新 `ask-w47-diagnostics.test.js` 覆盖新字段与缺失语义；跑前端全量 + build；交付单写明 SHA、真实测试输出、调用量（DeepSeek 0）、限制、回滚；等 A 通知按 C→B→A→D 集成（D 最后合入）。
