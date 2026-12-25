# D-W4.6 交付单：问答诊断展示（现有字段）+ 缺失字段 proposal

- 组别 / 任务：D（平台配套）· **W4.6 平台配套与诊断展示**
- 分支 / worktree：`refactor/weknora-platform` @ `D:/新建文件夹/docwise-web项目/.weknora_worktrees/platform`
- 基线：`refactor/weknora-agent-integration` @ `16ad02343279bb63bd90078748aa168f58e2ce90`（已 `git fetch origin && git merge --ff-only` 快进，无冲突）
- 子 Agent：**1 个只读 Explore 子 Agent**（盘点现有诊断字段与页面能力，未改代码；峰值 1 ≤1）
- 状态：**DONE（诊断 UI 用现有字段 + 缺失字段 proposal 已交；等 A 冻结契约后最终集成）**
- 模型调用：DeepSeek 0、glm-4v-flash 0、bge-m3 0（未发起任何问答/批量调用）
- 改动范围：仅前端 D 授权文件（`frontend/src/**` 除 `style.css`、`frontend/tests/**`）+ `docs/weknora/D_W4_6_*` + `docs/weknora/acceptance/*.png`；未改后端/共享契约/`style.css`/主库/开关

## 1. 提交记录

| 提交 | 内容 |
|---|---|
| `bd73569` | `feat(weknora): W4.6 问答诊断展示（现有字段：查询/阶段/候选/重排/上下文/出处/JSON/错误）` |
| `f666e53` | `test(weknora): W4.6 诊断展示测试（13 用例：字段映射/诚实缺失/组件/AgentChat 集成）` |
| `（本提交）` | `docs(weknora): W4.6 交付单 + 诊断字段盘点/缺失字段 proposal + 截图证据` |

改动文件：

| 文件 | 说明 |
|---|---|
| `frontend/src/askDiagnostics.js`（新增） | 诊断视图纯函数：现有字段归一化、阶段/候选/重排/重建上下文/来源/JSON 状态/错误汇总；缺字段不伪造；对提案未来字段前向兼容 |
| `frontend/src/components/AskDiagnostics.vue`（新增） | 默认折叠的诊断组件（`<details>`），展示 query、检索状态、阶段表、重排、候选与重建上下文、来源 ID、JSON/结构化状态、错误、原始诊断 JSON；scoped CSS 沿用 `.dw` 变量 |
| `frontend/src/components/AgentChat.vue`（最小 +3 行） | 导入 `AskDiagnostics`，在助手轮次（`turn.error` 或答案 settled 后）挂载默认折叠诊断区，不抢答案主线 |
| `frontend/tests/ask-diagnostics.test.js`（新增） | 13 个 vitest 用例（纯函数 8 + 组件 3 + AgentChat 集成 2） |
| `docs/weknora/D_W4_6_proposal.md`（新增） | 现有诊断字段/页面能力盘点 + 缺失字段 proposal（P1–P7：字段名/类型/默认值/用途/兼容性） |
| `docs/weknora/acceptance/D_W4_6_diagnostics_collapsed.png` / `_expanded.png`（新增） | 真实组件截图证据（折叠态 / 展开态） |

## 2. 字段来源清单（七项诊断信息）

> 完整盘点（含文件:行号）见 `docs/weknora/D_W4_6_proposal.md` §1；当前 UI 只消费现有字段，缺失项显示"未返回/需 proposal"。

| 诊断项 | 现有字段来源 | 本波 UI 展示 | 缺口 / 待 A 裁决 |
|---|---|---|---|
| query | 前端 `useAgent` 的 `turn.question`（发送时记录）；台账 `payload.question` | 「查询与检索状态」显示 query | 后端响应不回显 query（可选 proposal P6，非阻塞） |
| 候选 | `retrieval.stages[]` 的 `name/ok/n_in/n_out/ms`（含 dense 缓存统计、dual_compare 附加）；最终 top-k `chunks[]` / `evidence[]` | 阶段表（进入/产出/耗时/附加）+ 候选列表（来源 ID/类型/页码/表号/状态/flags/标题路径/上下文） | **缺**：rerank 前候选池与逐候选 `fts/dense/rrf/rerank` 分数/名次（内部已有，适配层剥离）→ proposal **P2** |
| rerank | `stages` 中 `rerank{ok,n_in,n_out,ms}`；`retrieval.used` | 重排摘要（成功/失败、n_in→n_out、耗时）+ 最终候选顺序；明确标注逐候选分数未返回 | **缺**：逐候选 `rerank_score/rerank_rank` → proposal **P2** |
| 最终上下文 | `chunks[].text/markdown/parent_text` + `retrieval.context_expanded` | 按契约 §16.2 用 `text/parent_text` **重建预览**（每条候选上下文 + 合计字数），明确标注"重建≠模型实际 prompt" | **缺**：模型实际收到的完整 context/prompt（含锚点/表体标注/截断）→ proposal **P3** |
| 来源 ID | agent `sources`/`dropped_sources`；ask `source_block_ids`；`chunks[]/evidence[]` 的 `legacy_block_id/block_id/chunk_key/evidence_key`；`verification` 表号 | 校验通过来源、剔除来源、候选来源 ID 三组展示 | 基本具备；ask 顶层无 `sources` 别名，前端已兼容 |
| JSON 状态 | `verification` 三态；`turn.answerStatus`（前端支持 `answer_status`，后端当前未返回）；`stages[].ok` | 表格引用校验、回答状态、JSON 解析/修复（当前显示未返回 + 说明） | **缺**：JSON 解析/修复/schema 校验状态（`llm.py` 内部）→ proposal **P4**；可选 `answer_status` P7 |
| 错误信息 | `turn.error`、`retrieval.error`、`retrieval.fallback_reason`、`stages[].ok=false`、`steps[].ok=false`、`verification=table_mismatch` | 汇总错误列表（请求/检索/降级/阶段失败/引用校验/工具失败） | **缺**：阶段级 `error_code`/明细 → proposal **P5**；agent 非流式异常兜底（A/B 侧） |

## 3. 真实测试 / 构建 / 截图输出

| 检查 | 命令 | 结果 |
|---|---|---|
| 新增诊断测试 | `npx vitest run tests/ask-diagnostics.test.js` | **13 passed**（1.96s） |
| 前端全量测试 | `npm test`（`frontend/`） | **68 files / 853 passed**（W4.5 基线 67 files/840 + 新增 13；31.86s） |
| 前端构建 | `npm run build` | **成功**（13.42s，dist 生成；仅既有 >500kB chunk 体积提示，无错误） |
| 截图证据 | `node tools/shoot.mjs`（临时 Vite 预览 + 真实 `AskDiagnostics` 组件 + fixture turn；临时预览文件已删除） | `docs/weknora/acceptance/D_W4_6_diagnostics_collapsed.png`（900×900，10,982 B）、`D_W4_6_diagnostics_expanded.png`（900×1500，110,283 B） |
| 泄漏扫描 | `python scripts/scan_secrets.py --repo ..` | 扫描 810 个文件，**0 处** |
| 契约闸 | `python scripts/check_contract.py` | **通过：103 = 103 = 103**（无后端/端点改动） |
| 受保护文件 / 主库 | `sha256sum` | `frontend/src/style.css` = `89d2fba7…` 未改；`backend/tests/test_agent_core.py` = `a8387dd5…` 未改；主库 `docwise.db` = `26faf405…` 未变 |

**截图说明**：截图由真实 `AskDiagnostics.vue` 组件 + 与后端现有响应同形状的 fixture turn 渲染（临时 `diag-preview.html/js` 已删除、未入库）；未连接真实模型/未调用 DeepSeek。折叠态只占一行（不抢答案主线），展开态完整展示七项诊断信息。

13 个用例覆盖：
- 纯函数（8）：完整 turn 映射（query/检索/阶段/候选/重排/重建上下文/来源/JSON/错误）；`composeContextText` 契约 §16.2 同口径；失败阶段/降级/工具失败/引用 mismatch 错误汇总；空/旧响应不伪造；`evidence[]` 兜底无 text 不伪造上下文；逐候选 scores/ranks 仅存在才展示；未来 `context`/`json_status` 字段前向兼容；`normalizeStages` 坏项/缺数字/dual_compare 附加。
- 组件（3）：默认折叠、展开渲染各区块；错误列表与空诊断空态；缺 stages/候选/上下文的明确缺失提示。
- AgentChat 集成（2）：助手轮次挂载诊断且不改变答案/阶段1展示；错误轮次也展示诊断、不把诊断当答案正文。

## 4. 限制与未覆盖

1. **只改前端、只用现有字段**：候选池/逐候选 rerank 分数/模型实际最终上下文/JSON 解析修复状态当前响应没有，UI 如实显示缺失说明，未伪造；待 A 对 `D_W4_6_proposal.md` P1–P7 裁决后再接入（后端字段改动属 A/B 授权文件，D 不自行改）。
2. **Agent 路径的 retrieval/evidence/chunks 仅在 `docwise_decouple_enabled=true` 且本轮调用过检索/读块时返回**；否则诊断区只展示 query/来源/步骤/错误等现有字段，并提示缺少检索阶段/候选。
3. 截图使用 fixture 数据（未调用模型、未跑真实问答）；真实后端端到端截图需在集成环境有数据且允许调用模型时补拍（本波 DeepSeek 调用限制为 0，不批量问答）。
4. 诊断区默认折叠、挂在每轮助手回答下；未新增独立诊断页面/路由，未改 `style.css`、未改 `Stage1AnswerStatus` 既有行为。
5. 未改后端/共享契约/`api.json`/`main.py`/`config.py`/B/C 文件/`engine/**`/翻译 OCR；未合并 main、未迁主库、未切默认开关。
6. 未跑后端全量（无后端改动）；契约闸/后端回归由 A 集成时统一复核。

## 5. 回退方式

- 代码回退：不合并 `bd73569` / `f666e53` / 本交付单提交即可完全回退；`AgentChat.vue` 仅 +3 行，新增组件/纯函数/测试独立；无后端、数据库、开关或契约变更。
- 运行期回退：诊断区默认 `<details>` 折叠，不影响答案/轨迹/阶段1展示；若需临时隐藏可在 `AgentChat.vue` 移除 `<AskDiagnostics>` 一行（不影响其他功能）。

## 6. 集成说明（给 A）

- 合并本分支后：前端全量应为 **68 files / 853 passed**，`npm run build` 成功；后端无改动（仍为 W4.6 基线）；契约闸不变；`style.css` 未触碰。
- 诊断 UI 完全基于现有字段，无新 API 依赖；A 若批准 `D_W4_6_proposal.md` 中 P1–P7 并冻结契约，D 再按授权前端文件接入对应字段与测试。
- 等 A 冻结契约后最终集成；本组保持待命，不自行开下一波。
