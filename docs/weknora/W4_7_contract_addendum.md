# W4.7 问答口径契约追加说明（A，2026-12-26；W4.7-2 按 D 裁决更新）

> 本文件是 W4.6 §19（`docs/weknora/W4_6_contract_draft.md`）的追加修订，不改 §19 已有枚举/字段语义；仅追加字段与仲裁规则。W4.7-2 已按 `W4_7_D_adjudication.md` 冻结 P0–P6 共享字段，并实现 Agent 链路结构化诊断投影。所有变更在 `feat/weknora-w47-a` 离线实现与验证，未改默认功能开关。

## 1. 结构化答案 JSON（`llm.py::_parse_answer_json`，向后兼容）

```json
{
  "answer": "回答（中文，≤600 字）",
  "source_block_ids": ["b1"],
  "claims": [{"text": "可核验断言（≤160 字）", "source_block_ids": ["b1"]}],
  "supporting_excerpt": "支撑答案的原文摘录（≤180 字）",
  "unresolved_parts": ["未能回答的部分"],
  "question_parts": [{"part": "子问题", "status": "answered|partial|unresolved", "source_block_ids": ["b1"]}],
  "insufficient_evidence": false
}
```

- 新字段均可缺省：缺省时 `supporting_excerpt=""`、`unresolved_parts=[]`、`question_parts=[]`；旧格式输出仍可解析。
- 类型宽松归一：`unresolved_parts` 接受字符串或 `{text|part}` 对象；`question_parts` 接受字符串（归一为 `status=unresolved`）或对象（`status` 非三态时归一为 `unresolved`）；`source_block_ids` 缺省为空数组。
- 长度上限（提示词约束，解析不截断）：answer ≤600 字；claims ≤8 条、每条 ≤160 字；supporting_excerpt ≤180 字；unresolved_parts ≤6 条；question_parts ≤8 条；JSON 约 2000 字；`max_tokens=2400`（`docwise_qa_answer_max_tokens` 默认值 2000→2400）；`temperature=0.2` 不变。
- 提示词新增作答顺序：逐项找证据（question_parts）→ 强证据直接答 → 弱证据有限归纳（标注推断）→ 部分回答优先（unresolved_parts）→ 只有所有核心要点都无任何证据才整体拒答 → 保留已答来源不清空 → 拒答前自检 → 英文原词保留（问题或给定文本中出现的英文术语、专名、缩写须原样保留并可附中文解释；问题明确要求保留英文原词时不得只给中文译名；W4.7-8 追加，通用规则）。
- 修复提示词同步压缩（answer ≤400 字、claims ≤4 条每条 ≤100 字、excerpt ≤120 字、可省略 parts 字段）。

## 2. 证据分级与 `answer_status` 仲裁（`answer_validation.py`）

### 2.1 单条 claim 证据分级（确定性）

`validate_claim_support` 返回 `support`（旧三态不变）+ `evidence_level`（`strong|weak|none`）+ `term_coverage`：

| 等级 | 判定条件 | `support` |
|---|---|---|
| strong | 引文逐字命中来源；或 claim 含数字且全部在来源中；或无数字/引文但词项覆盖 ≥0.75 且命中 ≥2 个词项 | supported |
| weak | 仅零散词项重合（覆盖 <0.75，**词项重合不算强**）、或数字缺失（`number_not_in_source`） | weak |
| none | 无有效来源、引文不实、或无任何词项重合 | unsupported |

### 2.2 仲裁规则（替换 §19.3.2 的 `insufficient_evidence` 一票否决）

1. `json_status=failed` 或 `answer` 为空 → `error`（`refusal_reason=structured_error`）。
2. 模型 `insufficient_evidence=true`：
   - 存在强/弱有效 claims → `partial`（强支持时 `inference_only=false`；仅弱支持时 `inference_only=true`），不再整体拒答；
   - 无任何有效 claims → `insufficient_evidence`（`refusal_reason=model_insufficient`）。
3. 模型 `insufficient_evidence=false`：
   - 有强支持 claims：无弱/无支持且 citation 状态 supported 且顶层来源非空 → `answered`；否则 `partial`；
   - 仅弱支持 claims → `partial` 且 `inference_only=true`；
   - 无有效支持 claims → `insufficient_evidence`（有 claims 但全 unsupported → `refusal_reason=claims_unsupported`；否则 `no_valid_claim`）。
4. **保留已答来源**：顶层 `source_block_ids` 若模型给空，从有效 claims 的 `source_block_ids` 回填（不清空）。
5. `citation_check.status` 三态保持旧语义；`citation_check` 追加 `dropped: [{source_id, reason:"not_in_context", from:"top"|"claim:<claim_id>"}]`，旧 `dropped_source_ids` 保留。
6. `valid_claim_ids` = `evidence_level∈{strong,weak}` 且 `source_block_ids` 非空的 claim_id；`claims_available` 在 `/ask` 恒 `true`。
7. 新增顶层字段：`evidence_level`、`inference_only`、`refusal_reason`、`claims_available`、`valid_claim_ids`、`supporting_excerpt`、`unresolved_parts`、`question_parts`、`unresolved`、`context_roles`、`context_role_summary`、`supplementary_recall`；`claims[]` 追加 `evidence_level`、`term_coverage`。

### 2.3 `refusal_reason` 枚举（冻结）

`none`（answered/partial 非拒答）/`no_hit`/`model_insufficient`（模型标记不足且无有效 claims）/`no_valid_claim`（有 claims 但无有效支持）/`claims_unsupported`（claims 全 unsupported）/`recall_exhausted`（补召回 attempted 且 outcome∈{no_change,failed} 且仍 insufficient）/`structured_error`（JSON failed/空答案/error）/`table_mismatch`（表号校验冲突）。

## 3. 一次受限补召回（`ask.py` + `context_packer.py` 辅助）

- 触发（仅解耦 `/ask` 路径，确定性，**作答前**）：
  1. `missing_explicit_refs`：问题明确点名 `table_refs` / `figure_refs` / `formula_refs`，但当前 ContextPack 文本中找不到对应标记（`表/Table N`、`图/Figure N`、`式/Eq (N)`）；
  2. `duplicate_crowding`：检索候选重复文本多余条数 ≥2，或打包 `n_dedup` ≥2。
- 执行：每次请求**最多 1 次**补召回（`top_k=8`，`include_parent=True`，`max_parent_chars=4000`），查询为显式引用短语 + 查询词项（重复挤占时用原问题 + 词项）；合并时按 `source_id` / `chunk_key` / 规范化文本去重，只追加新命中并重新打包一次；不递归、不重复触发；补召回异常不影响主链路。
- `supplementary_recall` 冻结形状（`/ask` 顶层、`qa_trace`、Agent 链路同形）：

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

## 4. `unresolved` 与 `context_roles`（P4/P2）

- `unresolved`: `[{kind, value, reason}]`，`kind∈{table,figure,formula,subquestion,other}`，`reason∈{ref_not_in_context,model_unresolved}`；`value≤160` 字、最多 10 条；由 `_run_answer` 聚合显式引用缺失 + 模型 `unresolved_parts`。
- `context_roles`: `[{source_id, role, relation, chars, truncated, reasons}]`（来自 `ContextPack.blocks`，`role∈{focus,direct,relation,parent,neighbor}`）；`context_role_summary: {focus,direct,relation,parent,neighbor}`；`evidence_grades` 名称废弃；`evidence[].grade` 延期。

## 5. QA Trace 追加字段（`qa_trace.py`，兼容旧键）

- `model.raw_output`（已有）、`model.http_posts`（本次问答 DeepSeek POST 数 = `request_count`，含修复重试）、`model.tokens`（provider 暴露时填 prompt/completion/total + `available=true`；未暴露时 `null` + `available=false`）；
- `answer.evidence_level`、`answer.inference_only`、`answer.refusal_reason`、`answer.valid_claim_ids`、`answer.supporting_excerpt`、`answer.unresolved_parts`、`answer.question_parts`、`answer.unresolved`；
- `context_roles`、`supplementary_recall`（冻结形状）。
- `debug=true` 时随 `qa_trace` 内联返回；`/ask` 顶层响应追加 §2.2 字段（仅追加，不改旧字段）。

## 6. Agent 链路结构化诊断投影（P0，`routers/agent.py` + `agent/runtime.py`）

- 适用：`POST /api/agent/chat` 响应与 `POST /api/agent/chat/stream` 的 `final` 事件（产品主链路），不改旧字段与场景/工具行为。
- Agent 链路是 pydantic_ai 工具调用，不产出 claims/ContextPack；A 做**确定性如实投影**：
  - `answer_status`: answer 空→`error`；verified sources 非空→`answered`；否则→`insufficient_evidence`；
  - `refusal_reason`: error→`structured_error`；answered→`none`；无来源且有收集块→`model_insufficient`；无来源且无收集块→`no_hit`；
  - `claims=[]`、`claims_available=false`、`valid_claim_ids=[]`、`citation_check={status:"no_claim", claims:[], table_verification:null, dropped_source_ids:dropped_sources, dropped:[{source_id, reason:"not_in_context", from:"top"}]}`；
  - `json_status="ok"`（pydantic 结构化输出成功）、`request_count=usage.requests`、`qa_trace_id=null`；
  - `evidence_level=null`、`inference_only=false`、`supporting_excerpt=""`、`unresolved_parts=[]`、`question_parts=[]`、`context_roles=null`、`context_role_summary=null`；
  - `unresolved`: 显式引用未在收集块文本中命中（`ref_not_in_context`）；
  - `supplementary_recall={attempted:false, trigger:null, before/after 空, outcome:"skipped", reason:"not_supported_in_agent_chain"}`。
- 不伪造 claims/证据等级；D 在 Agent 链路应显示“不产出结构化 claims / 上下文角色 / 补召回（仅 /ask 提供）”。

## 7. 未变项

- `answer_status` 枚举仍为 `answered|partial|insufficient_evidence|no_hit|error`；`citation_check.status` 仍为 `supported|partial|unsupported|no_claim` 等旧枚举。
- 默认功能开关未改；唯一配置默认值变更是 `docwise_qa_answer_max_tokens` 2000→2400（W4.7 批准）。
- 不改 DB schema、不迁移主库、不动 `engine/**` 与翻译 OCR；`backend/tests/test_agent_core.py`、`frontend/src/style.css` 未动。
