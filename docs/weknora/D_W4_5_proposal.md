# D-W4.5 Proposal：active-only FTS 迁移/回滚与共享 schema 裁决申请

- 提案编号：**D-W4.5-P1**（对应 W4.5 议题 **CI-1** 的 D 侧迁移/回滚/投影维护部分）
- 提出方：D（平台配套）；日期：2026-12-26
- 共同基线：`refactor/weknora-agent-integration` @ `381a89ac3a525df04069daea873b1794ccaa08fa`
- 状态：**待 A 裁决**；本提案只描述设计与待裁决项，**未改任何共享 schema、模型、B/C 文件、前端或迁移脚本代码**
- 关联交付：`docs/weknora/D_W4_5_delivery.md`（迁移风险清单 / 测试矩阵 / API·前端适配清单 / 门禁材料索引）

## 1. 问题与证据

1. W4 验收阻塞 #2（`W4_acceptance.md` §3）：`retrieval_chunks_fts` 当前是 **external-content 全量投影**（`chunk_store.py:364-418`、`migrate_decouple_v1.py:223-270`），触发器对 `retrieval_chunks` 的**所有代、所有状态**行同步；检索 SQL 虽在 JOIN 后用 `_scope_sql`（`retrieval_backend.py:354-425`）过滤 `status='active'` 与 active generation，但 FTS5 `bm25()` 的语料统计覆盖整张 FTS 表（含 g1 + 历史 v2 代）。
2. 实测后果（`W4_B1_recheck.md`）：同一 active 代内容，干净库（FTS 2602 行）与叠加库（FTS 3791 行）上 S02-144 的 FTS 排名 #11 vs #4，`chunks_auto R@5` 0.9456 vs 0.9489；结果依赖库历史，不可复现，且 B 自报 0.9489 正是旧代 FTS 残留所致。
3. W4.5 目标：默认检索只让**当前 active 代且 active 状态、文档可见**的块进入 FTS 语料；历史代事实保留在 `retrieval_chunks` 不删，显式历史代查询有明确回退路径。

## 2. 方案对比与推荐

### 方案 A（推荐）：单表替换为 active-only 内容表 FTS5

把 `retrieval_chunks_fts` 从 external-content 改为**独立内容表 FTS5**（仍叫 `retrieval_chunks_fts`，rowid = `retrieval_chunks.chunk_id`），只由投影触发器写入 active 投影行：

```sql
CREATE VIRTUAL TABLE retrieval_chunks_fts USING fts5(
  chunk_key UNINDEXED,
  text,
  markdown,
  tokenize='trigram'
);
```

- 为什么不用 external-content：external-content 的 `rebuild` 会从 `retrieval_chunks` 读**全部行**，无法按代过滤；且部分删除/批量投影重建语义不可靠（本机 SQLite 实测 `DELETE`/特殊 delete 组合易出现索引与内容不一致）。独立内容表支持 `DELETE FROM retrieval_chunks_fts WHERE rowid = ?`、`SELECT rowid, text, markdown FROM retrieval_chunks_fts` 做行集对账、`INSERT INTO retrieval_chunks_fts(retrieval_chunks_fts) VALUES('integrity-check')`。
- 代价：text/markdown 在 FTS 内再存一份（当前 15 文档约 1200 块，量级数 MB，可接受）；换来实现与对账简单、无 external-content 删除陷阱。

### 方案 B（备选，增量新表）：保留旧 `retrieval_chunks_fts`，新增 `retrieval_chunks_fts_active`

- 新增 active 投影表 + 新触发器；旧表/旧触发器原样保留，默认检索切到新表；历史代查询可继续走旧表或 LIKE。
- 优点：迁移纯增量、回滚只需删新表/新触发器、旧迁移测试 `fts_snapshot` 零变化；风险最低。
- 缺点：双 FTS 表双写/双份存储；旧表仍被旧触发器维护且仍含全代（易误用、需要两套完整性检查）；长期需要二次清理。
- D 推荐 **方案 A**（单一真源、语义干净、无历史污染残留）；若 A 希望零旧测试影响/最小回滚面，可选方案 B，本提案的投影谓词、触发器与迁移步骤对两者通用（仅表名不同）。

## 3. 投影谓词（必须与 `_scope_sql` 默认作用域一致）

单行投影条件（`rc` = `retrieval_chunks`，`d` = `documents`，`pa` = `parse_artifacts`）：

```sql
rc.status = 'active'
AND d.status = 'active'
AND d.archived_at IS NULL
AND d.deleted_at IS NULL
AND (rc.chunk_key LIKE 'chk2:%' OR pa.is_current = 1)
AND (
  rc.generation = COALESCE(d.active_generation, 'g1')
  OR (
    d.active_generation IS NOT NULL
    AND rc.generation = 'g1'
    AND NOT EXISTS (
      SELECT 1 FROM retrieval_chunks rx
      WHERE rx.document_id = d.document_id
        AND rx.generation = d.active_generation
        AND rx.status = 'active'
    )
  )
)
```

- 与 `retrieval_backend._scope_sql`（`354-425`）逐条对齐（除按用户过滤：FTS 不能按用户分索引，保留全用户可见文档的 active 投影；查询侧仍按 `user_id` JOIN 过滤）。
- 保留 g1 回退分支：`active_generation IS NOT NULL` 但 active 代无 active 行时，允许 g1 active 行进入投影（与 `_scope_sql` 的 `NOT EXISTS` 回退一致）；`active_generation IS NULL` 时 `COALESCE` 取 g1。
- 建议 B 把该谓词抽成单一共享 SQL 片段/函数（如 `retrieval_backend.active_projection_sql(alias...)`），触发器 DDL、重建脚本、对账 SQL、`_scope_sql` 共用同一口径，避免两处漂移；测试用集合对比断言 `FTS rowids == 默认作用域 active chunk_ids`。

## 4. 触发器设计（方案 A）

所有触发器都在 `retrieval_chunks` / `documents` / `parse_artifacts` 的同一事务内执行；FTS 变更与业务写原子提交/回滚。

1. `retrieval_chunks_fts_ai`（`AFTER INSERT ON retrieval_chunks`）：按投影谓词 `INSERT ... SELECT NEW.chunk_id, NEW.chunk_key, NEW.text, NEW.markdown FROM documents d JOIN parse_artifacts pa ... WHERE ...`（仅新行命中投影时插入）。
2. `retrieval_chunks_fts_ad`（`AFTER DELETE ON retrieval_chunks`）：`DELETE FROM retrieval_chunks_fts WHERE rowid = OLD.chunk_id`（不命中时无副作用）。
3. `retrieval_chunks_fts_au`（`AFTER UPDATE OF chunk_key, text, markdown, status, generation, document_id, parse_artifact_id ON retrieval_chunks`）：先 `DELETE ... WHERE rowid = OLD.chunk_id`，再按新行谓词 `INSERT ... SELECT`。用 `UPDATE OF` 列清单避免 `locked`/`index_state`/`revision` 等无关更新造成无谓 delete+insert。
4. `documents_chunks_fts_au`（`AFTER UPDATE OF active_generation, status, archived_at, deleted_at ON documents`）：先删该文档全部 FTS 行（`DELETE ... WHERE rowid IN (SELECT chunk_id FROM retrieval_chunks WHERE document_id = NEW.document_id)`），再按新投影谓词 `INSERT ... SELECT` 该文档 active 投影行。
5. `documents_chunks_fts_ad`（`AFTER DELETE ON documents`）：删该文档全部 FTS 行（防 FK 未开级联时残留）。
6. `parse_artifacts_chunks_fts_au`（`AFTER UPDATE OF is_current ON parse_artifacts`）：按文档重建投影（仅 v1 `chk:` 行受 `pa.is_current` 影响；v2 `chk2:` 行不受影响，但统一重建最稳）。
7. 不需要对 `chunk_generations.status` 单独建触发器：投影只看 `documents.active_generation`；`build_generation` / `rollback_generation` 都在同一事务内更新 `documents.active_generation`（`generation.py:845,967` 及 g1 回滚置 `None` 分支），由 `documents_chunks_fts_au` 原子切换。

**生成/激活/回滚协议（A 裁决项）**
- `build_generation`：新代块插入时通常不是 active（不写 FTS 或写后被替换）；事务内更新 `documents.active_generation = gen_name` 时 `documents` 触发器把该文档投影整体重建为新代 active 行；事务提交后 FTS 只含新代；失败回滚时触发器对 FTS 的改动一并回滚，旧代投影保持。
- `rollback_generation`：只翻状态/指针不删行；`documents.active_generation` 更新触发同文档投影重建；回滚到 g1 置 `active_generation=NULL` 触发重建 g1 投影。
- `chunk_edit`（编辑/回滚修订）、`archive_chunk` / `restore_chunk`、`persist_chunks` 软归档：对 `retrieval_chunks` 的 UPDATE 由 `retrieval_chunks_fts_au` 维护；编辑历史代块时新行不命中投影 → FTS 不包含它，符合 active-only。
- `chunk_store.ensure_retrieval_fts`（B 所有）：改为创建 active-only FTS + 新触发器；若表/触发器缺失或检测到旧定义则重建 active 投影；`rebuild_fts` 改为上述 `DELETE + INSERT SELECT`（单事务）。

## 5. 历史代查询与检索回退

- 默认检索（无显式 `generation`）：`_fts_search` 查询 active-only `retrieval_chunks_fts`，bm25 语料 = active 投影，结果与库历史无关。
- 显式 `RetrievalQuery.generation`（如 `generation="g1"` 而文档 active 为 g2）：active FTS 中没有历史代行，**不能**直接 MATCH 返回空。建议 B 在 `_fts_search` / `_retrieve_in_session` 检测“请求代 ≠ 文档 active 投影”时跳过 FTS MATCH，走既有 `_text_like_recall`（`retrieval_backend.py:639-682`）按显式代做 LIKE/文本扫描，并在 `stages` 标 `fts_projection="historical_fallback"`；保留现有测试 `test_scope_active_generation_explicit_and_rollback` 的显式 g1 命中语义。历史代查询不要求 bm25 可复现（只作管理/回滚后查看）。
- `GET /api/chunks?generation=`、块详情/修订/回滚均直读 `retrieval_chunks`，不受 active-only FTS 影响。

## 6. 迁移与回滚设计

### 6.1 打包与标记（A 裁决项）

- 迁移脚本：建议在 D 已有的 `backend/scripts/migrate_weknora_v2.py` 增加独立模式 **`--fts-active`**（默认 dry-run；配 `--apply` / `--verify` / `--rollback --apply` / `--rebuild-fts`），**默认 v2 模式行为与现有 20 个迁移测试不变**；备选为新增 `backend/scripts/migrate_weknora_fts_active.py`（需 A 在 ownership 授权）。推荐前者减少脚本数量与链式调用复杂度。
- 新标记：`weknora_fts_active_20261226`（与 `weknora_v2_20261225`、`decouple_v1_20261225` 并存；共享 `_migration_marker` 表，只删自己的行）。
- 迁移顺序：`migrate_decouple_v1.py --apply` → `migrate_weknora_v2.py --apply` → `migrate_weknora_v2.py --fts-active --apply`。回滚顺序严格相反：`--fts-active --rollback --apply` → v2 `--rollback --apply` → 解耦 rollback（如需）。
- 顺序保护：v2 rollback 检测到 `weknora_fts_active_20261226` 存在时**拒绝执行**并提示先回滚 active FTS（避免 v2 回滚的 `fts_snapshot` 对账因 active FTS 结构变化误报/或留下半套 FTS）。
- 旧 FTS 快照保存（A 裁决项）：active 迁移会替换旧 FTS 表/触发器；回滚需还原旧结构。建议允许 D 在迁移脚本内创建迁移私有表 `_migration_fts_snapshot(name TEXT PRIMARY KEY, sql TEXT NOT NULL, captured_at TEXT)`（在 apply 事务内写入旧 FTS 表+触发器 SQL，回滚后删除该表），保证 SQLite 原始 DDL 字节级还原；备选：不建表，回滚用代码内规范旧 DDL 重建并按“归一化空白后等价 + 行数/可搜”校验（无法保证与任意历史建表 SQL 字节一致）。

### 6.2 Apply（单事务 `BEGIN IMMEDIATE`，写前 `VACUUM INTO` 备份）

1. 只读预检（dry-run 同路径）：v2 结构就绪（`verify` 或 `weknora_v2_20261225`）、`retrieval_chunks`/`documents`/`parse_artifacts` 存在；统计旧 FTS 表/触发器/行数、目标 active 投影行数（按第 3 节谓词）、缺失/孤儿/不匹配预估；检测旧 FTS 定义与 marker 状态；输出 JSON 计划，**不写库**（`mode=ro` + `PRAGMA query_only=ON`）。
2. 备份：`VACUUM INTO` 到 `<库目录>/backups/docwise-weknora-fts-active-<stamp>.db`，校验 `integrity_check=ok` 且关键表计数与源库一致；记录备份路径/大小/sha256 到输出。
3. 事务内执行：
   - 删除旧 FTS 触发器（3 个旧名）与旧 `retrieval_chunks_fts`（含 shadow tables 自动删除）；
   - 创建新内容表 FTS5 + 新触发器（第 4 节）；
   - 按第 3 节谓词 `INSERT INTO retrieval_chunks_fts(rowid, chunk_key, text, markdown) SELECT ...` 全量重建 active 投影；
   - 写入 `_migration_fts_snapshot`（若 A 批准）与 `_migration_marker` 新标记；
   - 事务内对账（见 6.4），失败整体 ROLLBACK（FTS 结构/数据/标记全部回到迁移前）。
4. 提交后再次只读 verify；输出 `verify.ok`、active 投影行数、各文档分布、耗时。幂等：标记 + schema 自省双判据；已完成且对账通过 → noop（不重复备份）；标记缺失但新结构已存在（半途/外部重建）→ 修复重建并补标记；标记在但结构漂移/行集不匹配 → 报错并给出 `--rebuild-fts` 修复命令（或自动重建后校验，按 A 口径）。

### 6.3 Rollback（`--fts-active --rollback --apply`，先备份再单事务）

1. 预检/预览：统计当前 active FTS 行数、旧快照是否存在、回滚后旧 FTS 预期行数（= `retrieval_chunks` 全表行数）；无 marker/无新结构 → noop。
2. 备份当前库（`VACUUM INTO`，校验 integrity）。
3. 事务内：删新触发器与新 FTS 表；从 `_migration_fts_snapshot` 取旧表/旧触发器原始 SQL 重建（无快照时用规范旧 DDL：external-content + 旧 3 触发器）；执行 `INSERT INTO retrieval_chunks_fts(retrieval_chunks_fts) VALUES('rebuild')` 回填全部行；删除 active 标记与快照表（若建）；事务内对账：旧 FTS SQL 与迁移前快照一致（或规范化一致）、行数 = `retrieval_chunks` 总行数、MATCH 抽检可用、`PRAGMA integrity_check=ok`；失败整体 ROLLBACK。
4. 幂等：重复 rollback noop；回滚后可重新 apply（重迁）且结果一致。

### 6.4 完整性检查与故障恢复

- **FTS 内部完整性**：`INSERT INTO retrieval_chunks_fts(retrieval_chunks_fts) VALUES('integrity-check')`（捕获异常即失败）+ 数据库 `PRAGMA integrity_check`。
- **行集对账**（单 SQL 可算四项）：
  - `expected_count`：第 3 节谓词命中的 `retrieval_chunks` 行数；
  - `actual_count`：`SELECT COUNT(*) FROM retrieval_chunks_fts`；
  - `missing_rows`：谓词命中但 FTS 无同 rowid 的行数；
  - `orphan_rows`：FTS 有 rowid 但不在谓词命中集的行数；
  - `content_mismatch`：`rowid` 对应但 `chunk_key/text/markdown` 与主表不一致的行数。
- **触发器完整性**：`sqlite_master` 中 6 个新触发器存在且 DDL 与期望定义一致（旧 3 个触发器不存在）；`documents`/`parse_artifacts` 触发器存在。
- **代状态一致性**：`documents.active_generation` 非空但无对应 `chunk_generations` active 记录、或 active 投影为 0 的文档列表（报告 warning/需人工确认，不自动改数据）。
- **故障恢复命令**（迁移脚本/运维脚本）：`--fts-active --verify` 只读检查；`--fts-active --rebuild-fts --apply` 单事务 `DELETE FROM retrieval_chunks_fts` + 按谓词 `INSERT SELECT`（先备份）；若触发器丢失/被外部重建导致漂移，先重装触发器再重建；若 FTS 查询运行期异常，B 侧降级到 scoped LIKE/文本扫描并标记 `degraded`，不 500、不返回假命中。
- **启动/ensure**：B 的 `ensure_retrieval_fts` 发现 FTS 表/触发器缺失或版本不符时重建 active 投影（单事务/提交前完成）；不在每次启动全量 rebuild（避免大库启动慢）；完整性检查放运维命令与迁移 verify。

## 7. 需要 A 裁决的事项（阻塞实现）

| # | 事项 | D 建议 | 备选 |
|---|---|---|---|
| 1 | 方案 A 单表替换 vs 方案 B 增量新表 | **方案 A**（单表 active-only 内容表 FTS5，语义单一） | 方案 B（保留旧表、新增 active 表） |
| 2 | FTS 表/触发器共享 schema 归属与 DDL 落点 | A 更新契约 §18；B 更新 `chunk_store.ensure_retrieval_fts`；A 决定是否同步 `migrate_decouple_v1.py`；D 迁移脚本按同构 DDL 转换 | 若 A 要求单一 DDL 常量放共享模块，请指定位置 |
| 3 | 迁移打包 | 在 `migrate_weknora_v2.py` 加 `--fts-active` 模式（默认行为不变） | 新增 `scripts/migrate_weknora_fts_active.py` |
| 4 | 旧 FTS 快照保存 | 批准迁移私有表 `_migration_fts_snapshot(name, sql, captured_at)`（事务内写、回滚删） | 不建表，规范旧 DDL 重建 + 归一化校验 |
| 5 | 历史代显式查询 | 由 B 在 `_fts_search` 对非 active 代走 `_text_like_recall` 回退并在 stages 标注 | 保留旧 FTS 表专供历史代（仅方案 B） |
| 6 | v2 rollback 与 active FTS 顺序 | 强顺序：active FTS rollback 必须先于 v2 rollback；v2 rollback 检测到 active 标记时拒绝 | 自动级联回滚（不推荐） |
| 7 | API 是否加只读字段（可选） | 暂不改响应形状；如前端需要历史代提示，建议 `GET /api/chunks` 响应追加 `active_generation`（A 裁决字段名/契约），字段未定稿前 D 不改前端 | 不改 API，前端仅展示已有 `generation` 并用文案提示 |

## 8. 兼容性与影响面

- 不改 `retrieval_chunks` 表结构/列，不改 `models.py`/`contracts.py`（除可选 `_migration_fts_snapshot` 由迁移脚本私有建表，不进 ORM；如 A 认为算共享 schema 请明确）；不改 API 路由与前端。
- 现有测试：单代/active 行直接查 `retrieval_chunks_fts` 的用例应继续通过（active 投影包含它们）；显式历史代检索测试需 B 的回退实现；v2 迁移 20 用例在默认模式不变。
- 回退：未执行 active FTS 迁移前零影响；执行后按 6.3 回滚恢复旧 FTS 结构/全量行；代码回退只需移除新触发器/迁移模式并重建旧 FTS（迁移脚本 rollback 覆盖）。

## 9. 下一步（待 A 裁决后）

1. A 裁决第 7 节 1–7 项并更新契约 §18 / 共享 DDL 口径。
2. D 在授权文件实现迁移脚本 `--fts-active` 模式 + 测试矩阵中 D 侧用例；B 实现检索切换/历史代回退/ensure 改造；A 集成与全量回归。
3. 按 `docs/weknora/acceptance/` 四道门禁材料逐门准备/演练，不跳过门禁。
