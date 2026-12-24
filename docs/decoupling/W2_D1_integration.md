# W2-D1 集成记录（A，2026-12-25）

- 集成分支：`refactor/decouple-integration`
- 集成前 HEAD：`cc3cc81b4b88464b1f289e1a78d62148710be28f`
- 合并方式：`--no-ff` 合并 `refactor/decouple-w2d1-api-agent-frontend`（HEAD `37f51e3`，代码 `57afaae`）→ 合并提交 `afca366`
- A 集成补充修复：`agent_adapter.search_library` 在带 `task_id` 时解析 `legacy_task_id→document_id`（chunks 后端按 `document_id` 过滤必需；未迁移按同号兼容），新增 `backend/tests/test_decouple_w2_integration.py` 2 用例
- 未合并/未推送 `main`；主库未迁移；0 模型调用；两处受保护改动未动

## 1. 核对结果

- 分支基于 `cc3cc81`；改动均在 D 授权独占范围：`adapters/{api_adapter,agent_adapter,legacy_adapter}.py`、`routers/ask.py`、`agent/packs/library.py`、`frontend/src/{stage1Status.js,stores/useAgent.js}`、`frontend/tests/stage1-chunks.test.js`、后端 2 个测试、交付单。
- 禁止项检查 clean：未改 `models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py/parsers/**/services/retrieval.py/worker.py/engine/**/frontend/src/style.css/frontend/src/mock/contract.js/routers/decouple.py`、B/C 独占文件、阶段0/1证据、两处受保护改动。
- 默认 `DOCWISE_DECOUPLE_ENABLED=false` 时 `ask.py` 仍走原 `_ask_hybrid` / `_ask_fts_legacy`，旧字段语义不变；开启后经 `get_retrieval_service()` facade，仅追加可选 `evidence[]`/`chunks[]`，异常/降级回落旧 FTS，不绕过引用/表号校验。
- 前端仅追加可选 `chunks[]` 消费，旧 `sources` 兼容路径保留；`style.css` 未动。

## 2. 集成后回归

| 检查 | 结果 |
|---|---|
| 新增/相关测试 | A 补充 2 + D 20 + 既有 ask/agent 回归（共 61 passed 定向） |
| 后端全量 pytest | **1091 passed, 2 warnings**（145.51s；基线 1069 + D 20 + A 2） |
| 前端 vitest | **65 files / 799 passed**（+1 文件 7 用例） |
| 前端 `vite build` | **成功** |
| ruff（整个 backend） | **All checks passed** |
| 契约闸 | **90 = 90 = 90**（`routers/decouple.py` 未挂载） |
| 泄漏扫描 | **663 文件 / 0 命中**（跳过二进制 29） |
| 受保护改动 | `test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…` 未变未提交 |
| 模型调用 | DeepSeek 0 / 免费 0 |

## 3. 与 D 交付单差异 / 是否需要 D 返工

- **无需整体返工**。唯一发现并已由 A 在集成中修复的缺口：`agent_adapter.search_library` 带 `task_id` 时直接把旧 `task_id` 当 `document_ids` 传给 chunks 后端，未做 `legacy_task_id→document_id` 映射（D 交付单称“未迁移时 chunks 后端按 legacy_task_id→document_id 映射”仅覆盖 `/ask` 与 `read_blocks`，未覆盖 `search_library` 带 `task_id` 路径）。A 已修复并加 2 个测试（映射到新 `document_id` / 未迁移回落同号）。
- 其余与交付单一致：`full_context` 与 `/api/agent/chat*` 不追加 `evidence/chunks`；未迁移 packs（cite/figures/materials/outline/translate）留 W3；`read_blocks` 排除归档文献为有意收紧；`routers/decouple.py` 未挂载。
- 给 D 的反馈：无需提交返工；W3 接剩余 packs 与 `/api/agent/chat*` 时请沿用 A 的 `task_id→document_id` 映射口径（`_document_id_for_task`/`api_adapter.resolve_document_id`），并注意 `search_library` 跨库/篇内两种 scope。

## 4. 回退

- `git revert <A 集成补充修复提交> afca366`；纯新增/兼容接线，无 schema/旧表/旧链路改动；默认开关关闭零影响。
