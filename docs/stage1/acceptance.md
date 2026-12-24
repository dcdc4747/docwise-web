# 阶段1 集成验收记录

> 规则：A 是唯一集成方；每模块记录 commit SHA、改动文件、测试真实结果、开关默认值、回退方法与结论。**验收不过的模块默认关闭**。

## 1. C1 可选结构化解析（Docling / MinerU）

- 状态：**已集成**（`stage1-implementation` @ `0fed2d0`，原分支 `stage1/c1-structured-parser` @ `0830413`）
- 交付提交：`403336b`（实现+测试）、`ff7f9ff`（OCR 坐标修正）、`0830413`（报告）
- 修改文件：新增 `backend/app/services/structured_parser.py`、`backend/tests/test_structured_parser.py`、`docs/stage1/C1_structured_parser.md`；未改既有文件
- 接口：`parse_document(pdf_path, *, engine="pymupdf", pages=None) -> ParseResult`；开关 `DOCWISE_STAGE1_STRUCTURED_PARSER`（**默认 false**）/ 引擎 `DOCWISE_STAGE1_STRUCTURED_PARSER_ENGINE`（默认 pymupdf）
- 审查结论：全部新增、未碰 `engine/` 与翻译线；失败如实 `unavailable/unsupported/error`；TableRef `evidence_status` 恒 `unverified`，不冒充已验证；`SourceChannel` 已扩 `docling/mineru`（契约 v1.2）；追加字段 `schema_version/source/metrics` 已批准
- 测试真实结果（主仓集成后）：`ruff check .` 通过；`check_contract.py` 87=87 通过；`pytest -q` **806 passed**（含 C1 25 + C2 26）
- 回退：开关默认 false；`git revert ff7f9ff 403336b`；无迁移、无新生产依赖
- 结论：**通过**；默认关闭，待负责人决定是否启用（Docling/MinerU 许可/体积未做 0.8 式审查，启用前需确认）

## 2. C2 受控视觉补读

- 状态：**已集成**（`stage1-implementation` @ `0fed2d0`，原分支 `stage1/c2-vision-read` @ `0a1a149`）
- 交付提交：`ee55742`（实现+测试）、`0a1a149`（报告）；集成提交 `45c09a4`（merge）
- 修改文件：新增 `backend/app/services/vision_read.py`、`backend/app/routers/vision.py`、`backend/tests/test_vision_read.py`、`docs/stage1/C2_vision_read.md`；A 集成时改 `backend/app/main.py`（注册 router）、`backend/.contract/api.json`（N52 + 总数 87）、`docs/contracts/api.md`（§2.12）、`docs/stage1/stage1_contract.md`（v1.2）
- 接口：`POST /api/tasks/{task_id}/vision-read`（**N52**；原 N46 与既有 Agent 端点撞号已改）；开关 `DOCWISE_STAGE1_VISION_READ`（**默认 false**）；失败态 `failure_state="visual_unavailable"`、成功追加 `checks` 已批准
- 审查结论：默认关闭时 `disabled` 且零外部请求；失败 `text=""`、`evidence_status="unverified"`、不伪造视觉证据；Key 只读配置/环境变量不打印；预算/缓存/重试有单测；未碰受保护文件与翻译线
- 真实小样本（C 交付，免费 glm-4v-flash）：6 次图像请求 / 7,151 tokens；ok=4（cross_modal 2 / visual_only 1 / conflict 1）、invalid_response=2（如实失败）；失败注入矩阵全覆盖
- 测试真实结果（主仓集成后）：`ruff check .` 通过；`check_contract.py` 87=87 通过；`pytest -q` **806 passed**
- 回退：开关默认 false；`git revert ee55742`（并撤 N52 注册与 api.json 条目）；无迁移、无新依赖
- 结论：**通过**；默认关闭（真实样本 2/6 解析失败，按可失败设计，不阻塞文本证据）

## 3. 受保护未提交改动核对（每次集成必查）

- `backend/tests/test_agent_core.py` sha256 = `6eeef0f383e92131876412abec64a8e1a04536db16652d1d39f1355d8df76702`
- `frontend/src/style.css` sha256 = `d540f9cca6be2ecb76fbe7b2d3ad10872ea68d8fed045e2a5086f10d8f2bdcfe`
- 集成 C1/C2 后哈希未变，未纳入任何提交。

## 4. 待集成模块

B1、B2、D1–D5（见 `stage1_ownership.md` 状态列）。

## 5. D1 MCP 只读适配层

- 状态：**已集成**（`stage1-implementation` @ `8ccf97f`，原分支 `stage1/d1-mcp` @ `9177f02`）
- 修改文件：新增 `backend/app/mcp/{__init__,adapter,policy,audit}.py`、`backend/scripts/run_mcp_server.py`、4 个 `test_mcp_*.py`、`docs/stage1/D1_mcp.md`；改 `backend/app/agent/packs/_budget.py`（仅 session_id 隔离 + 线程锁 + reset_session，旧路径兼容）、`backend/pyproject.toml`（mcp==2.4.1、jsonschema>=4.26,<5）
- 接口：stdio 本地单用户只读适配层；`DOCWISE_STAGE1_MCP`（**默认 false**）；白名单 `search_library,read_blocks`（只能收窄）；身份由 `DOCWISE_STAGE1_MCP_USER_ID` 服务端注入；schema 1:1（`additionalProperties:false` 不丢）；返回 `{data,note,summary,truncated}` 合法 JSON；审计只记元信息
- 审查结论：未触碰 `agent/contracts|registry|runtime`、现有 routers、config/main/api.json、前端、翻译线；写工具不可见；未知参数/冒充 user_id 拒绝；异常不泄漏 SQL/Key/路径；受保护文件未动
- 测试真实结果：`ruff check .` 通过；`check_contract.py` 87=87 通过；D1 模块 **36 passed**；`test_agent_core.py` **29 passed**（`_budget.py` 改动回归）；交付时全量 791 passed
- 回退：开关默认 false（脚本拒绝启动）；`git revert 9177f02`；无 DB 迁移
- 遗留：`uv.lock` 未更新（本机 uv 写入受环境限制，CI `uv sync` 会解析新依赖；需在可写环境补跑 `uv lock`）；远程 HTTP/多用户认证未实现（不在阶段1承诺）；`list_tasks` 未开放
- 结论：**通过**；默认关闭

## 6. B2 混合检索生产接入（Dense + FTS5 + RRF + Rerank）

- 状态：**已集成**（`stage1-implementation` @ `3870fa3`，原分支 `stage1/b2-hybrid-search` @ `74bee7b`）
- 修改文件：新增 `backend/app/services/embeddings.py`、`backend/app/services/retrieval.py`、`backend/tests/test_hybrid_retrieval.py`、`backend/tests/test_retrieval_fallback.py`、`docs/stage1/B2_hybrid_retrieval.md`；改 `backend/app/services/search.py`（仅追加共用 FTS 函数，原行为不变）、`backend/app/routers/ask.py`（超阈值路径接 hybrid，追加 `mode=hybrid` 与 `retrieval`）
- 接口：`retrieve(db, *, user_id, task_id, query, limit=None, requested="auto")`；开关 `DOCWISE_STAGE1_HYBRID_RETRIEVAL`（**默认 false**）；模型/超时/top_n/rrf_k 用 A 预置配置；零 schema 变更
- 降级矩阵（单测覆盖）：embedding 失败→FTS5-only（`used=fts, degraded=true`）；rerank 失败→RRF（`used=hybrid_rrf`）；无命中不调 LLM；检索异常不 500；重试仅 429/5xx/超时、熔断 30s；Key 不进日志/异常
- 真实指标（B 交付，免费 SiliconFlow，300 条同阶段0语料/页级金标，643 次调用 / 831,392 tokens，0 失败/0 重试/0 降级；DeepSeek 0）：
  - FTS5-only R@5 0.7844 / MRR@5 0.6181 / nDCG@5 0.6508
  - hybrid_rrf R@5 0.9078 / MRR@5 0.7619 / nDCG@5 0.7904
  - **hybrid_rerank R@5 0.9339 / MRR@5 0.8495 / nDCG@5 0.8619**（较 FTS5 R@5 +14.95pp；与 0.5 PoC 0.9372 差 0.0033，来自确定性平局键）
  - 端到端 avg 436.78ms / p50 367.37ms / p95 990.98ms；T6/T8 rerank 相对 RRF 有回退（已如实记录）
- 审查结论：未碰 config/models/db/main/worker/llm/前端/翻译线；`_keep_known_sources`、锚点补入、`memory_hint`、`record_ask` 均保留；受保护文件未动
- 测试真实结果（主仓集成后）：`ruff check .` 通过；`check_contract.py` 87=87 通过；B2 模块 + ask + contract **52 passed**（B2 新增 37）
- 回退：开关默认 false → 完全走现网 FTS 路径；`git revert 74bee7b`；无迁移
- 遗留：开关开启时对归档任务问答会因检索排除归档而无命中（契约 §3.1 作用域要求；默认关闭不影响现网）；是否默认开启待负责人决定
- 结论：**通过**；默认关闭

## 7. D2 Zotero 只读连接器（无授权条件下的阶段性交付）

- 状态：**已集成**（`stage1-implementation` @ `4988e80`，原分支 `stage1/d2-zotero` @ `465d281`）
- 修改文件：新增 `backend/app/connectors/{__init__,zotero,zotero_mock}.py`、`backend/app/routers/connectors.py`、`backend/tests/test_zotero_connector.py`、`docs/stage1/D2_zotero.md`；A 集成改 `main.py`（注册 router）、`api.json`（N53–N55，总数 90）、`docs/contracts/api.md` §2.12、D2 文档/注释 N 号改 N53–N55
- 接口：`ZoteroConnector`（status/list_items/search_metadata/preview_import/import_items）；状态 `disabled|not_configured|unauthorized|unavailable|mock|ok` + `provider=real|mock`；开关 `DOCWISE_STAGE1_ZOTERO`（**默认 false**）/ `DOCWISE_STAGE1_ZOTERO_MODE`；HTTP 端点 N53/N54/N55（需登录）
- 审查结论：只读（测试断言全部 GET）；无 Key 时如实 `not_configured`/`disabled`；mock 显式标 `provider=mock` 不计真实；不落库（`persisted=false`）；Key 不泄漏；未改 config/models/db/前端/翻译线；受保护文件未动
- 真实连接：**0 次**（本机无 Zotero 桌面端/本地库/Key）；真实授权验收清单见 `docs/stage1/D2_zotero.md` §6，**未声称真实连接完成**
- 测试真实结果：`ruff check .` 通过；`check_contract.py` 90=90 通过；D2 21 passed（+contract/ask 共 36 passed）；交付时全量 776 passed
- 回退：开关默认 false（0 网络请求）；`git revert 465d281`（并撤 N53–N55 注册与 api.json 条目）；无 DB 迁移
- 遗留：真实库连接待用户授权后按清单验收；`import_items` 持久化方案待 A 裁决（阶段1不落库）；未引入 pyzotero
- 结论：**通过（阶段性/无授权降级交付）**；默认关闭，真实库连接标记未验证

## 8. D3 安全加固（密钥保护 / 日志脱敏 / 泄漏扫描）

- 状态：**已集成**（`stage1-implementation` @ `141b915` + 扫描器误报修复提交；原分支 `stage1/d3-security` @ `2420ed9`）
- 修改文件：新增 `backend/app/redact.py`、`backend/scripts/scan_secrets.py`、`backend/tests/test_security_redaction.py`、`backend/tests/test_secret_scan.py`、`docs/stage1/D3_security.md`；改 `backend/app/logging_setup.py`（handler 级脱敏 Filter）、`backend/app/agent/crypto.py`（补密钥管理说明，加密格式不变）、`backend/app/agent/config_store.py`（`api_key` 不进 repr + `safe_dict()` 掩码）
- 开关：`DOCWISE_STAGE1_LOG_REDACT`（**默认 true**，纯防御性；可设 false 关闭）
- 审查结论：未改 `.env`/main.py/config.py/models.py/db.py/前端/翻译线；脱敏覆盖 msg/args/异常栈/uvicorn/httpx；扫描用 `git ls-files -z`；未处置 AGPL、未声称合规
- 测试真实结果：`ruff check .` 通过；D3 新增 **19 passed**；`test_agent_core.py` 回归 29 passed（合计 48 passed）；全仓泄漏扫描 **584 文件 / 0 命中**（修复了 D2 测试变量与文档示例的 4 处误报后）
- 回退：`DOCWISE_STAGE1_LOG_REDACT=false`；`git revert 2420ed9`；无 DB 迁移、加密格式兼容
- 遗留：AGPL 仍待负责人拍板；仓库外 `资料/API_KEY.env` 建议限权/轮换；`DOCWISE_SECRET` 轮换需一次性重加密脚本（仅给流程）；Windows `.env` ACL 需运维设置
- 结论：**通过**（安全加固项通过；AGPL 合规仍未处置、未声称合规）

## 9. D4 Provider 故障降级与 DeepSeek JSON 稳定性

- 状态：**已集成**（`stage1-implementation` @ `5dc769a` + A 接线 `93e3521`；原分支 `stage1/d4-resilience` @ `20e8ee5`）
- 修改文件：新增 `backend/app/providers/{__init__,errors,resilience,json_contract,client}.py`、4 个测试文件、`docs/stage1/D4_resilience.md`；改 `backend/app/llm.py`（统一经 Provider 层 + JSON 严格校验/有限重试）、`backend/app/agent/runtime.py`（仅 `_human_error` 映射 ProviderError）；A 集成改 `backend/app/routers/ask.py`（新增 `_call_answer_question` 捕获 ProviderError → 中文 503）、新增 `backend/tests/test_ask_provider_error.py`
- 开关：`DOCWISE_STAGE1_PROVIDER_RESILIENCE`（**默认 false**：1 次尝试、不重试不熔断）、`DOCWISE_STAGE1_DEEPSEEK_JSON_REPAIR`（**默认 false**：坏 JSON 不重试）
- 接口：`ProviderError` 子类（Config/Auth/RateLimit/Timeout/Server/Connection/BadResponse/CircuitOpen）；`chat/embed/rerank`；`parse_json_object`；`fallback_for(stage, exc)`；重试仅 429/5xx/超时/连接，上限 `1+retry`（retry≤5），熔断按 provider+model（3 次/30s）；坏 JSON/缺字段/空答案抛错不返回空壳
- 审查结论：未碰 config/main/models/db/前端/翻译线；Key 不进日志/异常；未绕过引用校验；`ask.py` 由 A 补齐 503 映射（不 500、不泄漏栈）
- 测试真实结果：`ruff check .` 通过；契约闸 90=90 通过；D4 模块 46 passed + A 新增 3 passed + ask/hybrid/fallback 回归共 **96 passed**；交付时全量 801 passed；DeepSeek 真实调用 **0 次**（全 mock）
- 回退：两个开关默认 false；`git revert 20e8ee5` + A 接线 revert；无 schema 变更
- 遗留：未做真实厂商故障注入（0 付费调用；如需真实小样本先报审批）；导读 JSON 截断抢救保持既有行为（问答 schema 已严格）
- 结论：**通过**；默认关闭

## 10. B1 task_blocks 证据覆盖修复

- 状态：**已集成**（`stage1-implementation` @ `5ffc42a` + 测试夹具修复；原分支 `stage1/b1-evidence-coverage` @ `55e7783`）
- 修改文件：新增 `backend/app/services/evidence_coverage.py`、`backend/scripts/backfill_evidence_blocks.py`、`backend/tests/test_evidence_coverage.py`、`docs/stage1/B1_evidence_coverage.md`；改 `backend/app/worker.py`（仅 `_persist_result` 末尾开关段，19 行）、`backend/app/routers/tasks.py`（仅 `_serialize_block` 追加 `source`/`evidence_status`）
- 接口：`diagnose_coverage` / `build_backfill_blocks` / `apply_backfill_blocks` / `rollback_backfill_blocks`；回填块 `p{page_index}_b{9000+seq}`、`layout.source="text-layer-backfill"`、`translated=null`；开关 `DOCWISE_STAGE1_EVIDENCE_BACKFILL`（**默认 false**）；零 schema 变更
- 审查结论：不改已有块/不改翻译引擎/不改扫描件 OCR；非 completed 与 OCR 任务不回填；抽取失败诚实报告并脱敏路径；脚本默认 dry-run、`--apply` 前 `VACUUM INTO` 备份、`--rollback` 只删回填块；主仓 `backend/data/docwise.db` 未被修改
- 指标（B 交付，0.6b 同口径 15 页/100 题临时库副本）：num_recall 0.1018→**1.0000**、token_recall 0.2751→**0.7825**、symbol_recall 0→**0.7941**、row_coverage 0.2576→**0.9927**；table-heavy num 0.0074→1.0000；全库副本 15 任务/2607 块可回填（主库未执行 apply）
- 测试真实结果：`ruff check .` 通过；契约闸 90=90 通过；B1 **13 passed**（含真实 task50 回填/二次 apply 0 新增/rollback 恢复/FTS 命中 1.771/脚本 CLI）；B1+相关回归 88 passed + 2 skipped（修复夹具后 13 passed）
- 回退：开关默认 false；脚本 `--rollback`；`git revert 55e7783`；写前自动备份
- 遗留：回填块 `translated=null`；worker 同步回填图密集 PDF 约 23s（默认关闭）；旧公式文献回填块较多（全库 apply 需负责人拍板）；`row_range` 未加
- 结论：**通过**；默认关闭；**未对主库执行全库 apply**

---

## 11. A 总验收：独立复跑记录（2026-12-25 00:22，D5 集成前）

### 11.1 检索指标独立复跑（集成后代码，非 B2 分支）

- 脚本：`D:/新建文件夹/docwise-web项目/.stage1_state/run_stage1_retrieval_eval.py`（由 B2 评测脚本复制，BACKEND 指向主仓集成代码；同 15 文档/1399 块语料 + 300 条页级金标）
- 结果文件：`.stage1_state/out/metrics_b2_a_full_20261225_002106.json`
- 调用：SiliconFlow 免费模型 embedding 297 次（9,738 tokens，文档块命中外部缓存）+ rerank 300 次（646,541 tokens）；**0 重试 / 0 失败 / 0 降级**；DeepSeek **0 次**
- 结果（300 条，主 K=5）：
  - FTS5-only：R@5 0.6667（探针3条）… 全量见 `metrics_b2_a_probe`/`a_full`；全量 hybrid_rrf R@5 **0.9078** / MRR@5 **0.7624** / nDCG@5 **0.7907**
  - **hybrid_rerank：R@1 0.7283 / R@3 0.8883 / R@5 0.9322 / R@8 0.9406 / MRR@5 0.8478 / nDCG@5 0.8598**
  - 与 B2 交付（R@5 0.9339 / MRR 0.8495 / nDCG 0.8619）差异 ≤0.002（1 条样本页序差异），结论一致：hybrid_rerank 显著优于 FTS5 与 RRF
  - 阶段耗时：fts avg 1.96ms / dense avg 88.22ms / rrf 0.02ms / rerank avg 287.91ms；端到端 wall 68.8s（3 并发）
- 说明：评测语料为阶段0 15 文档/1399 块，**不是生产全库**，数字仅用于同语料对比，不代表生产准确率。

### 11.2 故障注入相关测试（集成后代码）

- 命令：`pytest -q tests/test_retrieval_fallback.py tests/test_vision_read.py tests/test_degradation_paths.py tests/test_provider_retry.py tests/test_llm_json_strict.py tests/test_ask_provider_error.py tests/test_security_redaction.py`
- 结果：**100 passed**（覆盖 embedding/rerank 429/5xx/超时/坏 JSON/无 Key、DeepSeek 429/503/401/超时/坏 JSON、视觉限流/超时/坏 JSON/预算/关闭、Provider 重试/熔断、ask 中文 503、日志脱敏）

### 11.3 契约闸与泄漏扫描

- `scripts/check_contract.py`：**通过，锚点 90 = 代码 90 = 声明 90**
- `scripts/scan_secrets.py --repo docwise-web`：**599 文件 / 0 命中**（跳过二进制 28）
- 受保护未提交改动：`test_agent_core.py` / `style.css` sha256 与基线一致，未进入任何提交

## 12. D5 前端配套

- 状态：**已集成**（`stage1-implementation` @ `7b145aa`，原分支 `stage1/d5-frontend` @ `7551364`）
- 修改文件：新增 `frontend/src/stage1Status.js`、`frontend/src/stores/useStage1.js`、`frontend/src/components/Stage1AnswerStatus.vue`、`Stage1ServiceStatus.vue`、`frontend/src/stage1.css`、3 个前端测试文件、`docs/stage1/D5_frontend.md`、`docs/stage1/screenshots/stage1_states_preview.png`；改 `frontend/src/main.js`（仅加一行 import）、`AgentChat.vue`、`stores/useAgent.js`、`ReadView.vue`、`MeView.vue`
- 审查结论：**未改 `frontend/src/style.css`**（受保护）；未改 `mock/contract.js`、backend/**、契约；展示规则按契约 §10：未核验不吹成已核验、OCR 未核验、视觉补读、冲突、无依据拒答 vs 服务不可用、检索降级横幅（不显示原始分）、能力开关读 `/api/health.features`、Zotero mock 显式「非真实连接」；缺省字段兼容不报错
- 测试真实结果（主仓集成后）：`npm test` **64 files / 792 passed**（基线 760 + 32）；`npm run build` **成功**（仅既有 chunk 体积提示）
- 回退：`git revert 7551364`；后端 features 全 false 即无新入口；无 DB/接口破坏性变更
- 遗留：`evidence[]/degraded[]/answer_status/refusal_reason` 公共字段按契约暂缓，前端按 `mode` + `retrieval` + `sources` + `text_source` 推导；`/api/agent/chat` 与 `/stream` 尚未下发 `retrieval`/`mode`（仅 `/api/tasks/{id}/ask` 已下发），AgentChat 的降级横幅待后续接线；截图为组件状态静态预览非真实后端 E2E
- 结论：**通过**

---

## 13. 阶段1 最终总验收结果（2026-12-25 00:26）

| 检查项 | 结果 |
|---|---|
| 后端全量 pytest（集成后 `7b145aa`） | **981 passed, 2 warnings**（153.87s；`--basetemp` 仓库外） |
| 前端全量 vitest | **64 files / 792 passed**（基线 760 + 32） |
| 前端构建 `vite build` | **成功** |
| 契约闸 `scripts/check_contract.py` | **通过：锚点 90 = 代码 90 = 声明 90** |
| ruff（整个 backend，含 scripts） | **All checks passed** |
| 泄漏扫描 `scan_secrets.py` | **608 文件 / 0 命中**（跳过二进制 29） |
| 检索指标独立复跑（集成代码，300 条） | hybrid_rerank R@5 **0.9322** / MRR@5 **0.8478** / nDCG@5 **0.8598**；hybrid_rrf R@5 **0.9078**；0 失败/0 重试；与 B2 交付差 ≤0.002 |
| 故障注入相关测试 | **100 passed**（B2 降级矩阵、C2 视觉失败态、D4 Provider/JSON、A ask 503、D3 脱敏） |
| 受保护未提交改动 | `test_agent_core.py` / `style.css` sha256 与基线一致；**未纳入任何提交** |
| 未合并 `main` | `main` 仍为 `914b521`；阶段1仅在 `stage1-implementation` |
| DeepSeek 真实调用 | **0 次**（阶段1全程；无需付费审批） |
| 全局子 Agent 占用 | **0 / 4**（B/C/D 全部释放） |
| 模块开关默认 | 全部 `false`（仅 `DOCWISE_STAGE1_LOG_REDACT` 默认 `true`） |

---

## 14. 负责人拍板全部启用后的复验（2026-12-25 00:46）

- 默认开关：8 个阶段1模块开关全部改 `true`（日志脱敏保持 `true`）；契约 v1.3；提交 `3cc5453`。
- B1 主库全库回填：**inserted=2607**（15 任务），块数 4482→7089；已有 4482 行零变化（missing=0/changed=0）；`translated` 总字符 243,748 不变；二次 apply **0 新增 / 2607 skipped**；备份 `.stage1_state/backups/docwise-before-b1-20261225.db` 与脚本自动备份。详见 `enablement_record.md` §2。
- `uv.lock`：补入 `mcp==2.4.1` / `jsonschema` 及传递依赖，`uv lock --check` 通过；提交 `3cc5453`。
- 启用后回归：后端 **984 passed**；前端 **792 passed** + `vite build` 成功；契约闸 **90=90**；ruff 通过；泄漏扫描 **610 文件 / 0 命中**。
- 实际服务冒烟（本地 mock DeepSeek，0 付费）：health `features` 全 true；demo 登录；任务 43 块含 `source/evidence_status`；任务 50 有 179 个回填块；Zotero `not_configured/real`；`/ask` 返回 `mode=hybrid`、`retrieval.used=hybrid_rerank`、`source_block_ids=["p0_b4"]`。详见 `enablement_record.md` §6。
- C1/C2 未接入问答上下文，列为遗留（开关 true，服务/N52 可用；问答仍用 task_blocks + 混合检索）。
- 推送：`stage1-implementation` 已推 origin 与 gitee；`main` 未合并。

---

## 15. 串表修复（2026-12-25 03:52，S02-149 真实冒烟答错后）

- 问题：真实 DeepSeek 单条冒烟 S02-149（D3 Table E.5）引用同页 E.7 表体 `p21_b9003`，答成 1.528/3.562（正确 1.193/4.503）。
- 修复：
  - B1 回填块 `layout` 追加 `table_id/table_label/table_caption/table_caption_block_id/table_header`；存量 2607 回填块扫描，**34 个表体块完成绑定**（task 49/50 各 17），其余 2573 为正文/公式/无表题块不强行绑定；二次 apply `bound=0/unchanged=34`。
  - 检索按问题表号过滤其他表表体/表题并优先目标表题+表体；重排文本前置 `[Table X 表体] 表题/表头`。
  - 上下文标注 `【Table X 表体】`；`/ask` 追加 `verification` 表号引用校验：`table_mismatch` 拒答并清空引用、`table_unverified` 标注、`table_match` 正常。
- 离线复核（D3 全部 26 道 T4 表格题，生产 `retrieve`，免费模型）：目标表体进入 top2 **26/26**，串表污染 **0**，降级 **0**。
- 新增测试：`backend/tests/test_table_binding.py` **6 passed**。
- 全量回归：后端 **990 passed**；前端 **64 files / 792 passed** + `vite build` 成功；契约闸 **90=90**；ruff 通过；泄漏扫描 **611 文件 / 0 命中**；受保护两文件哈希未变。
- 契约升级 **v1.4**；文档 `docs/stage1/table_binding_fix.md`；主库回填绑定备份 `.stage1_state/backups/docwise-20261225-034006.db`（及 034416）。
- 未再调用真实 DeepSeek；如需再真问一条验证，先报数等负责人批准。
