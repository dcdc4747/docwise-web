# 阶段1 启用与运维执行记录（负责人 2026-12-25 拍板）

- 执行人：A（总集成与调度）
- 集成分支：`stage1-implementation`
- 依据：负责人 2026-12-25 指令「全部启用」+ B1 主库全库回填 + 补 `uv.lock` + 推送双远端 + 启用后全量回归与冒烟
- 未合并 `main`（`origin/main` 仍 `914b521`）；受保护改动 `test_agent_core.py` / `style.css` 原样保留、未提交。

## 1. 默认开关清单（`backend/app/config.py`）

| 配置字段 / 环境变量 | 默认值（启用后） | 说明 |
|---|---|---|
| `docwise_stage1_evidence_backfill` / `DOCWISE_STAGE1_EVIDENCE_BACKFILL` | **true** | 新任务落库后自动回填源 PDF 文字层缺失块 |
| `docwise_stage1_hybrid_retrieval` / `DOCWISE_STAGE1_HYBRID_RETRIEVAL` | **true** | 问答超阈值路径走 Dense+FTS5+RRF+Rerank |
| `docwise_stage1_vision_read` / `DOCWISE_STAGE1_VISION_READ` | **true** | N52 视觉补读可用；失败仍如实降级 |
| `docwise_stage1_structured_parser` / `DOCWISE_STAGE1_STRUCTURED_PARSER` | **true** | 可选结构化解析服务可用；默认引擎仍 `pymupdf`（`docwise_stage1_structured_parser_engine`） |
| `docwise_stage1_mcp` / `DOCWISE_STAGE1_MCP` | **true** | MCP stdio 服务可用（仍需配置 `DOCWISE_STAGE1_MCP_USER_ID` 才启动） |
| `docwise_stage1_zotero` / `DOCWISE_STAGE1_ZOTERO` | **true** | 无授权时如实返回 `not_configured`，**不假装连上** |
| `docwise_stage1_provider_resilience` / `DOCWISE_STAGE1_PROVIDER_RESILIENCE` | **true** | Provider 有限重试/熔断/统一异常 |
| `docwise_stage1_deepseek_json_repair` / `DOCWISE_STAGE1_DEEPSEEK_JSON_REPAIR` | **true** | 坏 JSON 仅重试一次（有限） |
| `docwise_stage1_log_redact` / `DOCWISE_STAGE1_LOG_REDACT` | **true**（保持） | 日志/异常栈脱敏 |

- 任一模块异常可单独置 `false` 回退，无需改代码。
- 测试隔离：`backend/tests/conftest.py` 新增 autouse fixture，在**测试中**默认把这些外部调用开关置 false（避免单测误连外部服务）；生产默认值由 `config.py` 决定，`test_stage1_defaults.py` 断言生产默认全为 true。
- 契约升级 `v1.3`（默认值表 + 变更记录）；`.env.example` 占位值改 1。

## 2. B1 主库全库回填结果

- 执行命令：`backend/scripts/backfill_evidence_blocks.py --apply --backup-dir .stage1_state/backups`
- 备份：
  - 手工备份：`.stage1_state/backups/docwise-before-b1-20261225.db`（11MB）
  - 脚本自动备份：`.stage1_state/backups/docwise-20261225-003816.db`
- 结果：
  - 扫描 55 任务；回填 15 个任务：**inserted=2607**、skipped=0、errors=[]
  - 回填前后块数：**4482 → 7089**；`translated` 总字符 **243,748 → 243,748（零变化）**
  - 逐主键核对已有 4482 行（id/task_id/block_id/translated/text/status/error/layout）：**missing_old=0、changed_old=0**
  - 新增 2607 行全部 `layout.source="text-layer-backfill"`、`translated=null`
  - 二次 `--apply`：**inserted=0、skipped=2607、missing=0**（幂等）
  - FTS 命中验证：`MATCH '"1.771"'` 命中 2 行（含回填表体块）
  - 回填任务与块数：31(7)、36(343)、37(343)、39(343)、40(314)、41(314)、42(164)、43(2)、46(164)、48(3)、49(179)、50(179)、51(294)、52(32)、56(183)
- 回滚方式：`python scripts/backfill_evidence_blocks.py --rollback [--task-id N]`，或从备份恢复。

## 3. `uv.lock` 补跑

- 使用 uv 0.14.0 重新解析（`uv lock`），新增 `mcp==2.4.1`、`jsonschema>=4.26,<5` 及传递依赖（pyjwt/pywin32/referencing/rpds-py/sse-starlette 等）；`revision = 5` 保持。
- `uv lock --check` 验证通过（`Resolved 69 packages`，无变更）。
- 提交：`3cc5453`（`backend/uv.lock`，+605/-17 行）。

## 4. 推送确认

- 推送分支：`stage1-implementation`（不推 main）。
- 推送时本地/远端 HEAD：`dbef30fd55561f3038663350920e0856ab9e13ca`（代码/配置/锁文件/测试修复提交）；`origin` 与 `gitee` 均确认一致；`origin/main` 仍 `914b521`。
- 本记录提交后会再次推送 `stage1-implementation`，最终 HEAD 见汇报。

## 5. 启用后回归（主仓，2026-12-25 00:46）

| 检查项 | 结果 |
|---|---|
| 后端全量 pytest | **984 passed, 2 warnings**（111.27s；`--basetemp` 仓库外） |
| 前端全量 vitest | **64 files / 792 passed** |
| 前端构建 `vite build` | **成功** |
| 契约闸 `scripts/check_contract.py` | **通过：90 = 90 = 90** |
| ruff（整个 backend，含 scripts） | **All checks passed** |
| 泄漏扫描 `scan_secrets.py` | **610 文件 / 0 命中**（跳过二进制 29） |
| 受保护改动 | `test_agent_core.py` / `style.css` sha256 与基线一致，未提交 |
| DeepSeek 真实调用 | **0 次** |

> 说明：启用后首轮全量出现 2 个 B1 真实样本测试失败——原因是主库已被回填、测试夹具期望“回填前 4 块”。已让测试副本先回滚回填块再验证 dry-run/apply/幂等/rollback（`dbef30f`），重跑 984 passed。

## 6. 实际启动服务冒烟（本地 mock 模型，0 付费调用）

- 启动：`uvicorn app.main:app --host 127.0.0.1 --port 18080`；环境变量 `DEEPSEEK_BASE_URL=http://127.0.0.1:18081`、`DEEPSEEK_API_KEY=smoke-dummy-key`、`DOCWISE_ASK_FULL_CONTEXT_MAX_CHARS=1`（强制走混合检索）；本地 mock DeepSeek 监听 18081（返回基于上下文首个 `[block_id]` 的合法 JSON 答案）。
- 结果：
  - `GET /api/health` → 200 `status=ok`；`features` 8 项全部 **true**
  - `POST /api/auth/demo-login` → 200（demo 账号）
  - `GET /api/tasks` → 200，12 篇
  - `GET /api/tasks/43` → 200，22 块，块对象含 `source` / `evidence_status`
  - `GET /api/tasks/50` → 200，342 块，其中 `source="text-layer-backfill"` **179 块**（`p0_b9001…`）
  - `GET /api/connectors/zotero/status` → 200 `{state:"not_configured", provider:"real", mode:"local_api", configured:false}`（不假装连上）
  - `POST /api/tasks/43/ask` → **200**，`mode="hybrid"`、`retrieval.used="hybrid_rerank"`、`degraded=false`；stages：fts(0) → dense(22→8, 382ms) → rrf(8→8) → rerank(8→8, 265ms)；`answer="冒烟测试：已依据给定文本作答。"`、`source_block_ids=["p0_b4"]`
- 结论：服务可启动；问答主链路（鉴权 → 任务 → 混合检索 → 模型调用 → JSON 解析 → 引用过滤 → 返回）在真实服务进程内跑通；**全程未调用真实 DeepSeek**。
- 如需真实 DeepSeek 单条冒烟：预计 **1 次请求**、约 2k prompt + 200 completion tokens（任务 43 全量上下文约 5.2k 字符；混合路径约 8 块），费用极低；**当前未执行，等待负责人批准**。

## 7. C1/C2 接入问答上下文

- **今晚未接入**，明确列为遗留：
  - 开关状态：`DOCWISE_STAGE1_STRUCTURED_PARSER=true`、`DOCWISE_STAGE1_VISION_READ=true`（服务/端点可用：C1 `parse_document()`；C2 `POST /api/tasks/{id}/vision-read` N52）。
  - 现状：`/api/tasks/{id}/ask` 与 `/api/agent/chat*` **不消费** C1/C2 结果；问答仍使用 `task_blocks`（含 B1 回填块）+ 混合检索；C1/C2 未写入 `task_blocks`、未参与上下文拼装。
  - 原因：接入需要新的触发策略、上下文预算、证据状态标注与端到端回归，今晚无法在保证主链路安全的前提下完成；按负责人要求如实列为遗留，不伪装完成。

## 8. 真实 DeepSeek 单条冒烟（负责人批准 1 次；2026-12-25 01:04）

- 调用限制：仅 1 次真实调用；后端以 `DOCWISE_STAGE1_PROVIDER_RESILIENCE=false`、`DOCWISE_STAGE1_DEEPSEEK_JSON_REPAIR=false` 启动，确保不重试、不二次调用；本地转发代理只记录次数/usage/耗时（不记 Key/请求头）。
- 问题（S02-149，task 50 / D3 附录表）：`Table E.5: Neutral PAH flux ratios for log U = 3.00. 中，Size = standard、Ionization = low 行的 3.3/6.2 与 7.7/8.6 两个比值分别是多少？`
- 调用统计：**1 次** HTTP 200；模型 `deepseek-flash`；prompt **2017** tokens、completion **1413** tokens（其中 reasoning 1345）、total **3430** tokens；上游耗时 **5203ms**，客户端端到端 **10109ms**。
- 检索状态：`mode="hybrid"`、`retrieval.used="hybrid_rerank"`、`degraded=false`；stages：fts(8, 24ms) → dense(342→8, 4302ms) → rrf(16→8, 0.07ms) → rerank(16→8, 381ms)。
- 回答原文：`Size = standard、Ionization = low 行中，3.3/6.2 比值为 1.528，7.7/8.6 比值为 3.562。`
- 引用块 id：`["p21_b152", "p21_b9003"]`
- **答案判定：不对。**
  - 对照原文 `p21_b9001`（B1 回填的 Table E.5 表体，log U=3.00）：`standard low 1.193 0.337 4.503 0.296 3.152` → 3.3/6.2=**1.193**、7.7/8.6=**4.503**。
  - 模型给出的 1.528 / 3.562 实际来自 `p21_b9003`（同页另一张表，log U=5.00 的 E.7 表体）。
  - 检索上下文里 **p21_b9001 确实存在（rank 6）**，但模型把 caption `p21_b152`（Table E.5）与错误的表体 `p21_b9003` 关联，引用了 `p21_b152` + `p21_b9003`。
- 结论与根因：B1 回填块已让表格数字可被检索，但**表格块本身不带表号/表题/行列语义**，同页多张同结构表体在上下文中难以区分，模型发生 caption-body 错配；引用校验只保证块存在且进过上下文，不保证语义对应。属于**真实质量问题**，不是接口/检索故障。
- 后续修复建议（未执行，需另立任务）：① 回填时把表题/表号/表头与表体绑定（例如在表体块 `layout` 记 `table_id`，或在上下文标注 `Table E.5 表体`）；② 检索/重排对同页多表体做去重或按表题筛选；③ 答案后校验表体与引用 caption 的表号一致性；④ 评测集复核同类表格题。

## 9. 串表修复后真实 DeepSeek 复验（负责人批准 1 次；2026-12-25 04:00）

- 调用限制：仅 1 次真实调用；`DOCWISE_STAGE1_PROVIDER_RESILIENCE=false`、`DOCWISE_STAGE1_DEEPSEEK_JSON_REPAIR=false` 确保不重试/不二次调用；本地转发代理记录 `count=1`。
- 问题（S02-149，task 50 / D3 Table E.5）：`Table E.5: Neutral PAH flux ratios for log U = 3.00 中，Size = standard、Ionization = low 行的 3.3/6.2 与 7.7/8.6 两个比值分别是多少？`
- 调用统计：**1 次** HTTP 200；`deepseek-flash`；prompt **868** tokens、completion **207** tokens（reasoning 140）、total **1075** tokens；上游 **860ms**，客户端端到端 **6000ms**。
- 检索状态：`mode="hybrid"`、`retrieval.used="hybrid_rerank"`、`degraded=false`；stages：fts(8, 23.5ms) → dense(342→8, 4694ms) → rrf(8→8, 0.06ms) → rerank(8→8, 247ms)。
- 回答原文：`Size = standard、Ionization = low 行的 3.3/6.2 比值为 1.193，7.7/8.6 比值为 4.503。`
- 引用块 id：`["p21_b9001", "p21_b152"]`（表体 `p21_b9001` + 表题 `p21_b152`）
- `verification`：`status="table_match"`、`requested_tables=["E.5"]`、`cited_tables=["E.5"]`、`matched_body_tables=["E.5"]`
- **答案判定：正确**（对照 `p21_b9001` 原文 `standard low 1.193 0.337 4.503 0.296 3.152`：3.3/6.2=1.193、7.7/8.6=4.503）。
- 对比修复前：修复前答成同页 E.7 的 1.528/3.562 且引用 `p21_b152 + p21_b9003`；修复后上下文只保留 Table E.5 表题+表体（其余为普通正文），模型正确引用 `p21_b9001`。
