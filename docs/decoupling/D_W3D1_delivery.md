# W3-D1 交付单：翻译退出证据生命周期 + 剩余 packs/chat 透传

- 状态：**W3-D1 完成，可释放给 A 集成**
- 分支：`refactor/decouple-w3d1-translation-lifecycle`
- worktree：`.decouple_worktrees/w3d1-lifecycle`
- 基线：`refactor/decouple-integration` @ `5a5d54ee1a7c1a61ac78302c86e95d1b2e7c16c8`（契约 decoupling-v1.1；W1/W2 已集成）
- 代码+测试提交：**`3f5568df2abdc5c91f266b1befea4d0d1a409805`**
- 交付单提交：本文件所在提交（分支 HEAD，紧接 `3f5568d`）
- 默认开关：`DOCWISE_DECOUPLE_ENABLED=false`、`DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`（旧链路默认不变）

## 1. 文件清单（均在 D 授权独占范围内）

| 文件 | 变更 | 说明 |
|---|---|---|
| `backend/app/worker.py` | 修改 | 默认关闭时旧路径逐字不变；开启时经 `TranslationBoundary` 登记 `translation_jobs/artifacts/bindings`（成功/失败/取消/进度/重跑重置），不写 `evidence_items/retrieval_chunks/tables/parse_artifacts`；旧 `tasks/task_blocks` 兼容层照旧维护 |
| `backend/app/decouple/translation.py` | 追加 | 新增 `get_job_by_legacy_task_id()`、`reset_job()`（重跑同一旧任务复用同一 job，不删历史产物/绑定） |
| `backend/app/decouple/adapters/agent_adapter.py` | 扩展 | 新增 `AgentBlock`、`task_meta()`、`document_blocks()`（经 `RetrievalService` 读块流，legacy 补齐旧块 `text/translated/layout`，chunks 用 `TranslationBinding` 只读译文视图）、`collect_retrieval_results()` 上下文收集器；`search_library`/`read_blocks` 记录真实检索结果/块视图 |
| `backend/app/decouple/adapters/api_adapter.py` | 扩展 | 抽出 hit 行映射；新增 `chunks_to_append()`、`agent_decouple_payload()`（合并检索结果与块视图、按 `chunk_key` 去重；无检索结果不伪造 `retrieval`） |
| `backend/app/agent/packs/cite.py` | 修改 | `suggest_citation` 改走 `agent_adapter.search_library`（跨库 scope）；`list_citations` 读 Citation/Material 快照不变 |
| `backend/app/agent/packs/figures.py` | 修改 | `list_figures`/`read_figure` 经 `task_meta` + `document_blocks`（不再直读 `task_blocks`） |
| `backend/app/agent/packs/materials.py` | 修改 | `create_material` 经 `task_meta` + `document_blocks` 取块快照；`list_materials`/`get_material` 读 Material 表不变 |
| `backend/app/agent/packs/outline.py` | 修改 | `list_sections`/`read_section` 经 `task_meta` + `_load_blocks`（→`document_blocks`）；保留预算/截断/输出形状 |
| `backend/app/agent/packs/translate.py` | 修改 | `get_progress` 经 `task_meta` + `document_blocks` 统计块数/译文数；`request_retranslate` 仍置 `tasks.status=pending` 驱动旧 worker 队列（未改任务队列语义） |
| `backend/app/agent/runtime.py` | 修改 | `run_scene` / `stream_scene` 用 `collect_retrieval_results()` 收集本轮真实检索/块视图；开启解耦时在返回体 / `final` 帧只追加可选 `retrieval/evidence/chunks`（默认关闭不追加） |
| `backend/app/routers/agent.py` | 修改 | `/api/agent/chat` 把 runtime 返回的可选 `retrieval/evidence/chunks` 原样追加到响应；旧字段与缺省形状不变 |
| `frontend/tests/stage1-chunks.test.js` | 追加用例 | 新增 `sendAgentStream` final 帧消费可选 `retrieval/evidence/chunks` 用例（前端生产代码在 W2-D1 已消费这些可选字段，本轮未改 `frontend/src/**`、未改 `style.css`） |
| `backend/tests/test_decouple_adapters_lifecycle.py`（新） | 新增 5 用例 | 关闭时旧行为不变；开启只写 translation 表/不写证据表；失败不级联；删除翻译不级联证据；重跑复用同一 job |
| `backend/tests/test_decouple_adapters_packs.py`（新） | 新增 3 用例 | 5 个 packs 默认 legacy 输出等价；chunks 后端 + 译文视图全链路（含 library 篇内/跨库两种 scope）；无 Task 行时按 Document 读取与归属校验 |
| `backend/tests/test_decouple_adapters_agent_chat.py`（新） | 新增 5 用例 | runtime 关闭无新字段/开启追加字段；`/chat` 与 `/chat/stream` 追加透传；收集器合并去重且不伪造 retrieval |

**未修改**：`models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py/parsers/**`、`engine/**`、翻译线 OCR、`frontend/src/**`（含 `style.css`、`mock/contract.js`）、`routers/decouple.py`（未挂载）、B/C 独占文件、两处受保护改动。

## 2. 接口与行为

### 2.1 Worker 翻译边界（`worker.py` + `TranslationBoundary`）

- **默认 `DOCWISE_DECOUPLE_ENABLED=false`**：不调用任何新增分支（不查/不写 translation 表、不创建 Document），旧落库/台账/回填流程与现网一致。
- **开启时**：
  - `_claim` 成功后 `_decouple_begin(task_id)`：确保 `documents.legacy_task_id=task_id` 存在（缺失时按旧任务字段补齐映射行；`user_id` 为空则跳过登记），`TranslationBoundary.create_job(...)`（`legacy_task_id` 唯一）→ 若已有终态则 `reset_job()` → `mark_running()`；
  - 进度：`_persist_progress` 同步 `TranslationBoundary.update_progress`（0–100）；
  - 成功：`_record_decouple_result` → `complete_job(translated_path, dual_path, bindings)`，`bindings` 为有译文的块 `{evidence_key: ev:{document_id}:{block_id}, translated_text, status: "ok"}`；
  - 失败/取消：只调用 `fail_job` / `cancel_job`，**不级联**任何 Document/ParseArtifact/Table/Evidence/RetrievalChunk；产物路径由引擎原样给出（不复制/不改 `engine/**`）；
  - 仍维护旧 `tasks/task_blocks` 兼容层（老界面/legacy 检索不破）；**绝不写** `evidence_items/retrieval_chunks/tables/parse_artifacts`。
- `TranslationBoundary` 新增：`get_job_by_legacy_task_id(legacy_task_id)`、`reset_job(job_id, tier/source_lang/target_lang/engine)`。

### 2.2 剩余 5 个 packs（全部经 `agent_adapter` / `RetrievalService`）

- 所有 packs 已无 `TaskBlock` / `search_blocks` 直读（仅注释提及）；统一经 `agent_adapter`：
  - `search_library`（cite `suggest_citation`、library）：`mode="fts"`，带 `task_id` 时沿用 A 的 `documents.legacy_task_id → document_id` 映射（未迁移同号回落），跨库 = 不传 `document_ids`，篇内 = `[document_id]`；
  - `document_blocks(user_id, task_id)`（figures/outline/materials/translate）：legacy 后端走 `LegacyRetrievalService.list_chunks` 并用旧块行补齐 `text/translated/layout`（与旧输出等价）；chunks 后端走 `get_chunks` 并用 `TranslationBinding` 只读译文视图补齐 `translated`；任务不存在/非本人返回 `None`，归档/回收站返回 `[]`（契约 §9 口径，与旧 `blocks_of` 唯一有意收紧）；
  - `task_meta(user_id, task_id)`：归属校验 + 任务元信息（figures 的 regions、materials 的 filename、translate 的状态/进度等）；无 Task 行但有归属 Document 时 `document_blocks` 仍可读（`task_meta` 仍返回 None，translate 进度需旧任务行）。
- 非检索/非块读路径保持原表语义：`list_citations` / `list_materials` / `get_material` 读 Citation/Material 快照；`request_retranslate` 仍写 `tasks.status=pending` 交给旧 worker 队列（不涉及证据表）。

### 2.3 `/api/agent/chat` 与 `/api/agent/chat/stream`

- **只追加可选字段**（仅 `DOCWISE_DECOUPLE_ENABLED=true` 且本轮工具真的产生检索结果或块视图时出现；默认关闭/无命中时完全省略，旧字段形状不变）：
  - `retrieval`：与 `/ask` 同 6 键形状 `{requested, used, degraded, fallback_reason, stages, error}`（`used` 回映射旧词表；多次检索时 `degraded/fallback_reason/error` 取并集、`stages` 顺序拼接）；
  - `evidence[]` / `chunks[]`：映射自本轮真实 `RetrievalHit` 与 `RetrievalChunk` 视图，按 `chunk_key` 去重；保留 `legacy_block_id` 兼容别名；不含内部原始分。
- 非流式：`runtime.run_scene` 返回体新增可选键，`routers/agent.py::chat` 原样追加到响应；流式：`stream_scene` 的 `final` 帧追加（中间帧不变）。
- 收集机制：`agent_adapter.collect_retrieval_results()`（contextvars）在 runtime 每轮对话外开启，工具在线程池中继承同一 bucket；未开启解耦时 `_decouple_payload` 直接返回 `{}`（零输出变化）。
- 未覆盖（如实）：`full_context` 路径与 `/api/agent/chat*` 的中间流式帧不追加；未发生检索/块读取的轮次不追加（不伪造空证据/空 retrieval）。

### 2.4 前端

- W2-D1 已实现可选 `retrieval/evidence/chunks` 消费（`useAgent.applyStage1Fields` + `stage1Status.normalizeEvidence/normalizeChunks`，优先级 `evidence > chunks > sources`）；本轮仅补 `sendAgentStream` 流式 `final` 帧消费用例，`frontend/src/**` 未改，旧 `sources` 兼容路径不变。

## 3. 测试真实结果（worktree 内，2026-12-25）

| 项 | 结果 |
|---|---|
| 本轮新增单测（后端 3 文件） | **13 passed**（lifecycle 5 + packs 3 + agent_chat 5） |
| D 组全部单测（W1 20 + W2 20 + W3 13） | **53 passed**（另 A 集成补充 `test_decouple_w2_integration.py` 2 用例仍通过） |
| 定向回归（ask/agent/packs/MCP/worker/解耦） | **204 passed** |
| 后端全量 pytest | **1182 passed, 2 warnings**（132.70s；基线 1169 + 新增 13） |
| 前端 vitest | **65 files / 800 passed**（+1 流式消费用例） |
| 前端 `vite build` | **成功**（891ms；仅有既有 chunk 体积提示） |
| ruff（整个 `backend/`） | **All checks passed!** |
| 契约闸 `scripts/check_contract.py` | **通过：锚点 90 / 待实现 0 / 代码 90 = 声明 90**（未新增端点） |
| 泄漏扫描 `scripts/scan_secrets.py` | **678 文件 / 0 命中**（含新增测试与交付单；跳过二进制 29） |
| 两处受保护改动（主仓库工作区） | sha256 未变：`test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…`，仍未提交 |
| 付费 DeepSeek 调用 | **0 次** |
| 免费模型调用 | **0 次**（测试全部离线本地/mock/FunctionModel） |
| 子 Agent | **0 个** |
| 主库 | 未连接、未迁移、未写入 |

## 4. 回退方式

- 默认开关关闭，本任务改动不影响现网；回退提交：`git revert 3f5568d`（或丢弃本分支）。
- 运行期兜底：`DOCWISE_DECOUPLE_ENABLED=false` 或 `DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`；无 schema 变更、无数据迁移。
- `/api/agent/chat*` 追加字段为可选字段，旧调用方/前端忽略即可；`/ask` 兼容追加逻辑未变。

## 5. 是否可释放给 A 集成

**是。** 集成注意点：

1. `worker.py` 为 A 授权本任务单写：仅新增 `if self._decouple_enabled()` 分支，关闭时原有落库/台账/回填/恢复逻辑未改（全量 1182 passed 含既有 worker/engine/任务生命周期用例）。
2. `packs/{cite,figures,materials,outline,translate}.py`、`runtime.py`、`routers/agent.py` 为 A 授权本任务单写：旧字段/旧输出形状保持不变；`outline._load_blocks` 保留同名包装以便既有预算测试 monkeypatch。
3. 已知限制（如实）：worker 开启时仍写 `tasks/task_blocks` 兼容层并可能补建 `documents` 映射行（不写 Evidence/Chunk/Table/ParseArtifact）；`translate.request_retranslate` 仍置旧任务队列；归档/回收站文献在 packs 读块口径下不可读（契约 §9 收紧）；`/api/agent/chat*` 中间流式帧不追加可选字段；`routers/decouple.py` 仍未挂载。
4. 后续 W4 建议：演示库策展/文档 purge 时按契约 §11 清理 translation 产物与绑定（不级联证据）；`chunks` 后端质量修复（W2-B1-fix）后再评估切 `dual/chunks` 默认值；`routers/decouple.py` 挂载需 A 同步 `api.json`/`api.md`。
