# 契约通知全文（A → 负责人转发 B/C/D）

> 使用说明：以下【正文】可直接原样转发给 B、C、D 三个对话（各自按自己角色取用；不要互相转发或依赖彼此对话内容，一切以负责人/A 传达为准）。

---

【正文开始】

**主题：WeKnora-style Agent/Q&A v1 升级 · v2 契约冻结通知（W0 产出，待 W1 开工令）**

各位，解耦重构（W0–W4）已完成收尾，现进入 WeKnora 升级。我先交代基线和新契约，**收到本通知不等于开工**；开工以负责人转发的 W1 开工令为准。

**0. 基线**
- 集成分支 `refactor/weknora-agent-integration` @ `81fffcd`（从 `refactor/decouple-integration` @ `81fffcd` 拉出），worktree：`D:/新建文件夹/docwise-web项目/.weknora_worktrees/integration`。
- 复核：后端 pytest **1278 passed**、解耦测试 **288**、契约闸 **90=90=90**、泄漏扫描 **0 命中**（706 文件）；主库未迁移、默认开关仍 `false + legacy`、未合并 main。
- 已有 Document / ParseArtifact / Evidence / Table / RetrievalChunk / RetrievalService / Indexer / ChunkEdit / vision_ingest 全部复用，**不重做解耦、不另写检索引擎**。

**1. 本轮必须做的（对应你们各自模块）**
- C（解析多模态）：结构化 Markdown + 可追溯结构节点（`parse_artifact.v2`）；Table v2（GFM/HTML 双表示 + rowspan/colspan，`table.v2`）；代码/公式/链接/表格作保护区；DOCX Parser（W1）。
- B（检索证据链）：Chunker v2（`weknora-chunker-2.0.0`）+ **generation 隔离**（新旧切块并存、原子激活、可回滚、编辑/锁定块不被自动重建覆盖）；长表按行拆、子块带表头；标题面包屑进 embedding；父子块（小块召回 + 大块供上下文）；**Embedding 持久化缓存**（按内容 hash + 模型版本，query 只嵌入一次）；继续 FTS5 + bge-m3 + RRF(k=60) + rerank；普通问答与 Agent 共用 `RetrievalService`。
- D（平台配套）：块查看/编辑/修订/回滚/锁定 API；视觉任务 API（VisionIngestJob）与前端；v2 迁移脚本 `migrate_weknora_v2.py`（dry-run/apply/rollback/备份/幂等）；验收工具；新增端点清单交 A 更新 `api.json` 并挂载。

**2. 冻结契约**
- 主文档：`docs/contracts/weknora-agent-v2.md`（`weknora-agent-v2`，2026-12-25 冻结）。
- 文件所有权：`docs/weknora/ownership_v2.md`；W0 基线复核：`docs/weknora/W0_baseline_review.md`。
- 关键约定速览（以主文档为准，这里只列最容易被踩的）：
  1. **只追加不改旧语义**：v1 字段不改名不删除；新增字段必须有默认值；`CONTRACT_VERSION="weknora-v2.0"`。
  2. **结构节点**：`node_id = n:{document_id}:p{page}:{seq}`；`anchor` 写进文档 Markdown；推不出填 null，不编造。
  3. **保护区**：`{kind:code|formula|link|table, start, end}` 字符偏移；切块不得在保护区内部切断；保护区原样保留。
  4. **Table v2**：网格矩形容器（从属格填 `""`）；`has_spans` 时 `gfm_markdown` 必须为 `None`、走 `html_markdown`，禁止伪造 GFM 降级；`render_format ∈ {gfm, html}`；表头正文网格一致；`table` 父块 `editable=false`；行子块带 `header_context` 与 `table_row_start/end`。
  5. **generation**：新表 `chunk_generations`（`building→active→superseded`）+ `documents.active_generation`；`retrieval_chunks` 追加 `generation/chunker_version/logical_key/node_ids/protected_kinds/table_row_start/table_row_end/carried_from_generation/upstream_changed/source_orphaned`；v1 迁移行默认 `generation='g1'`、`chunker_version='chunk-indexer-1.0.0'`、`active_generation=NULL`。
  6. **原子激活/回滚**：单事务切换；回滚只翻指针不删数据；编辑/锁定块按 `logical_key` 搬运，绝不覆盖用户编辑；无对应上游则搬运为 `source_orphaned=true`。
  7. **embedding 缓存**：新表 `embedding_cache`，唯一键 `(model, model_version, text_sha256)`，键规范 `canonical_text`（NFC + CRLF→LF + strip），`model_version="{model}@{embedding_input_version}"`（当前 `embed-input-v2`），向量 float32 小端 BLOB；**每次 retrieve 的 query 只嵌入 1 次**；候选块向量命中不发 HTTP，miss 去重合并一次批量嵌入并回写；不缓存失败；表缺失自动退化进程内缓存。
  8. **父子上下文**：`RetrievalQuery` 追加 `max_parent_chars=4000 / generation / allow_legacy_fallback`；`RetrievalHit` 追加 `parent_text / parent_heading_path / parent_page / parent_truncated / generation / chunker_version / logical_key / node_id / protected_kinds`；表格命中父块截断也保留表号。
  9. **RetrievalResult v2**：追加 `generation / chunker_version / embedding_cache{persisted,candidate_total,cache_hits,cache_misses,query_embed_calls,embedded_texts} / context_expanded`；`used` 集合不变；`stages` 增 `parent_expand`。
  10. **VisionIngestJob**：新表 `vision_ingest_jobs`（状态 `queued/running/succeeded/partial/failed/cancelled`，`idempotency_key` 去重，租约 claim，重试 ≤2/上限 3）；API `/api/vision/ingest-jobs`（POST/GET/cancel）；固定 `glm-4v-flash`；部分成功必须 `partial`，不得伪装成功；worker 默认关闭。
  11. **块编辑 API（`/api/chunks`）**：GET 列表/详情/修订、PATCH（`text/note/expected_revision/reindex`）、POST rollback/lock/archive/restore；仅所有者，非所有者一律 404；表格块编辑 → 409 `chunk_not_editable`；PATCH/rollback 同事务更新文本 + 修订 + FTS，embedding 新键重算（失败则 `index_state=stale` + `embedding_status=deferred`，不抛 500）；修订 append-only。
  12. **开关与回退**：`docwise_weknora_v2_enabled=false`、`docwise_weknora_vision_worker_enabled=false`、`docwise_weknora_chunker_version="weknora-chunker-2.0.0"`、`docwise_embedding_input_version="embed-input-v2"`，沿用 `docwise_decouple_enabled=false` + `legacy`。**开关回退不等于数据库回滚**：先切回 legacy，不删新表；generation 回退只翻 `active_generation`；DB 回滚只用迁移脚本且需负责人批准。
  13. **迁移**：`migrate_weknora_v2.py` 只新增表/列（`chunk_generations`、`embedding_cache`、`vision_ingest_jobs` + 各表追加列），不改旧表数据；主库 `--apply` 必须等负责人单独批准。

**3. 文件所有权（唯一修改者，详见 `ownership_v2.md`）**
- A：`models.py`、`contracts.py`、`config.py`、`main.py`、`db.py`、`retrieval_service.py`（facade）、契约文档、`api.json`、`conftest.py`。
- B：`indexer.py`、`retrieval_backend.py`、`chunk_store.py`、`chunk_edit.py`、`adapters/agent_adapter.py`（+ 经批准的 `services/embeddings.py` 适配）。
- C：`decouple/parsers/**`、`evidence_builder.py`、`vision_ingest.py`、新增独立 `VisionIngestWorker`。
- D：`routers/decouple.py`、新增 `routers/chunks.py` / `routers/vision_jobs.py`、`scripts/migrate_weknora_v2.py` 等 `scripts/**`、前端（**除 `style.css`**）、验收工具。
- 共享文件（`models.py` / `contracts.py` / `config.py` / `main.py` / `api.json` / `conftest.py`）**只有 A 能改**；谁需要字段，写 proposal（字段名/类型/默认值/理由/影响/迁移）交 A 统一落库。**不许两对话同时改同一文件**。

**4. 分支与纪律**
- 新分支：B `refactor/weknora-retrieval`、C `refactor/weknora-parser`、D `refactor/weknora-platform`，各自从 `81fffcd` 拉**独立 worktree**（`.weknora_worktrees/{retrieval,parser,platform}`，等开工令后再建）。
- 一任务一分支、任务分提交、推 origin + gitee、**不强推**；不合并 `main`、不自行合并到集成分支；交付单 `docs/weknora/<组>_<任务>_delivery.md`。
- 硬约束：固定模型套装（对话 `deepseek-flash` 唯一花钱、批量调用先报数等批准；向量 `BAAI/bge-m3`、重排 `BAAI/bge-reranker-v2-m3`、视觉 `glm-4v-flash` 免费）；翻译线 OCR（BabelDOC/PDFMathTranslate）**绝对不砍不改不替换**；`engine/**` 不碰；Key 只在本地 `backend/.env`，不进仓库/日志/报告/测试；两处未提交改动（`backend/tests/test_agent_core.py`、`frontend/src/style.css`）**原样保留，不修改、不暂存、不提交**；不绕过引用校验/拒答逻辑；不把未完成伪装完成；全局同时运行子 Agent 上限 4（后台未结束也计数）。

**5. 下一步**
- 收到本通知后先读 `docs/contracts/weknora-agent-v2.md` 与 `ownership_v2.md`，**不要动代码**，等 W1 开工令（C 为主；B/D 以只读评审/设计草案为主）。有异议/补充在开工令回报里提，不擅自改契约。

【正文结束】
