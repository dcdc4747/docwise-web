# 前端升级返工总控交付单（A0 · 2026-12-26）

> 交接背景：国际版 W0–W4 交付在 `4edbfa2` 之后被真机逐页验收打回 P0×2 / P1×3 / P2×3；国际版 16:08 开工、16:25 限额中断，工作树留有未提交改动。本单为国内版 A0 总控接力：先核本地状态 → 裁决两套 W0 → 判定哪些返工保留 → 完成剩余 P0/P1/P2 → 真机复验 → 提交。

## 1. 本地状态核对（接手时）

- 工作树 `.weknora_worktrees/integration`（分支 `refactor/weknora-agent-integration`，`4edbfa2`）有 **5 个未提交改动**：`ChunkAdminPanel.vue` / `WeKnoraView.vue` / `PdfPane.vue` / `pdfLoader.js` / `vite.config.js`；`.weknora_worktrees/rework-d` 干净且与 `4edbfa2` 同提交。
- 逐行核对 diff 后判定：这 5 个文件是国际版留下的 **P0 返工（PDF workerSrc + 块管理旧版块只读兜底）与部分错误人话化**，方向正确、代码完整，**保留**；测试 935 通过、构建成功（接手时复跑确认），不是「假设已修复」——后面逐项真机复验。
- 另发现：之前 5173 dev 进程已被换成一个不在本 worktree 的服务（返回的 `useKnowledge.js` 不含任何新改动）；为不干扰其它对话的服务，A0 在自己工作树起了 **5180** 做本轮真机复验（Vite dev + 8000 后端 + `temp/rework_d/docwise_copy.db` 只读副本，不碰主库），复验完停掉。

## 2. 两套 W0 裁决

| 方案 | 提交 | 内容 | 裁决 |
|---|---|---|---|
| 集成分支 W0 | `d2dc7d5`（W0）→ `55862c4` / `c284850` / `c1aeae9` / `bfe48af` / `09cf3be` → `4edbfa2` | 升级层 `upgrade.css` + `userError.js` + `pageLabel.js` + `upgradeContext.js`，W1–W4 全部建在它上面（75 files / 935 passed） | **保留为唯一 W0 基线** |
| D 的 platform 分支 | `refactor/weknora-platform` `0df1bc8` + `904a1e5`（与集成分支同源于 `b22b5a4`，仅 W0，`frontend/src/upgrade/*` 分目录） | 只到 W0、未接 W1–W4；与集成分支是两份互不兼容的升级层 | **归档、不合并**（只读参考，分支留着不删） |

理由：集成分支的 W0 已被 W1–W4 和 390 实拍修正验证过，platform 方案缺少后续四波且测试面更窄；合并两套升级层会带来双份 token/样式冲突，违背「先基本后动画、不重写」的原则。

## 3. 本轮返工清单（提交见 §6）

| 级别 | 问题 | 根因 / 修法 | 文件 | 真机复验（1920/1280/1024/768，另 390/1440/768/900/1099/1100/1200/1366/1536 边界） |
|---|---|---|---|---|
| P0 | 阅读 PDF `Invalid workerSrc type.` 整页白屏 | Vite 8 dev 对 `.mjs?url` 返回脚本源码 → `worker.default` 为 undefined。改由 vite 插件把 worker 当静态资源发到 `/pdfjs/pdf.worker.min.mjs`（dev 直出 / build 落 dist），`workerSrc` 永远是字符串；PdfPane 失败文案人话化 | `pdfLoader.js`、`vite.config.js`、`PdfPane.vue` | `/read/56` 切双语：`hasCanvas=true`、正文无 `workerSrc/Invalid`、console 0 错误；`read-pdf-*` 四档截图 |
| P0 | 块管理报 `document_not_found` 0 块，而同篇详情 183 块 | 演示库未迁 WeKnora v2（`/api/chunks` 404），旧版 `task_blocks` 仍在。WeKnoraView 取同一份 `/api/tasks/{id}` 的旧版块，ChunkAdminPanel 在 v2 不可用时只读列出并写明「与详情同源、编辑需等迁移」。**兜底收紧**：仅在错误码为 `document_not_found` **且**当前文档编号 = 读者上下文那篇 taskId 时才出旧版块（5xx/断网或改了编号不串显旧块） | `WeKnoraView.vue`、`ChunkAdminPanel.vue` | 块管理页显示「旧版块 183 块（只读）」= 详情 183 块，页面无「文档不存在」字样；`weknora-*` 四档截图 |
| P1 | 计数 12/16 与待读口径打架 | 后端 `/api/me/overview` 与内置智能集合计数含回收站任务（16 = 12 + 4 已删），列表明确排除。契约冻结 → 前端对齐列表口径：`loadKnowledge` 增查 `GET /api/tasks?trashed=true`（只认带 `deleted_at` 的行）从概览篇数扣除；内置「状态=X」智能集合改按 `GET /api/tasks?reading_status=X` 实际条数重算 | `stores/useKnowledge.js` | 文献库标题「我的文献 · 12 篇」+ 概况「12 篇文献」+ 芯片「待读 12」+ 点待读「本筛选 12 篇 / 12 卡」全部一致 |
| P1 | 个人中心/后台外露服务器路径、脚本名、SQLite 语句 | 去掉 `storage.location` 绝对路径与 `backend/scripts/backup_db.py`、`VACUUM INTO`、`reset_password.py` | `MeView.vue`、`AdminView.vue` | 13 个页面文本扫描（路径/环境变量/堆栈/`backend/` 等）：**0 命中 / 0 错误** |
| P1 | 右栏覆盖裁切（阅读/写作/校对） | ① 写作右栏 6 页签在 340px 放不下，末尾「版本」裁 9px（`scrollWidth 348 > 339`）→ 收紧页签内边距/间距后 6 个全放下；② 1024–1099 阅读抽屉展开盖住顶栏「收起助手」开关 → 开关提到抽屉之上（z-index 61），抽屉自身关闭键与 Esc 保留；③ 1024 阅读顶栏按钮文字折成两行（中档/平衡、双语/PDF）→ 按钮 nowrap、文件名省略号；④ 193 个可见元素逐一扫描右栏内部横向溢出 = 0 | `upgrade.css`（`[UP-REWORK]`） | `writeSpec` 全宽页签 `SW=CW=339 / clipped=false`；1024/1099 `topbarCoveredByAssist=false`；proof 关闭键在 390/768/1024 可见；`read-drawer-1024.png` |
| P1 | 计数/待读 | 见上（12/16） | — | — |
| P2 | 详情弹层 Esc 无反应 | `TaskPanels` 增 window `keydown`：弹层开着时 Esc → `closePanel()` | `TaskPanels.vue` | 真机打开 183 块详情 → Esc → `panel:false` |
| P2 | 助手页签被挤扁 / 不吸顶 | 真机 1280 实拍发现：`.tabs`（`overflow-y:hidden` → min-height 0）作为列向 flex 子项被「导读」2146px 内容挤成 25px 高、按钮只露上半截。`.assist-pane > .tabs` 加 `flex:0 0 auto` + `position:sticky;top:0` | `upgrade.css`（`[UP-REWORK]`） | 阅读三页签 `tabbody top=101`（修前导读 77）、tabs 行高 48.8px/按钮 39px；手机底部抽屉滚动 tabsTop 恒定 677；`read-guide-*` 四档截图 |
| P2 | 筛选到 0 条出现双空态 | LibFilters 已有「这个筛选下没有文献 + 清除筛选」，LibraryView 又出「还没有文献」卡（且上传卡也冒出来）。空库卡/上传卡只在无筛选时出；筛选空态只留筛选条那一处 | `LibraryView.vue` | 筛「已读」：`.empty` 1 条（含清除筛选）、无「还没有文献」卡、无 upload-card |

## 4. 门禁

| 检查 | 结果 |
|---|---|
| 前端全量 vitest | **76 files / 943 passed**（接手的 935 + 新增 `upgrade-rework.test.js` 8 条；**未改任何既有断言**） |
| 前端构建 | `vite build` 成功；`dist/pdfjs/pdf.worker.min.mjs`（1,375,838 B）随构建产出 |
| 真机复验脚本 | `.weknora_w4_eval/rework/cdp_a0.mjs`（pdf / weknora / library / leaks+esc / widths / edge / overflow 场景）；截图脚本 `shots_rework.mjs` |
| 四档截图 | `docs/weknora/screenshots/frontend-rework/`，**45 张**：11 页 × 1920×1080 / 1280×900 / 1024×768 / 768×900，另 `read-drawer-1024.png` |
| `frontend/src/style.css` | 相对 `4edbfa2` **0 行改动**（新增全在 `upgrade.css`） |
| `backend/` `engine/` `test_agent_core.py` | 相对 `4edbfa2` **0 行改动**（未改契约/SSE/引擎/OCR） |
| 泄漏扫描 | `scan_secrets.py --repo .`：891 文件 / **0 命中** |
| 禁区 | 未合并 main、未迁主库、未切开关、未删数据、未泄漏 Key；真机走主库副本 + demo 账号，不调模型 |

## 5. 限制与未决（如实）

1. **概览「2834 块」未扣回收站**：篇数/待读已对齐列表（12），但 `/api/me/overview` 的 `blocks` 仍包含 4 篇回收站任务的块数（后端口径，前端拿不到每篇块数又不新增接口，未硬算）；接口返回的数字本身不矛盾到显眼，如需彻底对齐要改后端聚合（超本轮禁区）。
2. **块管理只读**：演示库未迁 WeKnora v2，旧版块只能只读展示；编辑/回滚/锁定/归档要等迁移/重建。直接从 `#/weknora` 手输旧任务号（没有阅读上下文）时仍按 v2 接口如实报文档不存在、不出旧版块；视觉任务面板（`VisionJobsPanel`）的 `document_not_found` 未单独兜底。
3. **1024–1099 阅读抽屉仍是覆盖式**：按形态约定右栏在该档是 fixed 抽屉（会盖住正文右侧），本轮只保证开关不被盖、关闭键与 Esc 可用，没有改成挤压正文布局。
4. **768 写作页**仍是「写作/素材/助手」三档单栏（助手列 `display:none` 到切助手档才出），本轮未改其信息架构。
5. **截图里的阅读模式**：同一次截图流程里浏览器配置档案沿用，先切过「双语 PDF」后后续宽度阅读页停在 PDF 模式（`read-paragraph-*` 在 1280/1024/768 实为 PDF 视图）——PDF 渲染本身是本轮 P0 复验目标，不影响结论；段落精读 1920 为段落视图。
6. **后端服务副本**：本轮真机后端跑在 `temp/rework_d/docwise_copy.db`（只读演示副本），生产库未动；接手时 8000 端口的后端进程已退出，A0 以副本库重启，交付后仍保留运行中的 5180/8000 仅供复核，可按需关闭。
7. 未推送远端前请负责人复核推送（见 §6）。

## 6. 提交与回滚

- 本单提交：见 `git log --oneline -1`（父提交 `4edbfa2`）。
- 单笔回滚：`git revert <本单 SHA>`（全部改动都是前端文件 + 文档/截图，无迁移、无开关、无后端变更）。
- 若只回滚某类修复：`git checkout 4edbfa2 -- frontend/src/stores/useKnowledge.js frontend/src/views/LibraryView.vue` 等按文件取。
