# W4.5 门禁 1：副本迁移演练（主库零写入）

- 门禁编号：**G1**（四道独立门禁之一；与主库迁移申请、shadow 观察、切流申请互不替代）
- 责任：D 准备/执行演练并记录；A 复核；负责人知悉
- 基线：`refactor/weknora-agent-integration` @ `381a89ac3a525df04069daea873b1794ccaa08fa` + W4.5 active-only FTS 变更（待 A 裁决实现）
- 当前状态：**模板就绪，待 active FTS 迁移模式实现后执行**；W4 A-W4-1 已完成 v2 链副本演练（`W4_A1_migration_drill.md`）可作前序证据，但不能替代 active FTS 演练

## 1. 门禁目标

在**仓库外独立副本**上验证 W4.5 迁移链 `migrate_decouple_v1 → migrate_weknora_v2 → active-only FTS` 的 dry-run / apply / verify / rollback / 重迁 / 幂等 / 对账全部通过；主库 `backend/data/docwise.db` **零写入**、sha256 不变；默认开关不变。

## 2. 执行前检查

- [ ] 代码已冻结到待演练 SHA（记录 `git rev-parse HEAD`），工作树干净
- [ ] 主库 sha256 记录：`sha256sum backend/data/docwise.db` = `26faf405e192f157f6f820c0d409100f511913e4230bcce3b476cf05c76d219e`
- [ ] 副本目录在仓库外（建议 `.weknora_w4_5_eval/`），副本文件名带时间戳；**不对主库执行 `--apply`/`--rollback --apply`**
- [ ] 演练期间停止任何会写副本的应用/worker；记录 SQLite 版本
- [ ] 备份目录独立于副本与仓库（建议 `.weknora_w4_5_eval/backups/`）
- [ ] 不调用 DeepSeek / glm-4v-flash / bge-m3 等任何模型

## 3. 演练步骤与记录表

| 步骤 | 命令/动作（在 `backend/` 下） | 通过标准 | 证据（命令输出摘要/路径/sha） |
|---|---|---|---|
| 0 复制 | 复制主库到仓库外副本（`cp`/`VACUUM INTO`）；算副本与主库 sha256 | 主库 sha 前后均为 `26faf405…`；副本可打开 |  |
| 1 解耦 v1 dry-run | `python scripts/migrate_decouple_v1.py --database-url <副本>` | 只读、列出缺 9 表/估算计数，不写库 |  |
| 2 解耦 v1 apply | 同上 `--apply` | 9 表 + 旧 FTS 建立、计数与估算一致、备份生成、verify 通过 |  |
| 3 v2 dry-run | `python scripts/migrate_weknora_v2.py --database-url <副本>` | 缺 3 表/缺列/缺索引计划正确、旧表计数输出、不写库 |  |
| 4 v2 apply | 同上 `--apply` | 3 表/21 列/4 索引/marker；verify.ok=true；旧列 hash 不变；FTS 快照不变；备份生成 |  |
| 5 v2 verify | 同上 `--verify` | ok=true、integrity_check=ok、旧表计数不变 |  |
| 6 active FTS dry-run | `python scripts/migrate_weknora_v2.py --fts-active --database-url <副本>`（打包方式以 A 裁决为准） | 只读；输出旧 FTS 快照、active 投影 expected 行数、预估 missing/orphan/mismatch、备份 null |  |
| 7 active FTS apply | 同上 `--fts-active --apply` | 单事务成功；新 FTS 表/触发器/marker 就绪；active 投影行数=expected；missing/orphan/mismatch=0；FTS integrity-check + DB integrity_check ok；备份生成 |  |
| 8 active FTS verify | 同上 `--fts-active --verify` | ok=true；触发器/快照/行集对账全过；exit 0 |  |
| 9 二次 apply 幂等 | 重复步骤 7 | noop=true、不新增备份、verify ok |  |
| 10 active FTS rollback | 同上 `--fts-active --rollback --apply` | 旧 external-content FTS + 旧 3 触发器恢复；旧 FTS 快照/结构一致；全量行回填（行数=`retrieval_chunks` 总行数）；active marker 删除；备份生成；verify ok |  |
| 11 v2 rollback 顺序保护 | 在 active 标记存在时尝试 v2 `--rollback --apply` | 被拒绝并提示先回滚 active FTS（若 A 采纳顺序保护） |  |
| 12 v2 rollback | `python scripts/migrate_weknora_v2.py --database-url <副本> --rollback --apply`（在 active 已回滚后） | 删 3 表/21 列/4 索引/marker；旧列 hash/FTS 快照/计数不变；verify.ok=true |  |
| 13 重迁 v2 + active FTS | 步骤 4 + 步骤 7 重跑 | 结构与首次一致；verify ok；无重复对象 |  |
| 14 终态 verify + 收尾 | 两条 `--verify`；重算主库 sha256 | 全部 ok；主库 sha 仍 `26faf405…`；副本/备份路径与 sha 记录归档 |  |

## 4. 失败处理

- 任一步骤失败：**立即停止**，保留副本、备份与完整输出；不得在主库重试、不得手工改副本后当作通过；回报 A 与负责人。
- 回滚/重迁失败：以最近一次 `VACUUM INTO` 备份恢复副本后重跑，并记录失败阶段与错误原文。
- 禁止用旧代残留库（含历史 g2 FTS 行）冒充干净副本。

## 5. 通过标准（G1 通过判据）

- [ ] 步骤 0–14 全部通过，dry-run 真正只读，备份完整且可校验
- [ ] 主库 sha256 前后恒为 `26faf405…`，主库零写入
- [ ] 迁移链可重复：apply→rollback→apply 幂等、结构一致
- [ ] active FTS 行集对账 0 缺失/0 孤儿/0 内容不一致；FTS integrity-check 与 DB integrity_check 通过
- [ ] 回滚恢复旧 FTS 结构/全量行；顺序保护生效
- [ ] 默认开关保持 `false`、backend `legacy`；未合并 `main`；模型调用 0
- [ ] 记录：演练 SHA、副本路径/sha256、备份路径列表、SQLite 版本、每步输出摘要、执行人/复核人/日期

## 6. 签核

| 角色 | 结论（PASS/FAIL） | 签名/日期 | 备注 |
|---|---|---|---|
| D 执行人 |  |  |  |
| A 复核 |  |  |  |
| 负责人知悉 |  |  |  |
