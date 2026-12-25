# A-W4-1 评测副本迁移演练报告（2026-12-25，主库零写入）

- 结论：**PASS**（仓库外副本上 `migrate_decouple_v1.py` + `migrate_weknora_v2.py` 全链演练通过；主库 `docwise.db` sha256 恒为 `26faf405e192…` 未变）。
- 副本目录：`.weknora_w4_eval/`（仓库外）；副本：`eval_db_main_copy_20261225_224539.db`；备份：`.weknora_w4_eval/backups/`（4 份）。

## 关键发现（必须先做解耦 v1 迁移）

主库当前是**阶段 1 v1 结构**（只有 `tasks`/`task_blocks` 等 30 张表；55 任务 / 7089 块；**没有** `documents`/`parse_artifacts`/`tables`/`retrieval_chunks` 等解耦表）。直接跑 `migrate_weknora_v2.py` 会报「目标库缺少旧表 `documents`，不是可迁移的解耦库」。因此主库迁移链为两步：
1. `backend/scripts/migrate_decouple_v1.py --apply`（建 9 张解耦表 + FTS，迁移 55 文档 / 7089 块）；
2. `backend/scripts/migrate_weknora_v2.py --apply`（建 3 张 v2 表 + 21 列 + 4 索引）。
另：`migrate_decouple_v1.py` 按当前 ORM 建表，已含 v2 列（首次 `migrate_weknora_v2 --apply` 只新建 3 张表，列已存在；回滚后重迁则显式补 21 列与索引并带 SQL DEFAULT）。两路均 `verify.ok=true`、`integrity_check=ok`，ORM 默认值生效，不阻塞。

## 演练步骤与结果（全部只写副本）

| 步骤 | 命令 | 结果 |
|---|---|---|
| 0 复制 | `cp 主库 → .weknora_w4_eval/eval_db_main_copy_*.db` | 14.4 MB；主库 sha256 前后一致 |
| 1 解耦 dry-run | `migrate_decouple_v1.py --database-url <副本>` | `missing_tables` 9 张；估算 tasks 55 / docs 55 / artifacts 48 / chunks 7089 / tables 28 / jobs 55 / bindings 2191 |
| 2 解耦 apply | 同上 `--apply` | 建 9 表 + FTS；实迁 documents 55、parse_artifacts 48、tables 28、evidence 7089、chunks 7089、revisions 7089、translation_jobs 55、translation_artifacts 55、bindings 2191；跳过非完成/无归属 7 任务；备份 `docwise-decouple-20261225-224543.db` |
| 3 解耦复查 | 同上（默认 dry-run） | `marker_done=true`、`missing_tables=[]`、`missing_fts=false` |
| 4 v2 dry-run | `migrate_weknora_v2.py --database-url <副本>` | 缺 3 表（chunk_generations/embedding_cache/vision_ingest_jobs）；旧表计数 55/7089/55/48/28/7089/7089/55/55/2191 |
| 5 v2 apply | 同上 `--apply` | 建 3 表；`verify.ok=true`、`integrity_check=ok`、`marker_done=true`；备份 `docwise-weknora-v2-20261225-224600.db`（11 条「无 SQL DEFAULT」warning 属新库 create_all 口径，ORM 默认值生效） |
| 6 v2 verify | 同上 `--verify` | `ok=true`；旧表计数不变 |
| 7 v2 rollback | 同上 `--rollback --apply` | 删 3 表 + 21 列 + 4 索引；`digests_match=true`、`fts_untouched=true`、`verify.ok=true`；备份 `...-224605.db` |
| 8 回滚后 verify | 同上 `--verify` | `ok=false`（按预期报告缺 v2 表/列/索引/标记，旧表计数仍不变） |
| 9 重迁 apply | 同上 `--apply` | 建 3 表 + 21 列 + 3 索引；`verify.ok=true`、`integrity_check=ok`、无 warning；备份 `...-224611.db` |
| 10 终态 verify | 同上 `--verify` | `ok=true`、`problems=[]`、`warnings=[]`、`integrity_check=ok`、`marker_done=true` |

## 对 W4 的影响

- W4 主库迁移申请必须按「解耦 v1 → weknora v2」两步报窗口/备份/回滚预案（回滚顺序相反：先 v2 rollback 再解耦 rollback）。
- 15 文档真实 v2 重建与 shadow 对比可在本副本（已解耦 + 已 v2）上进行；副本未触碰主库。
