# D-W4.6-1 交付单：前端消费 W4.6 冻结字段（§19.6）

- 组别 / 任务：D（平台配套）· **D-W4.6-1**
- 分支 / worktree：`refactor/weknora-platform` @ `D:/新建文件夹/docwise-web项目/.weknora_worktrees/platform`
- 基线：`refactor/weknora-agent-integration` @ `e7404e959b2a770606005ee0031f2ff0c07c4b18`（W4.6-0 契约冻结；e7404e9 仅 docs）
- 基线同步说明：platform 分支此前已有首轮 D-W4.6 提交（`bd73569`/`f666e53`/`fc49a17`，基于 `16ad023`），`git merge --ff-only origin/refactor/weknora-agent-integration` 无法快进；已用**普通 merge** 将 `e7404e9`（仅 5 个 W4.6 docs 文件）合入本分支（merge commit `451d40d`，无冲突、未 force-push、未并入集成分支）。
- 契约依据：`docs/weknora/W4_6_contract_draft.md` §19.6、`docs/weknora/W4_6_interfaces.md` §1.3、`docs/weknora/W4_6_ownership_amendment.md`；A 冻结字段
- 子 Agent：本任务 **0**（未启动；配额 ≤1 只读未用）
- 状态：**DONE**（仅前端 D 授权文件 + D 文档/截图；未改后端/共享契约/`style.css`/主库/开关）
- 模型调用：DeepSeek 0、glm-4v-flash 0、bge-m3 0（未发起任何问答/批量调用）

## 1. 提交记录

| 提交 | 内容 |
|---|---|
| `451d40d` | merge：将 e7404e9 W4.6-0 docs 合入 platform 分支（无冲突） |
| `bd4d704` | `feat(weknora): W4.6-1 前端消费冻结字段（answer_status/claims/citation_check/json_status/request_count/qa_trace_id）` |
| `aee4e96` | `test(weknora): W4.6-1 冻结字段前端测试（12 用例：映射/缺省未返回/qa_trace 不展示/AgentChat 集成）` |
| `（本提交）` | `docs(weknora): D-W4.6-1 交付单 + 截图证据` |

改动文件：

| 文件 | 说明 |
|---|---|
| `frontend/src/stores/useAgent.js` | 轮次初始化新增 `claims/citationCheck/jsonStatus/requestCount/qaTraceId`（缺省 null/空串）；`applyStage1Fields` 消费 `claims`/`citation_check`/`json_status`/`request_count`/`qa_trace_id`；**不保存/不展示 `qa_trace` 全文** |
| `frontend/src/stage1Status.js` | `normalizeAskResponse` 追加消费冻结字段（缺省 null/空串；`qa_trace` 不消费）；旧字段不变 |
| `frontend/src/askDiagnostics.js` | 新增枚举文案映射（answer_status/support/citation/json_status）与 claims/citation_check/request_count/qa_trace_id 归一化；缺字段显示"未返回"；`qa_trace` 不进入视图/raw |
| `frontend/src/components/AskDiagnostics.vue` | 新增「引用支持校验（claims / citation_check）」区块（逐条 claim：support/reason/来源；citation_check.status/table_verification/dropped_source_ids）；JSON 区块补 answer_status/json_status/request_count/qa_trace_id；默认折叠、scoped CSS、不改 `style.css` |
| `frontend/tests/ask-w46-fields.test.js`（新增） | 12 个用例（枚举映射 2 + 归一化 4 + 组件 2 + useAgent/normalizeAskResponse 4） |
| `docs/weknora/acceptance/D_W4_6_1_diagnostics_collapsed.png` / `_expanded.png`（新增） | W4.6-1 真实组件截图（含冻结字段；折叠/展开） |

## 2. 字段来源清单（更新，对应 §19.6 冻结字段）

| 冻结字段（§19.6） | 来源 / 契约 | 前端消费位置 | 展示口径 / 缺省 |
|---|---|---|---|
| `answer_status`（`answered\|partial\|insufficient_evidence\|no_hit\|error`） | A 冻结契约 §19.6；后端由 A 在 `routers/ask.py` 实现后返回（本轮 D 不改后端） | `useAgent.applyStage1Fields` → `turn.answerStatus`；`normalizeAskResponse.answerStatus`；`askDiagnostics` 映射 | 诊断区「答案状态（answer_status）」显示中文+原值；缺失显示「未返回」；未知值显示「未识别的答案状态：…」不猜 |
| `claims[]`（`claim_id/text/source_block_ids/support/reason`） | 同上 | `turn.claims`；`normalizeAskResponse.claims`；`askDiagnostics.claims` | 独立区块展示逐条 claim、support 标签（已支持/弱支持/不支持）、reason、来源 ID；缺失显示「未返回 claims[]」；空数组显示「claims 为空（0 条）」 |
| `citation_check`（`status/claims/table_verification/dropped_source_ids`） | 同上 | `turn.citationCheck`；`normalizeAskResponse.citationCheck`；`askDiagnostics.citationCheck` | 展示 citation_check.status、table_verification（复用旧表号三态文案）、dropped_source_ids；缺失显示「未返回」；dropped 并入来源区块剔除列表 |
| `json_status`（`ok\|repaired\|failed`） | 同上 | `turn.jsonStatus`；`normalizeAskResponse.jsonStatus`；`askDiagnostics.json` | 显示 JSON 正常/已修复/解析修复失败+原值；缺失「未返回」；`failed` 同时进错误列表；兼容旧对象形状（仅测试前向兼容） |
| `request_count`（int） | 同上 | `turn.requestCount`；`normalizeAskResponse.requestCount`；`askDiagnostics.json` | 显示「N 次」；0 显示「0（未调用模型）」；缺失「未返回」（不补 0） |
| `qa_trace_id`（str\|null） | 同上 | `turn.qaTraceId`；`normalizeAskResponse.qaTraceId`；`askDiagnostics.json` | 仅显示 trace id；缺失「未返回」 |
| `qa_trace`（object\|null，仅 debug=true） | 同上（契约明确不在产品界面展示） | **不消费、不写入 turn、不进入诊断 raw** | 产品界面完全不展示；测试断言 fixture 中 `qa_trace` 全文不出现于 DOM/诊断 JSON |
| 旧字段（`answer/source_block_ids/mode/retrieval/verification/evidence/chunks`） | 既有契约 | 既有消费路径不变 | 形状与语义不变；旧响应无新字段时全部显示「未返回」，不报错、不伪造 |

## 3. 真实测试 / 构建 / 截图输出

| 检查 | 命令 | 结果 |
|---|---|---|
| 新增冻结字段测试 | `npx vitest run tests/ask-diagnostics.test.js tests/ask-w46-fields.test.js` | **25 passed**（旧 13 + 新 12；1.47s） |
| 前端全量测试 | `npm test`（`frontend/`） | **69 files / 865 passed**（首轮 68/853 + 新增 12；23.91s） |
| 前端构建 | `npm run build` | **成功**（9.13s，dist 生成；仅既有 >500kB chunk 体积提示，无错误） |
| 截图证据 | `node tools/shoot.mjs`（临时 Vite 预览 + 真实 `AskDiagnostics` 组件 + 含冻结字段 fixture；临时预览文件已删除） | `docs/weknora/acceptance/D_W4_6_1_diagnostics_collapsed.png`（920×900，12,962 B）、`D_W4_6_1_diagnostics_expanded.png`（920×1900，144,253 B） |
| 泄漏扫描 | `python scripts/scan_secrets.py --repo ..` | 扫描 818 个文件，**0 处** |
| 契约闸 | `python scripts/check_contract.py` | **通过：103 = 103 = 103**（无后端/端点改动） |
| 受保护文件 / 主库 | `sha256sum` | `frontend/src/style.css` = `89d2fba7…` 未改；`backend/tests/test_agent_core.py` = `a8387dd5…` 未改；主库 `docwise.db` = `26faf405…` 未变 |

12 个新用例覆盖：
- 文案映射（2）：answer_status 五枚举/缺失/未知；claims support / citation_check / json_status 枚举/缺失。
- `normalizeDiagnostics`（4）：完整冻结字段映射（含 claims 计数、citation table/dropped、request_count、qa_trace_id）；缺字段全部「未返回」；空 claims[] vs 缺失区分 + request_count=0 + answer_status=error/json_status=failed 进错误；snake_case `/ask` 原始响应消费；均断言 `qa_trace` 全文不进入视图/raw。
- 组件（2）：展示 claims/citation_check/answer_status/json_status/request_count/qa_trace_id 且不含 `qa_trace` 全文/`"qa_trace":` 键；旧响应各区块「未返回」、不编造。
- `normalizeAskResponse` / `useAgent` / `AgentChat`（4）：旧字段不变 + 新字段消费/缺省；`sendAgent` 与 `sendAgentStream` final 帧消费冻结字段且不把 `qa_trace` 写入 turn；AgentChat 集成展开可见 claims 等且不上屏 trace 全文。

## 4. 限制与未覆盖

1. **只改前端**：A 的 `routers/ask.py` 尚未实现/集成 §19.6 字段（按 C→B→A→D 顺序）；前端已按冻结字段前向兼容，后端未返回时全部显示「未返回」，不伪造；待 A 集成后即生效。
2. `qa_trace` 全文按契约不进入产品界面，也不写入前端 turn/诊断 raw；只展示 `qa_trace_id`。
3. 截图使用 fixture 数据（未调用模型/未跑真实问答）；真实后端端到端截图待 A 集成后按需补拍（W4.6-0..3 DeepSeek 调用限制 0）。
4. 诊断区仍默认折叠、挂在每轮助手回答下；未新增独立页面/路由，未改 `style.css`、未改 `Stage1AnswerStatus` 既有行为。
5. 未改后端/共享契约/`api.json`/`main.py`/`config.py`/B/C 文件/`engine/**`/翻译 OCR；未合并 main、未迁主库、未切默认开关。
6. 未跑后端全量（无后端改动）；契约闸/后端回归由 A 集成时统一复核。

## 5. 回退方式

- 代码回退：不合并 `bd4d704` / `aee4e96` / 本交付单提交即可完全回退；`useAgent`/`stage1Status`/`askDiagnostics`/`AskDiagnostics` 改动均为可选字段消费与展示，旧字段路径保持不变；无后端、数据库、开关或契约变更。
- 运行期回退：诊断区默认折叠，不影响答案/轨迹/阶段1展示；旧响应缺新字段时显示「未返回」，不影响问答渲染。

## 6. 集成说明（给 A）

- 合并本分支后：前端全量应为 **69 files / 865 passed**，`npm run build` 成功；后端无改动（仍为 e7404e9 基线 + A 后续集成）；契约闸 103=103=103；`style.css` 未触碰。
- 合并本分支会带入 merge commit `451d40d`（e7404e9 docs）与首轮 W4.6 提交 `bd73569`/`f666e53`/`fc49a17` + 本轮 `bd4d704`/`aee4e96`；如 A 采用 cherry-pick，按上述提交清单取即可。
- 等 A 按 C→B→A→D 完成集成后最终联调；本组待命，不自行合并/不合并 main。
