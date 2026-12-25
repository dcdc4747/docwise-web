# W4.6 裁决：D-W4.6 Proposal（P1–P7）对照 §19 契约（A，2026-12-26）

- 依据：`W4_6_contract_draft.md`（§19 已冻结口径）、`W4_6_ownership_amendment.md`（`ask.py`/`llm.py` 与共享文件仅 A）、D 交付单 `D_W4_6_delivery.md` 与 `D_W4_6_proposal.md`（分支 `refactor/weknora-platform` @ `fc49a17`，基线 `16ad023`）。
- 结论：D 现有诊断 UI（仅用现有字段、缺字段如实显示未返回）**接受，待 C→B→A→D 最终集成**（本批不单独合并 D）；P1–P7 裁决如下：**4 项已覆盖/以 §19 冻结为准，2 项拒绝/本波不加，1 项暂缓**。

| 提案 | 内容 | 裁决 | 理由 / 落点 |
|---|---|---|---|
| **P1** | `retrieval.trace_id` | **已覆盖（以 §19 为准，不采用 `retrieval.trace_id`）** | §19.6 已冻结顶层 `qa_trace_id: str\|null`（与 `qa_trace` debug 内联）；`retrieval` 旧 6 键 + v2 可选键形状保持不变，不在 `retrieval` 内重复加 trace 字段 |
| **P2** | `retrieval.candidates`（逐候选 fts/dense/rrf/rerank 分与名次） | **已覆盖于 `qa_trace`（常规响应不加）** | §19.5 `qa_trace.retrieval.candidates` 已包含 rank/source_id/chunk_key/page/chunk_type/chunk_level/scores/ranks/flags/evidence_key/table_key；仅 `debug=true` 内联或 `docwise_qa_trace_enabled=true` 落盘。**常规 `/ask` 响应不暴露内部原始分**（保持 `api_adapter` 既有"不含内部原始分"原则与响应体积）；D 前端在 debug trace 可用时展示，常规响应如实显示"未返回" |
| **P3** | 顶层 `context` / `retrieval.context`（模型实际上下文） | **已覆盖于 `qa_trace.context_pack`（常规响应不加）** | §19.5 `qa_trace.context_pack` 含 `blocks`（source_id/role/chars/truncated/relation/reasons）、`excluded`、`stats`、`context_text`、`context_sha256`；仅 debug/trace 文件。常规响应不重复返回全文（`chunks[]` 已有文本，避免双份与体积膨胀）；D 可在 debug trace 展示真实上下文（替代"重建预览"），常规响应保留重建预览并注明"重建≠实际上下文" |
| **P4** | `json_status` object `{status,repaired,error_code,error}`（枚举 ok/repaired/invalid/not_applicable/unknown） | **已覆盖，以 §19 冻结为准：字符串枚举 `ok\|repaired\|failed`** | §19.6 冻结 `json_status: "ok"\|"repaired"\|"failed"`（可选；无模型调用时缺省/null）；不接受 object 形状。错误码/原因在 `qa_trace.error_code` 与 `qa_trace.model`（`provider_error`/`raw_output`）及 `answer_status="error"`；D 前端按字符串枚举展示，错误明细从 trace 读取 |
| **P5** | `stages[*].error_code` / `stages[*].error` | **暂缓（本波不加）** | `stages[]` 形状已冻结（旧 5 键 + 既有 dense/dual_compare 附加）；阶段错误明细放 `qa_trace.retrieval.stages/error` 与 `qa_trace.error_code`，不改常规 `stages[]` 形状；如后续确需暴露再单独 proposal |
| **P6** | 顶层 `query` 回显 | **拒绝（本波不加）** | 前端已有 `turn.question`，响应自包含非必需；诊断用 `qa_trace.question`（debug/trace）；保持 `/ask` 常规响应形状稳定 |
| **P7** | 顶层 `answer_status`（枚举 refused_no_evidence/verification_failed/error 等） | **已覆盖，以 §19 冻结枚举为准** | §19.6 冻结 `answer_status: "answered"\|"partial"\|"insufficient_evidence"\|"no_hit"\|"error"`（确定性推导，见 §19.3.2）；D 前端按此五态映射，不采用旧建议枚举 |

## 冻结给 D 的消费字段（与 §19.6 一致）

- `answer_status`（五态字符串）、`claims[{claim_id,text,source_block_ids,support,reason}]`（support: `supported|weak|unsupported`）、`citation_check{status,claims,table_verification,dropped_source_ids}`、`json_status`（`ok|repaired|failed`）、`request_count`（int）、`qa_trace_id`（string|null）；`qa_trace` 仅 `AskRequest.debug=true` 返回（产品界面不展示，仅诊断/导出）。
- D 后续（W4.6-D1，等 A 实现并集成后）：按上述冻结字段接入前端展示与测试（不展示 `qa_trace` 正文、不改后端、不改 `style.css`）；现有 `AskDiagnostics`（只用旧字段、缺失如实显示）保留并前向兼容。
- D 当前交付（`bd73569`/`f666e53`/`fc49a17`：前端 68 files/853 passed + build、泄漏 0、契约 103、受保护/主库未变、模型 0、子 Agent 1 只读）**验收通过，按 C→B→A→D 顺序在 A 完成主链路并合入 C/B 后统一集成**；本批不合并 D 分支。
- 提醒：D 交付单称基线 `16ad023`；A 已在其上提交 W4.6 首轮文档 `e7404e9`（仅 docs），D 最终集成前先 ff 到最新 HEAD。
