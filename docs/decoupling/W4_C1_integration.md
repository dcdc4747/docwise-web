# W4-C1 集成记录（A，2026-12-25）

- 集成分支：`refactor/decouple-integration`
- 集成前 HEAD：`d6dd2e3`（W4-D1 集成记录）
- 合并方式：`--no-ff` 合并 `refactor/decouple-w4c1-vision-ingest`（HEAD `65fb29b`，实现 `094964c`，基线 `9dd7bb6`）→ 合并提交 `5b99481`
- 合并结果：保留 W4-D1 的前端改动，同时新增 W4-C1 的 3 个文件（无冲突；C 分支相对其基线仅新增 3 文件）
- 未合并/未推送 `main`；主库未迁移；0 模型调用；两处受保护改动未动

## 1. 核对结果

- 改动 3 个文件均在 C 授权范围：新增 `backend/app/decouple/vision_ingest.py`、新增 `backend/tests/test_decouple_w4c1_vision_ingest.py`（20 用例）、`docs/decoupling/C_W4C1_delivery.md`。
- 禁止项检查 clean：未改 `citation_check.py`（冻结）、`chunk_store.py`、`evidence_builder.py`、`indexer.py`、`retrieval_backend.py`、`routers/**`、`worker.py`、`agent/**`、`parsers/**`、`services/vision_read.py`、`models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py`、`frontend/**`、`engine/**`、`translation.py`、`adapters/**`、`docs/contracts/**`、迁移脚本、两处受保护改动。
- 行为审查：
  - `ingest_vision_region` 先查开关（关闭直接 `disabled`，不读产物/不渲染/不调模型/不落库），再做文档/解析产物校验，调用 C 的 `read_vision_drafts`，失败/空结果如实 `degraded=True + failure_state="visual_unavailable"` 不落库；成功调用 B 的 `persist_vision_drafts`（只调用不改）。
  - 落库口径符合契约 §5/§14 决定：`source_channel="vision"`、`evidence_key=ev:{doc}:{block_id}`、保留草稿 `evidence_status`、视觉表封顶 `visual_only`/`conflict`、视觉自动键 `tbl:{doc}:p{page}:v{seq}` 的 `table_number=NULL`、父表头沿 `parent_table_key` 继承、既有表格区域补读传既有 `table_key/table_number` 并保留既有表头、按 `(document_id, evidence_key)` 幂等、不写 `task_blocks`。
  - 落库异常先 `db.rollback()` 再降级（`status="error"`），不抛 500、不留半成品；`commit=False` 仅 flush 由调用方提交。
- 默认开关未改：`DOCWISE_DECOUPLE_ENABLED=false`、`DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`。

## 2. 集成后回归

| 检查 | 结果 |
|---|---|
| 全部解耦测试（`tests/test_decouple_*.py`） | **288 passed**（基线 268 + 新增 20） |
| 后端全量 pytest | **1278 passed, 2 warnings**（127.47s；基线 1258 + 20） |
| 前端 vitest | **66 files / 815 passed**（与 W4-D1 集成基线一致，未触碰前端） |
| 前端 `vite build` | **成功** |
| ruff（整个 backend，含 scripts） | **All checks passed** |
| 契约闸 | **90 = 90 = 90** |
| 泄漏扫描 | **704 文件 / 0 命中**（跳过二进制 29） |
| 受保护改动 | 主仓 `test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…` 未变未提交 |
| 主库 | 未连接/未迁移/未写入（sha256 `26faf405…` 未变） |
| 模型调用 | DeepSeek 0 / 免费 0（20 个测试全部 mock 视觉 transport） |

## 3. 验收结论与是否需要 C 返工

- **通过，无需 C 返工。** 20 个新测覆盖：成功落库（evidence/table 字段、状态、自动键、不写 `task_blocks`）、幂等（二次调用缓存命中、`evidence_skipped=1`）、既有表格区域补读保留表头与表号、父表头继承、冲突状态 `conflict`、OCR 不升级 `verified_cross_modal`、10 类失败降级不落库、落库异常回滚降级、`commit=False` 事务语义、显式 `artifact` 路径。
- 已知限制（接受）：① 未接路由/worker/自动调度（仅编排入口；接线由后续/负责人决定）；② `user_id` 为可选参数，对外暴露前调用方须传已鉴权用户；③ 视觉表多行表头识别未实现；④ 预算为进程内计数（服务重启清零，未新增持久化表）；⑤ 已有表键补读按 B `(parse_artifact_id, table_key)` upsert 语义（旧表行被覆盖而非版本化）；⑥ 视觉草稿同键内容变化由 B `persist_evidence` 版本化。
- 回退：`git revert 094964c`（纯新增、无迁移/无新依赖/无配置路由改动）。

## 4. 后续

- 与 W4-D1 一起进入 W4-A1 总验收（见 `docs/decoupling/W4_A1_acceptance.md`）。
