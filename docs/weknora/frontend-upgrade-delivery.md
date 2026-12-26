# 前端升级交付报告（A0 集成总控 · 2026-12-26）

## 1. 结论

- 已按冻结计划 `frontend-upgrade-plan.md`（`ab4af1a`）完成 **W0 设计系统 → W1 阅读与块管理 → W2 问答与证据 → W3 写作与素材 → W4 文献库/个人中心/后台** 五波升级，外加一笔 390 实拍修正（`09cf3be`）；**21 项问题全部有对应修复/守卫用例/截图证据**（闭环表见 §5）。
- 最终门禁：前端 **75 files / 935 passed**（基线 70 / 884，新增 5 文件 / 51 用例，**未修改任何既有断言**）；`vite build` 成功；`frontend/src/style.css` **零改动**（新增 `upgrade.css` 升级层）；`backend/`、`engine/`、`backend/.contract/` 相对基线 **0 行改动**；主库 sha256 `100e99219c323b62…` 未变；泄漏扫描 **889 文件 / 0 命中**。
- 未合并 main、未迁库、未切开关、未删数据、未泄漏 Key；未新增/修改任何后端接口与 SSE 事件。

## 2. 基线与交付 SHA

| 项 | 值 |
|---|---|
| 仓库 / 分支 | `github.com/dcdc4747/docwise-web` · `refactor/weknora-agent-integration` |
| 工作树 | `D:/新建文件夹/docwise-web项目/.weknora_worktrees/integration` |
| 基线 | 代码 `bec1fe3c370284388d6e6011caa627bf3e3795fe`；交付单 `b22b5a42ec4594dc8bfbd604c7a13883017bea57` |
| 计划冻结 | `ab4af1a` |
| W0 | `d2dc7d5` |
| W1 | `55862c4` |
| W2 | `c284850` |
| W3 | `c1aeae9` |
| W4 | `bfe48af` |
| 实拍修正 | `09cf3be` |
| 文档/截图 | 本报告提交（见 `git log --oneline -8`） |

## 3. 改动文件（相对 `b22b5a4`，35 文件 +2422/−138；另加截图 49 张与 2 份文档）

**新增**
- `frontend/src/upgrade.css`（385 行，升级层：`--up-*` token、120/180/200ms 过渡、焦点环、页签滚动、<720 隐藏左栏、[UP-W1]/[UP-W3]/[UP-W4] 布局修复）
- `frontend/src/userError.js`（错误人话：5xx/网络/技术串映射；4xx 短中文业务句保留）
- `frontend/src/pageLabel.js`（页码唯一口径：仅正整数渲染「第 X 页」）
- `frontend/src/upgradeContext.js`（块管理上下文：sessionStorage `docwise_upgrade_ctx`）
- `frontend/tests/upgrade-w0..w4.test.js`（51 用例）
- `frontend-upgrade-plan.md`、`docs/weknora/frontend-upgrade-plan.md`、`docs/weknora/frontend-upgrade-acceptance.md`、`docs/weknora/frontend-upgrade-delivery.md`
- `docs/weknora/screenshots/frontend-upgrade/*.png`（49 张，3.9 MB）

**修改（前端）**
- 共享文件（A0 独占串行）：`App.vue`（+2：Esc→closeMenus）、`ReadView.vue`（+69：目录计数/页码/块管理上下文/助手宽度 clamp/resize/详情重试）、`WriteView.vue`（+130：三档映射/抽屉关闭键/Esc/过程页签/素材计数/错误空态/导出菜单）
- 基础：`main.js`、`auth.js`、`weknoraText.js`
- 组件：`AgentChat.vue`、`AskDiagnostics.vue`、`CiteChip.vue`、`ChunkAdminPanel.vue`、`AdminView.vue`
- 视图：`WeKnoraView.vue`、`LibraryView.vue`、`CollectionsView.vue`、`TagsView.vue`、`TrashView.vue`、`MaterialsView.vue`、`MemoryView.vue`、`ReadHomeView.vue`、`MeView.vue`
- Store：`useReader.js`、`useAgent.js`、`useWrite.js`、`useTasks.js`

**未触碰**：`frontend/src/style.css`、`backend/` 全部、`engine/` 全部、`backend/tests/test_agent_core.py`、`backend/.contract/`、`router.js`（路由表未增删）、主库。

## 4. 测试 / 构建 / 截图

| 波次 | 测试（vitest） | 构建 | 新增用例 |
|---|---|---|---|
| W0 | 71 files / 897 passed | ✅ | 13 |
| W1 | 72 files / 911 passed | ✅ | 14 |
| W2 | 73 files / 917 passed | ✅ | 6 |
| W3 | 74 files / 925 passed | ✅ | 8（+1 于 09cf3be） |
| W4 | 75 files / 934 passed | ✅ | 9 |
| 最终 | **75 files / 935 passed** | ✅ `vite build` | 51 |

**四档截图**（`docs/weknora/screenshots/frontend-upgrade/`，终版构建，49 张）：
- 宽度：`1600×1000` / `1280×900` / `1024×800` / `390×844`
- 页面：`01-library`、`02-reader-ask`、`03-reader-guide`、`04-reader-terms`、`05-weknora`、`06-write-materials`、`07-write-log`、`08-write-versions`、`09-materials`、`10-collections`、`11-me`、`12-readhome`，另 `13-write-drawer-1024`（1024 抽屉关闭键）
- 说明：截图用仓库外静态夹具服务（`frontend/dist` + 只读 JSON 夹具，`.weknora_w4_eval/frontend_upgrade_shot/`），不连生产库、不调用模型/Key；390 实拍抓到并修掉一处手机写作页助手面板残留（`09cf3be`）。
- 逐波验收明细见 `docs/weknora/frontend-upgrade-acceptance.md`。

## 5. 21 项问题闭环表

| # | 类别 | 修复（提交） | 验证 |
|---|---|---|---|
| F-01 | 右栏裁切：导读/术语被裁不可滚 | W1：`upgrade.css` 只在当前页签为问答时锁滚动 | `upgrade-w1` + `03/04-*-{1600,1280,1024,390}` |
| F-02 | 右栏裁切：拖宽不回落 + 无效分隔条 | W1：`ReadView` clamp + resize；≤1099 隐藏 `.reader-body > .splitter` | `upgrade-w1` |
| F-03 | 右栏裁切：写作 6 页签裁掉「版本」 | W0：`.tabs` 横向滚动不换行 | `upgrade-w0` + `08-write-versions-*` |
| F-04 | 素材写作溢出：素材卡/芯片长内容 | W3：`.cite-chip/.cite-src` 可缩断行、`.mat-*` 断词 | `upgrade-w3` + `06/09-*-390` |
| F-05 | 素材写作溢出：版本 `<pre>` 溢出 | W3：补齐 `.wr-versions` 段（`pre-wrap/anywhere/滚动`） | `upgrade-w3` + `08-write-versions-1600` |
| F-06 | 素材写作溢出：手机「素材」档空白 | W3：`showPane('materials')` 映射到助手素材页签 | `upgrade-w3` |
| F-07 | 块管理丢上下文：不携带文献 | W1：`upgradeContext` + WeKnoraView 自动带入/回显文献名 | `upgrade-w1` + `05-weknora-1600` |
| F-08 | 块管理丢上下文：返回固定回库页/无出口 | W1：有上下文回 `#/read/:taskId`；无文档给 EmptyState 出口 | `upgrade-w1` |
| F-09 | 计数矛盾：块「共 N 块」= 本页 | W1：「本页 N 块（还有下一页/已到末页）」；提示改「应用文档编号」 | `upgrade-w1` |
| F-10 | 计数矛盾：目录 N 节含死条目 | W1：`tocJumpCount` + 不可跳条数单列 | `upgrade-w1` |
| F-11 | 计数矛盾：写作素材筛选态计数 | W3：「本筛选 X / 共 Y」；待删不提前扣总数 | `upgrade-w3` |
| F-12 | 计数矛盾：文献库总数 vs 网格 | W4：只修空态矛盾（只有进行中时不再让清筛选）；标题口径保留既有断言（见验收 §4） | `upgrade-w4` + `01-library-*` |
| F-13 | 计数矛盾：吊销会话总数不减/口径 | W4：总数同步递减；注明「30 天内有效登录会话」；错误与表格并存 | `upgrade-w4` |
| F-14 | null 页：第 null/NaN 页 | W1 `pageLabel` + W2/W3 接入（目录/块面板/诊断/CiteChip/素材） | `upgrade-w0/w1/w2/w3` |
| F-15 | null 页：素材 toast 第 null 页 / trigger 字面 null | W2 诊断 `—`；W3 `materialPageText`「页码待定」 | `upgrade-w2/w3` |
| F-16 | 内部报错：HTTP/detail/Failed to fetch 上屏 | W0 `userError` 接入 `auth.js`；W1/W2/W3/W4 接入 reader/agent/write/tasks/trash/me/export | `upgrade-w0..w4` |
| F-17 | 内部报错：块管理/视觉 errorText | W1：5xx/英文/网关页人话化，不附 code；4xx 中文+code 保留 | `upgrade-w1` + `weknora-admin` |
| F-18 | 菜单 Esc | W0 App 全局 Esc→closeMenus；W2 模型下拉；W3 导出菜单/抽屉 Esc+点外 | `upgrade-w0/w2/w3` |
| F-19 | 空状态：过程页签空白/素材错误空态/去读懂落库页 | W3：过程页签日志+空态；错误标题改「素材暂时取不到」保留出口；`goRead→readHome` | `upgrade-w3` |
| F-20 | 空状态：各页错误/空态不分、无重试；快捷问题无响应；个人中心空态 | W4 各页互斥+重试；W2 快捷问题内部提交；W4 会话空态出口 | `upgrade-w2/w4` |
| F-21 | 移动端三栏：<720 双导航 / 写作 1024 抽屉 / 手机溢出 | W0 隐藏左栏；W3 抽屉关闭键+Esc+三档互斥（09cf3be）；W4 集合行/个人中心三列换行 | `upgrade-w0/w3/w4` + 390/1024 截图 |

## 6. 风险与限制

1. **既有断言约束带来的口径取舍**：LibraryView 标题总数、AgentChat 步数、视觉任务 `error_message`、素材失败保留出口四处按既有用例口径保留，已在验收 §4 逐条说明。
2. **块管理文档编号**：默认用 `taskId`（未迁移库同号兼容）；若库已迁移且 `document_id ≠ legacy_task_id`，需用户手改输入框（前端拿不到映射，未新增接口）。
3. **契约闸未本地重跑**：沙箱 Python 缺 `fastapi`；但 `backend/` 相对基线 diff 为 0，`api.json` 未变，103=103=103 口径不受影响。
4. **截图夹具**：截图为终版构建 + 只读 JSON 夹具（非生产库），覆盖视觉/布局/交互可见项；真实数据下的 `05-weknora` 列表为空（夹具未造 chunks），不影响本次布局验收。
5. **未做**：未合并 main、未迁主库、未切开关、未删数据；未推送远端前请负责人复核（推送状态见 §7）。

## 7. 推送与回滚

- 推送：本地分支 `refactor/weknora-agent-integration` 已前进 8 个提交（`ab4af1a..09cf3be` + 文档提交）；按既有流程推 origin + gitee（非强制、未合并 main）。
- 单波回滚：`git revert 09cf3be bfe48af c1aeae9 c284850 55862c4 d2dc7d5`（按需取）。
- 整体降级：删 `main.js` 的 `import './upgrade.css'` 并删 `upgrade.css` 即恢复基线样式；其余按提交 revert。
- 无数据库迁移、无配置开关、无强推。

---

## 8. 返工交付（2026-12-26 真机逐页验收后）

P0（PDF workerSrc 白屏 / 块管理 document_not_found 与 183 块矛盾）、P1（计数 12/16 与待读 / 内部路径与脚本外露 / 右栏裁切）、P2（详情 Esc / 助手页签被挤扁不吸顶 / 筛选双空态）已修复并真机复验；前端 **76 files / 943 passed**、构建成功、45 张四档截图（1920/1280/1024/768）。详见 **`docs/weknora/frontend-rework-delivery.md`**。
