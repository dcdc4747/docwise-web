# 前端升级逐波验收记录（W0–W4）

- 角色：A0 集成总控
- 工作树：`D:/新建文件夹/docwise-web项目/.weknora_worktrees/integration`
- 分支：`refactor/weknora-agent-integration`
- 基线：`b22b5a42ec4594dc8bfbd604c7a13883017bea57`（代码 `bec1fe3`）
- 说明：本会话未发现独立的 D 组前端升级分支/交付单；按总控授权，**A0 以串行单写者身份执行 D 角色改动**（共享文件 `App.vue` / `ReadView.vue` / `WriteView.vue` 全程由 A0 独占），逐波提交、逐波测试/构建，并由 A0 按冻结计划做验收。B/C 只读清单见 `frontend-upgrade-plan.md` §7。
- 计划冻结：`ab4af1a`（`frontend-upgrade-plan.md`，根目录与 `docs/weknora/` 同内容）

---

## 1. 提交序列

| 波次 | 提交 | 主题 | 文件数 | 前端测试 | 构建 |
|---|---|---|---|---|---|
| 计划冻结 | `ab4af1a` | 冻结总控计划（IA/token/组件/五波边界/ownership/验收矩阵） | 2 | — | — |
| W0 | `d2dc7d5` | 设计系统升级层（token/120–200ms 过渡/焦点环/错误人话/Esc 关菜单/移动端隐藏左栏） | 8 | 71 files / **897 passed** | ✅ |
| W1 | `55862c4` | 阅读与块管理（右栏裁切/助手宽度 clamp/块管理上下文/计数与页码口径/错误人话） | 7 | 72 files / **911 passed** | ✅ |
| W2 | `c284850` | 问答与证据（错误人话/快捷提问可提交/轨迹 Q 序号/诊断 null 与页码） | 5 | 73 files / **917 passed** | ✅ |
| W3 | `c1aeae9` | 写作与素材（三档映射/抽屉关闭键与 Esc/过程页签/素材计数/错误空态/溢出与页码） | 4 | 74 files / **925 passed** | ✅ |
| W4 | `bfe48af` | 文献库/个人中心/后台（计数与空态口径/错误态互斥与重试/会话总数/移动端溢出） | 12 | 75 files / **934 passed** | ✅ |
| 实拍修正 | `09cf3be` | 手机写作页单栏三档互斥与顶栏不折行（390 截图抓到 `.assist-pane` 覆盖 `.wr-helper` 隐藏规则） | 2 | 75 files / **935 passed** | ✅ |

> 每波提交均满足：`frontend/src/style.css` diff 为空；`backend/`、`engine/`、`backend/tests/test_agent_core.py`、`backend/.contract/` diff 为空；前端全量 vitest 通过；`vite build` 成功。

---

## 2. 逐波验收明细

### W0 设计系统（`d2dc7d5`）
- 文件：`upgrade.css`（新增）、`userError.js`（新增）、`pageLabel.js`（新增）、`main.js`（引入顺序 style→stage1→upgrade）、`auth.js`（`apiJson` 错误人话 + 网络异常包装）、`weknoraText.js`（`errorText` 5xx 人话）、`App.vue`（Esc → `closeMenus()`）、`tests/upgrade-w0.test.js`（13 用例）。
- 验收：`upgrade.css` 定义 36 个 `--up-*` token；动效三档 120/180/200ms；`prefers-reduced-motion` 兜底；`.tabs` 横向可滚；`<720` 隐藏 `.rail`；`userError` 对 5xx/网络/技术串的映射用例全过；`style.css` 未改。
- 截图（终版构建）：库页/阅读页/写作页 × 1600/1280/1024/390。

### W1 阅读 + 块管理（`55862c4`）
- 文件：`ReadView.vue`、`WeKnoraView.vue`、`ChunkAdminPanel.vue`、`useReader.js`、`upgradeContext.js`（新增）、`upgrade.css`（[UP-W1]）、`tests/upgrade-w1.test.js`（14 用例）。
- 关键点：
  - F-01：`upgrade.css` 仅在「当前激活页签含 `.agent-pane`」时锁右栏滚动；导读/术语恢复 `overflow:auto;padding:14px` 并自带滚动。
  - F-02：`readAssistWidth()` 恢复时按视口 clamp（扣左栏 260/58 与正文最小 520）；新增 `resize` 监听；1024–1099 隐藏 `.reader-body > .splitter`。
  - F-07/F-08：`upgradeContext`（sessionStorage `docwise_upgrade_ctx`）带 `taskId+filename` 进 `#/weknora`；WeKnoraView 自动带入文档编号并回显「当前文献：xxx · 文档编号 N」；返回按钮在有上下文时回 `#/read/:taskId`。
  - F-09/F-10/F-14：块列表「本页 N 块（还有下一页/已到末页）」；空态提示改「应用文档编号」；目录只计可跳条目并单列不可跳条数；目录/块面板页码走 `pageLabel`。
  - F-16/F-17：`useReader` 详情/理解层/改译文/下载、`weknoraText.errorText` 5xx 全部人话化；`errorText` 4xx 保留中文 + error_code（既有用例口径）。
- 验收：`tests/upgrade-w1.test.js` 14 用例 + `weknora-admin` 25 + `app.smoke` 50 + `block-edit` 10 全过；全量 911 passed。

### W2 问答 + 证据（`c284850`）
- 文件：`useAgent.js`、`AgentChat.vue`、`AskDiagnostics.vue`、`CiteChip.vue`、`tests/upgrade-w2.test.js`（6 用例）。
- 关键点：
  - F-16：`useAgent` 保存配置/非流式/流式/SSE error 全部走 `humanizeStatus/humanizeError`（4xx 中文业务句保留）。
  - F-20：空态快捷问题改为内部 `askQuick()` 直接 `sendAgentStream`（之前只 `$emit('quick')`，父组件未监听）。
  - C-07：轨迹页 Q 序号按用户消息计数（Q1/Q2，不再按 messages 下标出 Q2/Q4）；thinking-only 收起行显示「思考过程」，不出现「0 步」；既有「过程 N 步 / 2 步」口径保留（用例未改）。
  - F-14/F-15：诊断空 trigger 显示 `—`；候选页码走 `pageLabel`；`CiteChip.pageText` 只收正整数（NaN/`'null'` 不渲染）。
  - F-18：模型下拉 Esc / 点外关闭。
- 验收：`agent-chat` 19 + `ask-diagnostics` 13 + `ask-w47-diagnostics` 19 + 新增 6 全过；全量 917 passed。

### W3 写作 + 素材（`c1aeae9`）
- 文件：`WriteView.vue`、`useWrite.js`、`upgrade.css`（[UP-W3]）、`tests/upgrade-w3.test.js`（8 用例；09cf3be 后 9 用例）。
- 关键点：
  - F-06：手机三档「素材」→ 助手栏 + 素材页签（`showPane('materials')`），不再指向已删除的 `.wr-materials`。
  - F-21②：1024–1099 助手抽屉内置 `.wr-assist-close` 关闭键；Esc 依次关导出菜单 → 助手抽屉 → 校对抽屉。
  - F-19：`过程` 页签渲染 `sessionLog` 与空态（原先空 div + 不可达 `v-else`）；素材失败时 EmptyState 标题改「素材暂时取不到」但保留两个出口（既有用例要求）；`goRead()` 改 `navigate('readHome')`。
  - F-11：素材页签筛选态「本筛选 X / 共 Y」；待删撤销窗口不提前扣总数。
  - F-04/F-05：`.cite-chip/.cite-src` 可缩可断行、`.mat-*` 断词；新增 `.wr-versions/.wr-verlist/.wr-vermeta/.wr-verops/.wr-verpreview/.wr-verbody`（`pre-wrap` + `anywhere` + `max-height` 滚动）。
  - F-15：`useWrite.materialPageText` 统一页码，null →「页码待定」。
  - F-18：导出菜单 Esc/点外关闭；导出失败人话化。
- 验收：`write-view` 18 + `write-helper-tabs` 2 + `write-versions` 3 + `materials-view` 17 + `materials-entry` 12 + 新增全过；全量 925 passed。

### W4 文献库 / 个人中心 / 后台（`bfe48af`）
- 文件：`LibraryView.vue`、`CollectionsView.vue`、`TagsView.vue`、`TrashView.vue`、`MaterialsView.vue`、`MemoryView.vue`、`ReadHomeView.vue`、`MeView.vue`、`AdminView.vue`、`useTasks.js`、`upgrade.css`（[UP-W4]）、`tests/upgrade-w4.test.js`（9 用例）。
- 关键点：
  - F-12：只有进行中任务时，网格空态改说「目前只有进行中的文献——翻译完成后会出现在这里」，不再提示清一个不存在的筛选；标题总数口径保持既有用例逐字断言的「我的文献 · N 篇」（见 §4 偏差）。
  - F-13：吊销会话后 `sessionsTotal` 同步递减；文案补「（30 天内有效登录会话）」；错误提示与表格并存；空态给「去读懂一篇」出口。
  - F-20：集合/标签读取 `useKnowledge.errors` 显示错误 + 重试、不再把失败说成「还没有集合/标签」；回收站/读懂/素材/记忆/后台错误与空态互斥 + 重试；`useTasks`/回收站/个人中心导出错误人话化。
  - F-21③：<720 集合行/操作区换行、`.me-kind` 改 `minmax(0,1fr) 64px auto`、`.me-ops` 换行。
- 验收：`me-sessions` 3 + `me-view` 16 + `memory-view` 21 + `trash` 4 + `materials-view` 17 + `knowledge-ia` 16 + `app.smoke` 50 + 新增 9 全过；全量 934 passed。

### 实拍修正（`09cf3be`）
- 390 截图发现：`style.css` 后置的 `.dw .assist-pane{display:flex}` 与 `<1024px` 的 `.wr-helper{display:none}` 同权重、后加载胜出 → 写作档下助手面板被顶到正文下面（手机「三栏残留」）。
- 修法：`upgrade.css` 追加 `@media (max-width:1023px) { .dw .wr .wr-helper{display:none} .dw .wr.wr-pane-helper .wr-helper{display:flex} }`；同时 `.ptop .btn` 不折行、`.ptop .fname` 省略号。重拍 390 截图确认正文档只剩正文。
- 验收：新增 1 条源码守卫；全量 935 passed；`vite build` 成功。

---

## 3. 门禁汇总（最终 HEAD）

| 检查 | 结果 |
|---|---|
| 前端全量测试 | **75 files / 935 passed**（基线 70 / 884，新增 5 文件 / 51 用例，未改任何既有断言） |
| 前端构建 | `vite build` 成功（2929+ modules，约 3–5s） |
| `frontend/src/style.css` | `git diff b22b5a4..HEAD` **空** |
| `backend/` / `engine/` / `backend/.contract/` | diff **0 行**（契约/SSE/引擎/翻译 OCR 均未触碰） |
| 主库 `backend/data/docwise.db` | sha256 `100e99219c323b62…` 前后一致 |
| 泄漏扫描 | `scan_secrets.py --repo .`：**889 文件 / 0 命中** |
| 契约闸 | 本地环境缺 `fastapi` 未重跑；因 `backend/` diff 为 0，`api.json` 逐字节未变，103=103=103 口径保持不变 |
| 截图 | 49 张（12 页面 × 4 档 + 1 张 1024 写作抽屉），`docs/weknora/screenshots/frontend-upgrade/` |
| 子 Agent | 仅 B/C 两个只读审计子 Agent（各 1，全局 2 ≤ 4），未写文件 |

---

## 4. 偏差与未做（如实）

1. **LibraryView 标题口径未改**：既有 `app.smoke.test.js` 逐字断言 2 篇完成 + 1 篇进行中时标题为「我的文献 · 3 篇」。本波不改标题总数，改的是**网格空态**（只有进行中任务时不再让用户清一个不存在的筛选）。
2. **F-17 视觉任务 `error_message`**：既有用例断言列表显示 `视觉服务超时（provider_timeout）`（中文业务字段，不是堆栈/HTTP）。保留该显示；仅对 5xx/英文异常/网关页在 `errorText` 层做人话化，不附 error_code。
3. **AgentChat 步数口径**：既有用例断言 call+result 计 2 步。保留「过程 N 步」与元信息「N 步」；只修轨迹 Q 序号与 thinking-only「思考过程」。
4. **素材失败态**：既有用例明确要求「错误提示 + 两个空态出口并存」。未做互斥删除，改为错误时标题/说明不称「还没有素材卡」，出口保留。
5. **契约闸**：环境无后端依赖未重跑（见 §3）。
6. **未做**：未合并 main、未迁主库、未切开关、未删数据；未新增后端端点/字段；`F-07` 文档编号默认用 taskId（未迁移库同号兼容；迁移后编号不同时允许用户手改输入框，未做自动映射查询）。
7. **截图数据**：用仓库外静态夹具服务（`frontend/dist` + 只读 JSON 夹具，`.weknora_w4_eval/frontend_upgrade_shot/`），不是生产库、不调用任何模型/Key；页面结构与样式与构建产物一致。

---

## 5. 回滚

- 单波回滚：`git revert 09cf3be bfe48af c1aeae9 c284850 55862c4 d2dc7d5`（按需取其中一笔）。
- 整体降级（保留提交历史）：删除 `frontend/src/main.js` 对 `./upgrade.css` 的引入并删除 `upgrade.css`，即回到基线样式；其余 JS 改动按提交 revert。
- 无数据库迁移、无配置开关、无远端强推。

---

## 6. 返工（真机逐页验收后，2026-12-26 下午）

W0–W4 交付 `4edbfa2` 之后真机逐页验收发现 P0×2 / P1×3 / P2×3，返工与复验明细另见 **`docs/weknora/frontend-rework-delivery.md`**（含两套 W0 裁决、每项修法/文件/真机测量前后值/45 张四档新截图 `docs/weknora/screenshots/frontend-rework/`、限制与回滚）。W0 基线维持本文件 `d2dc7d5`，D 的 `refactor/weknora-platform` (`904a1e5`) 归档不合并。
