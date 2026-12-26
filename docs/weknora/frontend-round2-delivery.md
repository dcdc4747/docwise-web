# 前端第二轮返工总控交付单（A0 · 2026-12-26）

> 基线：`refactor/weknora-agent-integration`，本轮开工前 HEAD `b09ecd0`。
> 分工落实：D 计数分支裁决合并；A0 串行单写者完成本轮集成后的剩余修复与真机验收；B/C 只读结论尚未由助手转达（见 §6 遗留）。

## 1. D 计数分支裁决

| 分支 | 裁决 | 依据 |
|---|---|---|
| `fix/frontend-rework-d-on-a`（`dba273f` + `fff43ec`，基于 `b09ecd0`） | **合并**（`--ff-only` 快进合入集成分支，集成分支 HEAD 到 `fff43ec`） | 根因修复：后端 `overview` / `smart-collections` / `collections` / `tags` 的计数 SQL 统一排除软删（`Task.deleted_at IS NULL`、`Material.deleted_at IS NULL`），与列表 `GET /api/tasks` 同口径；撤掉 A0 上一版的前端二次扣减（避免后端改完后 12 被扣成 8）。附带 4 个测试文件共 4 条新用例；端点/字段/SSE **0 改动**。 |
| `fix/frontend-rework-d`（`92cffcf`，旧分支） | **不合并**（保留分支、不删） | 与 A0 的 `99d7c95` 大量重复（右栏页签/Esc/双空态等已修过），且修改了 `upgrade-w1` / `weknora-admin` 既有测试断言，并叠了后端计数改动，会造成双写冲突。 |

**待读口径确认（A0 按契约与代码判定）**：列表 `GET /api/tasks?reading_status=todo` 明确排除归档与回收站（后端 `list_tasks` 条件），契约 `docs/contracts/api.md` 规定软删进回收站、`?trashed=1` 只看回收站。故「待读」= **可见库列表中 `reading_status=todo` 的篇数**。当前真机口径：标题「我的文献 · 12 篇」= 概况「12 篇文献」= 智能集合「待读 12」= 点待读「本筛选 12 篇」（共 12 张卡），概况块/素材同步变为 **2802 块 / 5 条素材**（不再含回收站那 4 篇与 2 条软删素材）。B 的只读结论如不同，请助手转达后再裁决微调。

**门禁（合并后集成 HEAD 复跑）**：
- 前端 **77 files / 952 passed**（`fff43ec` 时 76/943；本轮 +1 文件 `frontend-round2.test.js` 9 条，并因产品文案要求改写了 5 处**钉住内部词外露**的旧断言——逐条见 §4 说明）。
- `vite build` 成功；`dist/pdfjs/pdf.worker.min.mjs` 正常产出。
- 后端 pytest：`test_collections` + `test_overview_and_history` + `test_smart_collections` + `test_tags` **37 passed**；`test_me` **17 passed**；ruff 针对改动文件 **All checks passed**。
- 泄漏扫描 `backend/scripts/scan_secrets.py --repo .`：893 文件 / **0 命中**。

## 2. 剩余问题逐项修法与真机复验（1920×1080 与 1624×940）

真机环境：前端 5180（集成工作树 Vite dev）+ 后端 8000（运行合并后计数代码），demo 账号登录，未调用模型、未写业务数据（只点只读按钮/切页签）。

| 问题 | 修法（文件） | 1920 实测 | 1624 实测 |
|---|---|---|---|
| 窄宽 1624 右栏遮工具条 / 标题截断 | ① 校对抽屉改为从顶栏下方起（≥1024 `top:52px`，遮罩同步），不再盖住顶栏「校对检查 / 导出」；② 阅读顶栏文件名 `flex:0 1 auto + ellipsis` 防长文件名撑爆工具条、按钮不缩；写作顶栏按钮不折行（`upgrade.css`） | 顶栏底 49 < 右栏顶 52；右栏不遮工具条；文档右缘 1574 < 助手左缘 1580；校对抽屉顶 52 = 顶栏底 52，`doesNotCoverToolbar=true`，顶栏按钮均 `visible` | 顶栏右缘 1624，最后一颗按钮右缘 1606 ≤ 1624，页面横向溢出 `ovx=0`；文档右缘 1278 < 助手左缘 1284（不重叠）；校对 `doesNotCoverToolbar=true`、顶栏按钮全部可点 |
| 内部外露：WeKnora / task_blocks / 模型名 / 幂等键 / 术语实现说明 / session / p0_b / 引擎错误原文 / 测试备注 | 集中改可见文案与映射函数：`WeKnoraView`/`ChunkAdminPanel`/`VisionJobsPanel`（去掉 WeKnora v2、feature_disabled/not_migrated/vision_disabled 原文、task_blocks、模型名 `zhipu / glm-4v-flash`、「幂等键」→「请求编号（防重复提交）」、块编号 `p0_b0` 改「第 X 页 · 第 N 块」）；`ledgerText.js` 新增 `toolText`/`summaryText`/`blockPositionText`（MeView 与 ProcessView 共用），清掉 `exposure/manual-edit/model-api/text-layer` 代号、会话 `s_xxx`、摘要里的 `p0_b`、原始报错（`result.json / 退出码 / 日志尾部 / Cannot open` → 「翻译没有完成：翻译程序异常退出…」）；`MeView` 去掉 `_serialize_user / 契约 §1.2 / M2 布点 / --fs-scale` 说明、设备 UA 归成人话（Chrome/Safari/其他客户端），`stage1Status`/`Stage1ServiceStatus` 去掉 `DeepSeek JSON`/`Provider`/`阶段1` 字样；`ReadView` 术语底部实现说明改人话、段落/导读 tooltip 只给页码 | 8 类页面扫描（库、段落、术语、WeKnora、视觉、校对、个人中心台账、处理过程、后台）**全部 0 命中** | 同 8 类页面扫描 **全部 0 命中** |
| 视觉双空状态 | 沿用上轮 `LibraryView` 互斥逻辑并补真机验证：筛选到 0 条时，空态只由 `LibFilters` 的 `EmptyState` 说一次 | 筛「已读」：可见 `.empty` 1 个，额外空态卡 `0`，上传卡未弹出（截图 `02-library-filtered-1920.png`） | 同 1920（截图 `02-library-filtered-1624.png`） |
| 段落浮条遮图注且被吸顶栏裁 | 点段落产生的浮标改为**行内流** `.selchip-row`（紧跟被点段落下方，含「就这句提问」与「存为素材」），不再绝对定位盖上一段；划词浮标保留浮动但按 `.doc-pane` 可视区顶部夹位（贴顶放选区下方） | 图注下浮条 `belowCap=true`、`coversCap=false`、`coversPrev=false`、完全在视口内（截图 `03-read-para-chip-1920.png`） | 同 1920：`belowCap=true`、`coversCap=false`、`coversPrev=false`、`inPane=true` |
| 精读末尾视觉块顺序重复 | 根因：视觉块 `p0_b9001…` 页码回到前页却排在主文之后，`buildParagraphRows` 顺序插页分隔 → 文末从第 1 页再排一遍。改 `buildParagraphRows` 按页码**稳定排序**（同页内主文在前、视觉块在后），解析不出页码的留最后不编页码（`blockLabel.js`） | 页分隔共 11 页（第 1 页标题卡 + 第 2…11 页），`dupPage=false`、块页码单调（`nonMonotonicBlockPages=false`）、183 块一个不丢；尾块落回第 9–11 页 | 同 1920（11 页、无重复、`chipInline=true`） |
| 目录内滚带动正文 | `.dw .toc-list { overscroll-behavior: contain }`（`upgrade.css`） | 计算值 `overscroll-behavior-y = contain`；目录滚到底后再滚轮，正文 `scrollTop` 不变（`docBefore=20675` → `docAfter=20675`） | 计算值 `contain`；正文 `scrollTop` 不变（20754 → 20754） |
| 术语切换保留滚动位置 | `ReadView` 包一层 `onAssistTabChange`：切页签后 `nextTick` 把助手滚动容器 `scrollTop` 置 0 | 导读滚到 400 → 点术语后 `scrollTop=0` | `before:400 → after:0` |
| 素材公式符号缺失 | 素材里的数学字体字母（U+1D400–1D7FF 如 `𝐴/𝑚/𝜅`，字体缺字形显示空白/方框）做 **NFKC** 归一化为普通字母：`mathText()`（`materialsText.js`）用于素材卡正文/译文/备注、出处芯片 `quote`、写作页插入引文预览与删除提示 | 「Theorem 3.3. A m b」「定理3.3。 A m b」，全段 `hasMathUnicode=false` | 同 1920（`normalized=true`、`hasMathUnicode=false`） |
| 后台自己停用按钮外观可用 | `AdminView` 拉 `/api/auth/me` 识别当前账号，自己那行「停用」「降为用户」按钮 `:disabled="isSelf(row)"` 并给 title 说明，行内显示「当前登录」；`toggleActive`/`toggleRole` 入口也拦截并提示；后端本就有自停用/自降级 400 守卫（`admin.py`） | demo 行：重置密码 `disabled:false`（可用）、停用 `disabled:true`、降为用户 `disabled:true`（截图 `11-admin-1920.png`） | 同 1920（停用/降为用户均 `disabled:true`） |
| 待读口径 | 见 §1：合并 D 分支按列表同源口径落地 | 12 / 12 / 12 一致 | 同 1920 |

## 3. 交付物与截图

- **截图目录**：`docs/weknora/screenshots/frontend-round2/`（**22 张**，全部终版代码实拍）：
  - 11 页 × 2 档：`01-library`、`02-library-filtered`、`03-read-para-chip`、`04-read-pdf`、`05-weknora`、`06-vision`、`07-write-materials`、`08-proof`、`09-me-ledger`、`10-process`、`11-admin` × `{1920, 1624}`。
- **测试**：前端 77 files / **952 passed**；后端计数与 me 相关 **54 passed**；ruff 通过；build 通过；scan_secrets 0 命中。
- **改动文件（本轮新增提交，相对 `fff43ec`）**：
  - 前端代码：`src/blockLabel.js`、`src/ledgerText.js`、`src/materialsText.js`、`src/stage1Status.js`、`src/stores/usePrefs.js`、`src/stores/useReader.js`、`src/upgrade.css`、`src/views/{MeView,ProcessView,ReadView,WeKnoraView,WriteView}.vue`、`src/components/{AdminView,ChunkAdminPanel,MaterialCard,Stage1ServiceStatus,VisionJobsPanel}.vue`
  - 测试：新增 `tests/frontend-round2.test.js`；更新 5 处**明确断言了旧外露文案**的用例（`app.smoke` 的 `原文块 p0_b0 + p0_b1` tooltip → `原文 · 第 1 页`；`materials-entry` 组件计数 2→3（行内条也挂「存为素材」）；`me-view` 的 `M2 布点` → 不含、`Safari / iPhone` → `Safari 浏览器`；`weknora-admin` 的 `feature_disabled`/`not_migrated`/`vision_disabled` 原文与模型名断言 → 断言人话与**不含**内部词；`prefs-sync` 未改、保留了 `没从服务端取到` 关键字）。
- **受保护边界**：`frontend/src/style.css` 未改（全部追加在 `upgrade.css`）；`engine/`、`backend/tests/test_agent_core.py`、翻译/OCR 脚本 **0 改动**；后端仅 D 分支改的 4 处计数 SQL 过滤条件（不含契约/SSE 字段变更）；未合 main、未迁主库、未切开关、未删数据、未泄漏 Key。

## 4. 回滚

- 撤回本轮前端修复：`git revert <本轮提交 SHA>`（不影响已并入的 `fff43ec` 计数后端修复）。
- 撤回 D 计数后端改动：`git revert dba273f fff43ec`（若撤回 D，需一并撤回 `fff43ec` 里撤掉的 `useKnowledge` 前端扣减逻辑，否则 12/16 矛盾会回来）。

## 5. 遗留与限制（如实）

1. **B/C 只读清单未送达**：四对话不自动传话，本轮未收到 B（待读/计数）与 C（精读排序/公式符号）的只读结论；这两块的口径与改动已由 A0 依据代码/契约/真机数据判定落地。若 B/C 结论与之冲突，请助手转达后再做一轮小改。
2. **`1624 右栏遮工具条` 的精确场景**：在 1920 与 1624 的阅读（段落/PDF）、写作、校对页面上实测顶栏均位于右栏上方（y 不重叠）；本轮额外修掉了校对抽屉从 y=0 盖写作顶栏这一处真实的「右栏遮工具条」与长文件名撑顶栏风险。若验收同学的 1624 指的是其它弹层（例如窄屏助手抽屉盖开关），需要补一张问题截图定位。
3. **内部编号仍在 DOM 属性与调试明细里**：段落 `id` / `data-block-id` 保留 `p0_b0`（锚点与既有测试选择器依赖，正常界面不显示；tooltip 已清）；处理过程「看明细」展开后的原始 payload JSON 仍含 `session_id`/`block_id` 等原始字段（用户主动点开才可见，既有测试要求保留）；问答诊断面板（AskDiagnostics）面向排查，其 sourceId 展示与状态芯片 `queued/failed` 代码（`weknora-admin` 测试钉住）保留原样。
4. **视觉块无译文**：`b9xxx` 这类图内文字块后端本身无译文（`translated` 为空），段落精读在所属页显示其原文文字（顺序已归位、不再重复排页）；未做图内文字翻译（属后端/引擎范畴，不在禁区边界内擅动）。
5. **后端计数为行为修正而非契约变更**：D 分支改了 4 个查询的过滤条件，响应字段与状态码不变；本地只跑了受影响测试文件（54 条）+ ruff，未在沙箱重跑全量 1600+ 后端测试（环境原因未跑全量；若 CI 有其它测试把「含软删」当旧预期，需同步预期——已核 `test_me.py` 17 条全过）。
