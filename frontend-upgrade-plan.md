# 前端升级总控计划（frontend-upgrade-plan.md · 冻结版）

- 冻结时间：2026-12-26（15:40 GMT+8）
- 角色：A0 集成总控
- 仓库：`github.com/dcdc4747/docwise-web`（本地工作树 `D:/新建文件夹/docwise-web项目/.weknora_worktrees/integration`）
- 集成分支：`refactor/weknora-agent-integration`
- 基线：代码 `bec1fe3c370284388d6e6011caa627bf3e3795fe`，交付单 `b22b5a42ec4594dc8bfbd604c7a13883017bea57`（本地/远端 HEAD 一致，工作区干净）
- 基线门禁：后端 1665 passed；前端 70 files / 884 passed + `vite build` 成功；契约闸 103=103=103；主库 `backend/data/docwise.db` sha256 `100e99219c323b62…` 未动；W4.7 最终验收 300 题 271/300=90.33%、表格 26/26（背景数据，本轮不重跑、不调参）
- 本文件是**冻结件**：五波边界、ownership、验收矩阵以本文件为准；后续变更只能追加「修订记录」，不改写已冻结条目。

---

## 0. 一句话结论

本轮只做**前端基础层升级**：浅色干净、先基本后动画（过渡只用 120–200ms）、只修可复现的布局/交互/视觉/文案问题；**不改后端契约与 SSE、不动 engine / test_agent_core / 翻译 OCR、不硬改 style.css（新增 upgrade 层）、不合并 main、不迁库、不切开关、不删数据、不泄漏 Key**。按 W0 设计系统 → W1 阅读与块管理 → W2 问答与证据 → W3 写作与素材 → W4 文献库/个人中心/后台 五波推进，每波独立提交、独立测试、独立构建、四档截图、可单独回滚。

---

## 1. 红线与硬约束（验收一票否决）

| # | 红线 | 判据（可机检） |
|---|---|---|
| R1 | 不改后端契约 / SSE 事件形状 | `backend/.contract/api.json` 与 `backend/app/routers`、`backend/app/agent/runtime.py` 相对基线 diff 为空；契约闸 103=103=103 |
| R2 | 不动 `engine/`、`backend/tests/test_agent_core.py`、翻译/OCR 链路 | 相对基线 `git diff --stat` 对这三处为空 |
| R3 | `style.css` 不硬改 | `git diff -- frontend/src/style.css` 为空；新样式只进 `frontend/src/upgrade.css`（`main.js` 在 `style.css`、`stage1.css` 之后引入） |
| R4 | 不合并 main / 不迁库 / 不切开关 / 不删数据 | 不执行 `git merge main`、不写 `backend/data/docwise.db`（sha256 前后一致）、不改 `config.py` 默认开关、不跑删除类脚本 |
| R5 | 不泄漏 Key | `python backend/scripts/scan_secrets.py --repo .` 0 命中；截图/交付单不含令牌、Key、`.env` 内容 |
| R6 | 只读子 Agent | 全局 ≤4，A0/B/C/D 各 ≤1；B/C 只读，不写文件、不提交 |
| R7 | 共享文件串行 | `App.vue` / `style.css` / `ReadView.vue` / `WriteView.vue` 同一时刻只有一个写者（见 §6） |
| R8 | 不破坏既有用例 | 每波结束前端全量 `vitest run` 全绿 + `vite build` 成功；如需改断言，必须在交付单写明「行为变更 + 原断言为什么不成立」 |

---

## 2. 信息架构（IA）

保留现有哈希路由与两级形态，不新增页面、不新增路由（`router.js` 的 `ROUTES` 不动）：

| 层级 | 页面 | 路由 | 说明 |
|---|---|---|---|
| L1 | 我的论文（历史记录） | `#/` | 库页：筛选、卡片网格、空/筛空/错误三态 |
| L1 | 读懂开工页 | `#/read` | 上传、示例、继续读 |
| L2 | 阅读工作区 | `#/read/:taskId` | 左：段落精读/原版/纯中文/双语；右：问答/导读/术语三副页签；<1024 为底部抽屉三档 |
| L1 | 写作 | `#/write` | 写作 + 助手（素材/对话/提纲/引用/过程/版本）；1024–1099 助手为抽屉；<1024 单栏三档 |
| L1 | 素材库 / 集合 / 标签 / 回收站 | `#/materials` `#/collections` `#/tags` `#/trash` | 资产层 |
| L1 | 记忆 / 处理过程 / 个人中心 / 后台 | `#/memory` `#/process` `#/me` `#/admin` | 个人与系统层 |
| L1 | 块与视觉任务 | `#/weknora` | 块管理 + 视觉任务；**本轮新增「携带当前文献上下文」**（会话态，不改路由表） |

导航口径：桌面左栏（≥720 常驻，<860 收成 58px 图标态）；**手机 <720 只保留底部 5 标签栏（库/写作/检查/记忆/我的），左栏隐藏**（修复双导航挤占内容列）。

---

## 3. 设计系统（W0 冻结）

### 3.1 Token（全部定义在 `upgrade.css` 的 `.dw` 作用域，前缀 `--up-`，不覆盖旧 token 定义）

| 类别 | Token | 值 | 用途 |
|---|---|---|---|
| 表面 | `--up-bg` / `--up-surface` / `--up-surface-2` | `#f6f7f9` / `#ffffff` / `#fafbfc` | 浅色干净底、卡片、次级面 |
| 描边 | `--up-line` / `--up-line-soft` | `#e6e8ec` / `#f0f1f4` | 1px 分隔、弱分隔 |
| 文字 | `--up-ink` / `--up-ink-2` / `--up-muted` / `--up-faint` | `#1b1f26` / `#4b5563` / `#6b7280` / `#98a2b3` | 主/次/辅/占位 |
| 强调 | `--up-accent` / `--up-accent-hi` / `--up-accent-soft` / `--up-accent-line` | `#3d5296` / `#31437c` / `rgba(61,82,150,.08)` / `rgba(61,82,150,.32)` | 主操作、选中、出处 |
| 语义 | `--up-ok` / `--up-warn` / `--up-danger` | `#0f9d58` / `#b45309` / `#c0392b` | 成功/提醒/危险（仅语义色） |
| 圆角 | `--up-r-sm` / `--up-r-md` / `--up-r-lg` / `--up-r-pill` | `6px` / `10px` / `14px` / `999px` | 控件/卡片/面板/胶囊 |
| 间距 | `--up-sp-1..7` | `4/8/12/16/20/24/32px` | 沿用 7 级，不加第 8 级 |
| 字号 | `--up-fs-ui` / `--up-fs-meta` / `--up-fs-micro` | `13.5px` / `12.5px` / `11.5px` | 界面/元信息/微标 |
| 动效 | `--up-dur-fast` / `--up-dur` / `--up-dur-slow` / `--up-ease` | `120ms` / `180ms` / `200ms` / `cubic-bezier(.2,.8,.2,1)` | 只用于 hover/focus/展开/抽屉；`prefers-reduced-motion` 与 `[data-motion="system"]` 下全部压成 0ms |
| 阴影 | `--up-shadow-1` / `--up-shadow-2` | `0 1px 2px rgba(16,24,40,.04),0 1px 3px rgba(16,24,40,.06)` / `0 8px 24px rgba(16,24,40,.10)` | 卡片/浮层 |
| 焦点 | `--up-focus` | `0 0 0 3px rgba(61,82,150,.18)` | `:focus-visible` 统一焦点环 |

### 3.2 动效纪律

- 只做 4 类过渡：按钮/链接/页签 hover 与 active（120ms）、菜单/下拉展开（120–180ms opacity+translateY 2px）、抽屉/面板滑入（180–200ms）、焦点环（120ms）。
- 不做：页面转场、骨架屏动画、列表错位动画、无限循环装饰动画（既有进度条纹除外）。
- 所有新增过渡必须带 `@media (prefers-reduced-motion: reduce)` 与 `.dw[data-motion="system"]` 兜底。

### 3.3 组件清单（复用优先，新增仅 3 个纯函数模块 + 1 个样式层）

| 组件/模块 | 归属 | 本轮动作 |
|---|---|---|
| `upgrade.css`（新增） | A0 | W0 设计 token、过渡、焦点环、页签横向滚动、移动端隐藏左栏；W1/W3/W4 仅追加本波修复规则（每波独立段落，带波次注释） |
| `src/userError.js`（新增） | A0 | 统一错误人话：`humanizeStatus(status, detail, fallback)` / `humanizeError(err, fallback)`；5xx→「服务暂时不可用，请稍后重试」，网络异常→「网络连接中断，请检查网络后重试」，401→「登录已过期，请重新登录」，技术串（Traceback/HTTP xxx/Internal Server Error/堆栈/英文异常）不直出；4xx 业务短句保留 |
| `src/pageLabel.js`（新增） | A0 | `pageLabel(page)`：仅当 `Number.isFinite(Number(page)) && Number(page) > 0` 才返回「第 X 页」，否则返回 `''`；供目录/CiteChip/诊断/素材文案统一调用 |
| `src/upgradeContext.js`（新增） | A0 | 块管理上下文（当前 taskId / filename / 来源路由），sessionStorage 持久化；不读写 `location.hash`（契约 §0.5） |
| `EmptyState.vue` / `HonestNote.vue` / `AiBadge.vue` / `Icon.vue` | D | 复用，不改形状 |
| `AgentChat.vue` / `AskDiagnostics.vue` / `ChunkAdminPanel.vue` / `VisionJobsPanel.vue` / `MaterialCard.vue` | D | 按波次做行为与文案修复 |
| `ReadView.vue` / `WriteView.vue` / `App.vue` | A0（共享文件锁） | 串行修改；D 若需改动，提交 diff 提案由 A0 落地 |
| `style.css` | 冻结 | 不修改；所有覆盖放 `upgrade.css`（同权重后加载生效，必要时用 `.dw .x` 提高一级选择器） |

---

## 4. 五波边界

| 波次 | 主题 | 范围（做） | 明确不做 | 退出门槛 |
|---|---|---|---|---|
| **W0** | 设计系统基础层 | `upgrade.css` token/过渡/焦点环/页签滚动/移动端隐藏左栏；`userError.js` 接入 `auth.js`、`weknoraApi.js`、`weknoraText.js`；`App.vue` Esc 关菜单；`main.js` 引入 upgrade 层 | 不改任何页面业务逻辑；不改路由；不改 store 数据结构 | 前端全量测试绿、build 成功、`style.css` diff 空、四档截图（库/阅读/写作） |
| **W1** | 阅读 + 块管理 | 右栏导读/术语裁切修复；助手宽度按视口 clamp + ≤1099 隐藏无效分隔条；阅读页「块管理」携带当前文献（taskId+文件名）到 `#/weknora`，块管理页自动带入文档编号并显示「当前文献」；返回按来源回 `#/read/:taskId`；块管理「本页 N 块 + 还有下一页/已到末页」与空态提示按钮名；目录只计可跳转条目；阅读页任务详情/理解层失败给错误态+重试；块管理/视觉任务 5xx 不直出原文 | 不新增后端端点、不改 `/api/chunks` 契约；不伪造 total；不改块编辑/回滚语义 | 测试绿、build 成功、块管理上下文用例、四档截图（阅读/块管理） |
| **W2** | 问答 + 证据 | `useAgent` 错误人话化（5xx/网络/异常，4xx 业务短句保留）；AgentChat 空态快捷问题真正可提交；轨迹页 Q 序号按用户消息计数；thinking-only 不显示「过程 0 步」；`AskDiagnostics` 空 trigger 显示 `—`、页码走 `pageLabel`；问答空态/失败态可重试 | 不改 SSE 事件与 `/api/agent/chat*` 契约；不改步数口径（既有「过程 N 步」测试保留） | 测试绿、build 成功、四档截图（问答/轨迹/诊断） |
| **W3** | 写作 + 素材 | 手机写作页三档「素材」映射到助手素材页签（修死选择器空白）；1024–1099 助手抽屉加关闭键 + Esc 关闭；「过程」页签渲染会话日志与空态；素材页签筛选态计数「本筛选 X / 共 Y」；素材错误与空态互斥；「去读懂一篇」→ `#/read`；素材卡/出处芯片/版本 `<pre>` 溢出修复；素材页码 null 走 `pageLabel`；导出菜单 Esc/点外关闭 | 不改草稿/引文/版本接口；不改 `WriteEditor` 编辑器行为；不改保存防抖 | 测试绿、build 成功、四档截图（写作三档/素材/版本/过程） |
| **W4** | 文献库 + 个人中心 + 后台 | 文献库顶部计数与网格口径一致（可读/含进行中分列），网格空态区分「进行中」与「筛选空」并用 `EmptyState`；集合/标签/读懂/记忆/回收站/后台错误态与空态互斥 + 重试；个人中心吊销会话后总数同步、文案改「有效登录会话」、错误与列表并存、空态出口；手机端集合行操作与个人中心数据三列换行；`ReadHomeView` 错误态 | 不改接口；不改账户/会话后端语义；不改管理后台权限逻辑 | 测试绿、build 成功、四档截图（库/集合/个人中心/后台） |

---

## 5. 21 项问题登记表（用户口径 → 源码证据 → 波次 → 验收）

> 编号 F-01..F-21；「B-xx / C-xx」为只读审计清单编号（§7）。验收统一含：对应 vitest 用例 + 四档截图目检 + 全量测试/构建。

| # | 类别 | 现象（源码位置） | 波次 | 修复要点 | 验收 |
|---|---|---|---|---|---|
| F-01 | 右栏裁切 | 阅读页右栏切「导读/术语」后内容被裁、不能滚（`.tabbody:has(.agent-pane)` 命中隐藏页签；style.css:3707） | W1 | upgrade.css 限定当前页签或恢复非 ask 页签滚动/内边距 | 用例 + 截图 |
| F-02 | 右栏裁切 | 助手拖到 760 后缩窗不回落，正文被挤到 ~74px；1024–1099 仍显示无效分隔条（ReadView.vue:636-650） | W1 | 初始化/`resize` 按可用宽 clamp；≤1099 隐藏 `.splitter` | 用例 + 截图 |
| F-03 | 右栏裁切 | 写作页右栏 6 页签在 340px 下「版本」被裁（AssistPane.vue:21-33；style.css:4131） | W3 | `.tabs` 横向可滚、不换行、不裁切 | 用例 + 截图 |
| F-04 | 素材写作溢出 | 素材卡/出处芯片长文件名、长 URL 顶出窄栏（style.css:1920 选择器对应 DOM 已不存在） | W3 | 全局 `.cite-chip/.cite-src` 可缩可断行；`.mat-*` 断词 | 用例 + 截图 |
| F-05 | 素材写作溢出 | 版本预览 `<pre class="wr-verbody">` 无 `pre-wrap` 横向溢出 | W3 | 补 `.wr-versions` 段样式（`pre-wrap` + `anywhere` + 滚动） | 用例 + 截图 |
| F-06 | 素材写作溢出 | 手机 <1024 点写作页「素材」档整片空白（`.wr-pane-materials .wr-materials` 无此节点；WriteView.vue:6-10） | W3 | 素材档映射到助手素材页签；删死选择器 | 用例 + 截图 |
| F-07 | 块管理丢上下文 | 阅读页 `goWeKnora()` 只 `navigate('weknora')`；WeKnoraView 要手输编号（ReadView.vue:785；WeKnoraView.vue:88-110） | W1 | `upgradeContext` 带 taskId/filename；自动带入并回显当前文献 | 用例 + 截图 |
| F-08 | 块管理丢上下文 | 块管理「← 我的论文」固定回库页；未指定文档只有一行说明无出口（WeKnoraView.vue:44） | W1 | 有来源回 `#/read/:taskId`；无文档给「用当前文献打开」/最近文献出口 | 用例 + 截图 |
| F-09 | 计数矛盾 | 块管理「共 N 块」实为当前页（limit 20）；空态提示点不存在的「加载」（ChunkAdminPanel.vue:79,15-17） | W1 | 改「本页 N 块」+ 下一页/末页提示；提示改「应用文档编号」 | 用例 + 截图 |
| F-10 | 计数矛盾 | 目录「目录 · N 节」含 `blockId=null` 不可跳条目（ReadView.vue:104,305） | W1 | 只计可跳条目，必要时注明「M 条暂不能跳转」 | 用例 |
| F-11 | 计数矛盾 | 写作素材页签筛选态显示筛选数不标口径；待删先扣数（WriteView.vue:231,1270-1279） | W3 | 筛选态「本筛选 X / 共 Y」；待删单独标注 | 用例 |
| F-12 | 计数矛盾 | 文献库顶部 `N 篇` 含进行中任务，网格 `taskCards` 排除；空态无条件让清筛选（LibraryView.vue:116-129,311-316） | W4 | 口径分列；空态区分进行中/筛选空；仅筛选时给清除出口 | 用例 + 截图 |
| F-13 | 计数矛盾 | 个人中心吊销会话后 `sessionsTotal` 不减；「在线」实为 30 天有效会话；错误替换整表（MeView.vue:79-85,485-491） | W4 | 吊销后同步总数/重拉；文案改「有效登录会话」；错误与列表并存 | 用例 |
| F-14 | null 页 | 页码 null/NaN 显示「第 null/NaN 页」（CiteChip.vue:58-63；ReadView 目录 `item.page+1`；AskDiagnostics） | W1（helper）/W2/W3 接入 | `pageLabel(page)` 统一；非法值不渲染页码 | 用例 |
| F-15 | null 页 | 素材插入引文/回原文 toast「第 null 页」；诊断 `trigger \|\| 'null'` 字面 null（useWrite.js:426,480,493；AskDiagnostics.vue:448） | W2/W3 | 走 `sourceLabel` / `pageLabel`；空 trigger 显示 `—` | 用例 |
| F-16 | 内部报错 | 全局 `HTTP 500`、后端 `detail` 原文、`Failed to fetch` 直出（auth.js:39-46；useAgent.js:198,214；useReader.js:784,1129；useWrite.js；useLibrary.js） | W0 helper / W2/W3/W4 接入 | `userError.js` 统一人话；技术细节只进 `console.warn`/诊断折叠 | 用例 |
| F-17 | 内部报错 | 块管理/视觉任务 `errorText` 追加 `error_code`、`selectedJob.error_message` 原文上屏（weknoraText.js:112-124；VisionJobsPanel.vue:270） | W1 | 5xx 一律人话；4xx 已知 code 保留中文标签；`error_message` 只进折叠排查区 | 用例 |
| F-18 | 菜单 Esc | 账号/阅读 mode·dl·more·dual/写作 wrDrafts·wrNew·导出/模型下拉/确认框不能 Esc 关闭、点外不关、焦点不还（App.vue:612-621 等） | W0 | App 全局 Esc→`closeMenus()`；各局部菜单接 Esc/点外；关闭还焦点 | 用例 |
| F-19 | 空状态 | 写作「过程」页签空白无空态；素材失败与「还没有素材卡」并存；「去读懂一篇」落库页（WriteView.vue:418-419,250-267,1743） | W3 | 过程页签渲染日志/空态；错误与空态互斥；`goRead`→`readHome` | 用例 |
| F-20 | 空状态 | 集合/标签/读懂/阅读/记忆/回收站/后台错误与空态不分、无重试；问答空态快捷问题无响应；个人中心会话空态无出口 | W4（问答部分 W2） | 错误态与空态互斥 + 重试；AgentChat 快捷问题内部提交；MeView 用 `EmptyState` | 用例 + 截图 |
| F-21 | 移动端三栏 | ① <720 左栏与底部标签栏并存（App.vue:751-753）；② 写作 1024–1099 抽屉盖住开关、无关闭键、Esc 关不掉（WriteView.vue:66,1446）；③ 手机集合行操作/个人中心三列溢出（CollectionsView.vue:57-119；MeView.vue:125-133） | W0 / W3 / W4 | ① upgrade.css <720 隐藏 `.rail` 并让布局占满；② 抽屉加关闭键 + Esc；③ 移动端换行/单列 | 用例 + 四档截图 |

计数自洽：右栏裁切 3（F-01..03）+ 素材写作溢出 3（F-04..06）+ 块管理丢上下文 2（F-07..08）+ 计数矛盾 5（F-09..13）+ null 页 2（F-14..15）+ 内部报错 2（F-16..17）+ 菜单 Esc 1（F-18）+ 空状态 2（F-19..20）+ 移动端三栏 1（F-21）= **21**。

---

## 6. Ownership 与共享文件串行裁决

| 角色 | 可写范围 | 只读范围 | 约束 |
|---|---|---|---|
| **A0 总控** | `frontend-upgrade-plan.md`、`frontend/src/upgrade.css`、`frontend/src/userError.js`、`frontend/src/pageLabel.js`、`frontend/src/upgradeContext.js`、`frontend/src/main.js`、`App.vue`、`ReadView.vue`、`WriteView.vue`、`router.js`、`auth.js`、`docs/weknora/frontend-*` | 全部 | 每波独立提交；合并/回滚裁决 |
| **D 交付组** | `frontend/src/components/*`（除共享文件）、`frontend/src/views/*`（除 ReadView/WriteView）、`frontend/src/stores/*`、`weknoraApi.js`、`weknoraText.js`、`agentResult.js`、`askDiagnostics.js`、`materialsText.js`、`frontend/tests/*` | `App.vue` / `ReadView.vue` / `WriteView.vue` / `style.css`（只读，提 diff 提案） | 不碰共享文件；不改契约；每波提交前自跑相关测试 |
| **B 组** | 无（只读） | 布局/视觉/响应式/空状态/null 展示 | 只读清单（§7.1）纳入本计划；不改任何文件 |
| **C 组** | 无（只读） | 交互/状态/文案语义 | 只读清单（§7.2）纳入本计划；不改任何文件 |

**共享文件锁（串行裁决）**：
1. `App.vue`、`style.css`、`ReadView.vue`、`WriteView.vue` 同一时刻只允许一个写者；本轮四者全部由 A0 持有，D 组不直接改。
2. 波次顺序固定 W0 → W1 → W2 → W3 → W4；上一波未通过退出门槛（测试/构建/截图）不进入下一波。
3. 每波改动只落本波文件；发现跨波问题记入下一波 backlog，不顺手改。
4. `style.css` 冻结；任何覆盖必须写进 `upgrade.css` 并带 `.dw` 前缀与波次注释（如 `/* [UP-W1] ... */`）。
5. 提交前核对：`git diff --name-only` 不含红线文件；`git diff -- frontend/src/style.css` 为空。
6. 冲突/回滚：每波一个独立提交；回滚 = `git revert <wave-sha>`（不 force-push、不重写历史）；若 upgrade 层导致不可控回归，删除 `main.js` 引入 + 删除 `upgrade.css` 即可整体降级。

---

## 7. B / C 只读清单（纳入计划）

### 7.1 B 组只读清单（布局/视觉/响应式/空状态/null）

| 编号 | 摘要 | 映射 |
|---|---|---|
| B-01 | 手机写作页「素材」档空白（死 `.wr-materials` 选择器） | F-06 |
| B-02 | 阅读页右栏导读/术语被 `.tabbody:has(.agent-pane)` 裁切不可滚 | F-01 |
| B-03 | <720 手机仍渲染 58px 左栏 + 底部标签栏双导航 | F-21① |
| B-04 | 写作 1024–1099 助手抽屉盖住开关、无关闭键、Esc 关不掉 | F-21② |
| B-05 | 阅读页助手拖宽不随视口回收；1024–1099 无效分隔条 | F-02 |
| B-06 | 写作右栏 6 页签 340px 裁掉「版本」 | F-03 |
| B-07 | 集合/标签/素材/记忆/回收站/后台错误态与空态并存、无重试 | F-20 |
| B-08 | 读懂页/阅读页任务详情失败仍显示「还没有文献/没有可读段落」 | F-20 / W1 |
| B-09 | 写作「过程」页签空白（`sessionLog` 落在不可达 `v-else`） | F-19 |
| B-10 | 素材卡/出处芯片长文件名溢出（旧 `.wr-materials` 覆盖失效） | F-04 |
| B-11 | 版本预览 `<pre>` 无样式横向溢出 | F-05 |
| B-12 | 素材 `page` 为 null 时 toast 显示「第 null 页」 | F-15 |
| B-13 | 诊断 `trigger \|\| 'null'` 字面 null；页码 NaN/null | F-14 / F-15 |
| B-14 | 手机集合行操作、个人中心数据三列横向溢出 | F-21③ |

### 7.2 C 组只读清单（交互/状态/文案语义）

| 编号 | 摘要 | 映射 |
|---|---|---|
| C-01 | 阅读页→块管理不带上下文；返回固定回库页 | F-07 / F-08 |
| C-02 | auth/stores 把 `HTTP xxx`、`detail`、`Failed to fetch` 直出 | F-16 |
| C-03 | `useAgent` 问答/设置失败直出 `HTTP xxx`/`detail` | F-16 / W2 |
| C-04 | 块管理/视觉任务 `errorText` 追加 error_code、`error_message` 原文 | F-17 |
| C-05 | 导读/术语/翻译失败/改译文失败直出后端 detail | F-16 / W1 |
| C-06 | 块管理「共 N 块」= 当前页；空态提示不存在的「加载」 | F-09 |
| C-07 | AgentChat 步数口径（保留既有「过程 N 步」）；轨迹 Q 序号按消息下标 | W2（只修 Q 序号与 thinking-only） |
| C-08 | 目录「N 节」含不可跳条目 | F-10 |
| C-09 | 写作素材页签筛选态计数与总数打架 / 待删扣数 | F-11 |
| C-10 | 素材失败与空态并存；「去读懂一篇」落库页 | F-19 |
| C-11 | 个人中心吊销会话后总数不减；「在线」口径；错误替换整表 | F-13 |
| C-12 | 文献库顶部总数含进行中任务但网格排除；空态无差别让清筛选 | F-12 |
| C-13 | 菜单/弹层 Esc、点外、焦点归还缺失 | F-18 |
| C-14 | 问答快捷问题无响应；块管理无文档无出口；个人中心空态无动作 | F-20 / F-08 |

---

## 8. 验收矩阵

### 8.1 每波通用门禁

| 检查 | 命令（在集成 worktree 下） | 门槛 |
|---|---|---|
| 前端全量测试 | `cd frontend && npx vitest run` | 全绿，用例数 ≥ 884（只增不减，除非交付单说明） |
| 前端构建 | `cd frontend && npx vite build` | 退出码 0，无新增警告级错误 |
| CSS token 体检 | 含在 vitest `tests/css-tokens.test.js` | 无未定义 token；`--sp-8` 不出现 |
| 红线扫描 | `git diff --name-only <base>..HEAD` + `git diff -- frontend/src/style.css` | 不含 engine/test_agent_core/翻译 OCR/契约文件；style.css diff 空 |
| 主库哈希 | `sha256sum backend/data/docwise.db` | 与基线 `100e9921…` 一致 |
| 泄漏扫描 | `python backend/scripts/scan_secrets.py --repo .` | 0 命中 |
| 四档截图 | `tools/shoot.mjs`：1600×1000 / 1280×900 / 1024×800 / 390×844 | 每波涉及页面 4 档齐全，无裁切/横向溢出/控制台错误 |

### 8.2 分波验收项

| 波次 | 必过用例（新增/既有） | 四档截图页面 | 独立提交 |
|---|---|---|---|
| W0 | `upgrade-w0.test.js`（token 定义、过渡时长 120–200ms、reduced-motion、userError 映射、Esc 关菜单、<720 隐藏 rail、style.css 未改） | 库页、阅读页、写作页 | `feat(frontend): W0 设计系统升级层` |
| W1 | `upgrade-w1.test.js`（右栏滚动规则、splitter clamp、块管理上下文、块计数文案、目录计数、pageLabel） | 阅读页（问答/导读/术语）、块管理页 | `feat(frontend): W1 阅读与块管理` |
| W2 | `upgrade-w2.test.js`（快捷问题提交、轨迹 Q 序号、thinking-only 不显示 0 步、诊断 `—`、错误人话） | 阅读页问答/轨迹/诊断 | `feat(frontend): W2 问答与证据` |
| W3 | `upgrade-w3.test.js`（三档切换、抽屉关闭键/Esc、过程页签、素材计数、错误/空态互斥、goRead、溢出规则） | 写作页（三档/素材/过程/版本/1024 抽屉） | `feat(frontend): W3 写作与素材` |
| W4 | `upgrade-w4.test.js`（文献库计数口径、错误态互斥、会话总数、移动端规则） | 库页、集合、个人中心、后台 | `feat(frontend): W4 文献库个人中心后台` |

### 8.3 截图目录（仓库内，按波次）

`docs/weknora/screenshots/frontend-upgrade/W0|W1|W2|W3|W4/<name>-<width>.png`，由 `tools/shoot.mjs` 生成（后端用**主库只读副本** + 构建产物同源托管，不触碰主库）。

---

## 9. 风险与回滚

| 风险 | 影响 | 缓解 | 回滚 |
|---|---|---|---|
| upgrade.css 覆盖优先级不够（旧规则更具体） | 修复不生效 | 每波截图目检 + 源码级守卫用例；必要时 `.dw.dw` 提权 | 调整选择器；无数据影响 |
| upgrade.css 影响既有页面视觉 | 回归 | 只用 `.dw` 前缀 + 浅色 token；四档截图对比 | `git revert <wave>`；或删 `main.js` 引入 + 删 `upgrade.css` |
| 错误人话化误伤 4xx 业务提示 | 用户看不到具体原因 | 4xx 短中文 detail 保留；仅拦 5xx/网络/技术串 | `git revert` 对应波次 |
| 块管理上下文用 sessionStorage | 刷新后仍在、换文献覆盖 | 仅存 taskId/filename/from；进入 `#/weknora` 无上下文时保持手输 | 清 sessionStorage 键 `docwise_upgrade_ctx` |
| 改动共享文件（ReadView/WriteView/App） | 冲突面大 | 串行单写者；每波独立提交；先测后合 | 逐波 revert |
| 改断言被误读为「改测试凑绿」 | 可信度 | 交付单逐条列明原断言/新断言/原因；优先不改断言 | — |

**总体回滚**：`git revert <W4> <W3> <W2> <W1> <W0>`（按逆序）；无数据库迁移、无配置开关、无远端强推。

---

## 10. 交付物

1. 本计划：`frontend-upgrade-plan.md`（仓库根，另存 `docs/weknora/frontend-upgrade-plan.md` 同内容）
2. 每波提交：W0–W4 各一个独立提交（见 §8.2）
3. 逐波验收记录：`docs/weknora/frontend-upgrade-acceptance.md`（每波 SHA/文件/测试/构建/截图/风险/回滚）
4. 最终交付报告：`docs/weknora/frontend-upgrade-delivery.md`（含 SHA/文件/测试/截图/风险/回滚/未做清单）
5. 截图：`docs/weknora/screenshots/frontend-upgrade/`
6. 新增测试：`frontend/tests/upgrade-w0..w4.test.js`
