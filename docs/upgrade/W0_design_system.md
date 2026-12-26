# 前端升级 · W0 设计系统与基础布局（UPG-W0）

> 基线：`refactor/weknora-agent-integration` @ `b22b5a4`（交付单；代码 `bec1fe3`，W4.7 300 题 271/300 = 90.33%，表格 26/26）。
> 分支：`refactor/weknora-platform`（D 前端主攻）。本波只做 **W0**，等 A 验收后再进 W1。
> 约束：不改接口契约 / SSE；不动 `engine/`、`test_agent_core`、翻译 / OCR；**不硬改 `style.css`**；
> 不合并 main、不迁库、不切开关、不删数据、不泄漏 Key。

## 一、W0 目标与对应问题

| 21 项问题（本波覆盖） | 本轮处置 | 证据 |
|---|---|---|
| 右栏裁切 | 助手整条弹性链补 `min-width: 0`；对话 / 轨迹 / 出处 / 诊断长文本 `overflow-wrap: anywhere`；对话区 `overflow-x: hidden`；表格自己横滚 | 注入 440 字符无空格长串：右栏宽仍 340、右边界 = 视口、`tabbody.scrollWidth = clientWidth` |
| 阅读页纸面横向溢出（1024 档实测 36px） | `.page` / `.page h3` / `.authors` 允许任意断行（长文件名标题不再撑宽纸面） | 1024 档 `.doc-pane` `scrollWidth 784 → clientWidth`，横向滚动条消失 |
| 素材 / 写作溢出（出处芯片顶出卡片） | `.cite-chip` 允许折行 + `.cite-src/.cite-page/.cite-quote` `min-width: 0` + `overflow-wrap: anywhere`；素材卡 / 写作页 / 右栏共用 | 390 档写作素材页、1440 档素材卡截图 |
| 移动端三栏（写作页叠栏 / 素材档白屏） | `<1024px` 一次只露一个面板（`.wr-body` 抬权重显式写三档）；「素材」= 助手栏素材页签；「助手」停在素材页签时切到对话 | 390 档：写作档 `doc=flex/helper=none`；点「素材」→ `doc=none/helper=flex` 且高亮「素材」 |
| 手机左栏占列（58px 竖栏 + 内容 + 底部标签栏） | `<720px` 左栏改**顶部横向图标条**（可横滑、隐藏滚动条、读屏保留文字），不再抢正文宽度，入口一个不丢 | 390 档 rail 高 48px、横向条 `scrollWidth 444`（有意横滑）；六页 `docOverflow=0 / clipped=0` |
| 菜单 Esc | 外壳全局 Esc **先关打开着的下拉菜单**（账号 / 更多 / 下载 / 视图 / 新建 / 草稿），无菜单再清选中；写作页导出菜单同理由本页 Esc 关；页面自己的 Esc 监听见菜单开着时让路（只关最上面一层） | 真实浏览器：打开账号菜单 `openMenus=1` → Esc → `0`；用例 `upgrade-w0.test.js` |
| 空状态 | 统一 `EmptyState` 与各页空态类（`.mats-empty` / `.kn-empty` / `.mem-empty` / `.proc-empty` / `.rh-empty`）外观（浅底 + 虚线框 + 居中）；修「导读 / 术语已生成但为空」仍谎称「正在生成…」 | 用例 `guideEmptyText/termsEmptyText` |
| 内部报错 / 报错人话化（基础层） | `upgrade/errors.js`：业务 detail 原样透出；`Failed to fetch` / `NetworkError` / `Load failed` → 「网络连不上服务，请检查网络后重试」；`Internal Server Error` / `请求失败（HTTP 5xx）` → 按状态码给人话 + 下一步。出口统一在 `auth.js`（`apiJson` / `errorMessage`）与 `weknoraApi.js`（`parseErrorBody`） | 用例 8 条（纯函数 + `apiJson` 三态） |

> 其余问题（块管理丢上下文、计数矛盾、null 页、危险操作、证据引用展示、素材写作剩余项等）按计划在 W1–W4 处理，本波未动。

## 二、升级层结构（`frontend/src/upgrade/`）

```
frontend/src/upgrade/
├── index.css    入口（main.js 最后引入：style.css → stage1.css → upgrade/index.css）
├── tokens.css   --up-* 新增 token：语义底色 / 文字三级 / 阴影三级 / 焦点环 / 动效 120–200ms / 层级 / 控件尺寸
├── base.css     基础组件：Button / Card / Chip / Seg / Tabs / 输入控件 / 焦点环 / 滚动条
├── layout.css   布局容器与响应式：右栏弹性链、长内容断行、出处芯片、纸面断行、写作页三档、手机左栏横向条
├── states.css   菜单浮层与 160ms 展开、空状态、错误 / 诚实提示、toast、减少动效
├── errors.js    报错人话化：humanizeError / humanizeStatus / humanizeHttpError
└── README.md    **基础组件规范**（token、组件口径、布局口径、验证与回滚）
```

设计口径：**浅色干净**——白面 + 细边 + 极浅阴影；强调色只给主操作与选中态；交互过渡统一 120–200ms
（`--up-dur-1/2/3`），不做弹跳缓动；键盘焦点 `:focus-visible` 统一描边，鼠标点击不出环；
减少动效沿用「跟随系统」偏好（`data-motion="system"`）。细则见 `frontend/src/upgrade/README.md`。

## 三、改动清单（代码）

| 文件 | 改动 | 说明 |
|---|---|---|
| `frontend/src/upgrade/*`（新增 7 个文件） | 样式层 + 规范 + errors.js | 本波主体 |
| `frontend/src/main.js` | 追加 `import './upgrade/index.css'` | 最后引入；回滚删这一行 |
| `frontend/src/auth.js` | `errorMessage` 走 `humanizeHttpError`；`apiJson` 包住网络异常与非 JSON 响应 | 业务 detail 不变 |
| `frontend/src/weknoraApi.js` | `parseErrorBody` 走 `humanizeError` | 业务 detail / error_code 不变 |
| `frontend/src/App.vue` | 全局 Esc：`openMenu` 非空先 `closeMenus()` 并返回 | 只关最上面一层 |
| `frontend/src/views/WriteView.vue` | 窄屏三档 `switchPane()`（素材→助手栏素材页签；助手→非素材页签）；Esc 关导出菜单、菜单开着时不误关校对抽屉 | 修「素材档白屏」 |
| `frontend/src/views/ReadView.vue` | Esc 关助手抽屉前检查 `openMenu` 为空 | 修「一按 Esc 关两层」 |
| `frontend/src/stores/useReader.js` | `guideEmptyText` / `termsEmptyText` 区分「未译完 / 正在生成 / 已生成但为空」 | 空态说真话 |
| `frontend/tests/upgrade-w0.test.js`（新增） | 19 条守卫 | 入口顺序 / token / 动效时长 / 布局规则 / 写作三档 / 空态 / Esc / 报错人话化 |

**未动**：`frontend/src/style.css`（0 字节改动）、契约 / SSE、`engine/`、`test_agent_core`、翻译 / OCR、数据库、开关。

## 四、验证

- 前端单测：**71 files / 902 passed**（基线 70 / 884，+19 条守卫）。
- 构建：`npx vite build` 成功。
- 四档截图（1440×900 / 1024×768 / 768×1024 / 390×844，库页 / 阅读页 / 写作页）：
  `docs/upgrade/screenshots/w0_{lib,read,write}_{1440,1024,768,390}.png` + `w0_write_materials_390.png`（手机素材档）。
- 真实浏览器量测（无头 Chrome + 只读 mock API，不连真库）：
  - 4 档 × 6 页（库 / 阅读 / 写作 / 块管理 / 素材 / 我的）：**文档级横向溢出 0、被裁元素 0、意外横向滚动 0**
    （390 档仅左栏横向图标条 `scrollWidth 444 > 390`，为有意横滑）；
  - 1024 档阅读页 `.doc-pane` 横向滚动修复：`scrollWidth 784 → clientWidth`（原 36px 溢出消失）；
  - 右栏注入 440 字符无空格长串：`.assist` 宽 340、右边界 = 1440、`tabbody.scrollWidth = clientWidth`；
  - 390 档写作页：写作档 `doc=flex / helper=none`；点「素材」→ `doc=none / helper=flex`、高亮「素材」、素材页签激活；
  - 菜单 Esc：打开账号菜单 1 个 → Esc → 0 个。

## 五、回滚

- 样式层：去掉 `frontend/src/main.js` 里 `import './upgrade/index.css'` 一行，删除 `frontend/src/upgrade/`。
- 行为修复：按本波单个提交回退（`App.vue` Esc / `WriteView.vue` 三档 / `useReader.js` 空态文案 / `auth.js` + `weknoraApi.js` 人话化）。
- 本波无数据变更、无迁移、无开关切换。

## 六、下一步（等 A 验收）

- **W1 阅读块管理**：块管理带入当前文献上下文（从阅读页进入自动带文档号 + 返回阅读页）、
  块列表计数口径（当前页 vs 总数）、块详情空态 / 错误人话、危险操作（归档 / 回滚）二次确认。
- **W2 问答证据**：证据 / 引用展示（第 X 页 ·「这一句…」）、计数一致、null 页、报错人话化页面层落地。
- **W3 写作素材**：素材卡 / 写作页剩余溢出、引文与参考文献展示、危险操作（清空引文等）确认。
- **W4 文献库 / 个人中心 / 后台**：危险操作确认、计数、空状态与响应式收尾。
