# W3-A1 迁移对账 / 回滚演练记录（A，2026-12-25）

- 分支：`refactor/decouple-integration`（基线 `006f659`，本记录提交后为最新 HEAD）
- 范围：**仅在副本演练**；未动主库；未启动子 Agent；未合并 `main`；未动两处受保护改动；DeepSeek 0 次 / 免费模型 0 次（全部本地 SQLite + mock/无模型）
- 演练目录（仓库外，不提交）：`D:/新建文件夹/docwise-web项目/.decouple_w3a1_eval/`
  - 副本：`copy/docwise.db`（含 `-wal`/`-shm` 复制件）
  - 备份：`backups/docwise-decouple-20261225-072237.db`（迁移前，12,865,536 B）、`docwise-decouple-20261225-072353.db`（回滚前，39,759,872 B）、`docwise-decouple-20261225-072400.db`（回滚后重迁前）
  - 对账脚本/结果：`reconcile.py`、`apply1.json`、`apply2.json`、`apply3.json`、`apply4.json`、`reconcile1.json`、`rollback_dry.json`、`rollback_apply.json`、`rollback_verify.json`、`reconcile2.json`

## 1. 主库保护核对

| 项目 | 演练前 | 演练后 |
|---|---|---|
| `backend/data/docwise.db` sha256 | `26faf405e192f157f6f820c0d409100f511913e4230bcce3b476cf05c76d219e` | 同左（未变） |
| `docwise.db-wal` | 0 B（sha256 `e3b0c442…`） | 同左 |
| 文件大小/时间 | 14,413,824 B / 04:45 | 未变 |
| 主库新表 | 无（dry-run 计划 missing 9 表 + FTS） | 无（未对主库执行任何写操作） |

- 副本由 `docwise.db` + `-wal` + `-shm` 复制得到（副本 `docwise.db` 初始 sha256 与主库一致 `26faf405…`）；所有迁移/回滚/对账/冒烟均指向 `copy/docwise.db`（`DATABASE_URL` 显式覆盖并打印确认）。

## 2. 演练步骤与真实结果

### 2.1 dry-run（副本，未写）

- 输出：`marker_done=false`；`missing_tables` 9 张（documents / parse_artifacts / tables / evidence_items / retrieval_chunks / retrieval_chunk_revisions / translation_jobs / translation_artifacts / translation_bindings）；`missing_fts=true`
- 预估计数：tasks **55**、documents_est **55**、parse_artifacts_est **48**、evidence_est **7089**、chunks_est **7089**、tables_est **28**、translation_jobs_est **55**、translation_bindings_est **2191**

### 2.2 apply #1（副本，带备份）

- 备份：`backups/docwise-decouple-20261225-072237.db`（`VACUUM INTO`；`PRAGMA integrity_check=ok`；tasks 55 / task_blocks 7089；无新表）
- 建表：9 张新表 + `retrieval_chunks_fts`（外部内容表 + 3 个触发器）
- 写入计数：documents **55**、parse_artifacts **48**、tables **28**、evidence **7089**、chunks **7089**、chunk_revisions **7089**、translation_jobs **55**、translation_artifacts **55**、translation_bindings **2191**；`documents_skipped_existing=0`、`tasks_skipped_non_completed=7`、`tasks_skipped_no_owner=0`
- 备份完整性：`PRAGMA integrity_check=ok`

### 2.3 apply #2（幂等）

- `noop=true`、`created_tables=[]`、`fts_created=false`、各计数新增 0；**未产生新备份**（`backup=null`）

### 2.4 对账（迁移前备份 vs 迁移后副本；`reconcile1.json`，`ok=true`，failures=0）

| 检查 | 结果 |
|---|---|
| 备份中无新表 / 副本新表齐全 / 旧触发器保留 / 新触发器齐全 | 全部通过 |
| 旧表逐表内容哈希（29 张，排除 `_migration_marker`/`sqlite_sequence` 单列核对） | **0 处不一致** |
| `_migration_marker` 旧标记保留 + 新增 `decouple_v1_20261225` | 通过 |
| 旧表 `sqlite_sequence` | 0 变化 |
| `documents` 映射（user_id/filename/original_path→source_path/source_lang/target_lang/archived_at/deleted_at/status 推导） | 不一致 0、孤儿 0；状态 `active 12 / archived 39 / trashed 4` |
| `parse_artifacts` | 48 = completed 任务数；非 completed 0 条；shape：`legacy-task-blocks` + `legacy 28 / text-layer 17 / ocr 3`，均 `status=ok, version=1, is_current=1` |
| `evidence_items` 与旧块逐条值比对（text/translated_text） | 不一致 0；completed 块缺失 0；非 completed 证据 0；重复键 0；`evidence_key` 格式错 0 |
| 字符总量 | text **1,351,570**、translated **243,748**（与旧 `task_blocks` 合计一致） |
| 证据来源/状态分布 | `engine/unverified 3705`、`text-layer/unverified 586`、`text-layer-backfill/unverified 2607`、`ocr/ocr_unverified 191` |
| `tables` | 28；重复 key 0；有表号 28；有表题块绑定 26；有表头 28；`rows=[]` 28；`quality.trust="legacy_unstructured"` 28（不伪造结构） |
| `retrieval_chunks` | 7089；缺 chunk 的证据 0；重复 chunk_key 0；文本与证据不一致 0（**34 个 table 块**为 `header_context + "\n" + evidence.text` 的表头补齐前缀，属预期 WeKnora 表头补齐，非错配）；类型 `caption 30 / paragraph 7025 / table 34`（table 块 `table_protected=1`，全部 `editable=1, locked=0`） |
| `retrieval_chunk_revisions` | 7089；缺 revision 0；重复 0 |
| `translation_jobs/artifacts/bindings` | jobs 55 / artifacts 55 / bindings 2191；字段/路径/文本不一致 0；孤儿绑定 0 |
| `retrieval_chunks_fts` | 行数 **7089** = chunks；5 条 ASCII 词抽样 MATCH 全部命中对应 chunk（Jones/drunk/lurched/himself/light） |
| `PRAGMA integrity_check` / `foreign_key_check` | `ok` / 0 违规 |

### 2.5 回滚演练（副本）

- rollback dry-run：`marker_done=true`，列出 9 张待删新表，`backup=null`（未写）
- rollback apply：先 `VACUUM INTO` 备份 `backups/docwise-decouple-20261225-072353.db`（39,759,872 B，`integrity_check=ok`，含新表数据，可用于还原迁移后状态）；随后删除 `retrieval_chunks_fts` + 9 张新表、删除 `decouple_v1_20261225` 标记
- 回滚后核对（`rollback_verify.json`，`ok=true`）：新表残留 **0**；旧表 29 张逐表哈希 **0 处不一致**；旧触发器仅 `task_blocks_fts_ai/ad/au`；旧 FTS 仍 7089 行；旧 `_migration_marker` 保留；`integrity_check=ok`

### 2.6 回滚后重新迁移（副本）

- apply #3（回滚后重跑）：重新建表 + FTS，计数与 apply #1 完全一致（55/48/28/7089/7089/7089/55/55/2191；non-completed 跳过 7）；备份 `backups/docwise-decouple-20261225-072400.db`
- apply #4：`noop=true`（幂等仍成立）
- 再次对账（`reconcile2.json`）：`ok=true`，failures=0，所有检查与 §2.4 一致

### 2.7 迁移副本检索冒烟（无模型调用）

- 显式 `DATABASE_URL` 指向 `copy/docwise.db`，`DOCWISE_DECOUPLE_ENABLED=true`、`DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=chunks`：
  - `get_retrieval_service().name == "chunks"`；FTS 查询（active 文档 37，词 `Commerce`）→ `used=chunk_fts`、`degraded=False`、2 条命中（`chk:37:paragraph:…`）
  - 表号筛选（`table_numbers=["A.1"]`）→ 5 条命中，`table_number` 全部 `A.1`
- 未调用任何模型（无 embedding/rerank/DeepSeek 请求）

## 3. 限制与未做事项（如实）

1. **主库未迁移**：本次只演练副本；主库迁移需负责人单独批准（批准后同一脚本 `--apply --backup-dir`，先备份再对账，可随时 `--rollback`）。
2. 副本是**静态快照**（主库当前无活跃写入，wal 0 B）：未验证迁移期间并发写入/长事务锁表；`--task-id` 分批迁移未单独演练（只演练全库 apply/rollback）。
3. 旧表零改动已用 29 张表逐表内容哈希核对；但哈希比较为逻辑行内容，不覆盖页级空闲页/文件字节（物理文件因新建表必然增长，属预期）。
4. 迁移产物保留既有如实限制：`documents.source_sha256/page_count` 为 NULL、`parse_artifacts.markdown` 为 NULL（不伪造）；28 张表 `rows=[]`、`quality=legacy_unstructured`；表题块绑定 26/28（2 张表无表题块绑定，不编造）。
5. 旧迁移表题块 `table_number` 字段仍为空（检索层按表题文本算有效表号，见 W2-B1-fix）；本次未改迁移脚本/DB 字段。
6. 检索冒烟只验证 FTS + 表号筛选（0 模型调用），未重跑 300 题/26 表格题离线指标（W2-B1-fix 基线保留；W3-B1 会复跑并出对比）。
7. 演练副本/备份/脚本均在仓库外 `.decouple_w3a1_eval/`，**未提交进仓库**；备份含完整库副本，仅本机保留，不推送/不外传。

## 4. 提交与后续

- 本记录提交到 `refactor/decouple-integration` 并推送 origin + gitee；不合并/不推送 `main`。
- B 的 W3-B1 正在运行（分支 `refactor/decouple-w3b1-switch`、基线 `006f659`、配额 ≤2）；A 待其交付后集成、复跑回归与离线评测，再决定是否切 `chunks` 默认值与下达 W3-D2（`routers/ask.py` 接入 B 的 `citation_check`，D 单写；需在 B 交付并冻结接口后下达）。
- C/D 继续待命（0 子 Agent）。
