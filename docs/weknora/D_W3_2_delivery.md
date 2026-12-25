# D-W3-2 交付单：块管理 / 视觉任务前端界面 + API 封装 + vitest

- 组别 / 任务：D（平台配套）· **D-W3-2**（W4 开工令 D-W4-1 首项，补齐 W3 唯一阻塞项）
- 分支 / worktree：`refactor/weknora-platform` @ `D:/新建文件夹/docwise-web项目/.weknora_worktrees/platform`
- 基线：`refactor/weknora-agent-integration` @ `9440ab1`（W4 开工令指定；已 `git fetch origin && git merge --ff-only` 快进，无冲突）
- 契约依据：`docs/contracts/weknora-agent-v2.md` §8.3 / §9 / §15.6 / §15.7 / §15.8 / §17；`docs/weknora/W4_kickoff.md` §4 D-W4-1；`docs/weknora/W3_acceptance.md` §5
- 子 Agent 使用数：**0**（配额 ≤2，未启动任何子 Agent）
- 状态：**DONE**（块管理/视觉任务界面 + API 封装 + 25 个 vitest 用例；既有 66 files/815 全过；`npm run build` 成功；未改 `style.css`；未改后端/共享文件/主库/开关）

## 1. 提交记录

| 提交 | 内容 |
|---|---|
| `52ab186` | `feat(weknora): D-W3-2 块管理与视觉任务前端界面与 API 封装` |
| `8bf2d6a` | `test(weknora): D-W3-2 前端测试（25 用例：块管理/视觉任务/API/轮询）` |
| `（本提交）` | `docs(weknora): D-W3-2 交付单` |

改动文件（全部 D 独占范围；新增 5 个源文件 + 1 个测试 + 本交付单，最小扩展 3 个既有文件）：

| 文件 | 说明 |
|---|---|
| `frontend/src/weknoraApi.js`（新增） | 12 个端点的 API 封装 + `WeknoraApiError` + `parseErrorBody`（`{detail,error_code}` 兼容旧 `{detail}`/数组 detail） |
| `frontend/src/weknoraText.js`（新增） | 块类型/状态/索引/向量/任务状态/错误码中文映射、只读与回滚判据、重索引/修订摘要 |
| `frontend/src/components/ChunkAdminPanel.vue`（新增） | 块列表（代/类型/状态/游标分页）、详情、编辑、修订历史、回滚、锁定/解锁、归档/恢复、表格只读提示、错误中文提示、空/加载/错误态 |
| `frontend/src/components/VisionJobsPanel.vue`（新增） | 视觉任务提交（文档/区域/坐标框/幂等键）、列表/详情、状态与 error_code 中文、取消（终态禁用并提示 `job_terminal`）、开关关闭诚实提示、轮询与卸载清理 |
| `frontend/src/views/WeKnoraView.vue`（新增） | 「块与视觉任务」整页：文档编号输入 + 块管理/视觉任务页签 + 返回入口 |
| `frontend/src/App.vue`（最小扩展） | 新增 `#/weknora` 路由分支与 `<WeKnoraView />` 挂载（+12 行） |
| `frontend/src/router.js`（最小扩展） | `ROUTES` 追加 `weknora: '/weknora'`（+1 行） |
| `frontend/src/views/ReadView.vue`（最小扩展） | 桌面工具条与手机顶栏各加一个「块管理」入口（`navigate('weknora')`，+8 行） |
| `frontend/tests/weknora-admin.test.js`（新增） | 25 个 vitest 用例（全 mock `authFetch`，无真实网络/模型） |
| `docs/weknora/D_W3_2_delivery.md`（新增） | 本交付单 |

## 2. 功能与实现口径

1. **块管理界面**（`ChunkAdminPanel.vue`）
   - 按文档编号加载块列表：`GET /api/chunks?document_id=&generation=&chunk_type=&status=&limit=20&cursor=`；展示当前代、类型、页码、修订号、`index_state`（fresh/stale）、状态、锁定标记；游标分页提供上一页/下一页（游标栈回退）；筛选变更重置游标。
   - 点块调用 `GET /api/chunks/{chunk_key}?generation=` 与 `GET /api/chunks/{chunk_key}/revisions?limit=50`，展示详情与修订倒序；修订列表显示 revision/action/actor/note/时间/文本快照。
   - 编辑非表格块：文本 + 备注 + `reindex` 复选框，`PATCH /api/chunks/{chunk_key}` 带 `expected_revision`；成功后更新详情与列表、展示重索引三态（`ready`/`deferred`/`skipped` 与 `index_state`）并刷新修订。空文本本地拦截并提示 `invalid_text`。
   - 回滚：仅更早修订按钮可用，`POST .../rollback` 带 `revision` + `expected_revision`；成功提示并展示新修订与重索引结果。
   - 锁定/解锁（`POST .../lock`，表格父块允许）、归档（`POST .../archive`，表格/受保护/归档块禁用）、恢复（`POST .../restore`）。
   - 表格父块（`editable=false` / `table_protected` / `chunk_type=table`）：不出现编辑表单，显示只读提示「修改表格请走重新解析」，回滚与归档禁用。
   - 错误：读后端 `detail`（中文人话）并附 `error_code`；`feature_disabled` / `not_migrated` 显示诚实不可用提示；空列表、加载中、详情空态、错误态齐全；按钮均为 `type="button"`，输入有 `aria-label`，页签有 `role="tab"`/`aria-selected`。
2. **视觉任务界面**（`VisionJobsPanel.vue`）
   - 提交：文档编号、区域列表（页码、类型 `auto/figure/table/formula/text`、可选坐标框 `x0,y0,x1,y1`、1–20 项）、可选幂等键；本地校验正整数/矩形合法后 `POST /api/vision/ingest-jobs`；展示受理编号与状态（不接收客户端 provider/model）。
   - 列表/详情：`GET /api/vision/ingest-jobs`（按文档/状态筛选）与 `GET /api/vision/ingest-jobs/{job_id}`；状态中文映射覆盖 `queued/running/succeeded/partial/failed/cancelled`，`error_code` 中文映射（含 `provider_timeout`、`worker_abandoned` 等）。
   - 取消：queued/running 可点，`POST .../cancel` 后更新列表/详情；终态按钮禁用并显示「已结束，不可取消（job_terminal）」；取消遇 409 `job_terminal` 显示中文并刷新列表。
   - 开关关闭：POST 返回 409 `vision_disabled` 时显示诚实不可用提示「当前不能提交新任务；已有任务仍可查看和取消」并禁用提交；`not_migrated` 同理。
   - 轮询：有 `queued/running` 任务时每 3s 静默刷新列表/当前详情；无进行中任务或卸载时清理定时器；提供手动「刷新」。
3. **API 封装**（`weknoraApi.js`）：覆盖 8 个块端点 + 4 个视觉端点；统一 `authFetch`；错误解析 `{detail, error_code}` 并兼容旧 `{detail}` / FastAPI 数组 `detail`；网络异常归一为中文 `network_error`；不打印令牌/请求头/敏感信息。
4. **入口与路由**：新增 `#/weknora` 整页（`WeKnoraView.vue`）；阅读页桌面工具条与手机顶栏各有一个「块管理」按钮；不新增左栏项（避免破坏既有左栏 12 项断言），不改 `style.css`（新组件全部用 scoped CSS）。

## 3. 真实测试 / 构建输出

| 检查 | 命令 | 结果 |
|---|---|---|
| 新增前端测试 | `npx vitest run tests/weknora-admin.test.js` | **25 passed**（2.53s） |
| 前端全量测试 | `npm test`（`frontend/`） | **67 files / 840 passed**（既有 66 files/815 + 新增 25，22.34s） |
| 生产构建 | `npm run build` | **成功**（4.14s，dist 生成；仅既有 >500kB chunk 体积提示，无错误） |
| 泄漏扫描 | `python scripts/scan_secrets.py --repo ..` | **扫描 760 个文件，发现 0 处** |
| 受保护文件 | `sha256sum` | `frontend/src/style.css` = `89d2fba7…`、`backend/tests/test_agent_core.py` = `a8387dd5…` 均未改 |
| 主库 | `sha256sum` | `docwise.db` = `26faf405e192…` 未变 |
| 模型调用 | — | **DeepSeek 0 次；glm-4v-flash / bge-m3 等 0 次**（测试全 mock） |

25 个用例覆盖：
- API 封装（3）：8 个块端点路径/查询/请求体；4 个视觉端点路径/请求体；错误体解析与 `errorText`。
- 文案/判据（2）：索引/向量/重索引三态、任务状态；表格只读、不可归档、可回滚判据。
- 块管理（11）：列表展示与字段；无文档/空列表；筛选与游标分页；开关关闭/未迁移/404 提示；详情与修订倒序；编辑 PATCH + 重索引结果；空文本拦截；表格父块只读；回滚；锁定/归档/恢复；业务错误中文提示。
- 视觉任务（7）：提交与请求体；提交校验；列表状态/error_code/终态禁用；详情与取消；取消终态竞态；开关关闭提示；轮询与卸载清理。
- 页面/入口（2）：文档编号应用与页签切换；路由解析与 App/ReadView 接线源码断言。

## 4. 限制与未覆盖

1. 前端测试使用 mock `authFetch` 验证交互与请求形状，未在真实浏览器里连后端做端到端冒烟（W4 集成后由 A 跑全量回归与构建确认）。
2. 块管理需要手输「文档编号」：当前前端任务列表只暴露任务 `id`，没有 `task_id → document_id` 的映射接口，不把任务号冒充文档号；后续若 A 增加映射接口可在 `WeKnoraView` 预填。
3. 视觉开关状态通过提交时返回 409 `vision_disabled` 识别（`/api/decouple/status` 当前不返回 `docwise_weknora_v2_enabled`），未额外新增状态接口。
4. 块列表分页采用游标栈（上一页/下一页），未做跳页；视觉列表默认取前 20 条，未在 UI 展示 `next_cursor` 翻页（接口封装已支持）。
5. 修订历史只展示 `after_json.text` 的前 120 字快照；未做逐字段 diff。
6. 未改 `style.css`，新页面样式写在 3 个新组件的 scoped style 中，沿用既有 `.dw` CSS 变量与 `.btn` 类。
7. 既有文件仅最小扩展：`App.vue`（路由分支 + 挂载）、`router.js`（1 条路由）、`ReadView.vue`（2 个入口按钮），均已在第 1 节列出；未改其他既有组件。

## 5. 回退方法

- 代码回退：不合并 `52ab186` / `8bf2d6a` / 本交付单提交即可完全回退；新增文件独立，无数据库/开关变更；`style.css` 与后端未触碰。
- 运行期回退：`#/weknora` 仅为新路由，不影响既有页面；后端默认开关保持全 `false`，块/视觉接口在开关关闭时返回既有 409 提示。

## 6. 集成说明（给 A）

- 合并本分支后：前端全量 `npm test` 应为 **67 files / 840 passed**，`npm run build` 成功；后端无改动（仍为 W3 基线 1531）；契约闸仍 103=103=103（未新增后端端点）。
- 无需改 `main.py` / `api.json` / `docs/contracts/**`；`#/weknora` 为前端 hash 路由，不涉及后端 SPA 回退。
- 合并后请复核 `frontend/src/style.css` sha256 未变（本组未触碰）。
