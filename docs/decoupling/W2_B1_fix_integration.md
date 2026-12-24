# W2-B1-fix 集成记录（A，2026-12-25）

- 集成分支：`refactor/decouple-integration`
- 集成前 HEAD：`dc75cfc`（W3-D1 集成记录）
- 合并方式：`--no-ff` 合并 `refactor/decouple-w2b1-fix`（HEAD `5e749eb`，实现 `fb520a9`，基线 `5a5d54e`）→ 合并提交 `52fad41`
- 未合并/未推送 `main`；主库未迁移；0 模型调用；两处受保护改动未动

## 1. 核对结果

- 分支基线 `5a5d54e`；改动文件均在 B 独占 + 本次返工授权范围：`backend/app/decouple/{evidence_builder,indexer,retrieval_backend}.py`、`backend/tests/test_decouple_evidence.py`、新增 `test_decouple_evidence_w2fix.py` / `test_decouple_retrieval_translation.py`、`docs/decoupling/B_W2B1_fix.md`。
- 禁止项检查 clean：未改 `models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py/parsers/**`（仅只读 import `resolve_header_rows`）、`chunk_store.py`、`chunk_edit.py`、`routers/**`、`agent/**`、`worker.py`、`frontend/**`、`engine/**`、`translation.py`、`adapters/**`、`docs/contracts/**`、迁移脚本、两处受保护改动。
- 合并无冲突（`evidence_builder.py/indexer.py/retrieval_backend.py` 自 W2-B1 后未被其他集成触碰；测试文件仅追加）。

## 2. 集成后回归

| 检查 | 结果 |
|---|---|
| 全部解耦测试（`tests/test_decouple_*.py`） | **203 passed**（W3-D1 后 192 + Bfix 11） |
| 后端全量 pytest | **1193 passed, 2 warnings**（132.88s；基线 1182 + 11） |
| ruff（整个 backend，含 scripts） | **All checks passed** |
| 契约闸 | **90 = 90 = 90** |
| 泄漏扫描 | **682 文件 / 0 命中**（跳过二进制 29） |
| 受保护改动 | 主仓 `test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…` 未变未提交；集成 worktree 两文件与 HEAD 一致 |
| 前端 | 未触碰 `frontend/**`（以 W3-D1 基线 800 passed / build 成功为准） |
| 模型调用 | DeepSeek 0 / 免费 0 |

## 3. 验收结论与是否需要 B 返工

- **通过，无需 B 返工。** W2-B1 原两类未通过项均已修复，离线指标达到验收线：
  - 300 题页级金标（真实 `hybrid_rerank`，top_k=8）：`chunks_auto` R@5 **0.9472** / MRR@5 **0.8661** / nDCG@5 **0.8776**，均 ≥ `legacy_auto` 0.9339 / 0.8493 / 0.8617；`chunks_fts` R@5 **0.8228** > `legacy_fts` 0.7878；降级率 0.0（300/300）。
  - 26 条表格题：`chunks_auto` 26/26、mean rank 1.00、串表污染 0、降级率 0.0（与 W2-B1 基线持平，未回退）。
  - 续表表头/表键：删除反推表头；续表沿 `parent_table_key` 继承根表表头（不写回 `Table.header_rows`）；`table_number_from_key` 不把 `p{page}:{seq}` 当表号；无表题续表继承根表表号但保持 key 唯一。
  - 译文只读视图：`TranslationBinding.translated_text` 进入 embed/rerank 文本与 FTS 译文 LIKE 召回，`hit.text` 保持原文、不改 DB/`RetrievalChunk.text` 语义。
- 已知限制（接受，记为后续事项）：① 译文召回用 LIKE + 匹配词数启发式（不伪造 bm25）；② 迁移表题块 `table_number` 字段仍为空，检索层按表题文本算有效表号；③ 本轮 embedding HTTP 0 依赖既有磁盘缓存（非缓存时需免费模型重嵌入）；④ 评测语料为 15 文档 / 1416 块快照，非生产全库。
- 给 B 的反馈：无需返工；W3-B1 可基于本集成 HEAD 启动检索切换与引用/表号校验迁移。

## 4. 对 C/D 后续集成的基线说明

- 本记录提交后 `refactor/decouple-integration` 最新 HEAD 为含 W2-B1-fix `52fad41` 的提交。
- C 的 `W3-C1`（`refactor/decouple-w3c1-vision-evidence` @ `fb48412`，基线 `5a5d54e`）改动 `parsers/**`、`services/vision_read.py`、`test_decouple_parser_w3.py` 与 Bfix 文件**无重叠**，A 下一步直接合并验证。
- D 的 W3-D1 已集成（`adb6ca7`），待 W4 开工令。
