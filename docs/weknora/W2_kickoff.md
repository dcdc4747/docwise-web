# W2 开工令（WeKnora 升级 · Chunker v2 / generation / embedding 缓存 / 父子上下文）

- 签发：A 总集成负责人（2026-12-25，W1 集成完成后）
- 生效：负责人转发给 B/C/D 各自对话后生效；未收到转发不得开工，不跨对话传话。
- 契约：`docs/contracts/weknora-agent-v2.md`（含 **§15 W1 裁决增补，冻结修订，与正文冲突以 §15 为准**）
- 归属：`docs/weknora/ownership_v2.md`
- **基线**：`refactor/weknora-agent-integration` 最新 HEAD（包含 W1 集成合并 `036b176`、A 契约补丁、裁决文档、本开工令；A 转发时给出完整 SHA 与已推送的 origin/gitee 分支）。**不得用 `81fffcd` / `df37b99` / `dce30da` 当 W2 基线。**
- 全局同时运行子 Agent 上限 **≤4**（含后台未结束）：**B ≤2、C ≤1、D ≤1、A 0**；各组在自己的回复里报告本组当前运行数。

## 0. 各组目标与分支

| 组 | 任务 | 分支/worktree | 子 Agent | 交付 |
|---|---|---|---|---|
| B | B-W2-1 Chunker v2 + generation 隔离/carry + indexer/chunk_store/chunk_edit | `refactor/weknora-retrieval` @ `../.weknora_worktrees/retrieval`（新建） | ≤2（与 B-W2-2 合计） | 代码+测试+交付单+评测 |
| B | B-W2-2 Embedding 持久缓存 + 检索后端接入（代隔离/父子上下文/P6 管理方法/统计） | 同上同一 worktree/分支 | 合计 ≤2 | 代码+测试+交付单 |
| C | C-W2-1 parse_artifact.v2 样例 fixture + DOCX source_channel 修正 + 联动测试 | 既有 `refactor/weknora-parser` @ `../.weknora_worktrees/parser`（快进到 W2 基线） | ≤1 | 代码/fixture+测试+交付单 |
| D | D-W2-1 迁移脚本 `migrate_weknora_v2.py`（dry-run/apply/rollback/备份/幂等/对账）+ 测试 | `refactor/weknora-platform` @ `../.weknora_worktrees/platform`（新建） | ≤1 | 脚本+测试+交付单 |
| A | 契约/模型维护、集成 B/C/D、全量回归、独立复核评测、W2 验收 | `refactor/weknora-agent-integration` @ `.weknora_worktrees/integration` | 0 | 集成报告 |

**建分支命令（在 `docwise-web` 主仓/worktree 执行；先 `git fetch origin`）**
- B: `git worktree add ../.weknora_worktrees/retrieval -b refactor/weknora-retrieval origin/refactor/weknora-agent-integration`
- D: `git worktree add ../.weknora_worktrees/platform -b refactor/weknora-platform origin/refactor/weknora-agent-integration`
- C（已有 worktree）：在 `.weknora_worktrees/parser` 执行 `git fetch origin && git merge --ff-only origin/refactor/weknora-agent-integration`（应为快进；若不能快进立即停手报告 A，不 force-push）。C 继续在 `refactor/weknora-parser` 上分任务提交并普通推送 origin+gitee。
- 所有分支：一任务分提交、保留完整历史、不强推、不合并 `main`、不自行并入集成分支（由 A 集成）。

## 1. B-W2-1：Chunker v2 + generation 隔离 / carry / indexer / chunk_store / chunk_edit

**独占文件**：新增 `backend/app/decouple/chunker.py`、`backend/app/decouple/generation.py`；修改 `backend/app/decouple/indexer.py`、`chunk_store.py`、`chunk_edit.py`；新增/修改测试 `backend/tests/test_weknora_b_chunker.py`、`test_weknora_b_generation.py`、`test_weknora_b_carry.py`（可拆）；交付单 `docs/weknora/B_W2_1_delivery.md`。
**禁止**：`models.py/contracts.py/config.py/main.py/retrieval_service.py/api.json`（A），C 的 parsers，D 的文件，前端，`engine/**`，翻译线 OCR。

**必须实现（按契约 §3/§4/§15.3/§15.5）**
1. **Chunker v2**（`chunker_version="weknora-chunker-2.0.0"`，v2 显式开关 `docwise_weknora_v2_enabled`；默认 false 时 v1 行为完全不变）：
   - 读取 `ParseArtifact` v2：`structure.nodes`、`markdown_doc`（`protected_regions`）、`markdown`、`pages`；`Table` v2 字段（GFM/HTML、`cell_spans`、`header_row_count`、`caption_text`）。
   - 保护区（code/formula/link/table）永不切断；保护区内原样进入 `chunk.markdown`；超长单保护区整块成 chunk（可超上限，`protected_kinds` 标注，不截断内容）。
   - 标题面包屑 `heading_path` 进入 embedding 输入（`breadcrumb_separator=" > "` 可配）；章节块作为父块（section 父文本=标题单行）。
   - 父子：长段落按句末切窗为 `chunk_level="child"`、`parent_chunk_key`=完整段落父块；表整表父块（`table`，`table_protected=true`，`editable=false`）+ 行组子块（`table_row`，`table_row_start/end`，`table_row_group_max_rows=8`/`table_row_group_max_chars=600`，带 `header_context` 表头前缀；表头 0 行不编造）；标题/短段/图注/公式按父章节挂接；短段合并（`min_paragraph_merge`）规则按 §15.3 首块锚。
   - `logical_key` 严格按 §15.3 公式；`generation`、`chunker_version`、`node_ids`、`protected_kinds`、`content_hash=sha256(text)`、`index_state="fresh"` 落齐。
   - v1 兼容：`Indexer`/`build_chunks` 旧入口与旧输出不改；v2 走新模块；`chunk_store` 保留 v1 写入语义，v2 分支按 generation 落库。
2. **Generation 生命周期**（`generation.py`）：
   - `build_generation`: 单事务登记 `chunk_generations(building)` → 写 chunks/revisions → 原子激活（旧 `active`→`superseded`+`superseded_at`，新 `active`，更新 `documents.active_generation`）；任一步失败整体回滚，旧代不变。
   - 唯一 active 由部分唯一索引兜底；同文档并发构建须串行化/唯一约束冲突可重试或拒绝（如实抛错，不产生双 active）。
   - `rollback_generation(document_id, target_generation)`: 事务翻转状态与 `documents.active_generation`，不删任何行、不改旧代 `retrieval_chunks.status`。
   - `list_generations` 返回契约对象；`stats` 固定 10 键（§15.5.1）。
3. **编辑/锁定块搬运（carry）**（§15.5.3–5）：
   - v2→v2 与 **g1→v2 只读来源**：命中按 `logical_key`（g1 用 fallback：非表格 `lk:{doc}:{chunk_type}:{evidence_key}` 按 §15.5.4 计算；表父块按 `table_key`）；**复制全部修订历史**到新 chunk_key（改 key/generation、保留修订号/动作/快照/时间），再追加 `action="carry"` 修订，编号连续；锁定/未锁定、编辑/仅锁定计数与 `upstream_changed` 判定按 §15.5.5。
   - 未匹配的来源编辑块 → 写新代搬运孤块（`source_orphaned=true`、`carried_from_generation`、`index_state="stale"`）；g1 行 `table_row` 不搬运。
   - 旧代行永不覆盖、不自动改 status；不物理删除。
4. **`chunk_edit` v2 扩展**：
   - 新可选参数 `expected_revision=None`（仅显式传时校验，不匹配抛 `ChunkRevisionConflictError`）、`reindex=True`、`generation=None`。
   - v2 定位按 `active_generation`/显式 `generation` + 所有权，**不要求 `is_current`**；v1(g1) 保留 `is_current=true` 逻辑不回归。
   - 表格父块/受保护块 edit/rollback/archive → `ChunkNotEditableError`；lock 允许。
   - 编辑/回滚写修订 `generation`、刷新 `content_hash`；reindex=true 时同步 FTS + embedding 新键（若可算/表存在）成功 `index_state="fresh"`，否则 `index_state="stale"`（不抛 500）；`reindex=false` 不动 embedding，`index_state="stale"`。
   - `ChunkAdminService` 的 list/get/revisions/lock/archive/restore 逻辑可在 `chunk_store`/`chunk_edit` 实现，供 B-W2-2 的 `retrieval_backend.py` 暴露（facade 已由 A 冻结，勿改 `retrieval_service.py`）。
**测试底线（新增 ≥25–35 用例）**：保护区不切断与原文保真；面包屑进 embedding 输入；父子/表行组/表头前缀/表长切分；logical_key 全类型公式；generation 构建/原子激活/失败回滚/唯一 active/rollback 指针；v2→v2 carry、g1→v2 carry、修订历史复制与回滚可用、上游变化 stale、孤块；chunk_edit 冲突/表格 409/归档/锁；默认开关关闭时 v1 全回归。

## 2. B-W2-2：Embedding 持久化缓存 + 检索后端（代隔离 / 父子上下文 / 管理方法）

**独占文件**：新增 `backend/app/decouple/embedding_cache.py`；修改 `backend/app/decouple/retrieval_backend.py`、`backend/app/services/embeddings.py`（只在缓存适配必要处，保持 `embed_texts`/`rerank` 公共签名与降级矩阵）、`backend/app/decouple/evidence_builder.py`（仅补 `docx` 通道映射，见 §15.1）；测试 `backend/tests/test_weknora_b_cache.py`、`test_weknora_b_retrieval_v2.py`；交付单 `docs/weknora/B_W2_2_delivery.md`。
**必须实现（契约 §5 / §6 / §7 / §15.4 / §15.6）**
1. **Embedding 缓存（`embedding_cache.py`）**：
   - 规范化（NFC、CRLF/CR→LF、strip）、`text_sha256`、`model_version=f"{model}@{embedding_input_version}"`、`cache_key` 用 `contracts.embedding_cache_key()`；读校验 `len(vector)==dim*4`；float32 小端 BLOB 读写。
   - 写入用 `INSERT OR IGNORE`/冲突安全；不缓存失败/空文本；`last_used_at`/`hit_count` best-effort；表缺失（未迁移）或读写异常 → 自动退化进程内路径且 `persisted=false`，不抛错。
   - 查询：**query 只嵌入 1 次**；候选先按缓存批量取，miss 去重后一次批量 `embed_texts` 并写回；命中不发 HTTP。
   - 统计六键严格写入 `RetrievalResult.embedding_cache`（§15.4.1），`query_embed_calls` dense 路径恒 1、fts 为 0；多文档求和。
   - 不额外受 `docwise_weknora_v2_enabled` 门控（表存在即用）。
2. **检索代隔离**：
   - 文档有 `active_generation` 时只检索该代 `status='active'` 块；无 active_generation 时回退 v1 行（`generation='g1'` 或旧迁移数据），legacy 后端不变。
   - `RetrievalQuery.generation` 显式指定时按该代；`allow_legacy_fallback` 生效；多文档混合时 generation 混则结果字段 None。
3. **父子上下文**：`include_parent=true` 时 `get_chunks` 与 retrieve 命中附加 `parent_text/parent_heading_path/parent_page/parent_truncated`（截断按句末，≤`max_parent_chars`，表父块保留表号）；`context_expanded` 与 flags 按 §15.4。
4. **管理方法实现**（实现 `ChunkAdminService` 全部方法；`DualRetrievalService` 转发到 chunks 实例；legacy 不实现）：
   - `list_chunks`：过滤/排序 `ordinal ASC, chunk_id ASC`、cursor=base64url(`ordinal:chunk_id`)、limit 1–200 默认 50、默认代按 §15.8.3；返回 `ChunkListPage`。
   - `get_chunk`、`list_chunk_revisions`、`set_chunk_locked`、`archive_chunk`、`restore_chunk`、`build_generation`（reuse B-W2-1 generation.build_generation，需检查 `docwise_weknora_v2_enabled`，未开抛 `FeatureDisabledError`）、`rollback_generation`、`list_generations`。
   - 异常按 §15.6：所有权/不存在 `ChunkNotFoundError`；表缺失/未迁移 `ChunkMigrationRequiredError`；显式 generation 不存在 `ChunkGenerationNotFoundError`；参数非法 `ChunkInvalidRequestError`。
   - `edit_chunk/rollback_chunk` 接受并透传 `expected_revision/reindex/generation`（接 B-W2-1）。
5. **评测（硬门槛）**：向 A 索取 v2 迁移后的评测副本（或按 D 脚本自行复制 `eval_db_1399`/`eval_db_tables` 到仓库外目录再迁移，**绝不碰主库**）；复用 `.decouple_w4a1_eval/run_w4a1_eval.py` 同口径跑：`chunks_auto` R@5 ≥ **0.9472**、26 表格题 **26/26**、串表 **0**；同时报告 `embedding_cache` 统计（预期二次检索 query_embed_calls=1、HTTP 候选嵌入 0、命中=candidate_total）；记录免费模型调用量（embedding/rerank HTTP 次数、tokens），DeepSeek **0**。表格行组导致回归须按 §15.5.7 处理并报告数据。

**B 交付要求**：两份交付单（或合并一份分节）：commit SHA、文件、公开签名、真实测试输出、限制、回退方式、评测 JSON 摘要；推 `refactor/weknora-retrieval` 到 origin+gitee；**不合并 main/集成分支**。

## 3. C-W2-1：最小样例 fixture + DOCX 通道修正

**独占文件**：新增 `docs/weknora/fixtures/parse_artifact_v2_sample.json`；修改 `backend/app/decouple/parsers/docx_parser.py`（仅 `source_channel`/fixture 相关必要小修）；新增 `backend/tests/test_weknora_c_w2_fixture.py`；交付单 `docs/weknora/C_W2_1_delivery.md`。
**必须做**
1. **fixture**：按契约 §15.1.3 生成最小 `parse_artifact.v2` 样例 JSON（1 页；标题 2、正文段含行内公式、代码块、GFM 简单表、HTML 合并单元格表、链接；含 `markdown_doc`、`nodes`、`protected_regions`、`structure.tables` 的 Table v2 字段）；偏移一律 Python `str` 码点；测试断言 `markdown[start:end] == text`（节点与保护区）与表格 GFM/HTML 规则（span 表 `gfm_markdown=None`）。fixture 以真实 `build_markdown_v2`/`build_table_v2` 产出为准（可写生成函数固化）。
2. **DOCX source_channel**：`docx_parser.py` 的表格草稿（`parse_docx_table` 返回）与页面块/结构节点相关位置写 `source_channel="docx"`（与 C 现有结构兼容，不破坏已有 54 测试）；`extract_tables` 读草稿 `source_channel` 后保留 `"docx"`（`SOURCE_CHANNELS` 已含）。
3. 回归：`tests/test_decouple_parser*.py` 全过；ruff 干净；默认路径 v1 不变。C 报告里注明 K2 顶层字段测试断言已由 A 在 W1 集成修正（冲突时以集成分支为准）。
**C 不需要做**：chunker/检索/路由/迁移/新解析特性（不在 W2 范围）。

## 4. D-W2-1：v2 迁移脚本（只做脚本与测试，W2 不加路由）

**独占文件**：新增 `backend/scripts/migrate_weknora_v2.py`、`backend/tests/test_weknora_d_migration.py`、交付单 `docs/weknora/D_W2_1_delivery.md`；不得改 `models.py/contracts.py/main.py/config.py/api.json`。
**必须实现**
1. 命令：默认 dry-run（只读、打印计划 JSON）；`--apply`；`--rollback`（预览）/`--rollback --apply`；`--database-url sqlite:///...`；`--backup-dir`。写前自动 `VACUUM INTO` 备份；标记 `weknora_v2_20261225`；幂等（重复 apply noop、不产生新备份）；完整回滚删 3 表 + 21 列 + 4 索引（保留旧表数据零改动，SQLite 版本不支持 DROP COLUMN 时用重建表方式，必须保留旧列数据/索引/触发器/FTS 不丢）。
2. 建表 3：`chunk_generations`、`embedding_cache`、`vision_ingest_jobs`，列/约束/索引与 `models.py` 完全一致（含部分唯一索引 `uq_chunk_generations_doc_active`、`uq_chunk_generations_doc_generation`、`ix_chunk_generations_doc_status`）。
3. 加列 **21**（契约 §11 + §15.8.5）：`documents.active_generation`；`parse_artifacts.markdown_doc/parser_supports`；`tables.has_spans/render_format/gfm_markdown/html_markdown/cell_spans/header_row_count/caption_text`；`retrieval_chunks.generation/chunker_version/logical_key/node_ids/protected_kinds/table_row_start/table_row_end/carried_from_generation/upstream_changed/source_orphaned`；`retrieval_chunk_revisions.generation`。NOT NULL 列全部显式 SQL `DEFAULT`（值见 §15.8.5），与 ORM 默认一致。
4. 索引 4：`uq_chunk_generations_doc_active`（部分唯一）、`ix_retrieval_chunks_doc_generation`、`ix_retrieval_chunks_logical_key`、`ix_retrieval_chunks_chunk_key`。
5. 对账（`--verify` 或 apply 后输出）：旧表数据哈希前后一致、新表/列/索引存在、计数、`PRAGMA integrity_check`、重复列/索引不重复、幂等；**不回填 g1 logical_key**；不碰 FTS 旧表数据（v2 不涉及旧 FTS 结构变更）。
6. 测试：纯临时 SQLite 副本，覆盖 dry-run 不写库、apply、二次 apply noop、对账、rollback 预览/执行、回滚后旧表数据零变化、重迁计数一致；严禁指向主库（断言测试内路径；不访问 `backend/data/docwise.db`）。
**D 交付单**：commit SHA、命令示例、dry-run/apply/rollback 真实输出摘要、限制与回退说明；推 `refactor/weknora-platform` 到 origin+gitee；不加路由，契约闸保持 90=90=90。

## 5. 全局红线（重申）

- 不合并 `main`；主库 `docwise.db` 全程只读不写（sha256 `26faf405…` 必须保持）；默认开关保持 `docwise_decouple_enabled=false`、`legacy`、`docwise_weknora_v2_enabled=false`、`docwise_weknora_vision_worker_enabled=false`。
- 两处受保护改动（`backend/tests/test_agent_core.py`、`frontend/src/style.css`）不触碰/不暂存/不提交。
- 翻译线 OCR（BabelDOC/PDFMathTranslate）不砍/不改/不替换；`engine/**` 不碰。
- Key 只在本地 `backend/.env`，不进仓库/日志/测试/报告；本波 **DeepSeek 0 次**；免费模型（bge-m3/bge-reranker-v2-m3/glm-4v-flash）调用需记录量，可缓存命中（评测用磁盘缓存预热的说明清楚）。
- 共享文件（`models.py/contracts.py/config.py/main.py/retrieval_service.py/api.json/conftest.py/docs/weknora/** 除各自交付单与 C fixture`）只有 A 能改；缺字段/需契约变更提 proposal 给 A，不擅自改。
- 任务分提交、独立测试、独立回退；不全量格式化；推 origin+gitee 同名分支（不强推）；不跨对话直接联系。

## 6. W2 波末验收门槛（A 汇总，全满足才能回复 INTEGRATED）

1. B/C/D 交付均已合入 `refactor/weknora-agent-integration`（由 A 合并，各自分支已推 origin+gitee）。
2. 后端全量 `pytest` 全过（含新增测试，数量≥W1 基线 1348 + 新增且无删减旧断言）；`ruff check .`（整个 backend）干净。
3. 前端 `vitest` 66 files/815 passed + `vite build` 成功（本波前端未改，回归确认）；契约闸 **90=90=90**；泄漏扫描 **0 命中**；两处受保护改动哈希一致；主库 sha256 未变；默认开关仍关闭。
4. 契约专项：Chunker v2 保护区/父子/表行组/面包屑；generation 原子激活/失败不破坏旧代/唯一 active/rollback 指针不删数据；carry 修订历史完整复制（含 g1→v2）且回滚/编辑可用；embedding cache `query_embed_calls==1`、命中不发 HTTP、模型版本隔离、表缺失降级 `persisted=false`；`RetrievalResult.embedding_cache` 六键与 flags 精确；管理方法签名与 facade 一致；迁移脚本 dry/apply/rollback/重迁/幂等/对账全过。
5. **检索与表格指标**（同语料、同脚本 `.decouple_w4a1_eval/run_w4a1_eval.py` 口径，在仓库外 v2 迁移副本）：`chunks_auto` R@5 **≥ 0.9472**；26 表格题 **26/26**、串表 **0**；报告 R@5 与严格通过率分开（本波不做严格问答评测，W4 另做；如需 DeepSeek 批量调用先报量等批准）。
6. 免费模型调用量记录（embedding HTTP/缓存命中、rerank HTTP/tokens），无泄漏 Key；DeepSeek 0 次。
7. 交付单齐全（`docs/weknora/B_W2_1_delivery.md`、`B_W2_2_delivery.md`、`C_W2_1_delivery.md`、`D_W2_1_delivery.md`），每个含 commit SHA/文件/签名/真实测试输出/限制/回退。

## 7. 回报格式（各组→负责人→A）

- 组别/任务、分支与 worktree、基线 SHA、提交 SHA 列表、子 Agent 实际使用数（峰值）、改动文件清单、真实测试命令与输出摘要（pytest/ruff/专门测试）、模型调用量、限制/未完成、回退方法。
- 只在全部要求达成时声明 `DONE`；有阻塞如实写 `BLOCKED` 与缺口，不把未完成说成完成。
- A 波末结论格式：`INTEGRATED` / `INTEGRATED_WITH_BLOCKERS` / `REJECTED` / `WAITING_OWNER_DECISION`；仅 `INTEGRATED` 才推进 W3。
