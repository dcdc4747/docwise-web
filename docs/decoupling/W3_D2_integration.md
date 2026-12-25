# W3-D2 集成记录、默认开关决定与 W4 开工令（A，2026-12-25）

- 集成分支：`refactor/decouple-integration`
- 集成前 HEAD：`5d299a6`（W3-B1 集成记录）
- 合并方式：`--no-ff` 合并 `refactor/decouple-w3d2-ask-citation`（HEAD `9904b9c`，实现 `71765c9`，基线 `5d299a6`）→ 合并提交 `eb93aec`
- 未合并/未推送 `main`；主库未迁移（`docwise.db` sha256 `26faf405…` 未变）；0 模型调用；两处受保护改动未动

## 1. 核对结果

- 改动 3 个文件均在授权范围：`backend/app/routers/ask.py`（+12 / -55）、新增 `backend/tests/test_decouple_w3d2_ask_citation.py`（11 用例）、`docs/decoupling/D_W3D2_delivery.md`。
- 禁止项检查 clean：未改 `citation_check.py`（冻结）、`config.py`、`contracts.py`、`retrieval_service.py`、`adapters/**`、`parsers/**`、`worker.py`、`agent/**`、`frontend/**`、`engine/**`、`translation.py`、`models.py/db.py/main.py/conftest.py`、迁移脚本、两处受保护改动。
- 合并无冲突（`ask.py` 自 W3-D1 后未被其他集成改动）。
- A 审查 `ask.py` diff：
  - `_verify_table_citations` 仅委托 `citation_check.verify_table_citations(question, answer, source_ids, block_info)`，同签名、无额外分支；旧链路与解耦链路共用一处，三态/文案/`source_ids` 处理与阶段1一致。
  - `_ask_decoupled`：`merged_block_info = citation_check.block_info_from_hits(result.items)`，随后 `update(block_info or {})`（既有 `block_info` 优先级更高、不被命中映射覆盖）；旧 `api_adapter.table_verification_info` 不再被 ask 调用但保留（其单测仍过）。
  - 旧 `/ask` 字段 `answer/source_block_ids/mode/retrieval/verification` 语义与形状不变；`verification` 仍只在非 None 时追加；开关关闭走原路径。
- 默认开关未改：`DOCWISE_DECOUPLE_ENABLED=false`、`DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`。

## 2. 集成后回归

| 检查 | 结果 |
|---|---|
| 全部解耦测试（`tests/test_decouple_*.py`） | **268 passed**（基线 257 + 新增 11） |
| 后端全量 pytest | **1258 passed, 2 warnings**（138.09s；基线 1247 + 11） |
| ruff（整个 backend，含 scripts） | **All checks passed** |
| 契约闸 | **90 = 90 = 90** |
| 泄漏扫描 | **697 文件 / 0 命中**（跳过二进制 29） |
| 受保护改动 | 主仓 `test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…` 未变未提交；集成 worktree 两文件与 HEAD 一致 |
| 前端 | 未触碰 `frontend/**`（以 W3-D1 基线 800 passed / build 成功为准） |
| 主库 | 未连接/未迁移/未写入（sha256 `26faf405…` 未变） |
| 模型调用 | DeepSeek 0 / 免费 0（单测 mock LLM 与注入 fake 检索） |

## 3. 验收结论与是否需要 D 返工

- **通过，无需 D 返工。** 交付单与实测一致：
  - 11 用例覆盖：`table_match` / `table_unverified`（保留 `source_ids` + 追加提示）/ `table_mismatch`（答案替换 + `source_ids=[]`，不静默串表）/ 无表号不追加 `verification` / 自动键 `tbl:..:p2:3` 与 `p2:v1` 不当表号 / `table_row` 视为表体 / 既有 `block_info` 不被命中覆盖 / 委托调用参数核对 / 开关关闭旧 `/ask` 不变 ×2。
  - `citation_check.py` 未被修改（冻结有效）。
- 已知限制（接受）：① `full_context` 路径与之前一样不做表号校验；② `routers/decouple.py` 仍不挂载（挂载需 A 同步 `api.json`/`api.md` 并过契约闸）；③ `api_adapter.table_verification_info` 保留但不再被 ask 调用（适配器层兼容保留）。
- 回退：`git revert 71765c9`（仅 `ask.py` 接线与测试，无 schema/默认开关改动）。

## 4. 决定：**暂不切换**默认开关（保持 `false` / `legacy`）

**决定**：不把 `DOCWISE_DECOUPLE_ENABLED` 与 `DOCWISE_DECOUPLE_RETRIEVAL_BACKEND` 默认值改为 `true` / `chunks`，本记录不改 `config.py`。理由：

1. **主库尚未迁移，且主库迁移需负责人单独批准**：主库当前只有旧 `tasks/task_blocks`，没有 `documents / parse_artifacts / tables / evidence_items / retrieval_chunks / translation_*` 9 张新表与 `retrieval_chunks_fts`。若默认 `enabled=true` + `chunks`：`/ask` 的 `_ask_decoupled` 会因缺表异常回落旧 FTS（功能上能答但每次降级、日志噪声）；worker 的 `_decouple_enabled` 分支会尝试写 `translation_jobs/artifacts/bindings`、`documents` 映射行而失败；agent packs / 新链路同样会访问缺失表 → **存在现网行为风险**。
2. **契约 §13.5 要求默认关闭、验收后逐级切**：目前 W3-A1 只在副本完成 apply/对账/rollback/重迁演练，主库未迁移、未做真实服务冒烟与回滚验证。
3. **切换前置条件未满足**：需负责人批准主库迁移 → 主库备份（`VACUUM INTO`）→ `migrate_decouple_v1.py --apply --backup-dir` → 对账（W3-A1 同口径 `ok=true`）→ 真实服务启动冒烟（不批量 DeepSeek）→ 切 `enabled=true` + `chunks` → 观察与一键回退验证；任何一步失败可 `--rollback` / 改回 `false+legacy`。

**切换预案（待负责人批准主库迁移后由 A 执行并另立记录）**：
- 代码：`config.py` 默认值 `docwise_decouple_enabled=True`、`docwise_decouple_retrieval_backend="chunks"`（A 独占，单独提交，可 `git revert`）；
- 数据：主库备份 + apply + 对账（旧表零改动、计数/字符/映射全对）+ 副本先演练；
- 运行：真实启动服务做非付费冒烟（健康检查、上传/旧任务详情、`/ask` 无 Key 降级路径、表号题不串表）；观察期保留 `DOCWISE_DECOUPLE_ENABLED=false` / `BACKEND=legacy` 一键回退；
- 回退：改回环境变量即可回旧链路；数据层 `--rollback`（先备份）删新表/新 FTS/标记，旧表不受影响。

## 5. W4 开工令（正式，2026-12-25）

> 基线：`refactor/decouple-integration` 最新提交（含 W3-D2 合并 `eb93aec` 与本记录提交；开工前 `git fetch`，从最新集成 HEAD 拉新分支/worktree，不堆叠、不 force-push）。
> 全局子 Agent 配额 ≤4：本波 D ≤1（W4-D1）+ C ≤1（W4-C1）= **2/4**；B 待命 0；A 不启动子 Agent。

### 5.1 D：W4-D1 前端状态/校验/降级展示与编辑回滚兼容（≤1 子 Agent）

- 分支：`refactor/decouple-w4d1-frontend-status`；worktree：`.decouple_worktrees/w4d1-frontend`；基线：最新集成 HEAD。
- 范围（只改前端 + D 测试 + 交付单）：
  1. 前端消费 `/ask` 可选 `verification`（`table_match` / `table_unverified` / `table_mismatch`）与 `retrieval.used/degraded/fallback_reason`、可选 `evidence[]/chunks[]` 状态展示（只展示真实字段，不伪造；旧响应无这些字段时行为不变）；
  2. 检索块编辑/锁定/回滚 UI：**仅在后端已有可调用接口时接入**；`routers/decouple.py` 尚未挂载、无可用编辑路由时不做假接口，改为展示状态/留交付单说明（不新增后端路由，不改 `api.json`/`api.md`）；
  3. 兼容旧字段（`answer/source_block_ids/mode/retrieval`），旧前端测试保持通过。
- 独占文件：`frontend/src/**` 中 D 既有可改文件（`stage1Status.js`、`stores/useAgent.js`、相关组件/新增前端模块与测试）、`frontend/tests/**`（新增/扩展）、`docs/decoupling/D_W4D1_delivery.md`。
- **禁止改**：`frontend/src/style.css`（受保护改动，原样保留）；`backend/**`（W4-D1 不改后端）；`docs/contracts/**`；两处受保护改动；不合并/不推送 main。
- 验收：`npm test` 全绿（含新增用例）；`npm run build` 成功；`ruff`/后端全量不受影响（未改后端）；泄漏扫描 0；受保护文件哈希未变；模型调用 0。
- 交付：实现+测试提交与交付单提交推 origin+gitee（不合并集成分支/main），交付单含 SHA/文件/行为/测试/限制/回退/截图或录屏说明（如可）。

### 5.2 C：W4-C1 视觉补读→草稿落库编排入口（≤1 子 Agent）

- 分支：`refactor/decouple-w4c1-vision-ingest`；worktree：`.decouple_worktrees/w4c1-vision-ingest`；基线：最新集成 HEAD。
- 范围（只新增 C 独占模块 + C 测试 + 交付单，不改 B/D/A 文件）：
  1. 新增 `backend/app/decouple/vision_ingest.py`：编排 C 的 `read_vision_drafts`（`parsers/evidence_draft.py`）+ B 的 `chunk_store.persist_vision_drafts`（只调用，不改 `chunk_store.py`），提供如 `ingest_vision_region(db, *, document_id, parse_artifact_id, source_path, page, bbox, question, reason=None, ...) -> dict`：读取视觉草稿/表格 → 落 `evidence_items`/`tables`（`source_channel="vision"`、保留草稿状态、视觉表封顶、自动键 `table_number=NULL`、父表头继承、按 `(document_id, evidence_key)` 幂等、不写 `task_blocks`）；
  2. 失败/不可用（开关关闭、无 Key、预算超限、超时、空结果等）：如实返回 `degraded=True` + `failure_state="visual_unavailable"`，不落库、不伪造证据、不抛 500；
  3. 不新增/修改路由、worker、默认开关、`config.py`、`contracts.py`、`services/vision_read.py`（只调用其现有 `read_region_for_document` 或 C 的 `read_vision_drafts`）；不调用真实模型（测试 mock transport）。
- 独占文件：新增 `backend/app/decouple/vision_ingest.py`、新增 `backend/tests/test_decouple_w4c1_vision_ingest.py`、`docs/decoupling/C_W4C1_delivery.md`。
- 禁止改：`backend/app/decouple/citation_check.py`（冻结）、`chunk_store.py`、`evidence_builder.py`、`indexer.py`、`retrieval_backend.py`、`routers/**`、`worker.py`、`agent/**`、`parsers/**`（只读调用）、`services/vision_read.py`（只读调用）、`models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py`、`frontend/**`、`engine/**`、`translation.py`、`adapters/**`、`docs/contracts/**`、迁移脚本、两处受保护改动；不合并/不推送 main；不迁移主库。
- 验收：新增测试（mock 视觉 transport + 临时 DB）覆盖成功落库（evidence/table 状态/自动键/幂等/不写 task_blocks）、失败降级不落库、父表头继承、开关关闭不调用模型；`ruff check .` 通过；契约闸 90=90=90；解耦测试 + 后端全量 pytest 全绿；泄漏扫描 0；受保护文件未动；DeepSeek/免费模型 0 次。
- 交付：实现+测试提交与交付单提交推 origin+gitee（不合并集成分支/main），交付单含 SHA/接口/测试/限制/回退/集成说明。

### 5.3 B / A

- **B**：待命（0 子 Agent）；若 W4 期间发现 `citation_check` / `persist_vision_drafts` / 检索缺陷，由 A 开小修令，不擅自改冻结模块。
- **A**：W4-A1 总验收准备：集成 W4-D1 / W4-C1 → 全量回归（后端/前端/build/契约闸/泄漏/受保护文件）→ 检索指标复核（免费模型，DeepSeek 0）→ 迁移副本复验与故障注入/回滚演练 → 总报告；**主库迁移与默认开关切换仍须负责人单独批准，不代批执行**。
