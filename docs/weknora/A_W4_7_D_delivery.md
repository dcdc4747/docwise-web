# A-W4.7-2 裁决 D Proposal 与冻结字段交付单（A，2026-12-26）

- 任务：只读核 D 三提交与 proposal/delivery → 逐项裁决 P0–P6 → 冻结字段表 → P0 评估 ownership 并离线实现 + 测试 → 备 12 题 A/B 协议（本步不调用 DeepSeek）
- 分支：`feat/weknora-w47-a`（基线 `01b5504`，含 A-W4.7-1 `115806e`/`fac903e`）
- **A-W4.7-2 提交 SHA：`3b3a70739a268f950ee6207aef788cf6c8687d3a`**（已推 origin+gitee `feat/weknora-w47-a`；尚未合入 `refactor/weknora-agent-integration`，按 C→B→A→D）
- D 交付只读核对：`refactor/weknora-platform` @ `6300943`（`79ab87a` feat、`f4b0670` test、`6300943` docs），未合入
- 外部调用：**DeepSeek 0 POST / 0 tokens；bge-m3 0；bge-reranker 0；glm-4v-flash 0**（离线单测全 mock）
- 子 Agent：**0**
- 未合并 main、未迁主库、未切默认开关、未改受保护文件/B/C/D 独占/engine/翻译 OCR

## 1. 裁决结论（P0–P6，详见 `docs/weknora/W4_7_D_adjudication.md`）

| 项 | 裁决 | 要点 |
|---|---|---|
| P0 Agent 链路字段 | **采纳方案①：Agent 链路透出结构化诊断投影** | `/api/agent/chat` 与 `/chat/stream` final 追加 §19.6 + P1–P5 冻结字段；不切产品到 `/ask`、不限 `/ask`；Agent 是工具调用式 pydantic_ai，不产出 claims/ContextPack，故如实投影（claims=[]、claims_available=false、citation_check=no_claim+dropped、evidence_level=null、context_roles=null、qa_trace_id=null、supplementary_recall=skipped） |
| P1 `refusal_reason` | 采纳 | 8 枚举 + none，`/ask`、Agent、trace 均返回；`no_hit`/`error` 同步补键；`recall_exhausted` 在补召回无新增/失败且仍不足时给出 |
| P2 证据分级 | **采纳但改名拆分** | `evidence_level`（strong/weak/none，支持强度）保留；上下文角色改名 `context_roles` + `context_role_summary`（focus/direct/relation/parent/neighbor）；`evidence_grades` 废弃；`evidence[].grade` 延期 |
| P3 `valid_claim_ids` + `citation_check.dropped` | 采纳 | valid = `evidence_level∈{strong,weak}` 且来源非空；dropped = `[{source_id,reason:"not_in_context",from:"top"|"claim:<id>"}]`；旧 `dropped_source_ids` 保留 |
| P4 `unresolved` | 采纳 | `[{kind,value,reason}]`，kind∈table/figure/formula/subquestion/other，reason∈ref_not_in_context/model_unresolved；≤10 条、value≤160 |
| P5 补召回字段 | **采纳，改名 `supplementary_recall`** | 形状 `{attempted,trigger,before,after,outcome,reason}`；`/ask` 顶层、trace、Agent 同形；语义为**作答前**一次受限补召回（非拒答后） |
| P6 no_hit trace + rerank 前候选池 | **延期** | 不影响 W4.7 诊断验收；候选池涉及 B 侧契约，后续单独立项 |

## 2. Ownership 评估与实现（P0）

- 评估：`backend/app/routers/agent.py`、`backend/app/agent/runtime.py` 不在 B/C/D 任何分支的改动范围（已核对 `git log 01b5504..` 三个分支均无这两文件）；作为 A 总集成在 `W4_7_ownership_amendment.md` 追加 A 独占（仅纯追加诊断投影字段，不改场景/工具/旧字段），无冲突，离线实现 + 测试完成。
- 实现：
  - `answer_validation.py`：`refusal_reason`、`claims_available`、`valid_claim_ids`、`citation_check.dropped`；`insufficient_evidence=true` 且无模型 claims 时不再自动造 claim；新增 `build_agent_diagnostics` 投影。
  - `ask.py`：`supplementary_recall` 改为冻结形状；顶层响应追加 `refusal_reason/claims_available/valid_claim_ids/unresolved/context_roles/context_role_summary/supplementary_recall`；`recall_exhausted` 覆盖；`_no_hit_structured` 补齐冻结键。
  - `qa_trace.py`：追加 `answer.refusal_reason/valid_claim_ids/unresolved`、`context_roles`、冻结形 `supplementary_recall`。
  - `agent/runtime.py` + `routers/agent.py`：`run_scene` 返回与 `stream_scene` final 追加投影；`/api/agent/chat` 透传 `_AGENT_DIAG_KEYS`。
- 冻结字段表（字段名/类型/缺失语义/来源链路）见 `docs/weknora/W4_7_D_adjudication.md` §3 与 `docs/weknora/W4_7_contract_addendum.md` §2–§6。

## 3. 文件清单

| 文件 | 改动 |
|---|---|
| `backend/app/decouple/answer_validation.py` | 冻结字段推导 + `build_agent_diagnostics` |
| `backend/app/routers/ask.py` | 冻结字段顶层输出 + 补召回形状统一 + `unresolved`/`context_roles` 聚合 + `recall_exhausted` |
| `backend/app/decouple/qa_trace.py` | trace 追加冻结字段 |
| `backend/app/agent/runtime.py`、`backend/app/routers/agent.py` | P0 Agent 链路透出（纯追加） |
| `backend/tests/test_weknora_a_w4_7_qa.py` | 更新补召回断言 + 新增 `refusal_reason/dropped`、Agent 投影、Agent 路由透出 3 用例（共 13 用例） |
| `docs/weknora/W4_7_D_adjudication.md` | P0–P6 裁决 + 冻结字段表 + 给 D 的接入指令要点 |
| `docs/weknora/W4_7_contract_addendum.md` | 按裁决更新契约追加 |
| `docs/weknora/W4_7_ownership_amendment.md` | 追加 agent.py/runtime.py A 独占说明 |
| `docs/weknora/W4_7_AB_protocol.md` | 12 题 A/B 对照协议（本步不执行） |

## 4. 离线验证（真实输出）

- 相关测试：`pytest tests/test_weknora_a_w4_7_qa.py tests/test_weknora_a_w4_6_qa.py tests/test_decouple_adapters_agent_chat.py` → **38 passed**
- **后端全量：1639 passed**（W4.6 基线 1626 + W4.7-1 10 + W4.7-2 3；耗时 254.28s）
- `ruff check app tests`：**All checks passed**
- 契约闸：**通过，锚点 103 / 待实现 0 / 代码 103 = 声明 103**
- 泄漏扫描：**849 文件，发现 0 处**
- 受保护两文件与 main diff 为空；主库 `docwise.db` 前 16 位 `26faf405e192f157` 未变；默认开关未变
- 前端未改（D 的 70 files/876 待其按冻结字段更新后集成验收）

## 5. 12 题 A/B 对照协议（备好，不执行）

- 见 `docs/weknora/W4_7_AB_protocol.md`：题号 `017,064,094,100,104,108,119,144,262,273,278,281`；单变量（同集成树 A 改动 revert vs 含 A 改动，同 DB 副本/模型/参数/判定/顺序）；硬上限 **48 POST / 60,000 tokens**；停闸：预算、429、连续 2 题 JSON repair 失败、trace 缺失、配置不一致、HTTP 非 200；不自动扩预算/不重跑刷分；300 题锁定。
- 本步 **未调用 DeepSeek**；待 C→B→A 集成完成、离线全绿后由助手按邹州授权另行开工。

## 6. 给 D 的最终接入指令（原文要点，助手可转交）

1. 只改 D 授权前端文件（`askDiagnostics.js`、`AskDiagnostics.vue`、`ask-w47-diagnostics.test.js`、D 文档）；不改后端/共享契约/`api.json`/`style.css`/B/C 文件。
2. **P0**：Agent 链路（`/api/agent/chat`、`/chat/stream` final）已透出结构化字段，直接消费顶层字段；Agent 链路 `claims=[]`、`claims_available=false`、`valid_claim_ids=[]`、`evidence_level=null`、`context_roles=null`、`context_role_summary=null`、`qa_trace_id=null`、`supplementary_recall.outcome="skipped"` 属如实语义，UI 显示“Agent 链路不产出结构化 claims/上下文角色/补召回（仅 /ask 提供）”，不要显示成 0 条或伪造推导。
3. **P1**：优先展示 `refusal_reason`（8 枚举 + none）；字段缺失（旧响应）才保留前端推导并标 `derived:true`。
4. **P2**：强度读 `evidence_level`（及 `claims[].evidence_level`）；角色读 `context_roles` + `context_role_summary`；`evidence_grades` 名称废弃；`evidence[].grade` 本波不做。
5. **P3**：有效 claims 读 `valid_claim_ids`，不再用 `support==supported` 推断；`citation_check.dropped` 展示 `{source_id,reason,from}`；旧 `dropped_source_ids` 兼容。
6. **P4**：`unresolved` 按 `[{kind,value,reason}]` 展示；无则显示“无未解决项”，字段缺失才显示“未返回”。
7. **P5**：字段名统一 `supplementary_recall`（不是 `supplemental_recall`），展示 `attempted/trigger/before/after/outcome/reason`；文案改为“作答前补召回（补充召回）”；Agent 链路 skipped 如实展示。
8. **P6**：延期，本波不接入。
9. 更新测试覆盖新字段与缺失语义，跑前端全量 + build，交付单写 SHA/测试真实输出/调用量 0/限制/回滚；等 A 通知按 C→B→A→D 集成（D 最后合入）。

## 7. 限制与回滚

- Agent 链路是 pydantic_ai 工具调用，不产出 claims/上下文包，故 `claims_available=false`、`evidence_level=null`、`context_roles=null`、`qa_trace_id=null`、`supplementary_recall=skipped`；`json_status="ok"` 仅表示结构化输出成功，不是 `/ask` 的 JSON mode 修复语义；Agent 无补召回实现（P5 仅在 `/ask` 生效）。
- `evidence[].grade`、rerank 前候选池（P6）延期；跨语言引用校验未改（按令仅记录）。
- 未跑 12 题 A/B、未重跑 300 题（锁定不刷分）；未合入 C/B/D 交付（按 C→B→A→D 待集成）。
- 回退：`feat/weknora-w47-a` 提交 `3b3a707`（W4.7-2）与 `115806e`（W4.7-1）可分别 revert；未合入集成分支；无 schema/迁移/默认功能开关变更。
