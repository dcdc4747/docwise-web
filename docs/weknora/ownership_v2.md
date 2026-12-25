# WeKnora 升级（v2）· 文件所有权表与分支登记（W0 冻结）

- 日期：2026-12-25
- 基线：`refactor/decouple-integration` @ `81fffcd8a015c708ac2360756e2bba28170ce571`
- 契约：`docs/contracts/weknora-agent-v2.md`（`weknora-agent-v2`，冻结）
- 规则：**每个文件同一时间只有一个写入所有者**；`models.py` / `contracts.py` / `config.py` / `main.py` / `db.py` / `backend/.contract/api.json` / `docs/contracts/**` / `tests/conftest.py` / `docs/weknora/**` 只由 A 修改；B/C/D 需要新字段先提 proposal 给 A，由 A 统一落共享文件。
- 全局子 Agent 同时运行上限 **4**（含后台未结束的）；每波实际配额见开工令。
- 红线：`engine/**` 与翻译线 OCR 为全局保护区；两处受保护改动（`backend/tests/test_agent_core.py`、`frontend/src/style.css`）任何组不得触碰（不 reset/checkout/stash/格式化/暂存/提交）。

## 1. 分支与 worktree 规划

| 组 | 分支 | worktree（统一根） | 状态 |
|---|---|---|---|
| A | `refactor/weknora-agent-integration` | `D:/新建文件夹/docwise-web项目/.weknora_worktrees/integration` | **已建（W0）@81fffcd；W1 已集成 C @036b176+** |
| B | `refactor/weknora-retrieval` | `D:/新建文件夹/docwise-web项目/.weknora_worktrees/retrieval` | W2 开工令创建（基线见 W2_kickoff） |
| C | `refactor/weknora-parser` | `D:/新建文件夹/docwise-web项目/.weknora_worktrees/parser` | **已建（W1）@df37b99；W2 从最新集成分支续开新任务分支** |
| D | `refactor/weknora-platform` | `D:/新建文件夹/docwise-web项目/.weknora_worktrees/platform` | W2 开工令创建（基线见 W2_kickoff） |

> 规则：B/C/D 的 worktree 均从 **`81fffcd`（或最新已批准的集成分支提交，按开工令指定）** 拉出，**不**基于旧解耦 worktree；一任务一分支、分提交、不堆叠、不强推；推 origin + gitee；**不合并 `main`**，不自行合并到集成分支（由 A cherry-pick/合并并记录）。

## 2. 文件所有权表（v2）

| 模块/边界 | 负责组 | 独占可改文件 | 只读/禁止修改 | 契约版本 |
|---|---|---|---|---|
| 契约/共享模型/集成/迁移审批 | **A** | `backend/app/models.py`、`backend/app/decouple/contracts.py`、`backend/app/config.py`、`backend/app/main.py`、`backend/app/db.py`、`backend/app/decouple/retrieval_service.py`（facade + `ChunkAdminService` 协议，**唯一写入者 A**）、`backend/app/decouple/contracts.py`（含 v2 异常/`ChunkListPage`）、`docs/contracts/**`、`docs/weknora/**`、`backend/.contract/api.json`、`backend/tests/conftest.py`、`backend/tests/test_decouple_contract.py`、`backend/tests/test_weknora_*.py`、`backend/scripts/migrate_decouple_v1.py` | `engine/**`、翻译线 OCR、两处受保护改动、B/C/D 独占文件 | weknora-v2.0 |
| B 检索证据链 | **B** | `backend/app/decouple/indexer.py`、`backend/app/decouple/retrieval_backend.py`、**新增** `backend/app/decouple/chunker.py`、**新增** `backend/app/decouple/generation.py`、**新增** `backend/app/decouple/embedding_cache.py`、`backend/app/decouple/chunk_store.py`、`backend/app/decouple/chunk_edit.py`、`backend/app/decouple/adapters/agent_adapter.py`、`backend/app/services/embeddings.py`（仅 embedding 持久缓存适配，不改既有公共签名/降级矩阵）、`backend/tests/test_weknora_b_*.py`、`backend/tests/test_decouple_indexer*.py`、`test_decouple_retrieval*.py`、`test_decouple_chunk_edit*.py`、`test_decouple_w2*.py`、`docs/weknora/B_*.md` | `models.py/contracts.py/config.py/main.py`、`routers/**`、`agent/**`（`adapters/agent_adapter.py` 可改）、`worker.py`、`frontend/**`、`engine/**`、C 的 parsers、D 的文件 | weknora-v2.0 |
| C 解析多模态 | **C** | `backend/app/decouple/parsers/**`（含新增 `docx_parser.py`、`markdown_v2.py`、`table_v2.py` 等）、`backend/app/decouple/evidence_builder.py`、`backend/app/decouple/vision_ingest.py`、新增独立 `VisionIngestWorker`（建议 `backend/app/decouple/vision_worker.py` 新文件，若需挂 worker 进程入口由 A 接线）、`backend/app/services/structured_parser.py`、`backend/app/services/vision_read.py`、`backend/tests/test_decouple_parser*.py`、`test_decouple_evidence*.py`、`test_decouple_w4c1_vision_ingest.py`、新增 `test_decouple_vision_worker.py`、`docs/weknora/C_*.md` | `engine/**`、翻译线 OCR（`scripts/ocr_blocks.py`/`translate_blocks.py`/`translation.py`）、`parsers/base.py` 协议由 A 冻结、`models.py/db.py/main.py/config.py`、`routers/**`、`worker.py`、`frontend/**` | weknora-v2.0 |
| D 平台配套 | **D** | `backend/app/routers/decouple.py`（挂载由 A 做）、**新增**视觉任务路由文件 `backend/app/routers/vision_jobs.py`（或经 A 批准的命名）、**新增**块编辑路由 `backend/app/routers/chunks.py`、`backend/app/routers/vision.py`（仅非破坏追加，需 A 批准）、`frontend/src/**`（**除 `style.css`**）、`frontend/tests/**`、`frontend/src/api.js`（或独立 api chunk 文件）、`backend/scripts/migrate_weknora_v2.py`、`backend/scripts/purge_embedding_cache.py`、`backend/scripts/**` 中 v2 验收/迁移脚本、`backend/tests/test_decouple_adapters*.py`、`test_weknora_*.py`、`docs/weknora/D_*.md`、`docs/weknora/acceptance/**`、`backend/tests/test_weknora_d_*.py` | `frontend/src/style.css`（受保护）、`engine/**`、`models.py/contracts.py/config.py/main.py/db.py`、`docs/contracts/**`、`backend/.contract/api.json`（A 维护；D 提交新增端点清单由 A 写入）、B/C 独占文件 | weknora-v2.0 |

### 2.1 共享/交叉点裁决

- **契约冻结**：`docs/contracts/weknora-agent-v2.md`、`docs/weknora/W0_baseline_review.md`、`docs/weknora/ownership_v2.md` 由 A 冻结；B/C/D 只实现/调用。需变更字段 → 提 proposal（字段名、类型、默认值、理由、影响面、迁移影响）→ A 批准并更新契约后再改代码。
- **`contracts.py` / `models.py` / `config.py` / `main.py`**：A 在 W1 首批提交统一落地新增字段/表/路由挂载；B/C/D 不得改。
- **`routers/ask.py`、`routers/agent.py`、`agent/runtime.py`、`agent/packs/**`**：W3 接入由 A 主导或 A 书面授权单写者（D 或 B），单写者原则；D 只改 `adapters/agent_adapter.py`（B 的文件）需 B 同意并写进交付单。
- **`chunk_store.py`**：B 独占；C 经 `vision_ingest` 调 `persist_vision_drafts` 接口不直接改 `chunk_store.py`。
- **`retrieval_service.py`**：**唯一写入者 A**（facade 协议/方法/异常转发）；B 只在 `retrieval_backend.py` 实现 `ChunkAdminService` 同名方法（W1 裁决 P6，修正此前通知清单与本表不一致）。
- **C 新增 W2 文件**：`docs/weknora/fixtures/parse_artifact_v2_sample.json`（C 独占）；`backend/app/decouple/parsers/docx_parser.py` 的 source_channel 小修由 C 做。
- **`backend/tests/test_decouple_parser_v2_*.py`**：C 独占；W1 集成时 A 仅修正 `test_decouple_parser_v2_markdown.py` 一处 `parser_supports` 断言（留痕于 `W1_adjudication.md`）。
- **`backend/tests/conftest.py`**：A 独占；新增公共夹具由 A 落地。
- **新增路由挂载与契约闸**：D 提供路由与端点清单 → A 修改 `main.py` + `backend/.contract/api.json` + `docs/contracts/api.md` → 过 `check_contract.py`（声明总数随之更新）。

## 3. 分支/提交纪律

1. 任务分提交：一个逻辑任务至少一个独立 commit，提交信息带任务号与范围；不混入无关格式化。
2. 每任务独立测试 + 独立开关/回退；默认关闭。
3. 推 `origin` + `gitee` 同名分支，保留完整历史，**不强推**。
4. 交付单写入 `docs/weknora/<组>_<任务号>_delivery.md`（commit SHA、改动文件、接口/契约、真实测试输出、限制、回退方式、集成说明、调用量）。
5. 任何组发现基线/契约与现实不符，先写进交付单并通知负责人/A，不擅自改契约。


## 4. W3 阶段文件分配补充（2026-12-25，A 冻结）

| 组 | W3 独占/授权文件 | 说明 |
|---|---|---|
| B | `backend/app/decouple/adapters/agent_adapter.py`、`backend/app/decouple/adapters/api_adapter.py`、`backend/app/routers/ask.py`（**W3 单写者授权**，仅解耦分支与追加字段，旧问答语义不变）、`backend/tests/test_weknora_b_w3_*.py`、`docs/weknora/B_W3_1_delivery.md` | 其余 B 既有文件冻结（W2 验收后非必要不改） |
| C | `backend/app/decouple/vision_worker.py`（新增，实现 `VisionIngestWorker`）、`backend/app/decouple/vision_ingest.py`（按需小修）、`backend/tests/test_weknora_c_w3_*.py`、`docs/weknora/C_W3_1_delivery.md` | 不改 `routers/**`、`main.py`、`worker.py`、共享文件 |
| D | `backend/app/routers/chunks.py`（新增，8 端点）、`backend/app/routers/vision_jobs.py`（新增，4 端点）、`backend/tests/test_weknora_d_w3_*.py`、`frontend/src/**`（**除 `style.css`**）、`frontend/tests/**`、`docs/weknora/D_W3_1_delivery.md`、`docs/weknora/D_W3_2_delivery.md` | 不挂载路由（A 集成时改 `main.py`）、不改 `api.json`/共享文件；前端复用 `api.js` 或新增模块 |
| A | `backend/app/main.py`（挂载 `chunks`/`vision_jobs`/`decouple`）、`backend/app/worker.py`（视觉 worker 生命周期接线，默认关闭）、`backend/.contract/api.json`、`docs/contracts/api.md`、`docs/contracts/weknora-agent-v2.md`、`docs/weknora/**`（除各组交付单）、`backend/tests/test_weknora_a_w3_*.py` | 负责 90→103 端点契约闸与波末验收 |

- 全局子 Agent 上限 **4**（含后台未结束）：W3 配额 **B≤1、C≤1、D≤2、A=0**（合计 ≤4）。
- W3 基线：`refactor/weknora-agent-integration` 最新 HEAD（包含 W2 验收与 W3 开工令提交；A 转发时给出完整 SHA）。各组在其既有分支上 `git fetch origin && git merge --ff-only origin/refactor/weknora-agent-integration` 快进到基线后开发、普通推送、不强推；不能快进立即停手报告。
