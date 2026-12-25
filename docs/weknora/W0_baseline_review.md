# W0 基线复核与契约冻结（WeKnora-style Agent/Q&A v1 升级）

- 日期：2026-12-25
- 角色：A 总集成负责人
- 集成分支：`refactor/weknora-agent-integration`（自 `81fffcd` 拉出）
- 集成 worktree：`D:/新建文件夹/docwise-web项目/.weknora_worktrees/integration`
- 结论：**基线成立，可以进入 W1 待批**；主库未迁移、默认开关未切、未合并 `main`。

## 1. 仓库现状核实（实测，非照抄背景）

| 项 | 实测结果 |
|---|---|
| 真实仓库根 | `D:/新建文件夹/docwise-web项目/docwise-web`（工作区根目录本身不是 git 仓库；根下 `docwise-web/` 子目录才是） |
| 主工作树分支/HEAD | `stage1-implementation` @ `2d6c641e1e2424927ba6e1efb4304fcbe0ff5e35`（**不是** `81fffcd`） |
| 解耦集成分支 | `refactor/decouple-integration` @ `81fffcd8a015c708ac2360756e2bba28170ce571`，位于 `.decouple_worktrees/integration`，工作区干净 |
| 远端分支 | origin 与 gitee 的 `refactor/decouple-integration` 均为 `81fffcd…` |
| `main` 指针 | 本地 `main` `914b521`；`origin/main` `e455266`；**gitee `main` `44c357a`**（三处均不一致，均不作为基线；未合并/未推送 main） |
| 两处未提交改动 | 主工作树 `backend/tests/test_agent_core.py`（sha256 `6eeef0f3…`）、`frontend/src/style.css`（sha256 `d540f9cc…`），与受保护记录一致；本波未触碰、未暂存、未提交 |
| 主库 | `docwise-web/backend/data/docwise.db` sha256 `26faf405…`，与 W4-A1 验收记录一致，未迁移 |
| 新集成 worktree | `.weknora_worktrees/integration`，分支 `refactor/weknora-agent-integration` @ `81fffcd`，工作区干净 |
| 开关默认 | `docwise_decouple_enabled=False`、`docwise_decouple_retrieval_backend="legacy"`（config.py L113-114） |

> 记录：`git worktree list` 显示历史解耦 worktree 仍有 15 个保留（`w1b1-*` 等），未清理；本波不为它们做任何清理动作。

## 2. 基线复核数字（本波实跑）

| 检查 | 结果 |
|---|---|
| 后端全量 pytest（新集成 worktree @ 81fffcd） | **1278 passed, 2 warnings**（211.93s） |
| 解耦测试收集 `tests/test_decouple_*.py` | **288 tests collected** |
| 契约闸 `python backend/scripts/check_contract.py` | **通过：锚点 90 / 待实现 0 / 代码 90 = 声明 90** |
| 泄漏扫描 `python backend/scripts/scan_secrets.py --repo .`（新 worktree） | **706 文件 / 跳过二进制 29 / 0 命中** |
| 前端 | 未在本波重跑；沿用 W4-A1 记录 66 files / 815 passed + build 成功（W1 前后各复跑一次） |

### 2.1 与背景/W4-A1 记录的出入（明确列出）

1. **泄漏扫描文件数 706 vs 验收报告 704**：同一提交、同一脚本，本次扫到 706 个文件（0 命中）。推测为扫描时点/枚举差异（报告写于 `5b99481` 之后、HEAD `81fffcd` 之前）；不影响「0 命中」结论，W1 起以各波实跑数字为准。
2. **gitee `main` 已到 `44c357a`**，与 `origin/main` `e455266` 不同。背景只提到 origin/main；本文件记录三处指针，均不当基线。
3. **`ChunksRetrievalService` 的 embedding 现状确认（GPT 审计点属实）**：`retrieval_backend.py` 在每次 `retrieve` 的 dense 阶段组装 `[query_text] + [每个候选块的 _embed_text(chunk, translation)]` 一次性送入 `embeddings.embed_texts`。`embed_texts` 只有进程内 LRU（512 条）与可选磁盘缓存目录（`DOCWISE_STAGE1_HYBRID_CACHE_DIR`），**没有按内容 hash + 模型版本的 DB 持久化缓存**；块变细后候选数放大 → 每次查询的嵌入文本量与缓存穿透风险同步放大。评测中 163,628 次「命中」靠评测脚本预热磁盘缓存，不是生产可用的持久化契约。→ 本轮必须按 v2 契约新增 `embedding_cache` 表与「query 只嵌入一次」规则。
4. **现存边界与遗留确认**：
   - `routers/decouple.py` 只有 `GET /api/decouple/status`，`main.py` 未 `include_router`（仅 `routers/vision.py` 的 `POST /api/tasks/{task_id}/vision-read` 已挂载）。
   - `vision_ingest.ingest_vision_region` 只在模块内定义，无路由、无 worker 调用（grep 仅命中 `__all__`）。
   - 块编辑/锁定/回滚只有服务层 `chunk_edit.py`（`legacy_adapter` 有同名占位方法，无 HTTP 路由）。
   - Zotero 连接器为诚实 `not_configured`，未见假连通。
   - `parsers/` 无 DOCX 解析器（只有 pymupdf/ocr/docling/mineru/vision），DOCX 解析为 W1 新增项。
   - `evidence_builder.py` / `indexer.py` / `chunk_store.py` / `retrieval_backend.py` 的 v1 行为与 W4-A1 验收记录一致（FTS5 + bge-m3 + RRF + rerank；表保护、父子块、表头补齐已存在但**没有 generation 隔离**：唯一约束 `(parse_artifact_id, chunk_key)`，重建以软归档方式处理旧块，编辑保留靠 `_find_preserved_chunk`）。
   - `Indexer` 现有版本 `chunk-indexer-1.0.0`；v2 将新增 `Chunker v2` 与 `generation` 表，不改变 v1 行为。

## 3. 300 题评测集、运行命令与严格通过率口径

| 项 | 值 |
|---|---|
| 评测集 | `evals/stage0/02_eval_set_samples.jsonl`（300 行，15 文档，T1–T8） |
| 标注说明 | `evals/stage0/02_标注说明.md` |
| 已锁答案 | `evals/stage0/03_answers_locked.jsonl`（300 条） |
| 判分结果 | `evals/stage0/03_judge_results.jsonl` |
| 指标文件 | `evals/stage0/03_baseline_metrics.json` |
| 严格通过率口径 | `verdict == "correct"` 条数 / 300；`partial`（0.5）**不计通过**，仅单列；加权均分 = (correct + 0.5 × partial) / 300，仅作辅助 |
| 基线 | correct 213 / partial 23 / incorrect 64 → **严格通过率 71.00%**；加权均分 74.83%；T4 表格题 17.50%（7/40）最弱 |
| 换算脚本 | `experiments/stage0/compute_metrics.py --eval … --answers … --judge … --out …` |
| 基线运行链路 | `experiments/stage0/run_ask_baseline.py`（调 `app.llm.answer_question`，按 `task_blocks` 全量上下文）→ 锁答案 → `judge_baseline.py`（deepseek-flash，thinking disabled，temperature 0）→ `compute_metrics.py`。**这是阶段0全量上下文基线链路，不是新 Agent/RetrievalService 链路** |
| 阶段0 调用量 | 答题 310 次 + 判分 310 次 ≈ 391 万 tokens（deepseek-flash） |

### 3.1 检索指标（R@5）复跑入口

- 脚本（仓库外，未提交）：`.decouple_w4a1_eval/run_w4a1_eval.py`；复制评测库 `eval_db_1399.db` / `eval_db_tables.db` → `*_w4a1.db`（不碰主库）。
- 命令（示例直接沿用）：
  ```bash
  python .decouple_w4a1_eval/run_w4a1_eval.py --workers 3 --tag w0
  ```
  （Key 仅从主仓 `backend/.env` 只读加载进进程；不打印/不落盘。）
- 指标：300 题页级金标 chunks_auto R@5 **0.9472**（legacy_auto 0.9339）、MRR@5 0.8636、nDCG@5 0.8757；26 表格题 chunks_auto 26/26、串表 0、mean rank 1.00。
- **注意**：语料是 15 文档实验语料（1399 块 / 1416 块表格库），非生产全库。W4 验收需同一语料、同一口径复跑，并同时报告 R@5 与严格通过率，二者互不替代。严格评测若需批量 DeepSeek，先报请求数/token/用途等负责人批准。

### 3.2 后续评测脚本归属

- W4 需要 D 在仓库内提供可重复的验收工具（数据准备 → 建库 → 迁移 → 检索指标 → 严格问答），现阶段仓库里只有阶段0 基线脚本与 W4-A1 仓库外脚本；按 v2 冻结的契约，**D 负责验收工具**，A 负责最终复核与报告。

## 4. 已冻结的 v2 契约文档清单

1. `docs/contracts/weknora-agent-v2.md` —— v2 主契约（结构节点/Markdown、Table v2、Chunk generation/chunker_version、embedding cache、父子上下文、RetrievalResult、VisionIngestJob、块编辑 API、新旧/legacy 共存回滚）。
2. `docs/weknora/ownership_v2.md` —— v2 文件所有权表与分支登记。
3. `docs/weknora/contract_notice_B_C_D.md` —— 给负责人转发的 B/C/D 契约通知全文。
4. `docs/weknora/W1_kickoff_draft.md` —— W1 开工令草案（等负责人确认后再发）。

## 5. 本波未做事项（按约束）

- 未改 `models.py` / `contracts.py` / `config.py` / `main.py` 及任何业务代码（v2 契约以文档冻结，代码落地从 W1 起由 A 第一批提交）。
- 未修改共享模型、未迁移主库、未切默认开关、未创建 B/C/D worktree、未通知 B/C/D 开工、未合并 `main`。
- 未运行 DeepSeek 批量调用（0 次）；未调用任何付费模型。
