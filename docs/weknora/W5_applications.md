# W5 申请要点（A 准备，2026-12-26；**仅准备，不执行**）

> 四项申请相互独立、逐项批准；任何一项未获批都不自动进入下一项。当前状态：主库 `26faf405…` 未迁移、默认开关全 `false`、`main` 未合并、DeepSeek 仅已执行的严格评测 605 次/713,825 tokens（6 条非 JSON 未重试，余 15 次额度不用）。

## 1. 合并 `main` 申请要点

- **来源**：`refactor/weknora-agent-integration` @ 最新 HEAD（含 W1–W4.5 全部交付：W4.5 候选 `83c1cfd` + C/D 合入 `2968fac`/`24d2434` + 裁决 #03 文档）。
- **目标**：`main`（不直接推送；按仓库流程提交 PR，由管理员 `dcdc4747` 审批后 Squash and merge）。
- **证据**：
  - W3 `INTEGRATED`；W4 `INTEGRATED_WITH_BLOCKERS` → W4.5 解决阻塞并 `INTEGRATED`。
  - 干净副本 shadow 3 次 `chunks_auto R@5 = 0.9506/0.9522/0.9522`（中位 **0.9522 ≥ 0.9472**）；表格 26/26、串表 0；确定性 `chunks_fts 0.8311`、`chunks_auto_rrf 0.9239` 三次一致；同轮 `legacy_auto` 0.9322–0.9339。
  - 严格评测 **226/300 = 75.33%**（partial 23、incorrect 51、6 条 JSON 解析失败计 incorrect）；DeepSeek 605 次 / 713,825 tokens（批准额度 600–620 次 / 1.5–4.0M tokens 内，未触闸）。
  - 全量后端 **1587 passed**；ruff 干净；前端 **67 files/840 passed** + build；契约闸 **103=103=103**；泄漏扫描 805 文件 0 命中；受保护两文件与主库未变。
- **变更摘要**：W1 解耦四边界 + W2 v2 解析/切块/检索/缓存 + W3 块管理/视觉任务 API/worker/前端 + W4 迁移演练与 v2 重建评测 + W4.5 查询期 active-only FTS/结构化短块保护/结构修复/迁移安全加固；契约 §15–§18 与 docs/weknora 全套记录。
- **风险/限制**：schema 级常驻 active FTS、`Evidence.evidence_type`、组合块派生视图、`.md` 运行时解析器为 backlog；S02-212 类"页级命中≠证据入上下文"留 W5 评估；6 条非 JSON 未重试；主库迁移与切流尚未执行（合并 main 不等于切流）。
- **回退**：Squash 提交可 revert；无 DB schema 变更（仅代码/文档）；默认开关保持 false。
- **待确认**：两处受保护未提交改动（`backend/tests/test_agent_core.py`、`frontend/src/style.css`）的处理口径须负责人确认（当前未提交/未触碰）；PR 描述含验证证据与截图说明。
- **申请动作**：负责人确认 → A 建 PR/说明 → 管理员审批 → Squash merge。

## 2. W5 主库迁移申请要点（另行批准）

- **对象**：`docwise-web/backend/data/docwise.db`（当前 sha256 `26faf405e192f157f6f820c0d409100f511913e4230bcce3b476cf05c76d219e`，55 任务/7089 块，v1 结构）。
- **前置**：W4.5 `INTEGRATED` + 合并 main 获批（建议顺序：先合并 main，再迁移窗口）；D-W4.5-1 加固已合入（`24d2434`）。
- **迁移链（两步）**：`migrate_decouple_v1.py --apply` → `migrate_weknora_v2.py --apply`（`--fts-active` 不立项，无需第三步）；先 dry-run 预览，再 `--apply`；`--allow-main` 仅负责人批准后显式使用（worktree 主库保护 H1 已修）。
- **窗口与备份**：停写维护窗口；写前 `VACUUM INTO` 备份（校验 integrity/关键表计数/sha256，`backup_info` 记录）；备份保留策略与路径（`backend/data/backups/` 或指定目录）。
- **对账**：3 新表/21 列/4 索引；旧表行数不变（11 张旧表）；`PRAGMA integrity_check=ok`；迁移标记 `decouple_v1_20261225` + `weknora_v2_20261225`；`verify.ok=true`；退出码 0。
- **回滚预案**：顺序严格反向（v2 rollback → 解耦 rollback）；v2 rollback 预览 `v2_data`（有 v2 数据默认拒绝 exit 3，`--allow-data-loss` 仅负责人显式批准时使用）；回滚前备份；演练证据见 `W4_A1_migration_drill.md` 与 `D_W4_5_1_delivery.md`（副本全链 exit 0、主库零写入）。
- **默认开关**：迁移本身不改任何默认开关（全 `false`、backend `legacy`）。
- **申请动作**：负责人书面批准（窗口、执行人、回滚负责人）→ 按 D `acceptance/W4_5_gate2_main_db_migration_application.md` 填写 → 执行并留存输出/备份/对账报告。

## 3. 影子观察申请要点（另行批准）

- **范围**：主库迁移完成后的副本/影子环境（不切开关）；`dual` 双跑或离线 shadow 对照（legacy vs chunks）。
- **语料**：15 文档 300 题 + 26 表格题（同协议）；可加主库 55 文档副本规模核对。
- **指标与记录**：`chunks_auto R@5` ≥3 次中位 ≥0.9472（报区间 + 同轮 `legacy_auto` 对照）；表格 26/26、串表 0、degraded 0；确定性阶段一致；登记副本 sha256/active generation/chunk_hash/FTS 行数/embedding 与 rerank 版本及调用量；严格评测如需重跑须另行批准（当前不重跑）。
- **可复现性**：clean 副本与叠加旧代副本 FTS 结果一致（S02-144 p1 均 #4；查询期 active-only FTS）。
- **观察期/停止条件**：观察期内任何回归（R@5 中位 <0.9472、表格串表>0、degraded>0、5xx/超时异常）→ 停止并回退开关；保留旧代/旧链路不删。
- **申请动作**：负责人批准观察窗口与验收口径 → 按 D `acceptance/W4_5_gate3_shadow_observation.md` 记录 → 达标后才进入切开关申请。

## 4. 切默认开关申请要点（另行批准，逐项）

- **前置**：合并 main 获批 + 主库迁移获批并执行成功 + 影子观察达标；每项单独批准、每次只切一项并观察。
- **开关项（建议顺序）**：
  1. `docwise_decouple_enabled`（false→true，先保持 backend=legacy，仅解耦链路读/写兼容）；
  2. `docwise_decouple_retrieval_backend`（legacy→dual，双跑对照观察，记录差异）；
  3. `docwise_decouple_retrieval_backend`（dual→chunks，切到 v2 检索）；
  4. `docwise_weknora_v2_enabled`（false→true，v2 解析/切块/API 生效）；
  5. `docwise_weknora_vision_worker_enabled`（false→true，视觉任务 worker 轮询；真实视觉调用另报量）。
- **回退**：开关回退 ≠ DB 回滚（切回 legacy/false 即恢复旧链路，不删新表/新代）；generation 回退用 `rollback_generation`；DB 回滚仅在迁移窗口内按批准执行。
- **监控**：`/api/decouple/status`、检索 used/degraded/fallback、延迟、错误率、引用定位质量；观察期与阈值按批准执行。
- **申请动作**：负责人逐项书面批准 → 按 D `acceptance/W4_5_gate4_cutover_application.md` 填写执行单 → 执行并记录 → W6 验收。
