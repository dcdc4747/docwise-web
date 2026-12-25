# W4-A1 总验收报告（解耦重构，A，2026-12-25）

- 集成分支：`refactor/decouple-integration`
- 本报告提交前 HEAD：`5b99481`（W4-C1 合并）；本报告提交后为最新集成 HEAD
- 关键提交链：W1-A1 `b001ab0` → W1-B1/D1/C1（`4742be0` / `a601773` / `94319db`）→ W2-B1/B2/C1/D1 → W3-D1 `adb6ca7` → W2-B1-fix `52fad41` → W3-C1 `e82cdb7` + 边界修复 `2f8933c` → W3-A1 演练 `ad6235b` → W3-B1 `4821576` + 契约冻结 `017e2ee` → W3-D2 `eb93aec` → W4-D1 `cc8e8e3` → W4-C1 `5b99481`（各波集成记录见 `docs/decoupling/`）
- 硬约束遵守情况：未合并/未推送 `main`；**主库未迁移**（`docwise.db` sha256 `26faf405e192f157f6f820c0d409100f511913e4230bcce3b476cf05c76d219e` 全程未变）；默认开关未切（`DOCWISE_DECOUPLE_ENABLED=false` / `legacy`）；两处受保护改动未动未提交（`test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…`）；DeepSeek 0 次；子 Agent 全局 ≤4（本波实际 D 1 + C 1）；Key 未进仓库/日志/结果。

## 1. 交付范围总览（W0–W4 全部集成）

| 边界 | 主要交付（均在 `refactor/decouple-integration`） |
|---|---|
| 契约与迁移 | `docs/contracts/decoupling-v1.md`（`decoupling-v1.1`，含 §5 视觉自动键、§9 `citation_check` 冻结接口、§13/§14）；`app/decouple/contracts.py`；9 张新表 `models.py`；`scripts/migrate_decouple_v1.py`（dry-run/apply/rollback/备份/幂等） |
| Parser / 视觉（C） | `parsers/{pymupdf,ocr,docling,mineru,vision}_parser.py`、`stage1_adapter.py`、`markdown_builder.py`、`table_extractor.py`、`evidence_draft.py`（W3-C1）、`vision_ingest.py`（W4-C1，编排 `read_vision_drafts` + `persist_vision_drafts`）；`services/structured_parser.py`、`services/vision_read.py` 增量 |
| 证据 / 检索（B） | `evidence_builder.py`、`indexer.py`、`chunk_store.py`（含 `persist_vision_drafts`）、`chunk_edit.py`、`retrieval_backend.py`（FTS5+Dense bge-m3+RRF+Rerank、降级矩阵、dual_compare）、`citation_check.py`（三态表号/引用校验，冻结） |
| 翻译 / 适配 / API / 前端（D） | `translation.py`、`adapters/{legacy,api,agent}_adapter.py`、`routers/ask.py`（`_ask_decoupled` + `citation_check` 接线）、`agent/packs/*`、`agent/runtime.py`、`routers/agent.py`、`worker.py`（开关 guarded）、`frontend/src/stage1Status.js`、`stores/useAgent.js`、`components/Stage1AnswerStatus.vue`、`stage1.css` |
| 开关 | 默认 `false` + `legacy`；`dual` 影子 / `chunks` 可切换；`DOCWISE_STAGE1_HYBRID_RETRIEVAL`/`mode=fts` 可回纯 FTS5；迁移脚本 `--rollback` 可回退新表 |

## 2. 全量回归（集成 HEAD `5b99481`）

| 检查 | 结果 |
|---|---|
| 后端全量 pytest | **1278 passed, 2 warnings**（127.47s） |
| 全部解耦测试（`tests/test_decouple_*.py`） | **288 passed**（A/B/C/D 全部） |
| 前端 vitest | **66 files / 815 passed** |
| 前端 `vite build` | **成功**（仅既有 chunk 体积提示） |
| ruff（整个 backend，含 scripts） | **All checks passed** |
| 契约闸 `scripts/check_contract.py` | **90 = 90 = 90**（`routers/decouple.py` 未挂载） |
| 泄漏扫描 `scripts/scan_secrets.py` | **704 文件 / 0 命中**（跳过二进制 29） |
| 受保护改动 | 主仓两文件 sha256 未变、未提交；集成 worktree 与 HEAD 一致 |
| 主库 | 未连接/未迁移/未写入（sha256 `26faf405…` 未变） |
| 付费模型 | DeepSeek **0 次** |

## 3. 检索指标复核（W4-A1 复跑，免费模型，仓库外 `.decouple_w4a1_eval/`）

- 脚本：`run_w4a1_eval.py`（复用 W3-B1 口径，指向集成 worktree；评测库副本 `eval_db_1399_w4a1.db` / `eval_db_tables_w4a1.db`，不碰主库）
- 输出：`out/w4a1_eval_w4a1_20261225_085351.json`；语料为 15 文档实验语料（300 题用 1399 块快照；26 表格题用 1399 + 17 个 D3 表体补块 = 1416 块），**非生产全库**
- 免费模型调用：embedding HTTP **0**（磁盘缓存命中 163,628）、rerank HTTP **652** / tokens **1,506,709** / 重试 0；DeepSeek **0**

### 3.1 300 条页级金标（top_k=8，workers=3）

| 系统 | R@1 | R@3 | R@5 | R@8 | MRR@5 | nDCG@5 | 降级率 | used |
|---|---|---|---|---|---|---|---|---|
| legacy_fts | 0.4456 | 0.7239 | 0.7878 | 0.8328 | 0.6248 | 0.6568 | 0.0 | legacy_fts 300 |
| chunks_fts | **0.5572** | **0.7539** | **0.8228** | **0.8544** | **0.6991** | **0.7202** | 0.0 | chunk_fts 300 |
| legacy_auto_rrf（强制 rerank 失败） | 0.6272 | 0.8544 | 0.9194 | 0.9328 | 0.7821 | 0.8086 | 1.0（强制） | legacy_hybrid_rrf 300 |
| chunks_auto_rrf（强制 rerank 失败） | **0.6372** | **0.8600** | **0.9311** | **0.9361** | **0.7922** | **0.8181** | 1.0（强制） | chunk_hybrid_rrf 300 |
| legacy_auto（真实 hybrid_rerank） | 0.7283 | 0.8883 | 0.9339 | 0.9506 | 0.8477 | 0.8605 | 0.0 | legacy_hybrid_rerank 300 |
| chunks_auto（真实 hybrid_rerank） | **0.7433** | **0.9117** | **0.9472** | **0.9522** | **0.8636** | **0.8757** | 0.0 | chunk_hybrid_rerank 300 |

- 对比 W2-B1-fix 基线（`chunks_auto` R@5 0.9472 / MRR 0.8661 / nDCG 0.8776）：R@5 **持平**；MRR −0.0025、nDCG −0.0019（<0.003，rerank 免费模型逐次输出波动；同轮 `legacy_auto` 也从 0.8493/0.8617 波动到 0.8477/0.8605；本波未改检索排序逻辑/口径/金标）。
- 相对同轮 legacy：`chunks_auto` R@5 +0.0133、MRR +0.0159、nDCG +0.0152；`chunks_fts` 各项高于 `legacy_fts`；真实 hybrid 降级率 0.0（300/300）。

### 3.2 26 条表格题（真实 hybrid_rerank）

| 系统 | expected_in_top8 | expected_in_top2 | rank 分布 | mean rank | 串表污染 | 降级率 | 耗时 |
|---|---|---|---|---|---|---|---|
| legacy_auto | 26 / 26 | 26 / 26 | 1×25、2×1 | 1.04 | 0 | 0.0 | avg 340.84ms / p95 591.66ms |
| chunks_auto | 26 / 26 | 26 / 26 | 1×26 | **1.00** | 0 | 0.0 | avg 319.11ms / p95 476.90ms |

## 4. 迁移副本复验与回滚演练（W4-A1 重做，仓库外 `.decouple_w4a1_eval/mig/`）

- 从主库重新复制（`docwise.db` + `-wal` + `-shm`，副本初始 sha256 与主库一致），所有操作只指向副本；主库 sha256 前后均为 `26faf405…`。
- dry-run：tasks 55 / documents_est 55 / artifacts_est 48 / evidence_est 7089 / chunks_est 7089 / tables_est 28 / translation_jobs_est 55 / bindings_est 2191；缺 9 表 + FTS。
- apply #1（带备份）：documents **55**、parse_artifacts **48**、tables **28**、evidence **7089**、chunks **7089**、revisions **7089**、translation_jobs **55**、artifacts **55**、bindings **2191**；跳过非 completed 7、无主 0。
- apply #2：`noop=true`，新增 0，无新备份。
- 对账（`reconcile1.json`）：**ok=true，failures=0**——29 张旧表逐表内容哈希 0 不一致；旧标记保留 + 新标记写入；旧 `sqlite_sequence` 0 变化；documents 映射不一致 0/孤儿 0；artifacts 48=completed；evidence 与旧块 text/translated 不一致 0、缺失 0、非 completed 0、重复 0、key 格式错 0；字符总量 text 1,351,570 / translated 243,748 与旧表一致；tables 28（重复 key 0、有表号 28、表题块绑定 26、有表头 28、`rows=[]` 28、`legacy_unstructured` 28）；chunks 7089（缺 0、重复 0、文本不一致 0；34 个 table 块为 `header_context + "\n" + evidence.text` 表头前缀；caption 30/paragraph 7025/table 34）；revisions 7089（缺 0、重复 0）；translation jobs/artifacts/bindings 字段与文本不一致 0、孤儿绑定 0；FTS 7089 行 + 5 条抽样全部命中；`integrity_check=ok`、外键违规 0。
- rollback：dry-run 列出 9 表不写；apply 先备份（39,759,872 B，`integrity_check=ok`）再删 FTS + 9 表 + 新标记；核对（`rollback_verify.json`）`ok=true`：新表残留 0、旧表 29 张哈希 0 不一致、旧触发器保留、旧 FTS 仍 7089 行、旧标记保留、`integrity_check=ok`。
- 回滚后重迁：apply #3 计数与 #1 一致；apply #4 `noop=true`；再次对账（`reconcile2.json`）`ok=true`，failures=0。

## 5. 开关/降级/回退冒烟（迁移副本，无模型调用）

- 默认：`docwise_decouple_enabled=False`、`docwise_decouple_retrieval_backend="legacy"`；`configured_backend()=legacy`、facade `legacy`。
- 显式 `chunks` + `mode="fts"`：`used=chunk_fts`、`degraded=False`、命中正常。
- 故障注入（无 embedding Key）+ `mode="auto"`：`used=chunk_fts`、`degraded=True`、`fallback_reason=embedding_config_missing`、不抛异常（降级矩阵生效）。
- 回退 `legacy`：`used=legacy_fts`、命中正常。
- 表号筛选（`table_numbers=["A.1"]`）：5 条命中、`table_number` 全部 `A.1`（含 caption/table 块）。
- 说明：以上均为直接调用服务层（未启动 HTTP 服务、未调 LLM）；默认开关保持 `false/legacy`。

## 6. W4-A1 验收结论

- **通过（在「主库未迁移、默认开关未切」的既定约束下）**：代码/测试/契约闸/泄漏扫描/前端 build/检索指标/迁移副本对账与回滚/开关降级回退全部通过；无阻断性缺陷；W1–W4 计划内任务全部集成完毕。
- **不通过/待负责人批准的事项（不属于本报告可代批范围）**：
  1. **主库迁移**：需负责人单独批准后执行（备份→apply→对账→冒烟→观察），可 `--rollback` 回退；当前主库仍是旧表，未动。
  2. **默认开关切换**：维持 `DOCWISE_DECOUPLE_ENABLED=false` + `DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`；主库迁移完成并冒烟通过后再由 A 单独提交切换并记录（可一键回退）。
- 后续波次：**波次计划 W0–W4 已完成，无新的计划内波次**。剩余为负责人决策后的运维/增强项（见 §7），非阻塞验收。

## 7. 遗留与后续建议（按优先级）

1. **主库迁移与默认切换**（需负责人批准）：按 `docs/decoupling/migration_strategy.md` 与 `W3_A1_drill.md` 步骤执行；建议先迁移副本复验→主库备份→apply→对账→真实服务非付费冒烟→切默认→观察期保留一键回退。
2. **路由挂载**：`routers/decouple.py` 仍未挂载（挂载需 A 同步 `backend/.contract/api.json` 与 `docs/contracts/api.md`，过契约闸）；块编辑/锁定/回滚 HTTP 路由与前端交互 UI 待挂载后再接。
3. **视觉入口接线**：`vision_ingest.ingest_vision_region` 尚未接路由/worker/自动调度；对外暴露前调用方须传已鉴权 `user_id`；视觉表多行表头未实现；预算为进程内计数。
4. **已知口径限制**：译文召回为 LIKE + 匹配词数启发式（不伪造 bm25）；迁移表题块 `table_number` 字段为空（检索层算有效表号）；`full_context` 不做表号校验；未实现向量持久化；评测语料为 15 文档实验语料；`persist_vision_drafts` 对既有 `table_key` 为 upsert 覆盖语义。
5. **前端视觉验收**：W4-D1 仅 DOM 断言，未产出截图/录屏；可在本地启动后做一次视觉走查。
6. **B 待命**：若后续发现 `citation_check` / `persist_vision_drafts` / 检索缺陷，由 A 开小修令，不擅自改冻结模块。
