# D-W4.7-2 交付单：按 A 冻结裁决接入 W4.7 诊断字段（前端）

- 任务：W4.7 下一波 · D 按 A 冻结裁决接入（P0–P6）
- 分支：`refactor/weknora-platform`
- 本地基线：`6300943`（D-W4.7 首轮交付单）；**未合并 A 分支 / 集成分支**，按令等 A 按 C→B→A→D 最后合入
- 只读核对：A 分支 `feat/weknora-w47-a` @ `5f03816`（代码 `3b3a707`），依据 `docs/weknora/W4_7_D_adjudication.md`、`W4_7_contract_addendum.md` 及 `answer_validation.py` / `routers/ask.py` / `routers/agent.py` / `agent/runtime.py` 实际实现（未改 A 分支任何文件）
- 子 Agent：**0**（本轮未启动子 Agent，≤1 合规）
- 外部调用：**DeepSeek 0、glm-4v-flash 0、bge-m3 0、rerank 0**；未跑任何真实问答
- 状态：**DONE（待 A 按 C→B→A→D 集成）**

## 1. 结论先行

1. 按冻结字段完成前端接入：`refusal_reason`（P1，权威优先）、`evidence_level` + `claims[].evidence_level` + `context_roles` / `context_role_summary`（P2）、`valid_claim_ids` + `citation_check.dropped`（P3）、`unresolved`（P4）、`supplementary_recall`（P5，统一命名，作答前补召回文案）；P6 按裁决延期不接入。
2. **P0 Agent 链路透出直接消费**：`useAgent.applyStage1Fields` 与 `stage1Status.normalizeAskResponse` 消费 `/api/agent/chat`、`/chat/stream` final 与 `/ask` 的冻结字段；`claims_available=false`、`evidence_level=null`、`context_roles=null`、`context_role_summary=null`、`supplementary_recall.outcome=skipped / reason=not_supported_in_agent_chain` 按如实语义展示为"Agent 链路不产出结构化 claims / 证据强度 / 上下文角色 / 不执行作答前补召回（仅 /ask 提供）"，**不显示 0 条、不伪造推导**。
3. 旧响应/缺字段语义保留：`refusal_reason` 缺失才回退前端推导并标 `derived:true`；`valid_claim_ids` 缺失不再按 `support==supported` 推断（显示"未返回 valid_claim_ids（旧响应不推断）"）；`unresolved` 空数组=“无未解决项”、缺失=“未返回”；`supplementary_recall` 缺失=“未返回”。
4. 未改后端/共享契约/`api.json`/`style.css`/B/C 文件/主库/开关。

## 2. 改动文件与提交

| 提交 | 内容 |
|---|---|
| `52f4f7b` | feat：`frontend/src/askDiagnostics.js`、`components/AskDiagnostics.vue`、`stage1Status.js`、`stores/useAgent.js`（4 文件，+681/−68） |
| `e00ba85` | test：`frontend/tests/ask-w47-diagnostics.test.js`（19 用例，+486/−173） |
| （本提交） | docs：`docs/weknora/D_W4_7_2_delivery.md` |

**实现要点**
- `askDiagnostics.js`
  - 新增 `BACKEND_REFUSAL_REASON_LABELS`（8 枚举 + `none`）/`refusalReasonLabel`；`refusal` 优先采用后端 `refusal_reason`（`derived:false`，detail 标明权威枚举），缺失才调用 `deriveRefusalReason`（`derived:true`）。
  - 新增 `EVIDENCE_LEVEL_LABELS`（strong/weak/none）、`CONTEXT_ROLE_LABELS/ORDER`、`UNRESOLVED_KIND/REASON_LABELS`、`SUPPLEMENTARY_OUTCOME/TRIGGER/REASON_LABELS`。
  - `normalizeClaims` 增加 `evidenceLevel`/`evidenceLevelLabel`/`termCoverage`；`normalizeCitationCheck` 增加 `dropped[{sourceId,reason,from}]`，保留 `droppedSourceIds`。
  - `normalizeDiagnostics` 新增 `w47`：`refusal`、`evidenceLevel`、`inferenceOnly`、`contextRoles`（含 `summary`/`summaryEntries`/`items`）、`evidenceStatus`（现有 `evidence_status` 分布，辅助展示）、`validClaims`（严格按 `valid_claim_ids` 选 claims，含 weak；Agent 不产出语义）、`unresolved`、`supplementaryRecall`（冻结子结构 `attempted/trigger/before/after/outcome/reason`）、`note`。
  - 旧 `w47.evidenceGrades` / `w47.supplementalRecall` 已移除；`raw` 追加 W4.7 冻结字段（不含 `qa_trace` 全文）。
- `AskDiagnostics.vue`
  - W4.7 区块改为「拒答原因 / 证据强度 / 上下文角色 / 有效 claims / unresolved / 作答前补召回」；`data-role="diag-w47"` 及子项 `diag-refusal-reason`/`diag-refusal-detail`/`diag-evidence-level`/`diag-evidence-level-note`/`diag-inference-only`/`diag-context-roles`/`diag-context-role-summary`/`diag-context-role-chips`/`diag-context-role`/`diag-evidence-status`/`diag-valid-claims`/`diag-valid-claim`/`diag-valid-claim-sources`/`diag-valid-claims-empty`/`diag-unresolved`/`diag-unresolved-list`/`diag-unresolved-item`/`diag-supplementary-recall`/`diag-supplementary-recall-detail`/`diag-w47-note`。
  - claims 区块：Agent `claims_available=false` 显示"Agent 链路不产出结构化 claims（claims_available=false，仅 /ask 提供）"（不显示 0 条）；`citation_check.dropped` 展示 `{source_id,reason,from}` 明细并保留旧 `dropped_source_ids` chips；claim 卡片追加 `evidence_level` 标签。
- `useAgent.js`：轮次默认值补齐 W4.7 字段；`applyStage1Fields` 用 `'key' in payload` 保留 Agent 投影的 `null/false` 语义（`evidence_level`/`context_roles`/`context_role_summary`/`supplementary_recall`）。
- `stage1Status.js`：`normalizeAskResponse` 同步消费 W4.7 字段（缺省 `undefined`/`null`，不伪造）。

## 3. 字段来源清单（W4.7 五项，按冻结裁决）

| 诊断项 | 消费字段（来源） | 展示语义 |
|---|---|---|
| 拒答原因 | `refusal_reason`（`/ask` 顶层、Agent 投影、`qa_trace.answer.refusal_reason`） | 8 枚举 + `none` 中文映射，`derived:false`；字段缺失（旧响应）回退推导并标 `derived:true` |
| 证据强度 | `evidence_level`（`strong/weak/none/null`）、`inference_only`、`claims[].evidence_level` | `/ask` 显示三态；Agent `null` 显示"Agent 链路不产出证据强度（仅 /ask 提供）"；`inference_only=true` 额外提示"仅弱支持" |
| 上下文角色 | `context_roles[{source_id,role,relation,chars,truncated,reasons}]`、`context_role_summary{focus,direct,relation,parent,neighbor}` | 显示摘要计数 + 逐块角色；Agent `null` 显示"Agent 链路不产出上下文角色（仅 /ask 提供）" |
| 有效 claims | `valid_claim_ids`、`claims[].claim_id`、`citation_check.dropped[{source_id,reason,from}]`、旧 `dropped_source_ids` | 按 `valid_claim_ids` 选有效 claims（强/弱且来源非空）；Agent `claims_available=false` 显示不产出；`dropped` 展示 reason/from 明细并兼容旧 ids |
| unresolved | `unresolved[{kind,value,reason}]` | 有值逐条展示（kind/reason 中文）；`[]`=“无未解决项”；字段缺失=“未返回” |
| 作答前补召回 | `supplementary_recall{attempted,trigger,before,after,outcome,reason}` | 展示 attempted/trigger/before/after/outcome/reason；Agent `skipped + not_supported_in_agent_chain` 显示"Agent 链路不执行作答前补召回（skipped：not_supported_in_agent_chain）"；`no_hit` skipped 显示"未执行（skipped：no_hit）" |

## 4. 验证结果（真实运行）

| 检查 | 命令 | 结果 |
|---|---|---|
| 诊断相关测试 | `npx vitest run tests/ask-w47-diagnostics.test.js tests/ask-diagnostics.test.js tests/ask-w46-fields.test.js` | **44 passed**（W4.7 19 + W4.6 12 + 既有 13） |
| 前端全量 | `npm test` | **70 files / 884 passed**（W4.7 首轮 70/876 + 新增 8 用例） |
| 前端构建 | `npm run build` | **成功**（8.52s；仅既有 >500kB 体积提示） |
| 泄漏扫描 | `python scripts/scan_secrets.py --repo ..` | 扫描 847 文件，**0 命中** |
| 契约闸 | `python scripts/check_contract.py` | **通过：103 = 103 = 103** |
| 后端 | 未改动（A 分支离线 1639 passed 为其交付单口径） | 本轮未改后端、未合并 A 分支，未重跑后端 |

**受保护文件与主库未变**
- `frontend/src/style.css`：`89d2fba7dfbfe10a…`（未变）
- `backend/tests/test_agent_core.py`：`a8387dd598e2c129…`（未变）
- 主库 `docwise.db`：`26faf405e192f157…`（未变）

## 5. 限制

- 未与 A 分支联调（按令不自行合并集成分支）：前端按 A 冻结字段表与实现代码（`build_agent_diagnostics`、`ask.py` structured、`runtime.py` final）构造 fixture 测试；真实端到端需等 A 合入后验证。
- `evidence[].grade` 按裁决本波不做；`evidence_grades` 名称已废弃，UI 不再使用；仅保留现有 `evidence_status` 分布作辅助信息。
- P6（`no_hit` 的 `qa_trace` 内联 / rerank 前候选池）按裁决延期，本波未接入。
- 未做真实浏览器截图（无后端联调环境）；无模型调用。

## 6. 回退

- 不合并 `52f4f7b` / `e00ba85` / 本 docs 提交即可；仅前端诊断字段消费与测试，不改旧字段、后端、数据库、开关、契约。
- 局部回退：`git revert 52f4f7b e00ba85` 恢复到 W4.7 首轮诊断展示（`6300943`），既有诊断测试仍通过。

## 7. 状态与待办

- 未合并 main、未迁主库、未切默认开关、未改 `style.css`/`test_agent_core.py`/后端/共享契约/`api.json`/`main.py`/`config.py`/B/C 文件/`engine/**`/翻译 OCR；未泄漏 Key；DeepSeek 0；子 Agent 0。
- 已推 origin + gitee 的 `refactor/weknora-platform`；等 A 按 C→B→A→D 最后合入，集成后如需联调再按 A 通知处理。
