# D-W4.5-1 交付单：迁移脚本安全加固（H1/H2/M1/M2/M3/L1/L3）

- 组别 / 任务：D（平台配套）· **D-W4.5-1**（A 裁决 #01 批准，可立即开工；不依赖 CI-1 schema）
- 分支 / worktree：`refactor/weknora-platform` @ `D:/新建文件夹/docwise-web项目/.weknora_worktrees/platform`
- 基线：`refactor/weknora-agent-integration` @ `c5f7c93815100769cceb294c322e525b1a903ee2`（已 `git fetch origin && git merge --ff-only` 快进，无冲突）
- 裁决依据：`docs/weknora/W4_5_adjudication_01.md` §3.1 #5、§4 D-W4.5-1；`docs/weknora/D_W4_5_delivery.md` §1（H1/H2/M1/M2/M3/L1/L3）
- 子 Agent：本任务 **0**（未启动子 Agent；配额 1 只读未用）
- 状态：**DONE**（仅改 D 授权文件：`backend/scripts/migrate_weknora_v2.py` + 新增 `backend/tests/test_weknora_d_migration_hardening.py` + 本交付单；未动 schema/ORM/前端/B/C/共享/主库/开关）
- 模型调用：DeepSeek 0、glm-4v-flash 0、bge-m3 0

## 1. 提交记录

| 提交 | 内容 |
|---|---|
| `5dc24aa` | `fix(weknora): D-W4.5-1 迁移脚本安全加固（H1/H2/M1/M2/M3/L1/L3）` |
| `4982c65` | `test(weknora): D-W4.5-1 迁移安全加固测试（13 用例：主库保护/数据保护/只读/退出码/备份）` |
| `（本提交）` | `docs(weknora): D-W4.5-1 交付单（含副本演练证据）` |

改动文件：

| 文件 | 说明 |
|---|---|
| `backend/scripts/migrate_weknora_v2.py`（修改） | 加固 H1/H2/M1/M2/M3/L1/L3（+L2 `existing_tables`）；默认 v2 行为与 CLI 旧参数保持兼容 |
| `backend/tests/test_weknora_d_migration_hardening.py`（新增） | 13 个新用例；旧 `test_weknora_d_migration.py` 20 用例**未改**且全过 |
| `docs/weknora/D_W4_5_1_delivery.md`（新增） | 本交付单 |

## 2. 逐项实现（对应任务卡）

### H1：worktree 主库保护失效

- 根因：原 `MAIN_DB_PATH = BACKEND_DIR/data/docwise.db` 在 worktree 下指向不存在的 worktree 路径，真实主库在主检出 `docwise-web/backend/data/docwise.db`，从 worktree 指向真实主库 `--apply` 不被拦截。
- 修复：
  - 新增 `_git_main_roots(repo_root)`：解析 `.git` 文件（`gitdir: <main>/.git/worktrees/<name>`）推导主检出根目录；`.git` 为目录时取当前检出。
  - 新增 `_main_db_paths_for(repo_root)` / `_main_db_paths()`：合并 ① `MAIN_DB_PATH`（当前检出）② git 主检出 `<main>/backend/data/docwise.db` ③ 环境变量 `DOCWISE_MAIN_DB_PATH`（`os.pathsep` 分隔可多个）。
  - `_is_main_db` 同时做 resolved 路径比较与 `os.path.samefile` 兜底。
  - `--allow-main` 帮助文案更新；主库写入仍返回退出码 2 + `blocked="main_db_guard"`，dry-run/verify 仍允许。
- 测试：合成 worktree `.git` 文件指向合成主检出主库 → `_is_main_db` 为真且 `--apply` 被拦截（exit 2、无备份、主库字节不变）；环境变量覆盖路径同样拦截；旧测试 `test_main_db_guard_blocks_write_but_dry_run_allowed` 保持通过。

### H2：回滚遇 v2 数据默认拒绝 + 预览 + `--allow-data-loss`

- 新增 `_v2_data_counts(con)`：统计回滚将丢弃的数据
  - 新表行数：`chunk_generations` / `embedding_cache` / `vision_ingest_jobs`；
  - 既有表 v2 列非默认/非空计数（按 `NEW_COLUMNS` 的 default 生成谓词，含 `documents.active_generation`、`retrieval_chunks.generation/logical_key/node_ids/...`、`retrieval_chunk_revisions.generation` 等）；
  - 额外检测 `retrieval_chunks.chunk_key LIKE 'chk2:%'` 行；
  - 输出 `{has_data, tables, columns, extra, details}`。
- `build_rollback_plan` 增加 `v2_data` 与 `requires_allow_data_loss`；`--rollback` dry-run 预览输出完整 `v2_data` 与 `would_block`（只读、不建备份）。
- `rollback_changes(..., allow_data_loss=False)`：检测到 `v2_data.has_data` 且未显式允许 → 返回 `blocked="v2_data_present"`、`error` 提示 `--allow-data-loss`、**不备份、不写库**；CLI 退出码 **3**。
- 新增 CLI 参数 `--allow-data-loss`（仅允许与 `--rollback` 同用，否则 `SystemExit`）；显式允许后先备份再回滚，summary 带 `data_loss_acknowledged=true` 与 `v2_data`。
- 测试：造 v2 数据（retrieval_chunks generation/logical_key/node_ids、documents.active_generation、revision generation）→ 预览 `would_block=true`/不写库/不建备份；默认 `--rollback --apply` exit 3 且库不变；`--allow-data-loss` exit 0、schema 删除、备份生成；另测新表行数检测（3 张新表各 1 行）；旧空数据回滚测试全过。

### M1：只读连接 `query_only`

- `_connect_ro`：`mode=ro` 连接与 WAL 回退连接均设置 `timeout=5`、`PRAGMA busy_timeout=5000`、`PRAGMA query_only=ON`；设置失败关闭连接再抛错。
- 测试：`_connect_ro` 的 `PRAGMA query_only=1` 且写操作报 `OperationalError`；模拟 URI 打开失败走回退连接时同样 `query_only=1` 且拒绝写入。

### M2：apply / verify 退出码

- `apply_changes` summary 增加 `ok`；noop 分支执行 `_verify_fresh` 并以 `verify.ok` 决定 `ok`；提交后 `_verify_fresh` 结果决定 `ok`。
- `main` apply 退出码：`verify.ok=false` 或 `ok=false` → 返回 **1**（不再恒 0）；apply/rollback 捕获 `RuntimeError/sqlite3.Error/OSError` 输出 JSON `{ok:false,error}` 并返回 1。
- rollback summary 增加 `ok`；成功 0、verify 失败 1、v2 数据拦截 3；`--verify` 保持 ok 0 / 非 ok 1。
- 测试：apply 提交后 verify 注入失败 → exit 1 且 payload `ok=false`；已迁移库 noop verify 失败 → exit 1；apply 事务内失败经 CLI → exit 1 + JSON error（直接调 `apply_changes` 仍抛 `RuntimeError`，旧原子性测试不变）。

### M3 / L1 / L3：备份健壮性、命名、清理与记录

- `backup_sqlite`：
  - 连接 `timeout=5` + `PRAGMA busy_timeout=5000`；`VACUUM INTO` 失败按 `OperationalError` 重试（`BACKUP_RETRIES=3`，间隔 0.2s，测试可 monkeypatch sleep）；
  - 任意失败清理半成品 `target.unlink(missing_ok=True)`；
  - 校验 backup `integrity_check=ok` 且 `_old_counts(backup) == _old_counts(source)`，失败删除备份并 `SystemExit`；
  - 文件名按模式区分（L1）：`docwise-weknora-v2-apply-<stamp>.db` / `docwise-weknora-v2-rollback-<stamp>.db`（重名追加后缀）；
  - 新增 `_backup_info` 记录 `{path,size_bytes,sha256,integrity_check,counts}`，apply/rollback summary 增加 `backup_info`（保留原 `backup` 路径字段兼容）。
- 测试：apply/rollback 备份名分别含 `-apply-`/`-rollback-`，`backup_info` 的 size/sha256/integrity/counts 正确；`VACUUM INTO` 持续失败时目录无残留且抛 `SystemExit`；首次失败留下半成品后重试成功且目录仅一份完整备份。
- L2（顺带）：dry-run 计划输出增加 `existing_tables`（只读信息，不改变旧断言）。

## 3. 真实测试输出

| 检查 | 命令 | 结果 |
|---|---|---|
| 迁移旧 20 用例（未改） | `python -m pytest tests/test_weknora_d_migration.py -q` | **20 passed**（30.64s） |
| 新增加固用例 | `python -m pytest tests/test_weknora_d_migration_hardening.py -q` | **13 passed**（13.03s） |
| 迁移两文件合计 | `python -m pytest tests/test_weknora_d_migration.py tests/test_weknora_d_migration_hardening.py -q` | **33 passed**（49.48s） |
| 后端全量 | `python -m pytest -q`（独立 TMP/basetemp 避免沙箱拦截 pytest 清理） | **1575 passed, 2 warnings**（285.66s = W4.5 基线 1562 + 新增 13） |
| ruff | `python -m ruff check .`（整个 backend） | **All checks passed!** |
| 契约闸 | `python scripts/check_contract.py` | **通过：锚点 103 个全部在 / 待实现 0 个 / 103 = 103** |
| 泄漏扫描 | `python scripts/scan_secrets.py --repo ..` | 扫描 797 个文件，**0 处** |
| 受保护文件 | `sha256sum` | `frontend/src/style.css` = `89d2fba7…`、`backend/tests/test_agent_core.py` = `a8387dd5…` 未改 |
| 主库 | `sha256sum` | `docwise.db` = `26faf405e192…` 未变 |

## 4. 副本演练证据（主库零写入）

- 环境：仓库外 `D:/新建文件夹/docwise-web项目/.weknora_w4_5_eval/`；副本 `eval_db_main_copy_20261226.db`（从主库复制，sha256 `26faf405…` 一致）；备份目录 `.weknora_w4_5_eval/backups/`。
- 演练链（全在副本）：
  1. `migrate_decouple_v1.py` dry-run：缺 9 表/旧 FTS；apply：建 9 表 + FTS，实迁 documents 55 / parse_artifacts 48 / tables 28 / evidence 7089 / chunks 7089 / revisions 7089 / translation_jobs 55 / translation_artifacts 55 / bindings 2191，跳过非完成 7；备份 `docwise-decouple-20261226-014541.db`。
  2. `migrate_weknora_v2.py` dry-run：exit 0、pending=true、marker=false、backup=null。
  3. apply：exit 0；建 3 表（列已由 v1 create_all 带出，`added_columns={}`、`created_indexes=[]`）；`verify.ok=true`、`problems=[]`、`integrity_check=ok`；备份 `docwise-weknora-v2-apply-20261226-014558.db`（40,591,360 bytes、integrity ok、旧表计数一致）。
  4. verify：exit 0、ok=true。
  5. rollback 预览：exit 0；`v2_data.has_data=false`、`requires_allow_data_loss=false`。
  6. rollback apply：exit 0；删 3 表/21 列/4 索引；`verify.ok=true`；备份 `docwise-weknora-v2-rollback-20261226-014604.db`（40,665,088 bytes）。
  7. 重迁 apply：exit 0；补 3 表 + 21 列 + 3 索引；`verify.ok=true`；备份 `docwise-weknora-v2-apply-20261226-014608.db`（39,788,544 bytes）。
  8. 终态 verify：exit 0、ok=true。
  9. H2 实库规模演练：在副本造 1 行 v2 数据（chunk_id=1 generation=g2/logical_key/node_ids、document_id=2 active_generation=g2）→ rollback 预览 `would_block=true`；`--rollback --apply` **exit 3**、`blocked=v2_data_present`、无备份、不写库；`--rollback --apply --allow-data-loss` exit 0、`data_loss_acknowledged=true`、删表删列、备份生成。
- 主库 sha256 演练前后均 `26faf405e192f157f6f820c0d409100f511913e4230bcce3b476cf05c76d219e`（**零写入**）；未切开关、未改主库/受保护文件、未调用模型。

## 5. 限制与未覆盖

1. 本任务只做迁移脚本安全加固；**D-W4.5-2（active-only FTS 迁移实现）暂缓**，等 A 对 CI-1（方案 A/B、DDL 落点、事务边界）裁决后再开工；未新增 `--fts-active` 模式代码。
2. `--allow-data-loss` 的 v2 数据判定基于新表行数 + v2 列非默认/非空 + `chk2:` 键；若 v2 列被写成与默认值相同（如 `generation='g1'` 但语义为 v2）无法识别，属保守盲区（正常 v2 写入必为 `chk2:` 键，extra 检测可兜底）。
3. 主库保护路径推导依赖 `.git` 文件/目录布局（标准 git worktree）；非 git 部署可用 `DOCWISE_MAIN_DB_PATH` 显式覆盖；主库迁移前仍需人工核对路径与 `--allow-main` 双人确认。
4. 备份计数校验覆盖 11 张旧表行数（`COUNT_TABLES`），未对备份与源库做逐表内容哈希比对；备份 sha256 已记录在 `backup_info` 供事后核对。
5. dry-run 的 WAL 回退连接虽设 `query_only=ON`，SQLite 打开只读 WAL 库时仍可能创建/接触 `-shm` 辅助文件（不写业务数据）；演练/迁移要求停写。
6. 本任务未跑前端（无前端改动）；前端 67 files/840 基线不变。

## 6. 回退方式

- 代码回退：不合并 `5dc24aa` / `4982c65` / 本交付单即可；脚本为单文件改动，旧 20 用例在回退后仍通过；无数据库/开关/共享 schema 变更。
- 运行期回退：新行为仅影响 `migrate_weknora_v2.py` CLI；旧命令（dry-run/apply/verify/rollback）兼容；H2 拦截可用 `--allow-data-loss` 显式放行；主库保护仍可用 `--allow-main` 显式放行（需批准）。

## 7. 集成说明（给 A）

- 合并本分支后：迁移两文件 33 passed、后端全量 **1575 passed**、ruff 干净、契约闸 103=103=103、泄漏 0；无共享/ORM/前端/路由改动。
- 后续 D-W4.5-2 将在同一脚本增加 `--fts-active` 模式（按裁决 #01：不新增脚本、迁移私有表 `_migration_fts_snapshot`、强顺序 v1→v2→fts-active、v2 rollback 遇 active 标记拒绝），等 CI-1 裁决令。
