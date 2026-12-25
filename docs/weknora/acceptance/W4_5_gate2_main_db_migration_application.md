# W4.5 门禁 2：主库迁移申请（单独批准，不自动执行）

- 门禁编号：**G2**（独立于 G1 副本演练 / G3 shadow / G4 切流；通过 G1 不等于批准 G2）
- 申请方：D（平台配套）；审批方：负责人（A 复核）
- 当前状态：**未申请、未执行**；主库 `backend/data/docwise.db` sha256 `26faf405e192f157f6f820c0d409100f511913e4230bcce3b476cf05c76d219e` 未变

## 1. 申请事项

批准在指定维护窗口对主库 `backend/data/docwise.db` 执行 W4.5 迁移链：`migrate_decouple_v1`（若主库仍为阶段 1 v1）→ `migrate_weknora_v2` → active-only FTS 迁移；**只做数据结构/派生 FTS 升级，不切默认开关、不改 backend（保持 legacy）、不合并 main**。

## 2. 前置条件（全部满足才可进入审批）

- [ ] G1 副本演练 PASS（含 active FTS dry-run/apply/verify/rollback/重迁；证据链接）
- [ ] G3 shadow 观察通过（最终候选版本 R@5 中位 ≥0.9472、表格 26/26、串表 0；证据链接）
- [ ] A-W4-3 严格评测按批准额度在最终候选版本执行并达标（若尚未执行，主库迁移仍可单独评估但切流不得进行；按负责人裁决）
- [ ] `D_W4_5_proposal.md` 已裁决并实现；迁移脚本高风险项 H1（worktree 主库保护）、H2（回滚数据保护）、M1/M2/M3 已修复并有测试
- [ ] 迁移脚本版本/SHA 冻结；主库当前 sha256 已记录且与基线一致
- [ ] 备份与恢复预案已演练（至少一次从备份恢复副本成功）
- [ ] 维护窗口、停服范围（Web/worker/视觉 worker）、回滚决策人、观察期已书面确认

## 3. 主库现状与迁移链

- 现状（W4_A1 实测）：主库为阶段 1 v1 结构（tasks/task_blocks 等 30 表；55 任务 / 7089 块；无 documents/parse_artifacts/retrieval_chunks 等解耦表）。
- 迁移链（按顺序，逐步校验）：
  1. `python scripts/migrate_decouple_v1.py --database-url sqlite:///<主库> --apply`（建 9 表 + FTS + 迁 55 文档/7089 块；写前自动备份）
  2. `python scripts/migrate_weknora_v2.py --database-url sqlite:///<主库> --apply`（建 3 表/补 21 列/4 索引/marker；写前自动备份）
  3. `python scripts/migrate_weknora_v2.py --fts-active --database-url sqlite:///<主库> --apply`（active-only FTS 投影 + 触发器 + marker；写前自动备份；打包方式以 A 裁决为准）
  4. 每步后 `--verify`（active 步骤用 `--fts-active --verify`）；记录输出。
- 注意：脚本默认拒绝写主库；经本申请批准后仍需显式 `--allow-main`（或 A 裁决的等效双人确认参数），且命令中主库路径必须经两人核对。

## 4. 备份方案（写前必做）

- [ ] 迁移脚本自动 `VACUUM INTO` 备份（每步一份；目录默认 `<主库目录>/backups`，或 `--backup-dir` 指向仓库外专用目录）
- [ ] 额外做一份**仓库外冷备份**（复制或 `VACUUM INTO` 到独立磁盘/目录），记录路径、大小、sha256
- [ ] 备份校验：`PRAGMA integrity_check=ok`；关键表行数与源库一致；抽样可读
- [ ] 保留窗口：至少保留至切流观察期结束 + 负责人指定天数；不自动删除
- [ ] 恢复演练：在副本上用备份恢复并 verify（记录命令与结果）

## 5. 执行步骤（窗口内）

1. 公告维护窗口；停止 Web/worker/视觉 worker 等所有写进程；确认无连接写入。
2. 记录主库 sha256、文件大小、表/行数基线；再次确认备份目录可用空间。
3. 按第 3 节顺序逐步执行（每步 `--apply` 后立即 `--verify`；任何失败立即停止）。
4. 迁移后核对：旧表行数不变；3 表/21 列/4 索引/marker 齐全；active FTS 行集对账（expected=actual、missing=0、orphan=0、mismatch=0）；`PRAGMA integrity_check=ok`；FTS integrity-check 通过；旧表 hash/FTS 快照符合预期。
5. 记录每步备份路径、耗时、输出摘要；默认开关确认仍为 `false`、backend `legacy`；不启动新 worker。
6. 按观察期做只读冒烟（旧链路问答/任务详情/块查询在开关仍关闭时行为不变）。

## 6. 回滚预案（失败或观察异常时）

- 触发条件：迁移步骤失败/校验失败/观察期出现数据异常或旧链路不可用。
- 顺序：`--fts-active --rollback --apply` → `migrate_weknora_v2 --rollback --apply` → 如需回退到 v1 再执行解耦 rollback（A 脚本）；或直接用最近备份恢复主库文件（停写后替换并校验 sha256/integrity）。
- 注意：若 v2 已有业务数据，v2 回滚默认应被数据保护拦截（H2 修复后）；此时优先从迁移前备份恢复，避免丢数据。
- 回滚后验证：主库 sha/表行数/旧链路可用；记录回滚耗时与原因。

## 7. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 误写主库/路径写错 | 停写 + 路径双人核对 + 脚本主库保护（H1 修复）+ 先 dry-run |
| 备份不可用 | 写前 VACUUM + 仓库外冷备份 + 恢复演练 |
| 迁移中断/部分状态 | 单事务 BEGIN IMMEDIATE + 失败整体回滚 + 备份恢复 |
| active FTS 与检索不一致 | 迁移 verify 行集对账 + 观察期只读检查 + `--rebuild-fts` 修复 |
| 误切开关/影响线上 | 迁移不切开关；切流单独走 G4 |

## 8. 申请与批准

- 申请窗口：`YYYY-MM-DD HH:MM – HH:MM`（待填）
- 目标主库：`D:/新建文件夹/docwise-web项目/docwise-web/backend/data/docwise.db`（sha256 `26faf405…`）
- 迁移脚本 SHA：待填
- 备份路径/冷备份路径：待填
- 回滚决策人/观察期：待填
- 申请人（D）：__________ 日期：______
- A 复核：__________ 日期：______
- 负责人批准：__________ 日期：______（**未获批准不得执行**）
