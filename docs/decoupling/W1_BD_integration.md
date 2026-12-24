# W1-B1 / W1-D1 集成记录（A，2026-12-25）

- 集成分支：`refactor/decouple-integration`
- 集成前 HEAD：`daaeb4c5b91ee0c723372da6225d057cd0a37b2b`
- 合并方式：`--no-ff` 先合 B（`4742be0`）、再合 D（`a601773`）；未改业务代码、未解决冲突（无冲突）
- 未合并/未推送 `main`；两处受保护改动未动；主库未迁移；未调用付费/免费模型

## 1. 集成提交

| 组 | 源分支 | 源提交 | 集成合并提交 | 文件数 |
|---|---|---|---|---|
| B | `refactor/decouple-w1b1-evidence-indexer` | `7acfe83`（代码）/ `de48885`（交付单） | `4742be0` | 10 新增 |
| D | `refactor/decouple-w1d1-translation-adapter` | `ac92415`（代码）/ `15d2e21`（交付单） | `a601773` | 8 新增 |

- 两份分支均基于 `daaeb4c`，无堆叠、无 force-push；改动均为各自独占新增文件，未触碰 `models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py/parsers/base.py/services/retrieval.py/engine/**/routers/ask.py/worker.py/frontend/**`、两处受保护改动及阶段0/1证据。

## 2. 集成后验证（主仓集成 worktree）

| 检查 | 结果 |
|---|---|
| 新增解耦测试（A/B/D 全部） | **42 passed**（A 5 + B 17 + D 20） |
| 后端全量 pytest | **1032 passed, 2 warnings**（216.68s；基线 995 + 17 + 20） |
| 前端 vitest | **64 files / 792 passed**（前端未改，回归确认） |
| 前端 `vite build` | **成功** |
| ruff（整个 backend） | **All checks passed** |
| 契约闸 | **90 = 90 = 90**（`routers/decouple.py` 未挂载） |
| 泄漏扫描 | **645 文件 / 0 命中**（跳过二进制 29） |
| facade 后端选择 | `enabled=false→legacy`、`legacy→LegacyRetrievalService`、`chunks→ChunksRetrievalService`、`dual→DualRetrievalService`、非法值→`legacy`（实测） |

## 3. 与 B/D 交付结论不一致/需说明之处

- **无阻断性不一致**；测试数字为合并后的叠加：B 1012 + D 20 = **1032**（A 的 5 个 W1-A1 用例已含在 B/D 的基线 995 内）。
- **D 的 `GET /api/decouple/status` 路由**：按 D 交付单“未挂载、由 A 决定”，本轮**不挂载**（保持 API 契约 90=90 不变；后续如需暴露再加 anchor/api.md/前端）。
- **B 的 chunks 检索后端**：W1-B1 为 FTS-only；`mode="hybrid"` 如实 `degraded=true, fallback_reason="hybrid_unavailable"`，embedding/rerank 留 W2-B1；`DualRetrievalService` 为最小双读骨架（legacy 适配器合并后可用）。与交付单一致。
- **D 的 legacy 适配器 hybrid 委托**：已核对 `services.retrieval.retrieve(db, *, user_id, task_id, query, limit, requested)` 签名兼容；异常降级 FTS 逻辑与交付单一致。
- **B 的 `services/retrieval.py`**：确认原样未改（git diff 无该文件）。
- **D 的 `get_chunks` 未迁移占位 `parse_artifact_id=0`**：与交付单一致，W3 迁移后由真实 artifact id 替代。
- 泄漏扫描文件数差异（B 637 / D 627 / 合并 645）来自各分支新增文件与合并后合计，均 0 命中。

## 4. 给 B/D 的反馈（如需传回）

- **B**：W1-B1 通过集成；W2-B1 需把 chunks 后端的 embedding/rerank 接上（当前 `mode=hybrid` 降级为 `chunk_fts`），并保留 `DualRetrievalService` 对比指标；`table_protected/editable=false` 与 W1-A1 契约一致。
- **D**：W1-D1 通过集成；`routers/decouple.py` 暂不挂载（后续挂载需同步 `api.json` + `docs/contracts/api.md`）；legacy 适配器与 `services/retrieval.retrieve` 签名已核对兼容；`get_chunks` 未迁移占位可接受，W3 迁移后接真实 id。
- 两组 worktree 可释放；分支保留待后续参考，不合并 main。

## 5. 回退

- 回退合并：`git revert a601773 4742be0`（或切回 `daaeb4c`）；纯新增文件，无 schema/旧表/旧链路改动。
- 运行时：默认 `DOCWISE_DECOUPLE_ENABLED=false`、`DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`；任何开关不影响现网（ask/worker 尚未接入）。
