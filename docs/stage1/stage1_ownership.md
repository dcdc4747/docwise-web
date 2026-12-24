# 阶段 1 文件所有权表与执行波次（v1.1，2026-12-24）

- **唯一集成方**：A（总集成与调度）。B/C/D 不得自行合并到 `stage1-implementation`。
- **基线**：`stage0-baseline` @ `6674a13`；集成分支 `stage1-implementation`。
- **全局并发上限**：同时运行的子 Agent ≤ **4**；分组上限 B≤2、C≤1、D≤1；A 不启动子 Agent。**分组上限相加不等于可扩容**，全局以 4 为硬顶；出现额度/负载/干扰/积压立即降到 2 或 1。
- **占用登记**：`.stage1_coord/agent_slots.md`（各组启动/释放必须更新）。
- **分支/worktree 根目录**：`D:/新建文件夹/docwise-web项目/.stage1_worktrees/`（A 统一创建）。

## 1. 分支与 worktree 注册表

| 组 | 任务 | 分支 | worktree | 状态 |
|---|---|---|---|---|
| A | 总集成/契约/验收 | `stage1-implementation` | 主工作树 `docwise-web/` | 进行中（波次0） |
| B | 组分支 | `stage1/b-retrieval` | — | 已建 |
| B | B1 task_blocks 证据覆盖 | `stage1/b1-evidence-coverage` | `.stage1_worktrees/b1-evidence` | 已集成（`5ffc42a`/`4289c60`；默认关闭） |
| B | B2 Hybrid 检索生产接入 | `stage1/b2-hybrid-search` | `.stage1_worktrees/b2-hybrid` | 待启动（波次1） |
| C | 组分支 | `stage1/c-parsing` | — | 已建 |
| C | C1 Docling/MinerU 可选解析 | `stage1/c1-structured-parser` | `.stage1_worktrees/c1-parser` | 待启动（波次2） |
| C | C2 受控视觉补读 | `stage1/c2-vision-read` | `.stage1_worktrees/c2-vision` | 待启动（波次2，C1 交付后） |
| D | 组分支 | `stage1/d-platform` | — | 已建 |
| D | D1 MCP 生产接入 | `stage1/d1-mcp` | `.stage1_worktrees/d1-mcp` | 待启动（波次3） |
| D | D2 Zotero 接入 | `stage1/d2-zotero` | `.stage1_worktrees/d2-zotero` | 待启动（波次3，D1 交付后） |
| D | D3 密钥保护/加密与日志脱敏 | `stage1/d3-security` | `.stage1_worktrees/d3-security` | 待启动（波次4） |
| D | D4 Provider 降级 + DeepSeek JSON | `stage1/d4-resilience` | `.stage1_worktrees/d4-resilience` | 待启动（波次4，D3 交付后） |
| D | D5 前端配套 | `stage1/d5-frontend` | `.stage1_worktrees/d5-frontend` | 待启动（波次5） |

> 说明：C 组早期在 `.stage1_work_C`（分支 `feat/stage1-c-parsing-vision`）建过工作树，**不是本契约的规范分支**；C 组请改用上表 `c1-parser` / `c2-vision` worktree，旧工作树保持干净、不提交、由 C 自行确认后清理。

## 2. 文件所有权表

> 规则：**每个文件同一时间只有一个写入所有者**。跨组共享文件由 A 管理；`models.py` / `db.py` / `main.py` / `config.py` / `docs/contracts/*` / `backend/.contract/api.json` 只由 A 修改。下表"禁止修改"列对所有组同样适用（尤其 `engine/`、阶段0证据、两处受保护改动）。

| 模块 | 负责人对话 | 子 Agent | 可修改目录/文件（独占） | 禁止修改 | 依赖接口版本 | 分支/worktree | 当前状态 |
|---|---|---|---|---|---|---|---|
| 契约/总集成 | A | — | `docs/stage1/**`、`docs/contracts/**`、`backend/.contract/api.json`、`backend/app/config.py`、`backend/app/main.py`、`backend/app/models.py`、`backend/app/db.py`、`.env.example` | `engine/**`、`backend/scripts/ocr_blocks.py`、`backend/scripts/translate_blocks.py`、两处受保护改动 | v1.0 | `stage1-implementation` | 进行中 |
| B1 证据覆盖 | B | B1 | 新 `backend/app/services/evidence_coverage.py`、新 `backend/scripts/backfill_evidence_blocks.py`、新 `backend/tests/test_evidence_coverage.py`、`backend/app/worker.py`（仅 `_persist_result` 落库段）、`backend/app/routers/tasks.py`（仅 `_serialize_block` 段）、`docs/stage1/B1_evidence_coverage.md` | 上述禁止项 + `routers/ask.py`、`services/search.py`、`llm.py`、`frontend/**`、`models.py/db.py/main.py/config.py` | v1.0 | `stage1/b1-evidence-coverage` / `.stage1_worktrees/b1-evidence` | 已集成（`5ffc42a`/`4289c60`；默认关闭） |
| B2 混合检索 | B | B2 | 新 `backend/app/services/retrieval.py`、新 `backend/app/services/embeddings.py`、`backend/app/services/search.py`、`backend/app/routers/ask.py`、新 `backend/tests/test_hybrid_retrieval.py`、新 `backend/tests/test_retrieval_fallback.py`、`docs/stage1/B2_hybrid_retrieval.md` | 上述禁止项 + `worker.py`、`routers/tasks.py`、`llm.py`、`frontend/**`、`models.py/db.py/main.py/config.py` | v1.0 | `stage1/b2-hybrid-search` / `.stage1_worktrees/b2-hybrid` | 已集成（`3870fa3`/`81f0bc6`；默认关闭） |
| C1 可选解析 | C | C1 | 新 `backend/app/services/structured_parser.py`、新 `backend/tests/test_structured_parser.py`、`docs/stage1/C1_structured_parser.md` | `engine/**`、`ocr_blocks.py`、`translate_blocks.py`、`worker.py`、`routers/**`、`frontend/**`、`models.py/db.py/main.py/config.py` | v1.2 | `stage1/c1-structured-parser` / `.stage1_worktrees/c1-parser` | 已集成（0830413/0fed2d0；默认关闭） |
| C2 视觉补读 | C | C2 | 新 `backend/app/services/vision_read.py`、新 `backend/app/routers/vision.py`、新 `backend/tests/test_vision_read.py`、`docs/stage1/C2_vision_read.md` | `engine/**`、翻译线、`worker.py`、`llm.py`、`frontend/**`、`models.py/db.py/main.py/config.py`（路由注册由 A 在 `main.py` 做） | v1.2 | `stage1/c2-vision-read` / `.stage1_worktrees/c2-vision` | 已集成（ee55742/0a1a149/0fed2d0；N52；默认关闭） |
| D1 MCP | D | D1 | 新 `backend/app/mcp/**`（adapter/policy/audit）、新 `backend/scripts/run_mcp_server.py`、新 `backend/tests/test_mcp_*.py`、`backend/app/agent/packs/_budget.py`（仅会话隔离）、`backend/pyproject.toml` + `backend/uv.lock`（仅加 mcp/jsonschema）、`docs/stage1/D1_mcp.md` | `agent/contracts.py`、`agent/registry.py`、`agent/runtime.py`、现有 routers、`frontend/**`、`models.py/db.py/main.py/config.py`、`.env.example` | v1.1 | `stage1/d1-mcp` / `.stage1_worktrees/d1-mcp` | 已集成（`8ccf97f`；默认关闭） |
| D2 Zotero | D | D2 | 新 `backend/app/connectors/**`（含 `zotero_mock.py`）、新 `backend/app/routers/connectors.py`、新 `backend/tests/test_zotero_connector.py`、`docs/stage1/D2_zotero.md` | `engine/**`、翻译线、`agent/**`、现有 routers、`frontend/**`、`models.py/db.py/main.py/config.py`（路由注册由 A 做） | v1.1 | `stage1/d2-zotero` / `.stage1_worktrees/d2-zotero` | 已集成（`4988e80`；N53–N55；无授权降级交付） |
| D3 安全加固 | D | D3 | `backend/app/logging_setup.py`、`backend/app/agent/crypto.py`、`backend/app/agent/config_store.py`、新 `backend/app/redact.py`、新 `backend/scripts/scan_secrets.py`、新 `backend/tests/test_security_redaction.py` / `test_secret_scan.py`、`docs/stage1/D3_security.md` | `.env`（不得改写/提交/打印值）、`main.py`（已有 `setup_logging()` 调用，无需改）、`engine/**`、`frontend/**`、`models.py/db.py/config.py` | v1.1 | `stage1/d3-security` / `.stage1_worktrees/d3-security` | 已集成（`141b915`/`c7b11e6`；脱敏默认开） |
| D4 Provider 降级/JSON | D | D4 | 新 `backend/app/providers/**`（errors/resilience/json_contract）、`backend/app/llm.py`、`backend/app/agent/runtime.py`（仅 `_human_error` 段）、新 `backend/tests/test_provider_*.py` / `test_llm_json_strict.py` / `test_degradation_paths.py`、`docs/stage1/D4_resilience.md` | `routers/ask.py`（由 B2 接；D4 只提供接口）、`frontend/**`、`models.py/db.py/main.py/config.py`、翻译线 | v1.1 | `stage1/d4-resilience` / `.stage1_worktrees/d4-resilience` | 已集成（`5dc769a`/`93e3521`；默认关闭） |
| D5 前端配套 | D | D5 | `frontend/src/**`（**除 `frontend/src/style.css`**）、新 `frontend/src/stage1.css`、新前端测试文件、`docs/stage1/D5_frontend.md` | `frontend/src/style.css`（受保护）、`backend/**`、`frontend/src/mock/contract.js`（A 维护） | v1.0 | `stage1/d5-frontend` / `.stage1_worktrees/d5-frontend` | 已集成（`7b145aa`；style.css 未动） |

### 2.1 共享/交叉点裁决（避免两组同时改同一文件）

- `backend/app/routers/ask.py`：**仅 B2**；D4 的降级接口通过 `services/providers.py` + `llm.py` 提供，B2 在 ask 里接住异常并映射（或由 A 在集成时统一接线）。D4 不改 ask.py。
- `backend/app/config.py` / `main.py` / `models.py` / `db.py`：**仅 A**。各组需要新配置/路由注册/表结构，提给 A。
- `backend/app/routers/tasks.py`：**仅 B1**（且只动 `_serialize_block` 段）；C2/D2 的新路由放各自新文件 `routers/vision.py`、`routers/connectors.py`。
- `backend/app/worker.py`：**仅 B1**（且只动 `_persist_result` 落库段）；D4 不改。
- `docs/contracts/api.md`、`docs/contracts/data-model.md`、`backend/.contract/api.json`：**仅 A**。
- `frontend/src/mock/contract.js`：**仅 A**（D5 提需求，A 改）。
- 测试文件按模块新建，不共用同一文件；公共夹具 `backend/tests/conftest.py` 归 A，改动需提案。

## 3. 波次与启动条件

| 波次 | 任务 | 并发占用 | 启动条件 | 交付物 |
|---|---|---|---|---|
| 0 | 能力核实、仓库基线、分支/worktree、契约、所有权表 | 0/4 | 负责人指令 | 本文件、`stage1_contract.md`、`00_*` |
| 1 | B1 + B2（小规模试运行 2 个） | 2/4 | 波次0提交 + 契约可读 + 占用登记 | 各自分支提交 + 测试 + 报告；A 集成后释放 |
| 2 | C1 → C2（C 组 ≤1） | ≤1 | C1 交付并集成后启 C2；全局有空位可提前但 C 组不超 1 | 解析接口/视觉接口 + 测试 + 报告 |
| 3 | D1 → D2（D 组 ≤1） | ≤1 | D1 交付并集成后启 D2 | MCP 适配层 / Zotero 连接器 + 测试 + 报告 |
| 4 | D3 → D4（D 组 ≤1） | ≤1 | D3 交付并集成后启 D4 | 安全加固 / Provider 降级与 JSON 稳定性 + 测试 + 报告 |
| 5 | D5 前端配套 + A 总集成回归/演示路径/验收证据 | ≤1 | 后端接口稳定；D5 可更早做静态配套 | 前端提交 + 构建/测试；`docs/stage1/acceptance.md` |

- 补位原则：**交付 → A 审查集成 → 释放 worktree/Agent → 下一项补位**；全局同时运行子 Agent 不超过 4；试运行 2 个确认额度/负载/质量后再考虑扩到 4（当前不扩）。
- 每波开始前 A 汇报：任务、子 Agent 数、全局占用/上限、分支/worktree/所有权、接口版本、交付物、风险。
- 每个子 Agent 交付后收集：完成情况、commit SHA、文件清单、接口变更、测试命令与真实结果、指标、未解决问题、回退方法、是否需负责人决策、能否释放。
- 每波结束 A 汇报：已集成模块、未完成与原因、测试/验收证据、当前占用、补位计划、对主链路影响、是否有需批准的付费调用。

## 4. 状态更新约定

- 子 Agent 完成/阻塞时，在 `.stage1_coord/` 写交付单（`<任务>_delivery_<日期>.md`），包含上述字段，并更新 `agent_slots.md` 释放名额。
- A 集成后在本文件更新状态列与 `docs/stage1/acceptance.md`。
