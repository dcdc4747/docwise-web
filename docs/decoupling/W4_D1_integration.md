# W4-D1 集成记录（A，2026-12-25）

- 集成分支：`refactor/decouple-integration`
- 集成前 HEAD：`9dd7bb6`（W3-D2 集成记录）
- 合并方式：`--no-ff` 合并 `refactor/decouple-w4d1-frontend-status`（HEAD `48ee89e`，实现 `fe6c9a9`，基线 `9dd7bb6`）→ 合并提交 `cc8e8e3`
- 未合并/未推送 `main`；主库未迁移（`docwise.db` sha256 `26faf405…` 未变）；0 模型调用；两处受保护改动未动
- 集成顺序决定：**先集成 W4-D1，不等 C**。理由：W4-D1 仅前端、与 C 的 W4-C1（后端新增 `vision_ingest.py`）无文件重叠，先合并可尽早锁定验收、避免两分支堆叠后再合的风险；C 交付后单独集成 W4-C1，随后统一做 W4-A1 总验收。

## 1. 核对结果

- 改动 6 个文件均在 D 授权范围：`frontend/src/stage1Status.js`、`frontend/src/components/Stage1AnswerStatus.vue`、`frontend/src/stores/useAgent.js`、`frontend/src/stage1.css`（新增/追加样式）、新增 `frontend/tests/decouple-status-display.test.js`（15 用例）、`docs/decoupling/D_W4D1_delivery.md`。
- 禁止项检查 clean：未改 `frontend/src/style.css`（受保护，分支无 diff）、`frontend/src/mock/contract.js`、`backend/**`（含 `routers/decouple.py`、`api.json`/`api.md`）、`docs/contracts/**`、两处受保护改动。
- 合并无冲突（纯前端，后端与 C 均无重叠）。
- 行为审查：
  - `normalizeVerification` 只认三态枚举（`table_match`/`table_unverified`/`table_mismatch`），缺省/非法返回 `null`；`table_mismatch` 时回答态为 `verification_failed`，不把校验失败显示成普通拒答；组件只展示响应真实字段，旧响应无新字段不渲染新块。
  - `retrieval.used` 词表映射只对已知值显示人话，未知不编造；降级提示沿用既有逻辑。
  - `chunks[]` 仅只读展示响应真实提供的 `locked/editable/revision/index_state`，缺失不补默认值。
  - 编辑/锁定/回滚 UI：按开工令核对后端无可调用 HTTP 路由（`routers/decouple.py` 仅未挂载 `GET /api/decouple/status`，块编辑/回滚只有 Python 服务层），**未做假接口、未改后端路由/契约**；交付单已说明。
  - `normalizeAskResponse` 与 `useAgent` 兼容旧字段（`answer/text`、`source_block_ids/sources`）并消费可选 `verification`。

## 2. 集成后回归

| 检查 | 结果 |
|---|---|
| 前端 vitest | **66 files / 815 passed**（基线 65/800 + 新增 1 文件 15 用例） |
| 前端 `vite build` | **成功**（2.69s；仅有既有 chunk 体积提示） |
| 后端全量 pytest | **1258 passed, 2 warnings**（128.68s；与 W3-D2 基线一致，未受影响） |
| ruff（整个 backend） | **All checks passed** |
| 契约闸 | **90 = 90 = 90** |
| 泄漏扫描 | **700 文件 / 0 命中**（跳过二进制 29） |
| 受保护改动 | 主仓 `test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…` 未变未提交；集成 worktree 两文件与 HEAD 一致 |
| 主库 | 未连接/未迁移/未写入（sha256 `26faf405…` 未变） |
| 模型调用 | DeepSeek 0 / 免费 0 |

## 3. 验收结论与是否需要 D 返工

- **通过，无需 D 返工。** 与交付单一致：
  - 15 个新测覆盖：verification 三态/缺省非法、mismatch 回答态、`normalizeAskResponse` 旧/新字段、`used` 词表与降级、`normalizeChunkStatuses` 只展示真实字段、组件三态/检索/块状态/旧响应不变、`sendAgent`/`sendAgentStream` 可选字段与 `source_block_ids` 兼容、`AgentChat` 集成展示。
  - 旧响应（无 `verification/retrieval/evidence/chunks`）展示行为不变；样式追加在 `stage1.css`，受保护 `style.css` 未动。
- 已知限制（接受）：① 编辑/锁定/回滚 UI 未做（后端无可调用 HTTP 路由；待 A 后续挂载路由并同步 `api.json`/`api.md` 后再接交互）；② `routers/decouple.py` 仍未挂载；③ 未产出截图/录屏（DOM 断言覆盖，集成后可本地启动做视觉验收）；④ 仅展示真实字段，不伪造。
- 回退：`git revert fe6c9a9`（纯前端 + 测试；无后端/schema/默认开关改动）。

## 4. 后续

- C 的 W4-C1（`vision_ingest.py` 视觉补读→草稿落库编排入口）仍在运行；交付后 A 从最新集成 HEAD 合并、跑后端全量回归与前端（如未触碰前端则沿用本基线 815 passed + build），随后做 W4-A1 总验收。
- 主库迁移与默认开关切换仍须负责人单独批准，不代批执行；`DOCWISE_DECOUPLE_ENABLED=false` / `legacy` 默认值未改。
