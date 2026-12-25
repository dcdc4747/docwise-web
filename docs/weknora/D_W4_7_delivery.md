# D-W4.7 交付单：诊断展示（拒答原因 / 证据等级 / 有效 claims / unresolved / 补召回前后差异）

- 任务：W4.7 开工令 · D 诊断展示（平台配套）
- 分支：`refactor/weknora-platform`
- 基线核对：`refactor/weknora-agent-integration` @ `01b55044e923cc97734f6a6c362d51501291d5b1`（W4.6 最终验收交付单 HEAD；候选代码 `be72a7e585801ab19bf4c8972d85c56921a7eb3c`）；platform 由 `f5d0736` 快进到 `01b5504`（`git merge --ff-only`，无冲突）
- 子 Agent：**1 个只读 Explore**（盘点 W4.7 诊断字段缺口，未改代码）；全局 ≤1 合规
- 外部调用：**DeepSeek 0、glm-4v-flash 0、bge-m3 0、rerank 0**；未跑任何真实问答
- 状态：**DONE（待 A 冻结新字段后最终集成）**；本波只用现有字段做可推导展示，缺失项如实显示"未返回"

## 1. 结论先行

1. **关键发现（P0）**：产品问答主链路是 `useAsk → sendAgentStream → /api/agent/chat/stream`（`frontend/src/stores/useAsk.js:125-136`、`AgentChat.vue:355` 挂载诊断区），而 W4.6 §19.6 结构化字段目前只在 `/api/tasks/{task_id}/ask` 返回（`backend/app/routers/ask.py:586-593`）；`routers/agent.py:184-203` 与 `runtime.py:619-639` 未透出 `answer_status/claims/citation_check/json_status/request_count/qa_trace_id`。因此产品 UI 的诊断区在 Agent 链路下这些项显示"未返回"。已作为 **P0** 写入 `D_W4_7_proposal.md`，请 A 裁决（Agent 链路透出 / 产品切 `/ask` / 明确仅 `/ask` 场景）。
2. 本波前端已用现有字段补齐三项可推导诊断：**拒答原因（推导，非权威枚举）**、**证据状态分布（现有 `evidence_status`）**、**有效 claims（`support=supported` 及来源）**；**unresolved** 与 **补召回前后差异** 当前无任何响应字段（也无拒答后补召回机制），如实显示"未返回"，不伪造。
3. 新字段提案已写 `docs/weknora/D_W4_7_proposal.md`（P0–P6，含字段名/类型/默认值/用途/兼容性），**未改后端 / 共享契约 / `ask.py` / `llm.py` / `style.css`**，等 A 冻结后再接入。

## 2. 改动文件与提交

| 提交 | 内容 |
|---|---|
| `79ab87a` | feat：`frontend/src/askDiagnostics.js`（+188 行）、`frontend/src/components/AskDiagnostics.vue`（+71 行） |
| `f4b0670` | test：`frontend/tests/ask-w47-diagnostics.test.js`（新增 11 用例） |
| （本提交） | docs：`docs/weknora/D_W4_7_proposal.md`、`docs/weknora/D_W4_7_delivery.md` |

**实现要点**
- `askDiagnostics.js`：新增 `REFUSAL_REASON_LABELS` 与 `deriveRefusalReason()`（按 `answer_status` + `claims` + `json_status` + `request_count` + `retrieval.degraded/error` 推导 `no_hit/structured_error/no_valid_claim/claims_unsupported/model_insufficient/partial/not_refusal/unknown`，标 `derived: true`）；`normalizeDiagnostics` 新增 `w47` 视图（`refusal` / `evidenceGrades` / `validClaims` / `unresolved` / `supplementalRecall` / `note`），不改旧字段形状，`qa_trace` 全文仍不进入 UI/raw。
- `AskDiagnostics.vue`：新增「W4.7 拒答原因 / 证据等级 / 有效 claims / unresolved / 补召回」折叠区块（`data-role="diag-w47"`），默认随诊断区折叠，沿用既有 `.dw` 变量与 scoped 样式，未改 `style.css`。
- 既有字段/组件/测试行为保持不变。

## 3. 字段来源清单（W4.7 五项）

| 诊断项 | 现有字段来源（后端/前端） | 缺口与 proposal |
|---|---|---|
| 拒答原因 | `answer_status`（`ask.py:586-593`、`answer_validation.py:238-255`）；`claims[].support/reason`；`citation_check.status`；`json_status`；`request_count`；`retrieval.degraded/error`；模型 `insufficient_evidence` 布尔仅在内部（`llm.py:439`） | 缺权威细分原因 → **P1 `refusal_reason`**（`none/no_hit/model_insufficient/no_valid_claim/claims_unsupported/recall_exhausted/structured_error/table_mismatch`）；当前 UI 展示推导值并标注"非权威枚举" |
| 证据等级 | `evidence[].evidence_status` / `chunks[].evidence_status`（`verified_text/verified_cross_modal/visual_only/ocr_unverified/conflict/unverified`，`api_adapter.py:216-260`、`contracts.py:61-67`）；`claims[].support`；`chunk_type`；上下文角色 `focus/direct/relation/parent/neighbor` 仅在 `qa_trace.context_pack.blocks`（`qa_trace.py:76-123`、`context_packer.py:712-763`） | 缺响应级证据分级/角色 → **P2 `evidence_grades`**（+ 可选 `evidence[].grade` / `evidence_grade_summary`）；当前 UI 展示 `evidence_status` 分布并明确说明"不是上下文角色分级" |
| 有效 claims | `claims[]`（`support/source_block_ids/reason`）；`citation_check.status/claims/dropped_source_ids`；顶层 `source_block_ids`（`ask.py:551-554,1002-1006`） | 缺显式有效列表与丢弃原因 → **P3 `valid_claim_ids` + `citation_check.dropped[{source_id,reason,from}]`**；当前 UI 以 `support=supported` 为有效，汇总条数/有效来源并标出不在候选列表的来源 |
| unresolved | 仅 `qa_trace.query_analysis`（`table_refs/figure_refs/formula_refs/terms/is_continuation`）与 `context_pack.excluded`（`context_packer.py:18-29`），均仅 debug/trace | 响应无 `unresolved`，无"查询要素是否被证据覆盖"判定 → **P4 `unresolved[{kind,value,reason}]`**；当前 UI 显示"未返回" |
| 补召回前后差异 | 无（无拒答后补召回机制；检索内部 `_reference_supplement_ids` 仅并入 `fts` 阶段 `n_out`，`retrieval_backend.py:549-560,1524-1538`，非拒答触发） | 完全缺失 → **P5 `supplemental_recall{attempted,trigger,before,after,outcome,reason}`**；当前 UI 显示"未返回" |

其他：`no_hit` 路径 `_no_hit_structured()`（`ask.py:476-489`）即使 `debug=true` 也不返回 `qa_trace`；`qa_trace.retrieval.candidates` 仅最终 top-k（`ask.py:445-473`），无 rerank 前候选池 → 列为 **P6（可选低优先）**。

## 4. 验证结果（真实运行）

| 检查 | 命令 | 结果 |
|---|---|---|
| 新增诊断测试 | `npx vitest run tests/ask-w47-diagnostics.test.js tests/ask-diagnostics.test.js tests/ask-w46-fields.test.js` | **36 passed**（新增 11 + 既有 13 + W4.6 12） |
| 前端全量 | `npm test` | **70 files / 876 passed**（W4.6 基线 69/865 + 新增 11） |
| 前端构建 | `npm run build` | **成功**（10.16s；仅既有 >500kB 体积提示） |
| 泄漏扫描 | `python scripts/scan_secrets.py --repo ..` | 扫描 844 文件，**0 命中** |
| 契约闸 | `python scripts/check_contract.py` | **通过：103 = 103 = 103** |
| 后端 | 未改动 | 预期仍 1626 passed（本轮未改后端，未重跑） |

**受保护文件与主库未变**
- `frontend/src/style.css`：`89d2fba7dfbfe10a…`（未变）
- `backend/tests/test_agent_core.py`：`a8387dd598e2c129…`（未变）
- 主库 `docwise.db`：`26faf405e192f157…`（未变）

## 5. 限制

- 拒答原因是前端**按现有字段推导**，不是后端权威枚举；`insufficient_evidence` 细分（模型拒答 vs 补召回后仍不足 vs 表号冲突等）无法从现有响应区分。
- 证据等级只展示现有 `evidence_status`（文字/视觉/OCR/核验状态），不是 W4.7 上下文角色/证据分级；角色信息仅在 debug `qa_trace.context_pack`。
- `unresolved`、补召回前后差异完全依赖 A/B 新增字段与补召回实现，当前只能显示"未返回"。
- 产品 UI 走 Agent 链路，§19.6 结构化字段当前未透出（P0）；若 A 不在 Agent 链路透出，诊断区在真实产品中大部分字段为"未返回"（仅 `/ask` 响应或单测 fixture 可见）。
- 未做真实浏览器截图/端到端（无后端新字段，且本轮未调模型/未跑问答）；未跑后端测试（后端零改动）。

## 6. 回退

- 不合并 `79ab87a` / `f4b0670` / 本 docs 提交即可；仅新增前端诊断视图与测试，不改旧字段、不改后端、不改数据库/开关/契约。
- 如需局部回退：`git revert 79ab87a` 后 `AskDiagnostics.vue` 与既有测试恢复 W4.6 行为（`w47` 区块消失）。

## 7. 状态与待办

- 未合并 main、未迁主库、未切默认开关、未改 `style.css`/`test_agent_core.py`/`ask.py`/`llm.py`/共享契约/`api.json`/`main.py`/`config.py`/B/C 文件/`engine/**`/翻译 OCR；未泄漏 Key；DeepSeek 0。
- 等 A 对 `D_W4_7_proposal.md`（P0–P6）裁决并冻结字段后，D 接入新字段展示与测试，再按 A 通知最终集成。
