# D-W4.5 交付单：迁移审查 / active-only FTS 迁移回滚方案 / 测试矩阵 / API·前端适配 / 四道门禁材料

- 组别 / 任务：D（平台配套）· **W4.5 立即任务**（对应议题 CI-1 的 D 侧）
- 分支 / worktree：`refactor/weknora-platform` @ `D:/新建文件夹/docwise-web项目/.weknora_worktrees/platform`
- 基线：`refactor/weknora-agent-integration` @ `381a89ac3a525df04069daea873b1794ccaa08fa`（已 `git fetch origin && git merge --ff-only` 快进，工作区原干净）
- 契约 / 依据：`docs/contracts/weknora-agent-v2.md` §15.6–§15.8；`docs/weknora/W4_acceptance.md` §3（阻塞 #2）；`docs/weknora/W4_B1_recheck.md`；`docs/weknora/W4_A1_migration_drill.md`；用户 W4.5 开工令
- 子 Agent：**1 个只读 Explore 子 Agent**（审计迁移/备份/回滚与 active-only FTS 影响，未改任何代码；峰值 1 ≤2）
- 状态：**DONE（方案/审查/门禁材料阶段；代码实现待 A 对 `D_W4_5_proposal.md` 裁决）**
- 本波**未改任何代码/共享 schema/前端/主库/开关**；未调用任何模型（DeepSeek 0、glm-4v-flash 0、bge-m3 0）

## 0. 交付物清单

| 交付物 | 文件 |
|---|---|
| Proposal（待 A 裁决） | `docs/weknora/D_W4_5_proposal.md` |
| 迁移风险清单 / active-only FTS 迁移·回滚方案 / 测试矩阵 / API·前端适配清单 / 审计摘要 | 本文件 §1–§6 |
| 门禁 1：副本演练材料 | `docs/weknora/acceptance/W4_5_gate1_copy_drill.md` |
| 门禁 2：主库迁移申请材料 | `docs/weknora/acceptance/W4_5_gate2_main_db_migration_application.md` |
| 门禁 3：shadow 观察材料 | `docs/weknora/acceptance/W4_5_gate3_shadow_observation.md` |
| 门禁 4：切流申请材料 | `docs/weknora/acceptance/W4_5_gate4_cutover_application.md` |

## 1. 迁移风险清单（主对话审查 + 只读子 Agent 审计汇总）

### 1.1 高风险（迁移/回滚前必须处理或明确门禁）

| ID | 风险 | 证据 | 影响 | 建议处置 |
|---|---|---|---|---|
| H1 | **worktree 下主库保护失效**：`MAIN_DB_PATH = BACKEND_DIR/data/docwise.db`，而 platform worktree 的 `backend/data/` 没有 `docwise.db`，真实主库在主检出 `D:/新建文件夹/docwise-web项目/docwise-web/backend/data/docwise.db`；从 worktree 用 `--database-url` 指向真实主库时 `--apply` 不会被拦截 | `migrate_weknora_v2.py:56,191-195,1159-1174`；实测 worktree 下该路径不存在、主检出存在 | 可能未经 `--allow-main`/负责人批准写主库 | 主库判定改为“主检出真实主库路径 + worktree 路径 + 可配置环境变量/ git common dir 推导”，并加测试（从 worktree 指向真实主库必须返回 blocked） |
| H2 | **回滚静默丢数据**：v2 回滚直接删 3 表 + 21 列，不检查新表行数 / 非 g1 代 / v2 列非空；重迁时 `ADD COLUMN DEFAULT 'g1'` 会把遗留 `chk2:` 行标成 g1 | `migrate_weknora_v2.py:946-1109,108-128`；测试 `test_weknora_d_migration.py:982` 只在空新表上回滚 | v2 启用后误回滚丢失 chunk_generations/embedding_cache/vision_ingest_jobs 与 v2 字段，重迁数据失真（仅备份可救） | 回滚 dry-run/预览输出“将被丢弃”行数/表清单；检测到非空 v2 数据时默认拒绝，需显式 `--allow-data-loss`（或 `--force`）才执行；备份始终保留 |
| H3 | **active-only FTS 投影漂移**：现 FTS 触发器全代全状态同步；若新触发器未覆盖 `documents.active_generation/status/archived_at/deleted_at`、`parse_artifacts.is_current`、`retrieval_chunks` 的 text/status/generation/parse_artifact_id 等变化，或生成激活/回滚事务未同事务更新投影，会出现“检索可见集 ≠ FTS 行集” | `chunk_store.py:364-418`；`generation.py:845,967`；`retrieval_backend.py:354-425,684-733` | bm25 再次受历史/状态污染或漏召回；切换代后检索结果错乱 | 按 `D_W4_5_proposal.md` §3–§4：投影谓词与 `_scope_sql` 单一来源；触发器覆盖 6 类事件；`documents` 触发器在激活/回滚同事务重建该文档投影；迁移/verify 做行集对账与触发器完整性检查 |
| H4 | **迁移/回滚顺序风险**：active FTS 步骤替换 `retrieval_chunks_fts` 后，若直接跑 v2 rollback，`fts_snapshot` 对账会因 FTS 结构变化误报/或留下半套 FTS/触发器；链式顺序错误会破坏旧链路 | `migrate_weknora_v2.py:325-331,917-922,1005-1011` | 回滚失败或留下不一致状态 | 规定顺序 v1→v2→fts-active，回滚严格反向；v2 rollback 检测到 active 标记存在时拒绝并提示先回滚 active FTS（proposal 第 6.1 节，待 A 裁决） |

### 1.2 中风险

| ID | 风险 | 证据 | 影响 | 建议处置 |
|---|---|---|---|---|
| M1 | dry-run 的只读连接在 WAL 打不开时回退普通可写连接，未设 `query_only` | `migrate_weknora_v2.py:198-206` | dry-run 理论上可写/可建 `-wal`/`-shm`，违背“只读”承诺 | 回退连接设 `PRAGMA query_only=ON`；WAL 只读失败时优先 `immutable` 仅用于离线副本；主库 dry-run 仍保持只读 |
| M2 | apply/noop 与 CLI 退出码不严：`apply_changes` 在 `verify.ok=false` 时仍返回成功结构，`main` 对 apply 恒返回 0；noop 分支只返回 verify 不修复也不非零退出 | `migrate_weknora_v2.py:871-874,1175-1188,1220-1222` | 自动化门禁可能把 verify 失败的 apply 当成功 | apply 后 `verify.ok` 为 false 时返回非零退出码；noop 分支同样检查 verify；输出 `ok` 字段 |
| M3 | 备份健壮性不足：VACUUM 连接无 `busy_timeout`/重试；只校验 backup `integrity_check`，未比对关键表计数/sha256；无保留策略；baseline 读取/备份与写事务之间存在 TOCTOU（写前未持锁） | `migrate_weknora_v2.py:424-448,847-879` | 活跃写库时备份失败/备份不可用/磁盘累积；并发写导致 baseline 校验回滚（已有事务内 hash 对账兜底） | 主库迁移/演练强制停写（维护窗口）；VACUUM 连接加 busy_timeout + 失败清理残留；备份记录计数/sha256/路径；备份目录保留策略写入门禁 |
| M4 | `fts_snapshot` 强绑定旧 FTS 结构；active FTS 改动后旧 v2 测试/对账需同步 | `migrate_weknora_v2.py:325-331`；`test_weknora_d_migration.py:259-281` | 若直接改旧 FTS 会打破 v2 既有 20 用例与 `fts_untouched` 断言 | active FTS 作为独立模式/标记（默认 v2 行为不变），迁移前后快照按模式区分；旧 FTS 原始 DDL 存入迁移私有快照表（待 A 批准）或规范化校验 |
| M5 | 历史代显式查询退化：active FTS 只含 active 投影，`RetrievalQuery.generation="g1"` 在 active=g2 时 FTS MATCH 会空 | `retrieval_backend.py:367-385,684-733`；`test_weknora_b_retrieval_v2.py:90-115` | 显式历史代检索无结果/回归 | B 在 `_fts_search` 检测非 active 投影代时走既有 `_text_like_recall` 回退并标 stage（proposal §5，B 实现） |
| M6 | 旧 `migrate_decouple_v1.py` 按当前 ORM 建表已含 v2 列，且会先建旧 external-content FTS；主库链是 v1→v2→active FTS 三步 | `W4_A1_migration_drill.md`；`migrate_decouple_v1.py:223-270` | 若 active FTS 步骤假设旧 FTS 一定存在或 v2 列一定缺失会失败 | active 步骤同时支持“旧 FTS 存在/不存在”“v2 列已存在/刚补”两种状态；测试覆盖完整三步链 |
| M7 | 内容表 FTS5 会重复存 text/markdown，库体积增加；`retrieval_chunks_fts` 旧测试直接断言行内容 | 现有测试 `test_weknora_d_migration.py`、`test_decouple_chunk_edit*.py`、`test_weknora_d_w3_chunks.py` 等 | 磁盘略增；部分旧测试需按 active-only 语义复核 | 估算 15 文档约 1200 块、数 MB 级；迁移 verify 输出行数/体积；旧测试中直接查 FTS 的 active 行仍命中，显式历史代检索需 B 回退 |
| M8 | 触发器开销/无关更新：`lock`/`index_state`/`revision` 等更新若不排除会反复 delete+insert | 现有 `retrieval_chunks_fts_au` 对所有 UPDATE 触发 | 写放大/锁竞争 | 新 update 触发器用 `AFTER UPDATE OF chunk_key,text,markdown,status,generation,document_id,parse_artifact_id` |

### 1.3 低风险

| ID | 风险 | 建议 |
|---|---|---|
| L1 | apply/rollback 备份同前缀 `docwise-weknora-v2-*`，靠时间/后缀区分 | active FTS 备份用独立前缀 `docwise-weknora-fts-active-*` 并记录 mode |
| L2 | dry-run 输出未列 `existing_tables`（只列 missing） | 补 `existing_tables` 便于演练核对 |
| L3 | VACUUM INTO 异常/校验失败时可能残留目标文件 | `try/except` 清理 target 再抛出 |
| L4 | `verify` 不校验 FTS 内容/行数 | active FTS 模式新增完整性/行集对账；基础 v2 verify 可加 warning 提示（不改旧测试断言） |

## 2. active-only FTS 迁移/回滚方案（摘要；完整设计见 `D_W4_5_proposal.md`）

### 2.1 目标投影与 DDL

- 推荐方案 A：把 `retrieval_chunks_fts` 改为**独立内容表 FTS5**（`chunk_key UNINDEXED, text, markdown, tokenize='trigram'`），rowid = `retrieval_chunks.chunk_id`；只写入 active 投影行。
- 投影谓词与 `retrieval_backend._scope_sql` 默认作用域逐条对齐（`status='active'`、文档 active/未归档未删、v1 要求 `parse_artifacts.is_current=1`、`generation=COALESCE(active_generation,'g1')` 或 active 代无 active 行时的 g1 回退）。
- 触发器：`retrieval_chunks` 的 INSERT/DELETE/UPDATE(列清单) 三触发器 + `documents` 的 UPDATE(active_generation/status/archived_at/deleted_at)/DELETE 两触发器 + `parse_artifacts` 的 UPDATE(is_current) 触发器；全部与业务写同事务。
- 备选方案 B：保留旧 FTS，新增 `retrieval_chunks_fts_active` 增量表（回滚最轻，但双写/双存储/需两套检查）。

### 2.2 新增/重建/激活/回滚/历史查询/故障恢复

| 环节 | 设计 |
|---|---|
| 新增迁移 | `migrate_weknora_v2.py --fts-active`（默认 dry-run；`--apply` / `--verify` / `--rollback --apply` / `--rebuild-fts`）；标记 `weknora_fts_active_20261226`；写前 `VACUUM INTO` 备份；单事务 `BEGIN IMMEDIATE` 完成旧触发器/表替换 + 新触发器 + 全量 active 投影重建 + 标记 + 事务内对账；幂等（标记 + schema 自省双判据）；半途/漂移可修复重建 |
| 重建 | 单事务 `DELETE FROM retrieval_chunks_fts` + 按谓词 `INSERT INTO retrieval_chunks_fts(rowid,chunk_key,text,markdown) SELECT ...`；`--rebuild-fts --apply` 先备份；不在每次启动全量 rebuild |
| generation 激活 | `build_generation` 事务内更新 `documents.active_generation` → `documents_chunks_fts_au` 删除该文档旧投影并插入新代 active 投影；提交后 FTS 只含新代；失败整体回滚旧投影不变 |
| generation 回滚 | `rollback_generation` 翻状态/指针并更新 `documents.active_generation`（g1 回滚置 NULL）→ 同触发器原子切换投影；历史代块行仍保留在 `retrieval_chunks` 不删 |
| 编辑/归档/恢复 | `chunk_edit` 编辑/回滚修订、archive/restore、`persist_chunks` 软归档通过 `retrieval_chunks` UPDATE 触发器同步；编辑历史代块不进入 active 投影；`locked`/`index_state` 更新不触发 FTS |
| 历史代查询 | 默认检索只用 active FTS；显式 `generation` 非 active 投影时由 B 走 `_text_like_recall` 回退并标 `historical_fallback`；`GET /api/chunks?generation=` 直读表不受影响 |
| 完整性检查 | FTS `integrity-check` + DB `PRAGMA integrity_check`；行集对账（expected/actual/missing/orphan/content_mismatch）；触发器存在与 DDL 检查；active_generation 指向/零投影文档 warning |
| 故障恢复 | `--fts-active --verify` 只读；`--rebuild-fts --apply` 重建；触发器丢失先重装再重建；运行期 FTS 查询异常时 B 降级 scoped LIKE/文本扫描并标 degraded，不 500、不假命中 |
| 回滚 | 先备份当前库；单事务删新触发器/新表 → 按迁移前快照（建议 `_migration_fts_snapshot` 表）重建旧 external-content FTS + 旧 3 触发器 → `rebuild` 全量行 → 删 active 标记/快照 → 对账（旧 FTS 结构/行数/可搜/integrity）；失败整体回滚；回滚后可重迁 |

### 2.3 共享 schema 待裁决

见 `D_W4_5_proposal.md` §7：方案 A/B、FTS/触发器 DDL 落点、迁移打包、旧 FTS 快照表、历史代回退、v2 rollback 顺序、可选 API 字段；**未获 A 裁决前 D 不实现 schema/迁移代码**。

## 3. 测试矩阵

> 状态：`现`=现有基线覆盖；`新-D`=待 A 裁决后 D 在授权脚本/测试中新增；`新-B`=B 检索侧新增；`新-A`=A 集成/门禁验证。

| ID | 场景 | 预期 | 归属/状态 |
|---|---|---|---|
| M-01 | 迁移 dry-run（含 WAL 库）不写库、输出计划 | 无写事务、`query_only` 生效、计划含缺失/存在/计数/备份 null | D/新-D（补 query_only） |
| M-02 | 从 platform worktree 指向真实主库执行 `--apply` | 返回 blocked（主库保护生效），exit 2 | D/新-D（修 H1） |
| M-03 | 备份生成与校验 | `VACUUM INTO` 成功、backup `integrity_check=ok`、计数/哈希一致、失败清理残留 | D/现+新-D |
| M-04 | apply 原子性（中途 verify/DDL 失败） | 整体回滚，旧表 hash/FTS/计数不变，无 marker | D/现 |
| M-05 | 二次 apply 幂等 | noop、不新增备份、verify ok | D/现 |
| M-06 | 部分状态修复（缺表/缺列/缺索引/有 marker 缺 schema） | 补齐且不重复，verify ok | D/现 |
| M-07 | 回滚空 v2 数据 | 删 3 表/21 列/4 索引/marker，旧表 hash/FTS 快照不变，重迁一致 | D/现 |
| M-08 | 回滚存在 v2 数据（新表行/非 g1 块/非空 v2 列） | 默认拒绝并列出将丢弃行数；显式 `--allow-data-loss` 才执行且先备份 | D/新-D（修 H2） |
| M-09 | 回滚表重建回退（SQLite 不支持 DROP COLUMN 或列被依赖） | 保留旧列数据/索引/FTS 触发器，行数一致 | D/现 |
| M-10 | verify 漂移检测（缺列/错默认/错索引谓词/缺 marker） | `ok=false` 且 problems 明确；apply/verify 退出码非零 | D/现+新-D（修 M2） |
| M-11 | active FTS dry-run/apply/verify | 输出旧/新 FTS 快照、active 投影 expected 行数；apply 后新表/触发器/marker 就绪；verify 全过 | D/新-D |
| M-12 | active FTS 幂等/半途修复/漂移修复 | 二次 apply noop；标记缺失或触发器缺失可修复重建；verify 报漂移 | D/新-D |
| M-13 | active FTS rollback/重迁 | 旧 FTS 结构/全量行恢复、旧快照一致、可搜；重迁结果与首次一致 | D/新-D |
| M-14 | 迁移顺序保护 | active 标记存在时 v2 rollback 拒绝并提示先回滚 active；反向顺序正常 | D/新-D |
| F-01 | 插入 active 块 / 非 active 代块 / 归档块 | 仅 active 投影块进 FTS | D/新-D + B/新-B |
| F-02 | 编辑 active 块 / 编辑历史代块 | active 编辑后新文本命中旧文本不命中；历史代编辑不改 FTS | B/新-B + D 迁移触发测试 |
| F-03 | archive/restore、lock/unlock | archive 移出 FTS，restore 加回；lock 不改变 FTS 行 | B/新-B |
| F-04 | build_generation 激活 g2 / 失败回滚 | 激活后 FTS 只含 g2；失败后旧代投影不变 | B/新-B |
| F-05 | rollback_generation 到 g1 / g2 | 投影切回目标代；g1 回滚置 active_generation NULL 正确 | B/新-B |
| F-06 | g1 回退分支（active 代无 active 行） | 投影包含 g1 active 行，与 `_scope_sql` 一致 | D/新-D + B/新-B |
| F-07 | 文档归档/删除/恢复、parse_artifact.is_current 变化 | 投影随文档可见性与 v1 当前产物变化 | D/新-D |
| F-08 | 行集对账/完整性检查/重建 | missing=0/orphan=0/mismatch=0；人为删行/改文本可检出；rebuild 修复；FTS integrity-check 通过 | D/新-D |
| F-09 | 干净库 vs 叠加旧代库 | 同 active 内容 FTS 行集与 bm25 排名/分数完全一致；`chunks_fts`/`chunks_auto` 三次稳定 | A/门禁 3 + B |
| F-10 | 显式历史代查询（generation=g1，active=g2） | 走历史回退路径返回 g1 命中，不误用 active FTS，stages 标注 | B/新-B |
| F-11 | 既有直接查 `retrieval_chunks_fts` 的测试 | active 行仍命中；旧 v2 迁移 20 用例默认模式全过 | D/B/A 回归 |
| A-01 | 块管理 8 端点/前端块管理 | 响应形状不变；active-only 语义下编辑/回滚/归档正常 | D/回归 |
| A-02 | 视觉任务 4 端点/前端视觉任务 | 不受影响 | D/回归 |
| A-03 | 历史代编辑/回滚的前端提示 | 字段未定稿前不改前端；A 裁决 `active_generation`/`fts_projection` 后再评估 | D/待裁决 |
| G-01~04 | 四道门禁 | 见 `docs/weknora/acceptance/W4_5_gate*.md` 通过标准 | A/负责人 |

## 4. API / 前端适配清单

| 端点/组件 | active-only FTS 影响 | 是否需要改 API/前端 | 待裁决字段 |
|---|---|---|---|
| `GET /api/chunks` | 默认代仍 `active_generation`（空则 g1）；列表直读表；响应形状不变 | 不改；前端 `ChunkAdminPanel` 现有列表/代展示可继续用 | 可选追加 `active_generation`（用于历史代提示）—待 A 裁决，**未定稿前不改前端** |
| `GET /api/chunks/{chunk_key}` / `/revisions` | 直读 `retrieval_chunks`，历史代/修订仍可查 | 不改 | 无 |
| `PATCH /api/chunks/{chunk_key}` / `rollback` | 语义不变；编辑历史代块仍写修订/向量状态，但**不进 active FTS**；`reindex` 返回仍按 `index_state`/embedding 三态 | 不改；若 A 批准历史代提示字段，前端补充“历史代不参与在线检索”文案（当前不改） | `generation` 已有；可选 `active_generation` |
| `POST .../lock`、`archive`、`restore` | lock 不影响 FTS；archive 移出 active FTS、restore 加回；响应形状不变 | 不改 | 无 |
| 视觉任务 4 端点 / `VisionJobsPanel` | 与 FTS 无关 | 不改 | 无 |
| `GET /api/decouple/status`（D 路由） | 可只读追加 `fts_projection`/`fts_active_marker` 供运维/前端展示投影状态 | 可选；需 A 批准后才加；**本次不改** | 可选字段待 A 裁决 |
| 前端 `weknoraApi.js` / `weknoraText.js` / 组件 | 无结构变化；仅未来可能新增历史代/投影状态展示 | 本次不改；既有 67 files/840 用例保持 | — |
| 检索问答/Agent 响应 | 默认检索结果只来自 active 投影；历史代显式查询走回退；`used/degraded/fallback_reason/stages` 旧字段语义不变 | B 负责；D 路由/前端不需要改契约字段 | 若 stages 新增 `historical_fallback` 标记需 B/A 对齐 |

## 5. 四道独立门禁材料（索引）

| 门禁 | 文件 | 状态 |
|---|---|---|
| 1. 副本演练 | `docs/weknora/acceptance/W4_5_gate1_copy_drill.md` | 模板/清单已备；**未执行 active FTS 演练**（待实现+A 裁决；W4 A-W4-1 的 v2 副本演练已 PASS 可作前序证据） |
| 2. 主库迁移申请 | `docs/weknora/acceptance/W4_5_gate2_main_db_migration_application.md` | 申请材料已备；**未申请/未执行**，主库 sha256 `26faf405…` 未变 |
| 3. shadow 观察 | `docs/weknora/acceptance/W4_5_gate3_shadow_observation.md` | 观察方案/记录模板已备；待 active FTS 集成后按协议执行 |
| 4. 切流申请 | `docs/weknora/acceptance/W4_5_gate4_cutover_application.md` | 申请材料已备；**未申请/未执行**，默认开关全 false / backend legacy 未切 |

- 四道门禁互相独立：副本演练通过不等于可迁主库；主库迁移批准不等于可切流；每道均需单独证据与批准，不自动跨门。
- 严格评测 A-W4-3（已批准 600–620 次 DeepSeek）只在最终候选版本执行；D 不调用任何模型。

## 6. 只读子 Agent 审计摘要（1 个 Explore，未改代码）

- 迁移脚本结构升级与契约 §15.8.5 一致：3 表 / 21 列 / 4 索引 / 标记 `weknora_v2_20261225`；dry-run 默认只读、`VACUUM INTO` 备份+integrity 校验、apply 单事务 `BEGIN IMMEDIATE` + 事务内旧列 hash/FTS 快照对账 + 最后写 marker、失败整体回滚、二次 apply noop、rollback 幂等与重迁一致，均实现扎实。
- 主要缺口：H1 worktree 主库守卫失效、H2 回滚不检查 v2 数据会静默丢数据、M1 `_connect_ro` 回退可写连接无 `query_only`、M2 apply/verify 退出码不严、M3 备份健壮性/TOCTOU；FTS 为全量 external-content 投影（触发器无代/状态过滤，bm25 语料含旧代），active-only 需连带触发器、`documents.active_generation`/代状态变更、历史代查询回退、迁移对账与旧 FTS 快照恢复。
- 结论与建议已并入本文件 §1 与 `D_W4_5_proposal.md`。

## 7. 限制与下一步

1. 本交付为**审查/方案/proposal/门禁材料**；按 W4.5 工作流与“共享 schema 先向 A 提 proposal”，未改任何代码、schema、前端、主库或开关。待 A 裁决 `D_W4_5_proposal.md` §7 后，D 在授权文件实现迁移脚本 `--fts-active` 模式与 D 侧测试。
2. `W4_5_protocol.md`/`W4_5_contract_issues.md`/`W4_5_integration_plan.md`/`W4_5_gates.md` 在基线 `381a89a` 工作树未找到文件（仅见 `W4_5_kickoff.md` 未跟踪稿）；本交付依据用户 W4.5 开工令与现有 W4 文档编写，若 A 发布配套文档口径有差异以 A 裁决为准。
3. 旧 FTS 快照表 `_migration_fts_snapshot`、方案 A/B、迁移打包方式等为待裁决项，未擅自建表/改共享 DDL。
4. 未执行任何真实迁移/视觉/DeepSeek 调用；未触碰主库 `docwise.db`（sha256 `26faf405e192f157f6f820c0d409100f511913e4230bcce3b476cf05c76d219e` 未变）。
