# D-W3-1 交付单：块管理 API（8 端点）+ 视觉补读任务 API（4 端点）

- 组别 / 任务：D（平台配套）· **D-W3-1**
- 分支 / worktree：`refactor/weknora-platform` @ `D:/新建文件夹/docwise-web项目/.weknora_worktrees/platform`
- 基线：`refactor/weknora-agent-integration` @ `d9962ee3c45878dcec932ec7128d0f9d51504fd5`（W3 开工令指定；已在既有 worktree `git merge --ff-only` 快进，无冲突）
- 契约依据：`docs/contracts/weknora-agent-v2.md` §8.3 / §9 / §15.6 / §15.7 / §15.8 / §16.2；`docs/weknora/W3_kickoff.md` §3
- 子 Agent 使用数：**0**（配额 ≤2，未启动任何子 Agent）
- 状态：**DONE**（仅新增 2 个路由文件 + 2 个测试文件 + 本交付单；不挂载 `main.py`、不改 `api.json` / 共享文件；契约闸保持 90=90=90）

## 1. 提交记录

| 提交 | 内容 |
|---|---|
| `c9937d1` | `feat(weknora): D-W3-1 新增块管理与视觉任务路由（chunks/vision_jobs）` |
| `6a8ee5d` | `test(weknora): D-W3-1 路由测试（38 用例：块管理 24 + 视觉任务 14）` |
| `（本提交）` | `docs(weknora): D-W3-1 交付单（含 13 条端点表）` |

改动文件（全部 D 独占，均为新增，未改任何既有文件）：

| 文件 | 说明 |
|---|---|
| `backend/app/routers/chunks.py`（新增） | `/api/chunks` 8 端点（prefix `/api/chunks`） |
| `backend/app/routers/vision_jobs.py`（新增） | `/api/vision/ingest-jobs` 4 端点（prefix `/api/vision`） |
| `backend/tests/test_weknora_d_w3_chunks.py`（新增） | 块管理路由测试 24 用例 |
| `backend/tests/test_weknora_d_w3_vision.py`（新增） | 视觉任务路由测试 14 用例 |
| `docs/weknora/D_W3_1_delivery.md`（新增） | 本交付单（含 13 条端点表供 A 写入 `api.json`/`api.md`） |

## 2. 13 条端点表（供 A 写入 `backend/.contract/api.json` 与 `docs/contracts/api.md`）

> 12 个新端点（D 路由文件）+ 1 个既有未挂载端点（`GET /api/decouple/status`，`routers/decouple.py`，A 挂载）。
> A 侧动作：`main.py` 在 `webapp.mount_frontend(app)` 之前 `include_router(chunks.router)` / `include_router(vision_jobs.router)` / `include_router(decouple.router)`；`api.json` `anchors` +13、`declared_endpoint_count` 90 → **103**；`check_contract.py` 目标 **103=103=103**。路径参数 `{chunk_key}` / `{job_id}` 在闸里统一归一化成 `{param}`，无冲突。

| # | 方法 | 完整路径 | 说明 / 成功码 / 主要错误码（业务错误体 `{"detail","error_code"}`） |
|---|---|---|---|
| 1 | GET | `/api/chunks` | 块列表（需登录）；`?document_id`（必填）`&generation&chunk_type&status&page&limit(1–200,默认50)&cursor` → `200 {items,next_cursor,generation}`；401 / 404 `document_not_found` / 409 `feature_disabled` / 409 `not_migrated` / 404 `generation_not_found` / 422 `invalid_request`（limit/page/cursor 非法） |
| 2 | GET | `/api/chunks/{chunk_key}` | 块详情；`?generation=` 可访问历史代 → `200 RetrievalChunk`（含 revision/index_state/locked/editable/generation 等）；401 / 404 `chunk_not_found` / 409 `feature_disabled` / 409 `not_migrated` |
| 3 | GET | `/api/chunks/{chunk_key}/revisions` | 修订历史（按 revision 倒序）；`?limit`（1–200，默认 200）→ `200 {items:[RetrievalChunkRevision]}`；401 / 404 `chunk_not_found` / 409 `feature_disabled` / 409 `not_migrated` / 422 `invalid_request` |
| 4 | PATCH | `/api/chunks/{chunk_key}` | 编辑块（`?generation=` 可选）；body `{text, note?, expected_revision?, reindex=true}` → `200 {chunk, reindex:{synced,index_state,embedding_status}}`；401 / 404 `chunk_not_found` / 409 `feature_disabled` / 409 `not_migrated` / 422 `invalid_text`（空/非字符串 text） / 422 `invalid_request` / 409 `chunk_not_editable`（表格/受保护/归档） / 409 `revision_conflict` |
| 5 | POST | `/api/chunks/{chunk_key}/rollback` | 回滚到更早修订（`?generation=` 可选）；body `{revision, expected_revision?}` → `200 {chunk, reindex:{...}}`；401 / 404 `chunk_not_found` / 404 `revision_not_found` / 409 `feature_disabled` / 409 `not_migrated` / 409 `chunk_not_editable` / 409 `invalid_rollback` / 409 `revision_conflict` / 422 `invalid_request` |
| 6 | POST | `/api/chunks/{chunk_key}/lock` | 锁定/解锁（`?generation=` 可选；表格父块允许锁）；body `{locked: bool}` → `200 RetrievalChunk`；401 / 404 `chunk_not_found` / 409 `feature_disabled` / 409 `not_migrated` / 422 `invalid_request` |
| 7 | POST | `/api/chunks/{chunk_key}/archive` | 软归档（`?generation=` 可选）→ `200 RetrievalChunk`（status=archived,index_state=stale）；401 / 404 `chunk_not_found` / 409 `feature_disabled` / 409 `not_migrated` / 409 `chunk_not_editable`（表格/受保护块） |
| 8 | POST | `/api/chunks/{chunk_key}/restore` | 恢复归档（`?generation=` 可选）→ `200 RetrievalChunk`（status=active）；401 / 404 `chunk_not_found` / 409 `feature_disabled` / 409 `not_migrated` |
| 9 | POST | `/api/vision/ingest-jobs` | 提交视觉补读任务；body `{document_id, parse_artifact_id?, regions:[{page,bbox?,kind?}], idempotency_key?}` → **202** `VisionIngestJob`（status=queued，provider=zhipu，model=glm-4v-flash）；同 `(document_id, idempotency_key)` 重复提交 → **200** 原 job（不重置状态）；401 / 404 `document_not_found` / 409 `vision_disabled` / 409 `not_migrated` / 422 `invalid_request`（regions 1–20、page 合法、bbox 合法矩形、kind 枚举、幂等键 ≤128 等） |
| 10 | GET | `/api/vision/ingest-jobs` | 本人任务列表（不受开关门控）；`?document_id&status&limit(1–100,默认20)&cursor` → `200 {items,next_cursor}`；401 / 409 `not_migrated`（表缺失）/ 422 `invalid_request` |
| 11 | GET | `/api/vision/ingest-jobs/{job_id}` | 任务详情（不受开关门控）→ `200 VisionIngestJob`；401 / 404 `job_not_found`（非本人同 404） |
| 12 | POST | `/api/vision/ingest-jobs/{job_id}/cancel` | 取消任务（不受开关门控）；queued/running → cancelled（写 finished_at、清 lease_until）→ `200 VisionIngestJob`；401 / 404 `job_not_found` / 409 `job_terminal`（终态不可再取消） |
| 13 | GET | `/api/decouple/status` | 既有 D 路由（`backend/app/routers/decouple.py`，此前未挂载）：只读返回 `contract_version` / `schema_versions` / 开关生效值，无鉴权无敏感信息；A 挂载即计入 anchors |

## 3. 实现口径（逐条对契约）

1. **检查顺序（固定，全部用 raw Request 手动解析保证顺序）**：
   - `/api/chunks*`：认证 401（`Depends(get_current_user)`）→ 文档/块 404（只读归属预检）→ `docwise_weknora_v2_enabled=false` 409 `feature_disabled` → 表/列缺失 409 `not_migrated` → 载荷/参数校验 422 → 业务（facade）。
   - `/api/vision/ingest-jobs` POST：401 → 文档 404 `document_not_found` → 开关 409 `vision_disabled` → `vision_ingest_jobs` 表缺失 409 `not_migrated` → 载荷校验 422 → 建任务/幂等。
   - 视觉 GET/cancel：401 → 任务加载+所有权 404 `job_not_found` →（cancel）终态 409 `job_terminal`；**不受开关门控**。
   - 说明：为让"开关/迁移先于载荷校验"确定成立，POST/PATCH body 采用 `await request.body()` + `json.loads` 手动校验（非法 JSON/非对象 → 422 `invalid_request`），未用 pydantic body model（见限制 1）。
2. **只走 facade**：8 个 chunks 端点全部调用 `get_retrieval_service()` 的 `ChunkAdminService` 冻结方法（`list_chunks/get_chunk/list_chunk_revisions/edit_chunk/rollback_chunk/set_chunk_locked/archive_chunk/restore_chunk`），路由不写 `retrieval_chunks` / revisions / FTS SQL。仅两处只读 SELECT：404 归属预检（`documents`/`retrieval_chunks`，按 `user_id`+文档 active/archived_at/deleted_at 过滤，不暴露存在性）与 vision 的文档/任务加载。
3. **facade 异常映射（§15.6）**：`ChunkNotFoundError`（用实例 `error_code`，缺省 `chunk_not_found`；`document_not_found` 保留）→ 404；`RevisionNotFoundError` → 404 `revision_not_found`；`ChunkGenerationNotFoundError` → 404 `generation_not_found`；`ChunkNotEditableError` → 409 `chunk_not_editable`；`RollbackError` → 409 `invalid_rollback`；`ChunkRevisionConflictError` → 409 `revision_conflict`；`ChunkMigrationRequiredError` / `ChunkAdminUnavailableError` → 409 `not_migrated`；`FeatureDisabledError` → 409 `feature_disabled`；`ChunkInvalidRequestError` → 422（实例 `error_code` 为 `invalid_text` 用它，否则 `invalid_request`）。
   - 另：`get_retrieval_service().name == "legacy"` 时直接 409 `not_migrated`（legacy 适配器的 `list_chunks` 是旧签名、无管理能力；对应契约 `ChunkAdminUnavailableError → not_migrated`）。
4. **reindex 三态（§15.6.4）**：请求 `reindex=false` → `{synced:true, index_state:"stale"(或返回块原值), embedding_status:"skipped"}`；`reindex=true` 且返回块 `index_state=="fresh"` → `{synced:true, index_state:"fresh", embedding_status:"ready"}`；否则 → `{synced:true, index_state:"stale", embedding_status:"deferred"}`；`synced` 恒 true（FTS/修订已提交）；重索引失败仍 200 不抛 500。
5. **视觉任务**：
   - `regions` 归一化为 `[{page, bbox(或 null), kind}]`；`page ∈ [1,page_count]`，page_count 取目标解析产物（显式 `parse_artifact_id` 必须存在且属于该文档，否则 422；未传取当前 `is_current` 最新版；无产物时只校验 page≥1、不编造上界）；bbox 为 4 个有限数字且 `0≤x0<x1`、`0≤y0<y1`；kind ∈ `auto|figure|table|formula|text`。
   - 幂等：先查 `(document_id, idempotency_key)` 命中直接 200 原 job；并发重复提交捕获 `IntegrityError` 回滚后查回原 job 返回 200；`idempotency_key` 为 NULL/缺省不去重；不接收客户端 provider/model，写死 `zhipu`/`glm-4v-flash`；`attempts=0, max_attempts=3`。
   - cancel：仅 `queued|running` 可取消，条件 UPDATE（`WHERE job_id=? AND user_id=? AND status IN ('queued','running')`）置 `cancelled`+`finished_at`+`lease_until=NULL`；终态（succeeded/partial/failed/cancelled）→ 409 `job_terminal`；rowcount=0（并发终结）→ 409 `job_terminal`。
   - 列表：仅本人任务；`ORDER BY job_id DESC`；cursor = base64url(`job:<job_id>`)，`limit` 默认 20、范围 1–100；非法 limit/cursor/status/document_id → 422 `invalid_request`；`vision_ingest_jobs` 表缺失 → 409 `not_migrated`（单 job GET/cancel 表缺失时按"任务不存在"404 `job_not_found`，不 500）。
6. **错误体**：业务 404/409/422 统一 `{"detail": "<中文人话>", "error_code": "<code>"}`；401 由 `get_current_user` 保持 FastAPI 默认（`{"detail": ...}`）。不暴露英文栈/字段名。

## 4. 真实测试输出（平台 worktree `backend/` 下）

| 检查 | 命令 | 结果 |
|---|---|---|
| 新增路由测试 | `python -m pytest tests/test_weknora_d_w3_chunks.py tests/test_weknora_d_w3_vision.py -q` | **38 passed**（chunks 24 + vision 14；1 warning 来自 starlette，4.40s） |
| ruff | `python -m ruff check .`（整个 backend） | **All checks passed!** |
| 契约闸 | `python scripts/check_contract.py` | **通过：锚点 90 个全部在 / 待实现 0 个 / 代码里共 90 个 = 声明的 90 个**（本组不挂载，A 挂载后 103） |
| 全量收集 | `python -m pytest --collect-only -q` | **1457 tests collected**（W3 基线 1419 + 新增 38） |
| 全量 pytest | `python -m pytest -q`（独立 TMP/basetemp 避免沙箱拦截 pytest 清理临时目录） | **1457 passed, 2 warnings in 242.32s**（0 failed / 0 error） |
| 前端全量 | `npm test`（`frontend/`，无前端改动；依赖目录联接自 integration worktree 的 node_modules） | **66 files / 815 passed**（40.57s） |
| 泄漏扫描 | `python scripts/scan_secrets.py --repo ..` | **扫描 745 个文件，发现 0 处** |
| 受保护文件 / 主库 | `sha256sum` | `frontend/src/style.css` = `89d2fba7…`、`backend/tests/test_agent_core.py` = `a8387dd5…` 均未改；主库 `docwise.db` = `26faf405e192f157f6f820c0d409100f511913e4230bcce3b476cf05c76d219e` 未变 |
| 模型调用 | — | **DeepSeek 0 次；glm-4v-flash / bge-m3 等免费模型 0 次**（测试全 mock，路由不触发外部请求） |

覆盖清单（38 用例）：
- chunks（24）：401；开关 409 先于载荷校验；404 先于开关（他人文档/块）；legacy 后端 → 409 `not_migrated`；缺 v2 表/列 → 409 `not_migrated` 且不 500；列表默认代/排序/分页 cursor 两页无重复/过滤 chunk_type/page/status/空列表 generation=null；参数 422（document_id/limit/page/cursor）；他人/归档/不存在文档 404；详情字段与所有权/显式 generation；修订倒序与限流、非法 limit；PATCH 三态（ready/deferred/skipped）与文本/revision/FTS 生效、expected_revision 冲突、空文本 `invalid_text`、非对象/非法 JSON、表格块 409、归档块 409、非本人 404、note 截断 500、返回 chunk 与详情一致；rollback 成功（新 revision/action=rollback/reindex ready）、invalid_rollback、revision_not_found、revision_conflict、表格 409、非法参数；lock/unlock（含表格块允许）、非法 body；archive/restore（含表格块不可归档 409、缺失 404、归档后编辑 409、恢复后可编辑）；错误体形状（`detail` 中文 + `error_code`）。
- vision（14）：401；创建 202 与全字段形状；显式 artifact + regions 归一化；20 区域边界；幂等 200 原 job（状态不重置、跨文档独立、无 key 不去重）；422 全量校验矩阵（30+ 组非法载荷 + 非对象/坏 JSON）；404 隐藏他人/归档/删除/不存在文档；开关 409 `vision_disabled` 先于载荷校验、404 先于开关、不建任务；未迁移 409 `not_migrated` 先于载荷校验（列表 409 / 单 job GET 与 cancel 404 不 500）；详情所有权与开关关闭仍可读；列表过滤/倒序/两页游标、开关关闭仍可用、参数 422；cancel queued/running（清 lease、写 finished_at）、开关关闭仍可取消、终态 409 `job_terminal`（4 种终态均不改行）、所有权/缺失 404。

## 5. 限制与未覆盖

1. 为严格保证"开关/迁移先于载荷校验"，POST/PATCH body 用 `request.body()` + 手写校验，未使用 pydantic 请求模型：OpenAPI 中这 4 个写路由没有 requestBody schema（端点路径/方法/响应形状仍正确）；不影响 `check_contract.py` 与前端调用。
2. 视觉列表游标由 D 定义：`base64url("job:<job_id>")`、`ORDER BY job_id DESC`、`limit` 默认 20 / 上限 100（契约未定，已在交付单声明，A 如要改口径可提）。
3. 视觉列表在 `vision_ingest_jobs` 表缺失时返回 409 `not_migrated`；单 job 详情/cancel 表缺失按 404 `job_not_found`（§15.7.2 未列迁移步骤，不 500）。
4. 视觉 POST `page_count` 仅在能解析到解析产物时校验上界；无产物时只校验 `page≥1`（不编造页数）。
5. chunks 路由的 404 预检用只读 ORM SELECT（`documents`+`retrieval_chunks` 归属），用于满足"404 先于开关"；所有查询/写入/修订/回滚/FTS 均走 facade，无直接写 SQL。
6. `reindex=false` 返回的 `index_state` 取返回块自身值（B 实现为 `stale`），未单独硬编码。
7. 本波未做前端（D-W3-2 另交）；未启动 VisionIngestWorker（C 交付、A 接线）；未挂载路由、未改 `api.json`/`api.md`（A 做）。

## 6. 回退方法

- 代码回退：本组仅新增 4 个代码/测试文件 + 1 份交付单，未改任何既有文件；不合并对应提交即可完全回退；无数据库/开关变更（默认 `docwise_weknora_v2_enabled=false`）。
- 运行期回退：开关 `docwise_weknora_v2_enabled=false` 时 chunks 全部 409 `feature_disabled`、vision POST 409 `vision_disabled`（GET/cancel 仍可读/取消既有任务）；不删任何数据。

## 7. 集成说明（给 A）

- 合并本分支（已推 origin + gitee）后：
  1. `main.py` 在 `webapp.mount_frontend(app)` 之前追加：`from .routers import chunks, vision_jobs` 与 `from .routers.decouple import router as decouple_router`，并 `app.include_router(...)` 三者（共 +13 路由/端点）。
  2. `backend/.contract/api.json`：`declared_endpoint_count` 90→**103**；`anchors` 追加第 2 节表格 13 条（12 新 + `GET /api/decouple/status`）；`docs/contracts/api.md` 同步。
  3. 跑 `python scripts/check_contract.py` 应得 **103=103=103**；再跑全量 pytest / ruff / 泄漏扫描与前端回归。
- 前端 W3-D2 将按第 2 节端点表与错误体形状对接（D 组内同一交付方，契约一致）。
