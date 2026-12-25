# W4.5 集成与裁决记录 #03（A，2026-12-26）

- 集成分支：`refactor/weknora-agent-integration`；本批合并：C-W4.5-1 **`2968fac`**（merge `ed1d127`）、D-W4.5-1 **`24d2434`**（merge `ae96115`）；本裁决文档提交后为最新 HEAD。
- 前序：W4.5 候选 `83c1cfd`（shadow 中位 0.9522、严格评测 226/300=75.33%、DeepSeek 605 次/713,825 tokens 已执行）。

## 1. C-W4.5-1 核验与集成（PASS）

| 项 | 结果 |
|---|---|
| 分支/提交 | `refactor/weknora-parser` @ `ed1d127`（`27016d8` 实现/fixture/测试 + `ed1d127` 交付单）；基线 `c5f7c93` |
| 改动范围 | 仅 C 授权文件：`parsers/docx_parser.py`、`parsers/markdown_v2.py`、`parsers/stage1_adapter.py`、`services/structured_parser.py`、`tests/test_weknora_c_w4_5_1_fields.py`（+10 用例）、`tests/test_weknora_c_w4_fixtures.py`、7 个 W4.5 fixture + W2 样例重生成、`C_W4_5_1_delivery.md`；**未改** `evidence_builder.py`/共享/schema/ORM/契约默认参数/B/D/前端 |
| 内容 | 落地已批 JSON 级可选字段：`StructureNode.block_id`（必有/缺省 null）、`caption_of_node_id`（显式 `caption_of_block_id` 或表题按 `table_key` 指向表节点，推不出 null）、`column`（仅 PyMuPDF 双栏重排写 0/1，单栏 null）；不改 `contracts.py` dataclass、不改 DB schema |
| 合并 | `2968fac`（无冲突；与 `83c1cfd` 仅 docs 差异） |

## 2. D-W4.5-1 核验与集成（PASS）

| 项 | 结果 |
|---|---|
| 分支/提交 | `refactor/weknora-platform` @ `ae96115`（`5dc24aa` 加固 + `4982c65` 测试 + `ae96115` 交付单）；基线 `c5f7c93` |
| 改动范围 | 仅 D 授权文件：`scripts/migrate_weknora_v2.py`（+363/-30 行）、`tests/test_weknora_d_migration_hardening.py`（+13 用例）、`D_W4_5_1_delivery.md`；未改 `migrate_decouple_v1.py`（A）、共享/schema/ORM/前端 |
| 内容 | H1 worktree 主库保护（git common dir 推导主检出 + `DOCWISE_MAIN_DB_PATH` + samefile）；H2 回滚遇 v2 数据默认拒绝（预览 `would_block`、exit 3、不写库；`--allow-data-loss` 才执行且先备份）；M1 只读连接 `query_only`；M2 apply/verify 退出码；M3 备份健壮性/清理/记录；L1/L3 备份命名与清理；L2 `existing_tables` |
| 交付演练 | D 副本演练（`.weknora_w4_5_eval/`）：v1→v2 dry-run/apply/verify/rollback/重迁全 exit 0；H2 造数据 `would_block=true`、默认 rollback exit 3 不写库、`--allow-data-loss` exit 0；主库 sha256 恒 `26faf405…` 零写入；迁移两文件 33 passed（旧 20 未改 + 新 13） |
| 合并 | `24d2434`（无冲突） |

## 3. 合并预检与合并后门禁

- **合并预检**（临时 detached worktree：`83c1cfd` + C + D，即最终树）：ruff 干净；契约闸 **103 = 103 = 103**；全量后端 **1587 passed**（W4.5 候选 1564 + C 10 + D 13；旧断言无删减）。
- **合并后门禁**：泄漏扫描 805 文件 **0 命中**；契约闸 103=103=103；受保护两文件（`test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…`）与主库 `26faf405…` 未变；C/D 未改前端（`git diff 83c1cfd HEAD -- frontend` 为空，840 用例基线不变）；默认开关全 `false`。
- **候选检索指标复核（不改指标）**：用最终合并代码从基础库全新重建两副本：1218 / 1232 块、FTS 行 2617 / 2648、跨页合并 0 / 重复表块 0；**active 代 chunk_hash 与候选完全一致**（`771851e1c0fc15d4f614b63821931a990ba3540469726b6c55b8f9a3d6768c13` / `78d5a79e3cdee02e085dddb5cd20808d91fb1aba9faab5126a646d7a02de41f5`）；`chunker.py`/`retrieval_backend.py` 未被 C/D 改动 → shadow（中位 0.9522）与严格评测（75.33%）结果保持有效，**无需重跑 shadow**（本批免费模型调用 0 次；DeepSeek 0 次，6 条非 JSON 未重试、余 15 次额度未用）。

## 4. W4.5 完成度

- **W4.5 全部完成，结论 `INTEGRATED`（候选）**：B-W4.5（查询期 active-only FTS + 结构化短块保护）、C-W4.5（结构修复+fixture）、C-W4.5-1（JSON 字段）、D-W4.5-1（迁移安全加固）全部合入；D-W4.5-2（schema 级 active FTS 迁移）按裁决 #02 暂缓/不立项；`Evidence.evidence_type`、组合块派生视图、`.md` 运行时解析器为 backlog。
- 交付文档：`W4_5_kickoff.md`、`W4_5_protocol.md`、`W4_5_contract_issues.md`、`W4_5_integration_plan.md`、`W4_5_gates.md`、`W4_5_adjudication_01/02/03.md`、`W4_5_acceptance.md`、`W5_applications.md`；契约 §18 冻结。
- 下一步仅**准备申请**（不执行）：见 `docs/weknora/W5_applications.md` 四项要点（合并 main / W5 主库迁移 / 影子观察 / 切开关），均需负责人逐项批准。

## 5. 下一任务卡

- **B/C/D：待命**（W4.5 无新代码任务；硬禁区不变；子 Agent 配额 B≤1/C≤1/D≤1/A=0；全局 ≤4）。
- **A**：准备并提交四项申请；获批后按申请执行并做 W6 验收。
