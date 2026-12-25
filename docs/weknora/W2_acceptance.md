# W2 集成验收报告（A，2026-12-25）

- 结论：**W2 INTEGRATED**（C-W2-1、D-W2-1、B-W2-1/2 全部合入集成分支；全量回归/契约/泄漏/受保护/主库检查通过；指标复核见 §3，含免费重排抖动披露）。
- 集成分支：`refactor/weknora-agent-integration`
- 合并链（在 W1 HEAD `af07f48` 之后）：
  - C-W2-1：`2f20c49`（快进，含 `51b267e` + `2f20c49`）→ C 清理：`6a15cee`（merge `99dac34`）
  - D-W2-1：`65e8675`（merge `3e43a22` = `1c02550`+`e198e28`+`3e43a22`）
  - B-W2-1/2：`66664cb`（merge `a3fef4f` = `5f1b145`+`a9ff777`+`a3fef4f`）
  - A 集成补丁：`77c7ded`（`result_to_legacy_ask` 追加 v2 键 + 测试）
  - 验收文档与 W3 开工令随后提交（最终 HEAD 见推送消息）
- 未合并 `main`；未迁移主库；默认开关仍 `false + legacy`；未调用 DeepSeek；未触碰两处受保护改动、翻译线 OCR、`engine/**`。

## 1. 全量回归（集成 HEAD）

| 检查 | 结果 |
|---|---|
| 后端全量 pytest | **1419 passed, 2 warnings**（225.81s）= W1 基线 1348 + C 7 + D 20 + B 43 + A 1 |
| B 专项 `tests/test_weknora_b_*.py` | **43 passed** |
| C 专项（parser + fixture） | **165 passed**（158 + 7） |
| D 迁移专项 `tests/test_weknora_d_migration.py` | **20 passed** |
| ruff（整个 backend） | All checks passed |
| 前端 vitest | **66 files / 815 passed**；`vite build` 成功（W2 前端未改，回归确认） |
| 契约闸 | **90 = 90 = 90**（W2 未加路由） |
| 泄漏扫描（提交后） | 见推送前复扫：**0 命中**（文件数以复扫为准） |
| 两处受保护改动 | `test_agent_core.py` / `style.css` sha256 OK |
| 主库 | `docwise.db` sha256 `26faf405…` 未变 |
| DeepSeek | **0 次** |

## 2. 各交付复核结论

- **C-W2-1**：fixture 1 页 6 节点（含非 BMP emoji）、5 个保护区、2 张表（GFM/HTML），码点偏移自洽；`docx_parser` 表格草稿与页面块写 `source_channel="docx"`，`extract_tables` v1/v2 均保留；A 发现 3 行重复（常量/`setdefault`），C 提交 `99dac34` 清理，A 已合并（`6a15cee`）并复测 165 passed。
- **D-W2-1**：`migrate_weknora_v2.py` 3 表 + 21 列 + 4 索引、显式 SQL DEFAULT、`BEGIN IMMEDIATE` 原子事务、`VACUUM INTO` 备份、幂等/对账/回滚（含重建表回退）、主库写默认拒绝（`--allow-main` 仅显式放行）；测试全部临时副本，不碰主库。**无需返工**。
- **B-W2-1/2**：新增 `chunker.py`/`generation.py`/`embedding_cache.py`；generation 原子激活/carry（含 g1 只读来源、修订历史复制）/rollback 指针；Chunker v2 保护区/面包屑/父子/表行组；embedding 缓存改码表 + 六键统计；`ChunkAdminService` 9 方法与 Dual 转发；`evidence_builder` 补 docx 映射；`services/embeddings.py` 仅 `clear_embedding_cache` 联动。未改共享/A 独占/C/D 文件。**代码无需返工**。

## 3. 指标复核（同语料同脚本；A 独立复跑）

- 语料/脚本：仓库外副本（v2 schema 迁移 3 表/21 列/4 索引，旧表计数 1399/1416 不变，`integrity_check=ok`）；脚本严格沿用 `run_w4a1_eval.py` 口径（`run_bv2_eval.py`，A 复核改为指向集成分支 worktree 与独立副本 `.w2_a_verify/`）。Key 仅从本地 `.env` 读取进程环境，未打印/落盘；直连（未走代理）避免 502 降级。
- 三次有效运行（B 有效 1 次 + A 独立 2 次）：

| 运行 | 系统/阶段 | R@1 | R@3 | R@5 | MRR@5 | nDCG@5 | degraded |
|---|---|---|---|---|---|---|---|
| B 有效（`205155`） | chunks_auto | 0.7467 | 0.9067 | **0.9472** | 0.8652 | 0.8770 | 0.0 |
| A 复核 #1（`212125`） | chunks_auto | 0.7467 | 0.9133 | **0.9456** | 0.8663 | 0.8770 | 0.0 |
| A 复核 #2（`212427`） | chunks_auto | 0.7500 | 0.9100 | **0.9472** | 0.8677 | 0.8789 | 0.0 |
| 三次 | chunks_auto_rrf（rerank 失败 RRF） | 0.6372 | 0.8600 | **0.9311** | 0.7922 | 0.8181 | 1.0（强制） |
| 三次 | chunks_fts | 0.5572 | 0.7539 | **0.8228** | 0.6991 | 0.7202 | 0.0 |
| 三次 | legacy_auto | 0.7283–0.7317 | 0.8883–0.8900 | **0.9339** | 0.8471–0.8496 | 0.8601–0.8619 | 0.0 |

- **差异根因已定位（非回归）**：A 复核 #1 与其他两次仅差 1 题 `S02-232`（两金标页 D11 p1/p2）——同候选数（110）、同 embedding 全命中（`cache_hits=110, cache_misses=0, query_embed_calls=1`），仅免费 rerank 把 p2 从第 4 位排到第 6 位，使 recall@5 由 1.0 变 0.5（0.5/300 = 0.0016）。未被改动的 `legacy_auto` 自身在三次间 R@1 0.7283→0.7317、MRR 0.8471→0.8496，同样证明 `bge-reranker-v2-m3` 免费服务存在逐次排序抖动；所有确定性阶段（FTS/RRF）逐项完全一致。
- **结论**：中位 R@5 = **0.9472**（2/3 次达标，1 次因单题重排抖动为 0.9456）；26 表格题三次均 **26/26、串表 0、mean_rank 1.00**。代码/缓存/代隔离无回归。已写入契约 §16.4：W4 正式验收对 rerank 相关指标采用 **≥3 次运行中位数 + 区间** 并同轮报 `legacy_auto` 对照，不挑选单次最优、不放宽阈值。
- **embedding 缓存实测**：B 有效运行 300 题 `chunks_auto`：`persisted_all=true`，`candidate_total_sum=37835`、`cache_hits_sum=37835`、`cache_misses_sum=0`、`embedded_texts_sum=0`、`query_embed_calls_sum=300`（每查询恰 1）；冷启动阶段 `chunks_auto_rrf` miss 后批量补算 3370 条去重文本；26 表格题 `chunks_auto` 命中 4140 / miss 540，重跑 A 复核时 4680 全命中、`embedded_texts=0`。表缺失退化、坏行修复、模型版本隔离由 11 个单测覆盖。
- **免费模型调用量（三次合计，DeepSeek 0、glm-4v-flash 0）**：B 有效运行 1 次：bge-m3 HTTP 3 次/201 tokens（磁盘缓存命中 86,885）；A 复核 2 次：bge-m3 HTTP **0 次/0 tokens**（DB/磁盘缓存命中 82,652/次）。rerank：每次 652 次/1,506,564 tokens，共 3×652=1,956 次、4,519,692 tokens（含 B 成功一次 + A 两次；B 首跑代理 502 失败那次不计入有效指标，调用量见 `.bv2_eval/out/` 记录）。无 Key 泄漏。

## 4. B 限制/待办裁决

1. **① 评测语料为 v1 parse artifact（`active_generation=NULL→g1`），未重建 15 文档 v2 代**：**W2 接受，不阻塞**；W3 由 **B-W3-1** 用 C fixture 补真实 v2 artifact 端到端链（fixture → Chunker v2 → generation → retrieve/父块 → edit/rollback/revisions）；W4 必须对评测副本重建真实 v2 parse/chunk 代后复跑 R@5/表格题与影子对比（契约 §16.3）。
2. **② `result_to_legacy_ask` 缺 v2 新键**：**A 已落地**（`77c7ded`）：追加顶层 `generation`、`chunker_version`、`embedding_cache`、`context_expanded`，旧键形状不变；补 1 个测试（全量 1419 passed）。B 无需返工。
3. **③ D 路由注意点**（已写入 W3 开工令）：`ChunkNotFoundError.error_code` 可能为 `document_not_found`/`chunk_not_found`；空文本 `invalid_text`；reindex 三态由返回 `index_state` + 请求 `reindex` 推导；错误体 `{"detail","error_code"}`。

## 5. 遗留与 W3 范围（详见 `W3_kickoff.md`）

- W3 目标：Agent/Q&A 接入 v2（含父块上下文进上下文 + fixture 端到端）、`/api/chunks*` 8 端点 + `/api/vision/ingest-jobs*` 4 端点、前端块查看/编辑/修订/回滚/锁定与视觉任务提交/状态/取消、C 的独立 `VisionIngestWorker`、A 挂载路由 + `api.json` 90→103 + worker 生命周期接线。
- 待负责人：主库迁移/默认开关仍等单独批准（W4 后申请）；W4 批量 DeepSeek 严格评测先报量。W2 未执行任何主库写入。
