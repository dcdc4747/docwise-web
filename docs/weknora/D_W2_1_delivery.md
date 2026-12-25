# D-W2-1 交付单：WeKnora v2 数据层迁移脚本 `migrate_weknora_v2.py`

- 组别 / 任务：D（平台配套）· **D-W2-1**
- 分支 / worktree：`refactor/weknora-platform` @ `D:/新建文件夹/docwise-web项目/.weknora_worktrees/platform`
- 基线：`refactor/weknora-agent-integration` @ `af07f48367fb6b34fa17f872ff767202cb0838fb`
- 契约依据：`docs/contracts/weknora-agent-v2.md` §10.3 / §11 / §15.8.5 / §15.8.1 / §15.8.6
- 子 Agent 使用数：**0**（本组配额 ≤1，未启动任何子 Agent）
- 状态：**DONE**（仅脚本 + 测试 + 本交付单；未加路由，契约闸保持 90=90=90；未碰主库、未切开关）

## 1. 提交记录

| 提交 | 内容 |
|---|---|
| `1c02550` | `feat(weknora): D-W2-1 新增 migrate_weknora_v2.py 迁移脚本` |
| `e198e28` | `test(weknora): D-W2-1 迁移脚本测试（dry-run/apply/rollback/幂等/对账，20 用例）` |
| `（本提交）` | `docs(weknora): D-W2-1 交付单` |

改动文件（仅 3 个，全部 D 独占，未改任何共享文件）：

| 文件 | 说明 |
|---|---|
| `backend/scripts/migrate_weknora_v2.py`（新增） | 迁移脚本（dry-run/apply/rollback/verify/备份/幂等/对账/主库保护） |
| `backend/tests/test_weknora_d_migration.py`（新增） | 20 个用例，全部在 `tmp_path` 自建副本库，不访问主库 |
| `docs/weknora/D_W2_1_delivery.md`（新增） | 本交付单 |

## 2. 脚本用法与公开接口

```bash
# 在 backend/ 下（实测命令见第 4 节）
python scripts/migrate_weknora_v2.py --database-url sqlite:///副本.db            # dry-run（默认，只读）
python scripts/migrate_weknora_v2.py --database-url sqlite:///副本.db --apply    # 建表/加列/建索引 + 写标记
python scripts/migrate_weknora_v2.py --database-url sqlite:///副本.db --verify   # 只读对账，ok 退出码 0 否则 1
python scripts/migrate_weknora_v2.py --database-url sqlite:///副本.db --rollback # 回滚预览（只读）
python scripts/migrate_weknora_v2.py --database-url sqlite:///副本.db --rollback --apply
```

可选参数：`--backup-dir DIR`（默认 `<库所在目录>/backups`）、`--db-url`（同 `--database-url`）、
`--allow-main`（允许写主库，需负责人单独批准）。所有模式输出单行 JSON（`ensure_ascii=False`）。

模块常量（供 A 复核/对账）：`MARKER="weknora_v2_20261225"`、`NEW_TABLES`(3)、
`NEW_COLUMNS`(5 表 21 列，含类型/NOT NULL/显式 SQL DEFAULT)、`NEW_COLUMN_COUNT=21`、
`OLD_TABLE_INDEXES`(3)、`PARTIAL_ACTIVE_INDEX="uq_chunk_generations_doc_active"`、
`MODIFIED_TABLES`、`TOUCHED_TABLES`、`MAIN_DB_PATH`。

函数：`resolve_db_path`、`build_plan`、`apply_changes`、`rollback_changes`、
`build_rollback_plan`、`verify`、`backup_sqlite`、`data_digests`、`fts_snapshot`、`main`。

## 3. 实现口径（逐条对契约）

| 项 | 落地 |
|---|---|
| 新表 3 | `chunk_generations` / `embedding_cache` / `vision_ingest_jobs`：DDL 直接由 `Base.metadata` 的 `CreateTable`/`CreateIndex` 编译，与 `create_all` 一字不差（测试逐表比对 `sqlite_master.sql` 与 `PRAGMA table_info`）；含 `uq_chunk_generations_doc_generation`、`uq_chunk_generations_doc_active`（`WHERE status='active'` 部分唯一）、`ix_chunk_generations_doc_status` 等全部约束/索引 |
| 新列 21 | `documents.active_generation`；`parse_artifacts.markdown_doc/parser_supports`；`tables.has_spans/render_format/gfm_markdown/html_markdown/cell_spans/header_row_count/caption_text`；`retrieval_chunks.generation/chunker_version/logical_key/node_ids/protected_kinds/table_row_start/table_row_end/carried_from_generation/upstream_changed/source_orphaned`；`retrieval_chunk_revisions.generation`。NOT NULL 列全部显式 `DEFAULT`（`'g1'` / `'chunk-indexer-1.0.0'` / `'gfm'` / `'[]'` / `0`），与 §15.8.5 和 ORM 默认一致 |
| 索引 4 | 部分唯一索引 `uq_chunk_generations_doc_active`（随表建）+ 既有表 3 个：`ix_retrieval_chunks_doc_generation`、`ix_retrieval_chunks_logical_key`、`ix_retrieval_chunks_chunk_key` |
| 不回写旧表 | 迁移只做 DDL；**不回填 g1 `logical_key`**（verify 断言 `generation='g1' AND logical_key IS NOT NULL` 计数为 0）；旧表旧列数据前后 sha256 指纹一致（5 张被改表），其他旧表行数一致 |
| 原子性 | 用原生 sqlite3 显式 `BEGIN IMMEDIATE` + `COMMIT/ROLLBACK`（实测 SQLAlchemy `engine.begin()` 在 pysqlite 下 DDL 不随事务回滚，会残留半成品）。事务内完成"建表→加列→建索引→对账→写标记"，任一失败整批回滚（有注入失败用例） |
| 备份 | `--apply` / `--rollback --apply` 写前自动 `VACUUM INTO`（`docwise-weknora-v2-<时间戳>.db`，校验 `integrity_check=ok`）；幂等 noop 不产生新备份 |
| 幂等 | 标记 `weknora_v2_20261225` + schema 自省双判据：重复 `--apply` 输出 `noop:true`、不备份；部分完成（缺列/缺索引/表在但缺项）只补缺失项；"有标记但结构缺"会补齐结构（不只信标记） |
| 对账 | `verify`：新表/列/类型/NOT NULL/默认值/约束/索引/无重复列与索引/完整性；`apply` 输出含事务内对账（旧列数据 hash、FTS 快照、结构完整）；`rollback --apply` 校验 3 表 21 列 4 索引/标记已消失、旧索引保留、旧列数据 hash 与 FTS 快照与迁移前一致、`integrity_check=ok` |
| 回滚 | 删 3 表 + 21 列 + 4 索引 + 标记行（共享 `_migration_marker` 表本身保留，不动其他迁移记录）；删列在 SQLite ≥3.35 用 `DROP COLUMN`（本机 3.53.1），版本不支持或列被依赖时退回**重建表**（保留旧列数据、既有索引、FTS 同步触发器；有强制重建回退用例）；不触碰 `retrieval_chunks_fts` 虚拟表/触发器/数据 |
| 主库保护 | 目标解析为 `backend/data/docwise.db` 时，`--apply` / `--rollback --apply` 直接拒绝（退出码 2、`blocked:"main_db_guard"`、不写库不备份），必须显式 `--allow-main`（负责人单独批准）；dry-run/verify 只读允许。默认 `--database-url` 取 `settings.database_url`（同 v1 脚本口径），相对路径按 `backend/` 解析 |
| 只读连接 | dry-run/verify/rollback 预览用 `mode=ro` URI 打开，不写库 |

## 4. 真实运行输出（副本演练，不碰主库）

演练对象：把仓库外 `.decouple_w4a1_eval/eval_db_1399.db` 复制到
`D:/新建文件夹/docwise-web项目/temp/weknora_w2d1_rehearsal/legacy_copy.db`
（工作区 `temp/` 下临时副本，不进仓库；15 文档 / 1399 块）。

1. **dry-run**（只读）：`mode=dry-run`，`marker_done=false`，`missing_tables=["chunk_generations","embedding_cache","vision_ingest_jobs"]`，`missing_columns_total=21`，`missing_indexes=["ix_retrieval_chunks_doc_generation","ix_retrieval_chunks_logical_key","ix_retrieval_chunks_chunk_key"]`，`counts.retrieval_chunks=1399`，`backup=null`。
2. **apply**：`noop=false`，`created_tables` 3 张，`added_columns` 共 21（documents 1 / parse_artifacts 2 / tables 7 / retrieval_chunks 10 / retrieval_chunk_revisions 1），`created_indexes` 3 个，`backup=...\backups\docwise-weknora-v2-20261225-202007.db`，`verify.ok=true`，`integrity_check=ok`，`counts.retrieval_chunks=1399`（未变）；verify 仅 1 条 warning：`PRAGMA foreign_key_check 发现 30 条既有违规`（副本旧数据既有、非 v2 引入，新表为空；按 warning 不阻断）。
3. **verify**：`ok=true`，`integrity=ok`，`marker=true`，`problems=[]`。
4. **第二次 apply**：`noop=true`，`backup=null`，`verify_ok=true`。
5. **rollback 预览**：`dry_run=true`，`drop_tables` 3 张，`drop_cols_total=21`，`drop_indexes` 4 个（3 个旧表索引 + `uq_chunk_generations_doc_active`）。
6. **rollback --apply**：`noop=false`，`dropped_tables` 3 张，`dropped_cols_total=21`，`dropped_indexes=4`，`verify.ok=true`，`digests_match=true`，`fts_untouched=true`，`integrity=ok`。
7. **重迁 --apply**：`noop=false`，`created_tables` 3 张，`verify.ok=true`。
8. 备份目录 3 份（apply / rollback / 重迁 各 1；noop 无备份）。
9. 主库 `backend/data/docwise.db` sha256 演练前后均为 `26faf405e192f157…`（未变）。
10. 模型调用：**DeepSeek 0 次，免费模型 0 次**（脚本不调任何模型）。

## 5. 测试与门禁（真实输出）

运行环境：`backend/.venv`（Python 3.12.14，SQLite 3.53.1，SQLAlchemy 2.0.51）。

| 检查 | 命令（在 `backend/` 下） | 结果 |
|---|---|---|
| 新增迁移测试 | `python -m pytest tests/test_weknora_d_migration.py -q` | **20 passed**（1 warning，来自 starlette） |
| 契约闸 | `python scripts/check_contract.py` | **通过：锚点 90 / 待实现 0 / 实测 90 = 声明 90**（W2 不加路由） |
| ruff | `python -m ruff check .`（整个 backend） | **All checks passed!** |
| 全量收集 | `python -m pytest --collect-only -q` | **1368 tests collected**（基线 1348 + 新增 20） |
| 全量 pytest | `python -m pytest -q` | **1368 passed, 2 warnings in 282.70s**（基线 1348 + 新增 20，无删减旧断言） |
| 泄漏扫描 | `python scripts/scan_secrets.py --repo ..` | 扫描 726 文件 / 跳过二进制 29 / **0 命中** |

新增 20 个用例覆盖：dry-run 只读、apply 结构/默认值/旧数据零改动/FTS 未动、ORM 往返读写（旧行默认 + 新代行写入）、SQL DEFAULT 真实生效（每表 scratch 验证）、二次 apply noop 无新备份、部分状态续跑不重复、有标记无结构自愈、新库 create_all 仅补标记、verify 迁移前失败与漂移检测/自愈、部分唯一索引并发约束（同文档双 active 被拒 / 同名 generation 被拒）、迁移后结构与新库 create_all 对齐（新表 DDL 逐字一致 / 索引集合一致 / 列类型与默认值）、rollback 预览只读、rollback 执行恢复旧结构且旧数据与 FTS 逐项一致、干净库回滚 noop 且重复回滚幂等、回滚后重迁一致、失败注入原子回滚、强制重建表回退保留数据/索引/触发器、主库写保护（dry-run 允许 / 写拒绝 / `--allow-main` 放行，仅对临时假主库路径）、非法 URL/空库/参数组合拒绝。

## 6. 限制与说明

1. 仅支持 SQLite 文件库（`--database-url` 非 sqlite/内存库明确 `SystemExit`）。
2. 新表 DDL 与 `create_all` 完全一致（无 SQL 级默认值，依赖 ORM 客户端默认）；被 ALTER 的既有表新列带显式 SQL DEFAULT（契约 §15.8.5），因此"新库 create_all"与"老库迁移"在新列默认值上有一处已知差异——新库缺省 `dflt_value` 为 NULL，`verify` 对此只记 warning 不判错；迁移库必须带默认值（测试断言）。
3. 迁移不回填 g1 `logical_key`（§15.8.1）；g1 旧块搬运时的匹配由 B 在构建新代时只读计算。
4. `rollback --apply` 不删 `_migration_marker` 表本身（多个迁移共用），只删 `weknora_v2_20261225` 行；旧 FTS 结构/触发器/数据不动（即使在重建表回退路径下也原样重建触发器）。
5. 主库保护为"默认拒绝 + `--allow-main` 显式放行"；按红线本轮**未对主库执行任何写操作**，主库 `--apply` 仍等负责人单独批准。
6. `PRAGMA foreign_key_check` 的既有旧数据违规记为 warning（不阻断迁移）；新表空表无违规。
7. W2 不加路由：`api.json` / `main.py` 未改，契约闸 90=90=90；W3 再交 13 条端点清单。

## 7. 回退方法

- 代码回退：本组仅新增 2 个代码/测试文件 + 1 份交付单，无既有文件修改；回退即不采用本分支对应提交。
- 数据回退：`python scripts/migrate_weknora_v2.py --database-url sqlite:///副本.db --rollback --apply`（先自动备份，只删 3 表 + 21 列 + 4 索引，不改旧表数据；回滚后旧链路不受影响）。
- 开关：全程未改默认值（`docwise_decouple_enabled=false`、`legacy`、`docwise_weknora_v2_enabled=false`、`docwise_weknora_vision_worker_enabled=false`）。

## 8. 集成说明（给 A）

- 合并顺序：`refactor/weknora-platform` 已推 origin + gitee；本分支仅新增 3 个文件，与 B/C 文件无交集，可与 B/C 并行合并。
- 合并后复核建议：`pytest tests/test_weknora_d_migration.py -q`、`ruff check .`、`check_contract.py`（应仍为 90=90=90）、`scan_secrets.py --repo .`。
- 后续 W3：D 将在 `routers/chunks.py` / `routers/vision_jobs.py` 交付 12 个新端点 + 挂载 `GET /api/decouple/status`（共 13 anchors，`declared_endpoint_count 90→103`，由 A 更新 `api.json`）；迁移脚本本身在 W3 不需再改（端点只读表中列）。
