# W3 开工令（WeKnora 升级 · Agent/Q&A 接入 / 块编辑 API / 前端 / 视觉 Worker+API）

- 签发：A 总集成负责人（2026-12-25，W2 波末验收通过后）
- 生效：负责人转发给 B/C/D 各自对话后生效；不跨对话传话。
- 契约：`docs/contracts/weknora-agent-v2.md`（含 §15 裁决增补、§16 W2 验收补记）；归属：`docs/weknora/ownership_v2.md`（含 §4 W3 文件分配）
- **基线**：`refactor/weknora-agent-integration` 最新 HEAD（包含 W2 验收 `W2_acceptance.md` 与本周开工令提交；A 转发时给出完整 SHA 与已推送状态）。**不得再用 `af07f48`/`6a15cee`/`a3fef4f` 等旧点。**
- **子 Agent 配额（全局同时运行 ≤4，含后台未结束）**：**B ≤1、C ≤1、D ≤2、A = 0**。各组在汇报中写明本组峰值。
- 所有分支在既有 worktree 上先 `git fetch origin && git merge --ff-only origin/refactor/weknora-agent-integration` 快进到基线（不能快进立即停手报告 A，不 force-push），再分任务提交、普通推送 origin+gitee、不合并 `main`、不自行并入集成分支。

## 0. 本波分工总览

| 组 | 任务 | 独占/授权文件 | 交付 |
|---|---|---|---|
| B | **B-W3-1**：普通问答/Agent 接入 v2（父块上下文 + v2 字段 + fixture 端到端 + 缺陷修补如有） | `adapters/agent_adapter.py`、`adapters/api_adapter.py`、`routers/ask.py`（W3 单写者授权，仅解耦分支/追加字段）、`tests/test_weknora_b_w3_*.py` | `docs/weknora/B_W3_1_delivery.md` |
| C | **C-W3-1**：独立 `VisionIngestWorker`（claim/lease/取消竞态/重试/终态/幂等） | 新增 `backend/app/decouple/vision_worker.py`、`vision_ingest.py`（按需小修）、`tests/test_weknora_c_w3_*.py` | `docs/weknora/C_W3_1_delivery.md` |
| D | **D-W3-1**：`routers/chunks.py`（8 端点）+ `routers/vision_jobs.py`（4 端点）+ API 测试 | 新增两个路由文件、`tests/test_weknora_d_w3_*.py` | `docs/weknora/D_W3_1_delivery.md`（含 13 端点表） |
| D | **D-W3-2**：前端块查看/编辑/修订/回滚/锁定状态 + 视觉任务提交/状态/取消 + 前端测试 | `frontend/src/**`（**除 `style.css`**）、`frontend/tests/**` | `docs/weknora/D_W3_2_delivery.md` |
| A | 集成、挂载路由、更新 `api.json`（90→103）与 `docs/contracts/api.md`、worker 生命周期接线（默认关闭）、全量验收 | `main.py`、`worker.py`、`api.json`、`docs/contracts/**`、`docs/weknora/**` | `docs/weknora/W3_acceptance.md` |

禁止：改 `models.py/contracts.py/config.py/db.py/conftest.py`（A 独占；需字段/契约变更先提 proposal）；改他人文件；改 `engine/**`；改翻译线 OCR；改两处受保护改动；挂路由（A 做）；改 `api.json`（A 做）；合并 `main`；主库迁移/默认开关切换；DeepSeek 调用；真实视觉模型调用（W3 单测全部 mock，glm-4v-flash 0 次；如需真实冒烟先报量报批——免费也先报）。

## 1. B-W3-1：Q&A / Agent 接入 v2（配额 ≤1）

**依据**：契约 §6/§7/§15.4/§15.6/§16.2。
**范围与要求**
1. `api_adapter.result_to_ask_retrieval(result)`：保留原 6 键（`requested/used/degraded/fallback_reason/stages/error`）语义，追加可选 v2 键 `generation`、`chunker_version`、`embedding_cache`、`context_expanded`（缺省/legacy 时为空值/0；不得改名旧键）。
2. `routers/ask.py::_ask_decoupled`：`RetrievalQuery` 增加 `include_parent=True`、`max_parent_chars=4000`（legacy 后端忽略、行为不变）；`source_block_ids`/引用校验/拒答/旧响应字段语义不变；非解耦路径（全量上下文、旧 FTS）零改动。
3. `api_adapter.hits_to_ask_items`（及 `hits_to_evidence`/`hits_to_chunks` 如涉及）：对 v2 命中（有 `parent_text`）按契约 §16.2 组装上下文：若规范化后 `parent_text` 包含 `hit.text` → 用 `parent_text`；否则 `hit.text + "\n" + parent_text`；表行 hit 用整表父块；`source_id` 仍对应原 hit；legacy 命中与旧路径输出不变。`chunks[]` 追加暴露 `parent_text` 等字段可选用，但旧字段形状不变。
4. `agent_adapter.py`：`search_library`/`document_blocks`/`read_blocks` 等 Agent 检索读取沿用 v2 代隔离（W2 已有），命中带 `parent_text` 时按同一规则把父块上下文交给 Agent（保持 chunk 身份/定位/出处）；legacy 路径不变。保持普通问答与 Agent 共用 `RetrievalService`。
5. **fixture 端到端测试**（承接 W2 遗留 ①）：加载 `docs/weknora/fixtures/parse_artifact_v2_sample.json` → `ParseArtifact` → `ChunkerV2.build`（或 `build_chunks_v2`）→ `generation.build_generation`（临时库）→ `ChunksRetrievalService.retrieve`（`include_parent=True`）→ `edit_chunk`/`rollback_chunk`/`list_chunk_revisions`/`get_chunk`/`list_chunks` 全链；断言节点/保护区/两张表（GFM+HTML 合并单元格）进入 chunk、表行父块上下文、编辑后可回滚；这是真实 v2 artifact 链路，不再只用 helper 构造。
6. 测试：新增 ≥10 用例覆盖上述点 + 旧问答/Agent 回归（全量旧测试不改断言；如确需适配，仅最小化并在交付单说明）。
**交付**：`B_W3_1_delivery.md`（commit SHA、文件、真实 pytest/ruff 输出、限制、回退）。

## 2. C-W3-1：独立 `VisionIngestWorker`（配额 ≤1）

**依据**：契约 §8 (8.1/8.2)、§15.7（含取消竞态/租约/attempts/worker_abandoned/幂等/开关）、§15.7.5。
**接口冻结（供 A 在 `worker.py`/`main.py` 接线，C 不改这些文件）**
```python
# backend/app/decouple/vision_worker.py（新文件，C 独占）
class VisionIngestWorker:
    def __init__(self, session_factory=None, *, poll_interval: float = 2.0,
                 lease_seconds: int = 120) -> None: ...
    def run_once(self) -> int | None:      # 处理至多 1 个可领取任务；无任务/开关关闭返回 None
    def process_job(self, job_id: int) -> dict:  # 处理单个已 claim 任务，返回结果摘要
    def poll_forever(self, stop_event: threading.Event | None = None) -> None:
        # 每轮检查 docwise_weknora_v2_enabled 与 docwise_weknora_vision_worker_enabled；
        # 任一 false 则休眠不领取（不退出/不报错）
```
**行为要求**
1. 领取：条件 UPDATE 原子 claim（`status='queued'` → `running`，`attempts=attempts+1`，写 `started_at`、`lease_until=now+lease`；`attempts < max_attempts`）；无任务不报错；多 worker 抢占不重复处理。
2. 执行：按 job.regions 逐区调用 C 的 `ingest_vision_region`（用户=job.user_id、目标文档/artifact、region规格）并落库（复用 `ingest_vision_region` + `persist_vision_drafts`，幂等）；provider/model 固定智谱 `glm-4v-flash`（不开放任意模型）；遵守视觉预算计数（超预算 → `failed`/`error_code="budget_exceeded"` 不继续）；失败按错误码归类（`provider_unavailable`/`provider_timeout`/`rate_limited`/`parse_failed` 等）。
3. 取消竞态：领取后、每个 region 前、落库前、终结前检查当前 status；若已 `cancelled` → 停止后续、**不写 result、不改状态**；终结必须条件 UPDATE（`WHERE job_id=? AND status='running'` 且租约有效），影响 0 行则放弃覆盖；终态 `succeeded|partial|failed|cancelled` 不可被覆盖。
4. 部分成功：有成功也有失败区域 → `partial`（result 记录成功/失败计数与 warnings）；全部成功 0 草稿也合法 `succeeded`；全失败 → `failed`。
5. 租约回收：`running` 且 `lease_until < now` 且 `attempts >= max_attempts(3)` → 置 `failed`、`error_code="worker_abandoned"`；否则可被重新 claim（仅在未到 max 时）。
6. 开关/安全：`docwise_weknora_v2_enabled=false` 或 `docwise_weknora_vision_worker_enabled=false` 时 `run_once` 不领取、`poll_forever` 不处理；不打印 Key；不直接读主库/不碰翻译 OCR。
7. 测试（新增 `tests/test_weknora_c_w3_vision_worker.py`，全 mock 无网络/无真实模型）：claim 原子性/并发不双领、成功/部分/全失败、取消在 queued/running/落库后各时点、终态保护、租约过期重领与 abandoned、attempts 上限、disabled 两个开关、幂等重复 run、异常收敛不崩；复用临时 SQLite（`Base.metadata.create_all` + 真实 `vision_ingest` mock 或打桩），不写主库。
**交付**：`C_W3_1_delivery.md`（commit SHA、签名、真实测试输出、限制、回退）。

## 3. D-W3-1：块管理 + 视觉任务路由（配额 ≤2，与 D-W3-2 合计 ≤2）

**依据**：契约 §8.3、§9、§15.6、§15.7、§15.8、§15.4、§16.2；B 注意点：`ChunkNotFoundError.error_code` 可能为 `document_not_found`/`chunk_not_found`；空文本 `invalid_text`；reindex 三态映射由返回块 `index_state` + 请求 `reindex` 推导。
**必须实现（仅新增 `routers/chunks.py`、`routers/vision_jobs.py`，不挂载 main、不改 api.json）**
1. `/api/chunks` 前缀 8 端点（全部仅所有者；非本人/不存在一律 404，不暴露存在性）：
   - `GET /api/chunks`（`document_id` 必填；`generation/chunk_type/status/page/limit(1–200,默认50)/cursor`）→ `{items, next_cursor, generation}`；游标不透明（B 已实现 facade），非法 cursor 422 `invalid_request`。
   - `GET /api/chunks/{chunk_key}`（`?generation=`）→ `RetrievalChunk`。
   - `GET /api/chunks/{chunk_key}/revisions`（`?limit=`）→ `{items:[...]}` 按 revision 倒序。
   - `PATCH /api/chunks/{chunk_key}` body `{text, note?, expected_revision?, reindex=true}` → `{chunk, reindex:{synced, index_state, embedding_status}}`（映射：reindex=false→skipped；true 且返回 fresh→ready；否则 deferred；synced 恒 true（FTS/修订已提交），业务错误按 §15.6 映射）。
   - `POST /api/chunks/{chunk_key}/rollback` body `{revision, expected_revision?}` → 同上。
   - `POST /api/chunks/{chunk_key}/lock` body `{locked: bool}` → `RetrievalChunk`。
   - `POST /api/chunks/{chunk_key}/archive` → `RetrievalChunk`；`POST /api/chunks/{chunk_key}/restore` → `RetrievalChunk`。
   - 开关/迁移顺序：认证 401 → 文档/块 404 → `docwise_weknora_v2_enabled=false` → 409 `feature_disabled` → 表/列缺失 → 409 `not_migrated` → 校验 422 → 业务；业务错误体 `{"detail":"中文人话","error_code":"<code>"}`（§15.6 表）；`ChunkAdminUnavailableError`/`ChunkMigrationRequiredError` → 409 `not_migrated`；`ChunkNotEditableError`→409 `chunk_not_editable`；`RollbackError`→409 `invalid_rollback`；`ChunkRevisionConflictError`→409 `revision_conflict`；`ChunkNotFoundError` 用实例 `error_code`（缺省 `chunk_not_found`）；空文本→422 `invalid_text`；其余 `ChunkInvalidRequestError`/参数校验→422 `invalid_request`。
   - 只走 `get_retrieval_service()` facade 方法（A 已冻结 `ChunkAdminService` 方法签名），禁止路由直写 `retrieval_chunks`/revisions/FTS SQL。
2. `/api/vision/ingest-jobs` 前缀 4 端点：
   - `POST /api/vision/ingest-jobs` body `{document_id, parse_artifact_id?, regions:[{page,bbox?,kind?}], idempotency_key?}` → `202 VisionIngestJob`（queued）；同 `(document_id, idempotency_key)` 重复 POST → 返回既有 job 200（不重置）；开关优先级与错误码按 §15.7：认证 401 → 文档/所有权 404 `document_not_found` → `docwise_weknora_v2_enabled=false` 409 `vision_disabled` → 表缺失 409 `not_migrated` → 校验 422（regions 1–20、page 合法、bbox 合法）→ 建任务；provider/model 固定 `zhipu`/`glm-4v-flash`；`user_id` 取当前登录用户；只写 `vision_ingest_jobs`。
   - `GET /api/vision/ingest-jobs/{job_id}` → 200 job；非本人/不存在 404 `job_not_found`；**不受开关门控**（关闭后仍可读）。
   - `GET /api/vision/ingest-jobs?document_id=&status=&limit=&cursor=` → `{items, next_cursor}`（本人任务；游标简单偏移/D 定义但须稳定，非法 422）。
   - `POST /api/vision/ingest-jobs/{job_id}/cancel` → queued/running 置 `cancelled`+`finished_at`+清 `lease_until`，200 job；终态 409 `job_terminal`；非本人 404；**不受开关门控**。
3. 测试（AST/TestClient 自建 app 挂 router；临时 SQLite + 必要表；不碰主库；不调模型）：覆盖 12 端点成功路径、404 隐藏所有权、409 各码、422 参数、idempotency、cancel 幂等/终态、开关/未迁移优先级、分页游标、表格块 409、expected_revision 冲突、reindex 三态推导、vision GET/cancel 在关闭开关下仍可用、错误体形状。
4. 交付单 `D_W3_1_delivery.md` 必须附 **13 条端点表**（方法、完整路径、说明/错误码）供 A 写入 `api.json` 与 `docs/contracts/api.md`：12 个新端点 + 挂载既有 `GET /api/decouple/status`（A 挂载；计入 anchors）。不得自行改 `api.json`/`main.py`。

## 4. D-W3-2：前端（配额含在 D≤2 内）

**范围**（`frontend/src/**` 除 `style.css`；不碰受保护 `frontend/src/style.css`；不引入新依赖除非先报 A 审批；不调用真实付费模型）
1. **块管理界面**：在现有工作区/阅读页（或新子视图，符合既有设计语言）提供：按文档查看块列表（代/类型/分页）、查看块详情、编辑非表格块（文本+备注，提交 PATCH）、查看修订历史、回滚到早前修订（POST rollback）、锁定/解锁（POST lock）、归档/恢复（archive/restore）；表格父块（`editable=false`）只读并提示走重新解析；清晰展示 `index_state`（fresh/stale）与 `embedding_status`（ready/deferred/skipped）、失败错误中文提示（读 `detail`/`error_code`）；无数据/加载/空/错误状态齐全；按键/焦点等基础可访问性。
2. **视觉任务界面**：提交视觉补读任务（文档、页/区域最简输入、可选幂等键）、任务列表/详情展示状态（queued/running/succeeded/partial/failed/cancelled/error_code 中文）、取消按钮（终态禁用并提示 `job_terminal`）、开关关闭时显示诚实不可用提示；轮询/手动刷新收敛（组件卸载清理定时器）。
3. API 封装：在 `frontend/src/api.js` 或新增独立 api 模块（D 独占），函数覆盖上述调用；错误统一解析 `{detail, error_code}` 且兼容旧 `{detail}` 形状；不硬编码用户/文档数据；不打印敏感信息。
4. 测试与构建：新增 vitest 测试（列表/编辑提交/修订回滚/表格只读/错误码提示/视觉任务提交与取消/禁用态/轮询清理等）≥12 用例；`npm test` 全过 + `npm run build` 成功；不得改 `style.css`；尽量不改无关既有组件（若需最小扩展须在交付单列出并保证既有 66 files/815 用例全过）。
5. 交付单 `D_W3_2_delivery.md`：文件、组件/函数、真实 vitest/build 输出、限制/未覆盖、回退。

## 5. A 在 W3 的集成工作（各组不要代做）

1. 合入 B/C/D 分支，解决冲突（预期无共享文件冲突）。
2. `main.py` 挂载 `routers/chunks.py`、`routers/vision_jobs.py`、`routers/decouple.py`（共 +13 路由/端点）；更新 `backend/.contract/api.json`：`declared_endpoint_count 90 → 103`、`anchors` 追加 13 条（12 新 + `/api/decouple/status`），同步 `docs/contracts/api.md`；确认 `check_contract.py` **103=103=103**。
3. `worker.py`/`main.py` 生命周期接线 `VisionIngestWorker`：仅当 `docwise_weknora_vision_worker_enabled=true` 且 `docwise_weknora_v2_enabled=true` 时启动后台轮询线程/任务（默认关闭；测试环境不自动启动；提供优雅 stop；不阻塞 FastAPI 启动；重复启动防护）。
4. 契约 §16 补记/`W3_acceptance.md`、全量回归与门禁、对外汇报。

## 6. W3 波末验收门槛（全部满足才 `INTEGRATED`）

1. 全部交付合入集成分支并推送 origin+gitee（各自分支不强推）。
2. 后端全量 `pytest` 全过（≥1419 基线 + 新增用例且无删减旧断言）；`ruff check .`（整个 backend）干净；新增路由/worker/adapter 测试真实通过。
3. 前端 vitest 全过（66 files/815 基线 + 新增）+ `vite build` 成功；`frontend/src/style.css` sha256 未变。
4. 契约闸 **103 = 103 = 103**；`api.json`/`docs/contracts/api.md`/D 端点表/D 实际路由四者一致（逐端点核对）。
5. 功能验收（API 测试/冒烟）：13 端点全部可路由；权限 404 不暴露存在性；错误码/错误体与 §15.6/§15.7 一致；视觉任务全状态机（queued→running→succeeded/partial/failed/cancelled、终态不可覆盖、取消竞态、租约/abandoned、幂等）由 C/D/A 测试覆盖；worker 默认关闭（开关 false 时不轮询/不领取）；Q&A/Agent 使用 v2 命中时父块上下文生效且旧响应兼容（`result_to_legacy_ask`/`api_adapter` 旧键不变）；块编辑/回滚后 FTS 生效、embedding 键更新/降级不 500。
6. 泄漏扫描 0 命中；两处受保护改动 sha256 OK；**主库 `docwise.db` sha256 `26faf405…` 未变**、默认开关保持 `false + legacy + v2 false + worker false`；不合并 `main`；DeepSeek **0 次**、glm-4v-flash **0 次**（测试全 mock）；如确需真实视觉冒烟先报量批准。
7. 交付单齐全（`B_W3_1`、`C_W3_1`、`D_W3_1`、`D_W3_2`）+ `W3_acceptance.md`；W4 前置清单（副本迁移/影子对比/v2 真实重建评测/严格通过率报量）在验收报告列明。

## 7. 回报格式

- 组别/任务、分支与基线 SHA、提交 SHA 列表、子 Agent 峰值、改动文件、真实测试输出摘要、模型调用量、限制/回退；仅全部达成才写 `DONE`，阻塞如实 `BLOCKED`。
- A 波末结论：`INTEGRATED` / `INTEGRATED_WITH_BLOCKERS` / `REJECTED` / `WAITING_OWNER_DECISION`；仅 `INTEGRATED` 才申请进入 W4（W4 波前仍需负责人确认）。
