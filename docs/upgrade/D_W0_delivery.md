# D-W0 交付单 · 前端升级样式层与基础布局

- **状态**：✅ 已完成，**待 A 验收**（验收通过后再进 W1 阅读块管理）
- **基线**：`refactor/weknora-agent-integration` @ `b22b5a4`（代码 `bec1fe3`，W4.7 300 题 271/300 = 90.33%，表格 26/26）
- **分支**：`refactor/weknora-platform`
- **实现提交**：`0df1bc8`（feat(upgrade): D-W0 前端升级样式层与基础布局）
- **交付单提交**：本文件所在提交
- **范围**：W0 设计系统 + 基础组件规范 + 布局容器 / 响应式 / 菜单 Esc / 空状态 / 报错人话化（基础层）
- **禁区核对**：`frontend/src/style.css` **0 字节改动**；契约 / SSE 未动；`engine/`、`test_agent_core`、翻译 / OCR 未动；未合并 main、未迁库、未切开关、未删数据、未写入任何 Key。

## 一、改了什么

### 1. 新增 `frontend/src/upgrade/`（升级层，`main.js` 最后引入）

| 文件 | 内容 |
|---|---|
| `index.css` | 入口：`@import tokens → base → layout → states`；回滚删 `main.js` 一行 import |
| `tokens.css` | `--up-*`：语义底色、文字三级、阴影三级、焦点环、动效 `120/160/200ms`、层级、控件高度 |
| `base.css` | Button / Card / Chip / Seg / Tabs / 输入控件 / `:focus-visible` 焦点环 / 细滚动条（浅色干净，过渡 120–200ms） |
| `layout.css` | 右栏弹性链 `min-width: 0` + 长文本断行；出处芯片折行；纸面断行；写作页 `<1024` 三档显式显示；手机 `<720` 左栏横向图标条 |
| `states.css` | 菜单浮层 + 160ms 展开；空状态统一外观（`.empty` 与 `.mats-empty/.kn-empty/.mem-empty/.proc-empty/.rh-empty`）；错误 / 诚实提示；toast；减少动效 |
| `errors.js` | `humanizeError / humanizeStatus / humanizeHttpError`：业务 detail 原样透出，英文技术话术 / 网络异常 / HTTP 5xx 换人话 |
| `README.md` | **基础组件规范**：token 口径、组件表、布局口径、验证与回滚 |

### 2. 行为修复（7 个既有文件）

| 文件 | 修复 |
|---|---|
| `main.js` | 追加 `import './upgrade/index.css'` |
| `App.vue` | 全局 Esc：**先关下拉菜单**（`openMenu` 非空 → `closeMenus()` 并返回），无菜单再清 `selChip/pickedBlockId` |
| `views/WriteView.vue` | ① 窄屏三档 `switchPane()`：素材 → 助手栏 + 素材页签；助手 → 非素材页签（修「素材档白屏」）；② Esc 关导出菜单；菜单开着时不误关校对抽屉 |
| `views/ReadView.vue` | Esc 关助手抽屉前检查 `openMenu` 为空（只关最上面一层） |
| `stores/useReader.js` | `guideEmptyText / termsEmptyText` 区分「未译完 / 正在生成 / 已生成但为空」，不再永远显示「正在生成…」 |
| `auth.js` | `errorMessage` 走 `humanizeHttpError`；`apiJson` 包住网络异常与非 JSON 响应 |
| `weknoraApi.js` | `parseErrorBody` 走 `humanizeError`（业务 detail / error_code 不变） |

### 3. 守卫用例 `frontend/tests/upgrade-w0.test.js`（19 条）

入口顺序 / 升级文件 / `--up-*` 全部有定义 / 动效时长 120–200ms / 右栏 `min-width:0` / 对话区只纵向滚 /
出处芯片折行 / 纸面断行 / 写作页三档规则 / 手机左栏横向条 / 空态统一 / 导读术语空态说真话 /
**真实挂载 App：打开账号菜单 → Esc → 关闭** / 报错人话化 8 条（业务 detail 保留、网络异常、5xx、兜底、`apiJson` 三态）。

## 二、验证结果

| 项 | 结果 |
|---|---|
| 前端单测 `npx vitest run` | **71 files / 902 passed**（基线 70 / 884，+19 条守卫；原有用例 0 回归） |
| 前端构建 `npx vite build` | ✅ 成功 |
| 后端 | 未改动（无文件变更），未跑后端测试 |
| 四档截图 | `docs/upgrade/screenshots/`：`w0_{lib,read,write}_{1440,1024,768,390}.png`（12 张）+ `w0_write_materials_390.png` |
| 真实浏览器量测 | 无头 Chrome + 只读 mock API（不连真库、不写数据）；4 档 × 6 页（库 / 阅读 / 写作 / 块管理 / 素材 / 我的）：**文档级横向溢出 0、被裁元素 0、意外横向滚动 0**（390 档仅左栏横向图标条 `scrollWidth 444 > 390`，有意横滑） |

### 关键修复前后对照（真实浏览器量测）

| 场景 | 修前 | 修后 |
|---|---|---|
| 1024 档阅读页 `.doc-pane` 横向溢出 | `scrollWidth 784` / `clientWidth 748`（纸面标题为无空格长文件名，多出 36px 横向滚动条） | `scrollWidth = clientWidth`，横向滚动条消失 |
| 右栏注入 440 字符无空格长串 | 旧样式无 `min-width:0`：flex 项按内容宽顶出被裁 | `.assist` 宽 340、右边界 = 1440、`tabbody.scrollWidth = clientWidth` |
| 390 档写作页 | 写作区 + 助手栏**同时竖排**（`.assist-pane{display:flex}` 同权重覆盖 `<1024` 的 `display:none`）；点「素材」白屏 | 写作档 `doc=flex / helper=none`；点「素材」→ `doc=none / helper=flex`、高亮「素材」、素材页签激活 |
| 390 档左栏 | 58px 竖栏 + 内容 + 底部标签栏三列并排，正文不足 332px | 顶部横向图标条（高 48px，可横滑、隐藏滚动条、读屏保留文字），入口不丢 |
| 菜单 Esc | 菜单开着按 Esc 无反应 | 账号菜单 `openMenus=1` → Esc → `0` |
| 素材 / 写作出处芯片 | 长 arXiv 文献名把 `.cite-chip` 顶出卡片右边界 | 芯片折行、长名任意断行，卡片内收住 |

## 三、四档截图清单

| 页面 | 1440×900 | 1024×768 | 768×1024 | 390×844 |
|---|---|---|---|---|
| 库页 `/` | `w0_lib_1440.png` | `w0_lib_1024.png` | `w0_lib_768.png` | `w0_lib_390.png` |
| 阅读页 `/read/1` | `w0_read_1440.png` | `w0_read_1024.png` | `w0_read_768.png` | `w0_read_390.png` |
| 写作页 `/write` | `w0_write_1440.png` | `w0_write_1024.png` | `w0_write_768.png` | `w0_write_390.png` |
| 手机素材档（点「素材」） | — | — | — | `w0_write_materials_390.png` |

> 截图用只读 mock API（3 篇文献 / 1 篇完成态含 14 块与导读术语 / 1 篇草稿 / 2 条素材），不接触主库。

## 四、未做 / 如实记

- **W1–W4 的问题本波未动**：块管理丢上下文（从阅读页进 `#/weknora` 不带文档号、返回只回库页）、
  块列表「共 N 块」其实是当前页条数、块管理 / 视觉任务的空态与错误提示、归档 / 回滚危险操作确认、
  null 页、问答证据引用展示与计数、写作 / 素材剩余项、文献库 / 个人中心 / 后台危险操作。
- **`AdminView` 里的「暂无账号 / 暂无任务」**（Naive UI 文本，不在 `.dw` 产品形态内）未改。
- **手机左栏横向图标条**是「不丢入口」与「不再占一列」的折中：图标无文字标签（读屏有），
  需横滑才能看到「素材 / 回收站」等靠后的入口；如果 A 更希望手机完全隐藏左栏并由标签栏/库页承接入口，
  可在 W4 一起调整（本波未删任何入口）。
- 未跑后端门禁（本波无后端改动）；CI 若跑全量，预期只受前端影响。

## 五、回滚

1. 样式层整层回滚：删除 `frontend/src/main.js` 的 `import './upgrade/index.css'` 与 `frontend/src/upgrade/`。
2. 行为修复逐文件回退：`git revert 0df1bc8`（或按文件 checkout 基线 `b22b5a4`）。
3. 本波无数据库 / 迁移 / 开关 / 数据变更，回滚无需数据操作。

## 六、待 A 验收（进入 W1 的前置）

- [ ] 升级层结构与「不改 `style.css`」确认（`git show --stat 0df1bc8`：style.css 不在变更列表）。
- [ ] 四档截图与量测数字复核（可复跑：`npx vitest run`、`npx vite build`）。
- [ ] Esc 只关最上面一层、写作页窄屏三档、空态文案三处行为认可。
- [ ] 报错人话化口径认可（业务 detail 保留，仅技术话术翻译）。
- [ ] 手机左栏「顶部横向图标条」方案认可或给出替代口径（见第四节）。
- [ ] 验收通过后 → **W1 阅读块管理**（带入当前文献上下文、计数口径、空态 / 错误、危险操作确认）。
