# W4.6 契约草案（§19 提案，A，2026-12-26，待负责人确认后冻结）

- 目标：把 docwise 问答检索核心升级为**证据整理、上下文打包、结构关系贯通、查询理解、结构化答案与引用校验**的候选版本；通用文档第一、论文结构适度强化；禁止 300 题过拟合与单题补丁。
- 基线：`16ad023`；W4.6-0..3 DeepSeek 调用 **0**；固定模型 `bge-m3` / `bge-reranker-v2-m3` / `glm-4v-flash` / `deepseek-flash`。
- 本草案为 A 独占契约草案；批准后以 `weknora-agent-v2` §19 冻结（旧字段语义不变，只做加法/可选字段）。

## 19.1 查询理解 `QueryAnalysis`（纯函数，A 所有 `query_analysis.py`）

```python
analyze_query(question: str, *, focus_block_ids: list[str] | None = None) -> dict
# 返回（全部确定性规则，无模型调用）：
{
  "normalized": str,               # 空白折叠/全半角归一
  "language": "zh"|"en"|"mixed",
  "intent": "fact"|"numeric"|"table"|"figure"|"formula"|"definition"|"compare"|"summary"|"other",
  "table_refs": [str],             # 归一化表号，复用 citation_check.requested_table_ids
  "figure_refs": [str],            # 图号（图1 / Fig. 2 / Figure 3）
  "formula_refs": [str],           # 公式号/符号片段（Eq. (17) / 公式(3)）
  "numbers": [str],                # 数字/量级/单位 token（供支持校验与关系补充）
  "units": [str],
  "terms": [str],                  # 归一化检索词（ASCII 词 + CJK 3-gram，去停用词）
  "focus_block_ids": [str],
  "is_continuation": bool          # 指代/续问线索（上述/如下/上式/该图/该表/它/this/above）
}
```
- 用途：ContextPacker 关系补充（表题/表头/图注/公式/邻居）、确定性引用支持校验、可选给 B 作检索 hints（B 只读消费，不修改本模块）。
- 冻结：键名与枚举值；新增键只能可选追加。

## 19.2 上下文打包 `ContextPacker`（A 所有 `context_packer.py`）

```python
class ContextPacker:
    def pack(
        self,
        *,
        question: str,
        hits: Sequence[RetrievalHit],       # 来自 RetrievalResult.items（按 rerank/RRF 顺序）
        query_analysis: dict,
        relation_resolver: RelationResolver | None,  # 结构关系只读查询（见 19.4）
        focus_block_ids: Sequence[str] = (),
        budget_chars: int = 12000,          # 配置 docwise_qa_context_max_chars
        max_item_chars: int = 4000,
        max_relations: int = 6,
        max_parents: int = 4,
    ) -> ContextPack
```

**`ContextBlock`**：`{source_id: str, text: str, role: "focus"|"direct"|"relation"|"parent"|"neighbor", relation: str|None, priority: int, chars: int, original_chars: int, truncated: bool, reasons: [str], chunk_key: str|None, page: int|None, chunk_type: str|None}`。
**`ContextPack`**：`{blocks: [ContextBlock], excluded: [{source_id, reason, detail?}], stats: {budget_chars, used_chars, n_direct, n_focus, n_relation, n_parent, n_neighbor, n_dedup, n_truncated, n_excluded}, source_ids: [str]}`。

**确定性规则（冻结）**：
1. **优先级顺序**：`focus`（提问锚点，若存在）→ `direct`（检索命中，按输入顺序，保留原 `source_id`）→ `relation`（显式结构关系补充）→ `parent`（切窗子块的父段落）→ `neighbor`（必要邻居）。
2. **直接证据优先**：每个 direct 命中必须优先入包；direct 文本 = 命中自身 `text`（若带 `parent_text` 仅作为 `parent` 角色候选，不替换 direct）。
3. **父块不重复淹没子块**：仅当命中为切窗子块（`chunk_level="child"` 且 `parent_text` 非空）时考虑父块；同一 `parent_chunk_key` 只入 1 次；若规范化后父文本包含子文本，只补父文本中**子文本之外**的前/后缀片段（`role="parent"`, `reasons=["parent_delta"]`），不重复贴全文；父块字符上限 `max_item_chars` 且总数 ≤ `max_parents`；超限/无增量则 `excluded` 记 `parent_covered_by_child` / `parent_limit`。
4. **显式关系补充（`relation`）**：只在数据里有明确关系时补充，每条记录 `relation` 类型：
   - `table_caption`：direct 为表/表行（`table_key`）时，补同 `table_key` 的题注块（`caption` 节点 `caption_of_node_id`/`table_key`）；
   - `table_header`：direct 为表行/续表时补 `header_context`（去重后，不重复已含表头）；
   - `figure_caption`：query 含图号/`figure` 意图且 direct 页存在图注节点（`caption_of_node_id` 指向图节点）时补图注；
   - `formula`：direct 含公式保护区（`protected_kinds` 含 `formula`）或 query 含 `formula` 意图时，补同页/同章节公式节点；
   - `neighbor`：仅当 `query_analysis.is_continuation` 为真或 direct 文本含指代线索时，补同页/同章节相邻节点（前后各至多 1）；
   - 总数 ≤ `max_relations`；找不到关系不编造（不产生块）；关系块同样受 `max_item_chars`/统一预算约束；`excluded` 记 `relation_limit`。
5. **去重**：按 `source_id` 与规范化文本（空白折叠）去重；保留最高优先级角色；被去重项进 `excluded`（`duplicate_source` / `duplicate_text`）。
6. **统一预算**：总字符 ≤ `budget_chars`（只计块文本，不计标签/系统提示/memory_hint）；按优先级贪心入包；单项超 `max_item_chars` 或剩余预算不足时按句末（`。！？.!?；;`）截断，保留头部，记 `truncated=true`、`original_chars/kept_chars`、`reasons=["budget_truncate"]`；仍放不下则 `excluded` 记 `budget_exhausted`；`used_chars` 精确记录。**不得超预算**。
7. **确定性**：相同输入 → 相同输出（稳定排序、无随机、无模型调用、无时间依赖）。
8. **source_id 约束**：`source_ids` 只包含本任务真实存在的块（`direct` 的 `source_id_of(hit)` 与补充块的 `legacy_block_id/block_id`）；未知来源进 `excluded`（`unknown_source`）并记 trace。
9. `memory_hint` 仍走系统提示注入（不进 ContextPack 块）；trace 记录其字符数/哈希。

**`excluded.reason` 枚举（冻结）**：`duplicate_source`、`duplicate_text`、`parent_covered_by_child`、`parent_limit`、`relation_not_found`、`relation_limit`、`budget_exhausted`、`budget_truncate`（同时 `truncated=true`）、`source_not_in_task`、`unknown_source`。

## 19.3 结构化答案与确定性引用支持校验

### 19.3.1 模型输出 JSON（`answer_question`，JSON mode 强制）

```json
{
  "answer": "字符串（必填；证据不足时写诚实说明）",
  "source_block_ids": ["块 id（必填 list）"],
  "claims": [{"text": "可独立核验的断言", "source_block_ids": ["支撑该断言的块 id"]}],
  "insufficient_evidence": false
}
```
- `claims` 可选（缺省 `[]`；兼容旧模型/旧测试）；`insufficient_evidence` 可选（缺省 `false`）。
- **JSON mode**：`provider.chat(..., json_mode=True)`（`response_format={"type":"json_object"}`）；解析用 `_parse_answer_json`（必填 `answer` 非空 str、`source_block_ids` list；`claims` 若存在须为 list[{text:str, source_block_ids:list}]）。
- **修复最多一次**：解析/结构校验失败 → 追加一条修复提示重试 **恰好 1 次**（同一 JSON mode）；两次均失败 → 不再重试；返回结构化错误（`answer_status="error"`, `json_status="failed"`, `request_count=2`, `source_block_ids=[]`, `answer` 为诚实中文提示，不编造答案，HTTP 200 非 500）；provider 网络/超时错误仍按既有 503 语义（`ProviderError`）。
- **请求计数**：`request_count` 记录本次问答实际模型请求次数（0=无命中不调模型；1=一次成功；2=一次修复；不含 embedding/rerank）。

### 19.3.2 `answer_status` 枚举（冻结，确定性推导）

`answered` | `partial` | `insufficient_evidence` | `no_hit` | `error`
- `no_hit`：ContextPack 无 direct 证据（现有 `_HONEST_NO_HIT` 文案，`called_model=false`, `request_count=0`）。
- `error`：JSON 两次失败/结构化错误（见上）；provider 失败走既有 503。
- `insufficient_evidence`：模型 `insufficient_evidence=true`，或 `claims` 为空且无有效 `source_block_ids`（诚实拒答保留）。
- `partial`：存在至少一条 claim 为 `unsupported`/`weak`，或部分 source_id 被丢弃（不存在于 ContextPack）但仍有有效内容。
- `answered`：所有 claims 均为 `supported`（无 claims 时以 `answer` 整体视为单条 claim 检查）且 `source_block_ids` 均有效。

### 19.3.3 引用：从"存在校验"升级到"支持校验"（确定性部分，A 所有 `answer_validation.py`）

1. **存在校验**：claim/source 的 `source_block_ids` 必须 ∈ `ContextPack.source_ids`（本任务真实块）；未知 id 丢弃并记 `dropped_source_ids`；旧 `_keep_known_sources` 行为保留。
2. **支持校验（确定性、无模型调用）**：对每条 claim 与其引用块的原文（ContextPack 中该 source_id 的 text）计算：
   - 数字/量级/单位一致性：提取 claim 中的数字 token（整数/小数/科学计数/`10^n`/`×10^`/百分比/常见单位 `dB/kpc/M⊙/...`，规范化逗号/空格/全半角），**claim 中每个数字都必须能在其引用块原文中找到**（规范化后子串或等价数值），否则 `missing_numbers` → `weak`/`unsupported`（`reason="number_not_in_source"`）；
   - 词项/实体重合：claim 与引用块原文的规范化词项/引号字符串/符号（ASCII 词、CJK 3-gram、引号内容、公式符号）重合；至少 1 个有效重合（或引号原样匹配）才可能 `supported`；
   - 表号一致：若 claim/问题涉及表号，沿用 `citation_check.verify_table_citations` 三态（`table_match/table_unverified/table_mismatch`，不改旧语义）；
   - 判定：`supported`（来源存在 + 无缺失数字 + 有词项/引号重合 + 表号一致（如涉及））；`weak`（有重合但缺数字/缺关键实体或仅弱词项重合）；`unsupported`（无有效来源 / 无重合 / 缺失数字或表号冲突）。
3. **输出**：`claims: [{claim_id, text, source_block_ids, support, reason, matched_numbers, missing_numbers, matched_terms}]`；`citation_check: {status: "supported"|"partial"|"unsupported"|"no_claim", claims: [...], table_verification: dict|None, dropped_source_ids: [str]}`。
   - `status` 聚合：全部 `supported` → `supported`；存在 `weak` → `partial`；存在 `unsupported` 或表号 `table_mismatch` → `unsupported`（表号冲突仍按旧 `citation_check` 替换答案/清 source_ids 语义）。
   - 旧响应字段 `verification`（表号三态）形状不变；新 `citation_check` 只追加。
4. **不得伪造**：`source_block_ids` 顶层仍为过滤后的已知来源（顺序稳定：claims 出现顺序去重）；`answer` 文本不改写（除旧表号 mismatch 语义外）；`answer_status` 与 `claims[].support` 一致。

## 19.4 结构关系只读接口（C 提供数据，A 的 `RelationResolver` 消费）

`RelationResolver` 为 A 在 `context_packer.py` 内的只读适配器，输入 `RetrievalHit`/`task` 上下文，返回可补充的候选块 `{source_id, text, relation, page, chunk_key?}`：
- 数据来源（已有/需 C 保障）：`ParseArtifact.structure.nodes`（`block_id`、`caption_of_node_id`、`table_key`、`node_type`、`level`、`heading_path`、`page`、`column`）与 `markdown_doc`；`EvidenceItem`（`block_id/evidence_key/table_key/table_number/heading_path/source_locator`）；`ParsedTable`（`table_key/table_number/caption/caption_evidence_key/header_rows`）；`retrieval_chunks`（`chunk_type/chunk_level/parent_chunk_key/table_key/header_context/protected_kinds/source_locator`）。
- C 的职责（W4.6-C1）：确保上述字段在真实 v2 重建中可被只读查询（图注→figure/table 节点、表题→表节点、公式节点、同页/同章节邻居可由 `nodes` 顺序与 `heading_path`/`page` 推出）；不改 schema；不引入新模型调用。
- B 的职责（W4.6-B1）：检索命中保留 `parent_text/parent_chunk_key/table_key/header_context/protected_kinds/evidence_key/source_locator`；可按 A 的 `QueryAnalysis`（只读）做可选检索 hints 实验；不改 `ask.py`/`llm.py`。

## 19.5 QA Trace（逐题诊断，A 所有 `qa_trace.py`）

每次 `/ask` 内部构造 trace（JSON 可序列化；**不含 API Key/请求头**；模型原始输出保留）：

```json
{
  "trace_id": "uuid", "timestamp": "ISO", "task_id": 1, "question": "...",
  "mode": "full_context|hybrid|decoupled|fts",
  "query_analysis": { ...19.1... },
  "retrieval": {
    "requested": "auto", "used": "...", "degraded": false, "fallback_reason": null,
    "generation": "g2", "chunker_version": "weknora-chunker-2.0.0",
    "stages": [ ... ],
    "candidates": [{"rank": 1, "source_id": "...", "chunk_key": "...", "page": 3,
      "chunk_type": "paragraph", "chunk_level": "paragraph", "scores": {}, "ranks": {},
      "flags": [], "evidence_key": "...", "table_key": null}],
    "error": null
  },
  "context_pack": {
    "stats": { "budget_chars": 12000, "used_chars": 0, "n_direct": 0, "n_focus": 0,
      "n_relation": 0, "n_parent": 0, "n_neighbor": 0, "n_dedup": 0, "n_truncated": 0, "n_excluded": 0 },
    "blocks": [{"source_id": "...", "role": "direct", "chars": 0, "truncated": false, "relation": null, "reasons": []}],
    "excluded": [{"source_id": "...", "reason": "budget_exhausted"}],
    "context_sha256": "sha256(labeled context)", "context_text": "最终送入模型的上下文原文（可选，默认开启于 trace 文件）"
  },
  "source_ids": ["..."],
  "model": {"answer_model": "deepseek-flash", "json_mode": true, "repair_attempts": 0,
    "request_count": 1, "json_status": "ok", "raw_output": "模型原始输出（首次/修复后）",
    "provider_error": null},
  "answer": {"text": "...", "status": "answered", "claims": [ ...19.3.3... ]},
  "citation_check": { ...19.3.3... },
  "latency_ms": 123, "error_code": null
}
```
- **持久化/开关**：`config.docwise_qa_trace_enabled: bool = False`（默认关；开启时写 `data/logs/qa_trace/YYYY-MM-DD.jsonl` 一行一题，并返回 `qa_trace_id`）；`AskRequest.debug: bool = False`（为 true 时响应内联 `qa_trace`，仅本任务所有者可见；trace 中不返回任何 Key/请求头）。测试可开开关写临时目录；生产默认关不增加 I/O。
- **逐题诊断脚本**（A，后续实现）：`backend/scripts/qa_diag.py`（只读评测副本 + 给定题集，输出逐题 trace 摘要与错误分类；**任何真实 DeepSeek 运行须负责人另行批准**）。

## 19.6 `/ask` API 追加字段（A 冻结；D 后续只读消费）

请求（`AskRequest`，追加可选字段，向后兼容）：
- `debug: bool = false`（仅 true 时响应带 `qa_trace`）。

响应（旧字段 `answer`、`source_block_ids`、`mode`、`retrieval`、`verification`、`evidence[]`、`chunks[]` **形状与语义不变**；新增字段均可选，旧客户端忽略）：
- `answer_status: "answered"|"partial"|"insufficient_evidence"|"no_hit"|"error"`
- `claims: [{claim_id: str, text: str, source_block_ids: [str], support: "supported"|"weak"|"unsupported", reason: str}]`
- `citation_check: {status: "supported"|"partial"|"unsupported"|"no_claim", claims: [...], table_verification: object|null, dropped_source_ids: [str]}`
- `json_status: "ok"|"repaired"|"failed"`
- `request_count: int`
- `qa_trace_id: str|null`
- `qa_trace: object|null`（仅 `debug=true` 且 trace 开启/构造时）

- 不新增/不删除路由端点（契约闸仍 **103 = 103 = 103**；若实现中确需新端点须先由 A 改 `api.json`/`docs/contracts/api.md`）。
- D 前端消费字段（W4.6-D1，A 冻结）：`answer_status`、`claims[].support/reason`、`citation_check.status/table_verification`、`json_status`；`qa_trace` 不在产品界面展示（仅诊断用）；不改变现有问答渲染契约。

## 19.7 配置追加（A 独占 `config.py`，默认值冻结）

| 配置 | 默认 | 说明 |
|---|---|---|
| `docwise_qa_context_max_chars` | `12000` | ContextPacker 统一字符预算（不含标签/系统提示/memory_hint） |
| `docwise_qa_context_item_max_chars` | `4000` | 单项（direct/parent/relation）字符上限 |
| `docwise_qa_context_max_relations` | `6` | 关系补充块总数上限 |
| `docwise_qa_trace_enabled` | `False` | QA trace 落盘（JSONL）开关；默认关 |
| `docwise_qa_json_mode` | `True` | 问答调用启用 JSON mode（`response_format=json_object`） |
| （常量，不配置化） | `1` | JSON 修复最多重试 1 次（两次均失败即 `json_status="failed"`） |
