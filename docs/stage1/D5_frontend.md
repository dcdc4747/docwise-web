# D5 · 前端配套交付说明

- 分支 / worktree：`stage1/d5-frontend` / `.stage1_worktrees/d5-frontend`（基线 `e671667`，契约 v1.1）
- 结论：新增阶段1展示态纯函数 + 两个组件 + 能力状态 store + 独立样式 `stage1.css`（**`style.css` 一字未改**），接入 `AgentChat` / `ReadView` / `MeView`；展示证据页码与状态（已核验/未核验/OCR 未核验/视觉补读/冲突）、无依据拒答 vs 服务不可用、检索降级（`retrieval.degraded`）、MCP/Zotero 等能力开关与连接器状态（如实显示未启用/未配置/未授权/不可用/mock 非真实连接）。前端 792 测试全过（基线 760 + 新增 32），`vite build` 通过；截图证据在 `docs/stage1/screenshots/`。

## 1. 交付文件

| 文件 | 说明 |
|---|---|
| `frontend/src/stage1Status.js`（新） | 纯函数：`pageOf`（页码只从后端 `page` 或 `block_id` 推导，推不出 null）、`evidenceStatusOf`（只认有效枚举；缺省 `ocr→ocr_unverified`，其余 `unverified`）、`normalizeEvidence`、`deriveAnswerStatus`、`deriveRetrievalStatus`、`fallbackDetail`、`buildAnswerView`、`featureStates`、`connectorStatusView` |
| `frontend/src/stores/useStage1.js`（新） | 读 `GET /api/health` 的 `features`；`stage1_zotero` 开启时再读 `GET /api/connectors/zotero/status`（404 标「接口尚未注册」）；失败不阻塞页面、不猜成已启用 |
| `frontend/src/components/Stage1AnswerStatus.vue`（新） | 单轮回答展示：状态徽标（已核验证据 / 有出处·未核验 / 证据存在冲突 / 无依据拒答 / 服务不可用 / 生成中）、检索降级横幅（含原因人话，不显示内部原始分）、出处列表（`第 X 页` 或 `页码待定` + 证据状态 + 来源） |
| `frontend/src/components/Stage1ServiceStatus.vue`（新） | 阶段1 能力状态（8 个开关：已启用/未启用）+ Zotero 连接器状态行（disabled/not_configured/unauthorized/unavailable/mock/ok，mock 显式「非真实连接」） |
| `frontend/src/stage1.css`（新） | 全部 `.st1-*` 样式（使用既有 token 并带 fallback，不新增未定义 token） |
| `frontend/src/main.js` | **仅加一行** `import './stage1.css'` |
| `frontend/src/components/AgentChat.vue` | 引入并渲染 `Stage1AnswerStatus`（收尾回答后 & 出错时）；新增可选 prop `textSource` |
| `frontend/src/stores/useAgent.js` | turn 增加 `mode / retrieval / evidence / answerStatus` 字段；`sendAgent` 与流式 `final` 事件经 `applyStage1Fields` 消费可选字段（缺省保持默认） |
| `frontend/src/views/ReadView.vue` | `<AgentChat :text-source="(currentTask && currentTask.text_source) || ''" />` |
| `frontend/src/views/MeView.vue` | 在「偏好」区内挂 `<Stage1ServiceStatus />`（不新增分区，不改导航） |
| `frontend/tests/stage1-status.test.js`（新） | 纯函数 16 用例 |
| `frontend/tests/stage1-answer-status.test.js`（新） | 组件 + AgentChat 集成 10 用例 |
| `frontend/tests/stage1-service-status.test.js`（新） | 服务状态组件 + store 6 用例 |
| `docs/stage1/screenshots/stage1_states_preview.png`（新） | 状态预览截图（真实组件 + `stage1.css` 静态渲染，非真实后端联调） |
| `docs/stage1/D5_frontend.md` | 本说明 |

未改动：`frontend/src/style.css`（受保护，`git diff` 为空）、`frontend/src/mock/contract.js`（A 维护）、`backend/**`、`docs/contracts/*`、`backend/.contract/api.json`、受保护改动。

## 2. 展示规则（对照契约 §10）

| 场景 | 展示 |
|---|---|
| 有出处但后端未给 `evidence_status` | 「有出处 · 未核验」+ 每条「第 X 页 · 未核验」+ 提示「检索到出处不等于答案已被证实」 |
| 后端 `evidence[].evidence_status` 为 `verified_text` / `verified_cross_modal` | 「已核验证据」（仅此时显示已核验） |
| `text_source="ocr"` 的出处 | `ocr_unverified` → 「OCR 未核验 · OCR」 |
| `evidence_status="visual_only"` | 「仅视觉补读」+ 来源「视觉补读」 |
| `evidence_status="conflict"` | 「证据存在冲突」+ 该条「证据冲突」 |
| `sources` 为空且有回答文本 | 「无依据拒答」+ 提示「这是无依据拒答，不是服务不可用」 |
| `turn.error`（Provider/检索等失败） | 「服务不可用」+ 提示「这不是「无依据拒答」；可以稍后重试」 |
| `mode="hybrid"` 且 `retrieval.degraded=true` | 「检索已降级」横幅 + 人话原因（如 `embedding_rate_limited` → 「已降级为词法检索（FTS5）（嵌入服务限流）」；`rerank_timeout` → 「已降级为融合排序（RRF）（重排服务超时）」）；不显示原始分 |
| `mode="hybrid"` 且未降级 | 不显示降级横幅；答案仍按证据状态显示（未给核验状态就是「未核验」） |
| 能力开关（`/api/health.features`） | 逐项「已启用 / 未启用」，缺省一律「未启用」；不硬编码为 true |
| Zotero 连接器状态 | disabled→未启用、not_configured→未配置、unauthorized→未授权、unavailable→不可用、mock→「Mock 模拟（非真实连接）」、ok(real)→已连接；mock 永不显示为真实已连接 |

## 3. 关闭新功能时的兼容行为

- 后端响应没有 `retrieval` / `evidence` / `answer_status`（v1.1 现状）：不显示降级横幅；出处按 `unverified`（OCR 则 `ocr_unverified`）展示；不报错、不要求新字段。
- `features` 全为 `false`（默认）：个人中心能力状态全部「未启用」；不出现「已启用 Docling/MinerU」等文案。
- 旧 mock（`frontend/src/mock/contract.js` 未改）与既有测试全部通过（64 文件 / 792 用例）。

## 4. 测试命令与真实结果

```bash
cd .stage1_worktrees/d5-frontend/frontend
# worktree 无 node_modules：用主仓 frontend/node_modules 建 junction（未进 git）
npx vitest run tests/stage1-status.test.js tests/stage1-answer-status.test.js \
  tests/stage1-service-status.test.js        # 3 files / 32 passed
npx vitest run                               # 64 files / 792 passed (baseline 760 + 32)
npx vite build                               # ✓ built in 1.56s
```

- 前端全量：**64 个测试文件 / 792 passed**（基线 760 + 新增 32）；`vite build` 成功（仅既有 chunk 体积提示）。
- 截图：`docs/stage1/screenshots/stage1_states_preview.png`（1280 宽，用无头 Chrome 对临时 Vite 预览页截图；预览页用真实 `Stage1AnswerStatus` / `Stage1ServiceStatus` 组件 + `stage1.css` 渲染 10 个状态，临时文件已删除，未提交）。

## 5. 失败样例（实测）

| 输入/状态 | 展示 |
|---|---|
| `{text:'答案', sources:['p2_b4']}` | 「有出处 · 未核验」；出处「第 3 页 · 未核验」 |
| `{text:'答案', sources:['odd-block']}` | 出处「页码待定」（不裸露 `odd-block`） |
| `{text:'文本中没有相关信息。', sources:[]}` | 「无依据拒答」+「不是服务不可用」 |
| `{text:'', sources:[], error:'模型服务限流了'}` | 「服务不可用」+「不是「无依据拒答」」 |
| `{mode:'fts', retrieval:{used:'fts', degraded:true, fallback_reason:'embedding_unavailable'}}` | 「检索已降级 · 已降级为词法检索（FTS5）（嵌入服务不可用）」 |
| `{mode:'hybrid', retrieval:{used:'hybrid_rerank', degraded:false}}` + `sources:['p0_b1']` | 不显示降级；仍显示「有出处 · 未核验」（不吹成已核验） |
| 连接器 `{state:'mock', provider:'mock'}` | 「Zotero 连接：Mock 模拟（非真实连接）」 |
| health 接口异常 | 不抛错；能力状态全部「未启用」 |

## 6. 回滚

- 前端改动纯增量：`git revert <D5 commit>` 即可；删除 3 个新组件/1 个纯函数/1 个 store/`stage1.css` 与 3 个测试文件，还原 `main.js`（一行）、`AgentChat.vue`、`useAgent.js`、`ReadView.vue`、`MeView.vue`。
- 关闭：后端 `features` 全 false 即无新入口/徽标；`style.css` 未改，不影响既有样式。
- 无数据库/接口破坏性变更。

## 7. 未解决问题

- `evidence[]` / `degraded[]` / `answer_status` / `refusal_reason` 公共字段按 v1.1 契约**暂缓**：当前前端按 `mode` + `retrieval.degraded/fallback_reason` + `sources` 空/非空 + `text_source` 推导；待 B2 集成后如确有必要，由 D 提 v1.2 变更提案，A 裁决后再追加。
- 后端 `/api/agent/chat` 与 `/api/agent/chat/stream` 目前尚未下发 `retrieval` / `mode`（B2/A 接入 hybrid 后才有）；前端已预留消费（`applyStage1Fields`），无字段时按兼容路径展示。
- 截图是**组件状态静态预览**（真实组件 + 样式，合成数据），不是带登录与真实后端的端到端录屏；完整端到端截图由 A 在集成验收时用 `docs/stage1/acceptance.md` 流程补录。
- 未改 `frontend/src/mock/contract.js`（A 维护）：如需 mock 增加 `retrieval`/`evidence` 样例，请 A 按本说明字段补充。
