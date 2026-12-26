# 升级层 · 基础组件规范（UPG-W0）

> 位置：`frontend/src/upgrade/`。在 `main.js` 里**最后**引入（`style.css` → `stage1.css` → `upgrade/index.css`）。
> **不改 `style.css`**：升级层只做「同权重靠后 / 更具体」的覆盖；回滚 = 去掉 `main.js` 里那一行 import。

## 一、文件分工

| 文件 | 管什么 | 不管什么 |
|---|---|---|
| `tokens.css` | `--up-*` 新增 token（语义底色、文字三级、阴影三级、焦点环、动效 120–200ms、层级、控件高度） | 不重定义已有的 `--accent / --surface / --line / --fs-* / --sp-* / --r-*` |
| `base.css` | 基础组件：Button / Card / Chip / Seg / Tabs / 输入控件 / 焦点环 / 滚动条 | 不改组件自己的 scoped 排版 |
| `layout.css` | 布局容器与响应式：右栏弹性链、长内容断行、出处芯片折行、手机顶栏、写作页三档切换、手机左栏横向条 | 不重排页面内部业务布局 |
| `states.css` | 菜单浮层、空状态、错误 / 诚实提示、toast、减少动效 | 不改状态机 / 不改文案 |
| `errors.js` | 报错人话化：`humanizeError` / `humanizeStatus` / `humanizeHttpError` | 不吞业务 detail、不替用户猜原因 |

## 二、设计口径（浅色干净）

- **颜色**：白面（`--surface`）+ 细边（`--line`）+ 极浅阴影（`--up-shadow-1`）；强调色 `--accent` 只给主操作与选中态。
- **语义色**：文字一律 `-ink` 版（`--danger-ink` / `--warn-ink` / `--ok-ink`），原色只做边 / 底 / 图标。
- **字号**：沿用 `--fs-*` 9 级与 `--lh-body`；升级层不新增字号。
- **圆角**：`--r-sm 6 / --r-md 10 / --r-lg 14`；按钮 8px（小号 7px），菜单 10px，空态框 14px。
- **阴影**：`--up-shadow-1`（卡片）/ `2`（菜单、抽屉）/ `3`（弹窗、toast）。
- **动效**：**只用 120–200ms**（`--up-dur-1/2/3`）+ `--up-ease`；不做弹跳；hover 只变颜色 / 边框 / 极轻位移。
- **减少动效**：只在 `data-motion="system"` 且系统 `prefers-reduced-motion: reduce` 时压掉（与既有偏好一致）。

## 三、基础组件规范

### Button（`.btn`）

| 变体 | 用途 | 关键样式 |
|---|---|---|
| `.btn` | 次要操作 | 白底 + `--line` 边；hover 边加深、底 `--surface-2` |
| `.btn.primary` | 一屏一个主操作 | `--accent` 底 + 白字；hover `--accent-hi`；active `--accent-press` |
| `.btn.danger` | 破坏性操作（删除 / 清空） | `--danger` 底 + 白字；hover `--danger-ink` |
| `.btn.ghost` | 顶栏 / 工具条 / 菜单触发 | 透明底；hover `--hover` 底 |
| `.btn.sm` | 紧凑位置（卡片操作、工具条） | 高 28px；≤1023px 手机顶栏 `.ptop .btn` 仍保持 44px 触控下限 |

- 键盘焦点：`:focus-visible` 2px `--accent` 描边 + 2px 偏移；鼠标点击不出环。
- 禁用：`opacity .55` + `cursor: not-allowed`，无阴影无位移。

### Card（`.card`）

- 白面、`--line` 边、`--r-lg`、`--up-shadow-1`；卡片内边距沿用各页既有（通常 20px）。

### Menu（`.menu` / `.menu-wrap`）

- 浮层：白底 + `--up-shadow-2` + `--r-md`；展开 `up-menu-in` 160ms 淡入 + 4px 上移。
- 菜单项：高 ≥32px、圆角 `--r-sm`、hover `--surface-3`；破坏项用 `.danger`（`--danger-ink` + `--up-danger-bg`）。
- **Esc 只关最上面一层**：由外壳 `App.vue` 的全局监听统一关 `openMenu`；页面自己的 Esc 监听（校对抽屉 / 助手抽屉）见到 `openMenu` 非空时让路。写作页的导出菜单由本页 Esc 监听关闭。
- ≤520px 菜单 `min-width: min(260px, calc(100vw - 32px))`，不顶出屏幕。

### 输入控件

- 升级层只统一圆角与焦点环：`border-color: --accent-line` + `box-shadow: --up-ring`；无边框控件（标题、编辑器、助手输入框）不重复加环。
- 边框颜色 / 高度由各组件自己定（升级层不覆盖）。

### 空状态（`EmptyState.vue` 与页面空态类）

- 两种变体（既有约定，不变）：`empty` 真空 → 主按钮动作；`filtered` 筛空 → 清除筛选出口；禁止「暂无数据」。
- 统一外观（升级层）：浅底 `--surface-2` + 1px 虚线 `--up-line-strong` + `--r-lg` + 居中；标题 15px/600，说明 ≤46ch 次要色，动作按钮居中排。
- 页面里既有的零散空态类（`.mats-empty` / `.kn-empty` / `.mem-empty` / `.proc-empty` / `.rh-empty`）对齐同一外观，模板不用改。

### 错误与诚实提示

- 错误：`--up-danger-bg` 底 + 浅红边 + `--danger-ink` 字（`.fail-card` / `.wk-error` / `.mat-saveerr` / `.pg-edit-error`）。
- 诚实提示：中性灰 `--unknown`，不用红黄。
- **报错人话化**（`errors.js`）：
  - 业务 detail（中文原因）原样透出；
  - 网络层异常（`Failed to fetch` / `NetworkError` / `Load failed` …）→「网络连不上服务，请检查网络后重试」；
  - `Internal Server Error` 等英文技术短语 / `请求失败（HTTP 5xx）` → 按状态码给人话 + 下一步；
  - 出口统一在 `auth.js`（`apiJson` / `errorMessage`）与 `weknoraApi.js`（`parseErrorBody`），页面层拿到的 `err.message` 已经是人话。

### Toast（`.toast`）

- 深色胶囊 + `--up-shadow-3`，`up-toast-in` 160ms 上浮；手机带标签栏时自动让开 `--tabbar-h + 安全区`。

## 四、布局与响应式口径

- **可伸缩链**一律补 `min-width: 0`（`.dw-main > section` / `.reader-body` / `.doc-pane` / 右栏助手整条链）。
- **长内容断行**：右栏对话 / 轨迹 / 出处 / 诊断、`.cite-chip`（含 `.cite-src` / `.cite-page` / `.cite-quote`）、素材卡正文统一 `overflow-wrap: anywhere`。
- **右栏**：`.assist { min-width: 0; max-width: 100% }`，对话区只纵向滚（`overflow-x: hidden`）；矩阵 / 表格自己横滚（`overflow-x: auto`）。
- **顶栏**：文件名允许省略（`min-width: 0` + `text-overflow: ellipsis`），不挤掉按钮；≤1023px 保留 44px 触控下限。
- **写作页 <1024px**：三档切换一次只露一个面板（`写作` / `助手`；`素材` = 助手栏的素材页签），修复 `.assist-pane{display:flex}` 覆盖导致的「写作区 + 助手栏同时竖排」。
- **手机（<720px）**：左栏由竖栏改为**顶部横向图标条**（可横滑、隐藏滚动条、读屏保留文字），不再占 58px 正文宽度；底部标签栏保持 5 项。

## 五、验证与回滚

- 守卫用例：`frontend/tests/upgrade-w0.test.js`；全量 `npx vitest run` + `npx vite build`。
- 四档截图（1440 / 1024 / 768 / 390）与裁切量测见 `docs/upgrade/D_W0_delivery.md`。
- 回滚：去掉 `main.js` 的 `import './upgrade/index.css'`（样式层整层失效，行为修复随对应提交回退）。
