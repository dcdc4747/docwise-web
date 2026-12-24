# B2 混合检索生产接入（Dense + FTS5 + RRF + Rerank）交付报告

- **日期**：2026-12-24
- **分支 / worktree**：`stage1/b2-hybrid-search` / `.stage1_worktrees/b2-hybrid`（基线 `e671667`）
- **契约**：`docs/stage1/stage1_contract.md` v1.1（§3、§11、§12、§13）
- **开关**：`DOCWISE_STAGE1_HYBRID_RETRIEVAL`（默认 `false`；关闭时问答链路与现网完全一致）
- **零 schema 变更**：不新增表/列，不改 `models.py` / `db.py` / `main.py` / `config.py`
- **DeepSeek 调用**：0 次（单测全部 mock；离线评测只用 SiliconFlow `bge-m3` / `bge-reranker-v2-m3`）

---

## 1. 完成情况

| 项 | 状态 | 说明 |
|---|---|---|
| `backend/app/services/embeddings.py` | 完成 | SiliconFlow `/embeddings`、`/rerank` 客户端；超时、有限重试（仅 429/5xx/超时，指数退避最多 2 次）、熔断快速失败、错误码分类、Key 不进日志/异常；纯 Python L2/余弦；进程内 LRU（键含模型名 + 文本 sha256）+ 可选磁盘缓存目录；无 numpy |
| `backend/app/services/retrieval.py` | 完成 | `retrieve(db, *, user_id, task_id, query, limit=None, requested="auto")`；FTS5 + Dense + RRF(k=60) + Rerank；Candidate / RetrievalResult 结构；作用域按 user 收口并排除删除/归档；排序与平局确定；降级矩阵逐条实现 |
| `backend/app/services/search.py` | 完成 | 保留 `search_blocks` / `blocks_of` / `query_tokens` / `short_cjk_terms` 原行为；新增共用任务内 FTS 查询 `fts_hits_for_task`（带 bm25 原始分，口径与 `ask._fts_search` 一致） |
| `backend/app/routers/ask.py` | 完成 | `full_context` 行为不变；超阈值且开关开启 → 调 `retrieve`；`mode` 追加 `hybrid`，追加 `retrieval` 字段（仅 hybrid/降级路径）；引用校验 `_keep_known_sources`、锚点补入、`memory_hint`、台账 `record_ask` 均保持；无命中不调 LLM；任何检索异常不 500 |
| `backend/tests/test_hybrid_retrieval.py` | 完成 | 24 个用例：RRF、平局/确定性、Candidate 形状、page 推导、组合文本、rerank 截断 1200、limit 上限、作用域、FTS 口径对齐、各检索路径、ask 集成 |
| `backend/tests/test_retrieval_fallback.py` | 完成 | 13 个用例：embedding/rerank 故障矩阵（429/5xx/超时/坏 JSON/无 Key）、无命中诚实拒答、开关关闭、重试退避与熔断快速失败、内部异常降级、FTS 也异常 |
| 真实指标评测 | 完成 | 仓库外脚本 `.stage1_b2_eval/run_b2_eval.py`，300 条全量跑完，0 失败/0 重试 |

---

## 2. 修改文件清单

- 新增 `backend/app/services/embeddings.py`
- 新增 `backend/app/services/retrieval.py`
- 修改 `backend/app/services/search.py`（仅追加共用 FTS 函数，不动既有函数）
- 修改 `backend/app/routers/ask.py`
- 新增 `backend/tests/test_hybrid_retrieval.py`
- 新增 `backend/tests/test_retrieval_fallback.py`
- 新增 `docs/stage1/B2_hybrid_retrieval.md`

未触碰：`config.py`、`models.py`、`db.py`、`main.py`、`worker.py`、`routers/tasks.py`、`llm.py`、`agent/**`、`check/**`、`frontend/**`、`engine/**`、阶段0 证据、`.env` / `.env.example`、`conftest.py`、受保护文件。

---

## 3. 接口与语义

### 3.1 `retrieval.retrieve`

```python
retrieve(db: Session, *, user_id: int, task_id: int, query: str,
         limit: int | None = None, requested: str = "auto") -> RetrievalResult
```

- `requested ∈ {auto, hybrid, fts}`；非法值抛 `ValueError`。
- `limit`：未传时取 `settings.docwise_stage1_hybrid_top_n`（默认 8），显式传入时限制在 `[1, 20]`。
- `used ∈ {hybrid_rerank, hybrid_rrf, fts}`（`full_context` 由 `ask` 自行产生，不经过 `retrieve`）。
- `stages`：仅记录实际执行过的阶段 `{name, ok, n_in, n_out, ms}`；未执行的阶段不伪造。
- `scores` / `ranks`：缺失键表示该阶段未参与（例如仅 Dense 命中的候选没有 `fts` 键；rerank 失败时没有 `rerank` 键）；不混比不同阶段原始分。
- 排序：
  - rerank 成功 → `rerank` 降序；
  - rerank 失败 → `rrf` 降序；
  - 仅 FTS → FTS 原始顺序（bm25 升序）；
  - 同分平局统一 `(task_id, block_id)` 升序。
- 候选文本：`combined = text + "\n" + translated`（空值跳过、两侧 strip）；rerank 单块截断 ≤ 1200 字符；Dense 侧对整篇任务块做嵌入（缓存）。
- `source_channel` 按契约 §1.4 推导：`layout.source` 优先 → `task.text_source == "ocr"` → `is_native_pair`（native）→ `engine`。
- `page`：`^p(\d+)_b\d+$` → 页序 + 1；解析不出为 `None`（不编页码）。

### 3.2 降级矩阵

| 故障 | 行为 | `used` | `degraded` | `fallback_reason` / `error` |
|---|---|---|---|---|
| 开关关闭 | FTS5-only（`ask` 直接走旧路径，不调 `retrieve`；直接调 `retrieve` 也 FTS-only） | `fts` | `false` | `null` |
| embedding 429 | 回退 FTS5-only | `fts` | `true` | `embedding_rate_limited` |
| embedding 5xx / 坏 JSON / 结构或维度不符 | 回退 FTS5-only | `fts` | `true` | `embedding_unavailable` |
| embedding 超时 | 回退 FTS5-only | `fts` | `true` | `embedding_timeout` |
| embedding 无 Key / 无 base_url | 回退 FTS5-only（不发 HTTP） | `fts` | `true` | `embedding_config_missing` |
| rerank 429 | 回退 RRF 顺序 | `hybrid_rrf` | `true` | `rerank_rate_limited` |
| rerank 5xx / 坏 JSON / 结构不符 | 回退 RRF 顺序 | `hybrid_rrf` | `true` | `rerank_unavailable` |
| rerank 超时 | 回退 RRF 顺序 | `hybrid_rrf` | `true` | `rerank_timeout` |
| rerank 无 Key | 回退 RRF 顺序（不发 HTTP） | `hybrid_rrf` | `true` | `rerank_config_missing` |
| FTS 无命中且 embedding 失败 | 不调 LLM，返回 `_HONEST_NO_HIT`、`source_block_ids=[]`、`mode="fts"`、`retrieval.degraded=true` | `fts` | `true` | 对应 `embedding_*` |
| 连续失败 ≥3 次（同一 provider+kind） | 熔断 30s 内快速失败（0 次 HTTP），按上表降级 | 按上 | `true` | 最近错误码 |
| `retrieve` 内部异常（`ask` 捕获） | 降级走旧 FTS5；若 FTS5 也异常 → 诚实无命中，不抛栈 | `fts` | `true` | `hybrid_unavailable` / `fts_unavailable` |

- 重试：仅 429 / 5xx / 超时；指数退避 `0.5s → 1.0s`，最多 2 次重试；坏 JSON、4xx、连接错误不重试。
- 日志：只记 `provider / kind / model / status / elapsed_ms / retries / degraded / code`；不含 Key、请求头、正文。
- 向量缓存：进程内 LRU 上限 512 条（可用 `DOCWISE_STAGE1_HYBRID_CACHE_MAX` 覆盖），键为 `(model, sha256(text))`；可选磁盘目录 `DOCWISE_STAGE1_HYBRID_CACHE_DIR`（未设则只用内存）；仅成功向量入缓存。

### 3.3 `POST /api/tasks/{task_id}/ask` 变更

- `mode` 枚举追加 `hybrid`：
  - `full_context`：低于阈值，行为与现网一致（不带 `retrieval`）；
  - `hybrid`：实际走到 `hybrid_rerank` / `hybrid_rrf`；
  - `fts`：开关关闭、embedding 失败回退 FTS、或检索无命中。
- 追加可选字段 `retrieval`：`{requested, used, degraded, fallback_reason, stages, error}`（仅混合路径/降级路径出现；不暴露 `scores` / 内部候选）。
- `source_block_ids` 仍经 `_keep_known_sources` 过滤（只保留真实存在且进入上下文的块）；锚点块（`focus_block_ids`）仍补入上下文并传递 `focus_block_ids`；`memory_hint`、`record_ask` 台账不变。
- 无命中不调模型，返回 `_HONEST_NO_HIT`、`source_block_ids=[]`。
- 不新增端点（契约闸：86 个端点不变）。

### 3.4 最小合理决定（契约未写死处）

1. `limit` 默认参数用 `None` 表示"取 `settings.docwise_stage1_hybrid_top_n`"，显式值上限 20（与契约"默认 top_n 或 8、上限 20"一致）。
2. LIKE 兜底命中没有 bm25 原始分，`scores.fts` 记 `0.0` 占位，排序按 `(task_id, block_id)` 升序；trigram 命中按 `bm25 ASC, task_id, block_id ASC`（比 0.4 的裸 `ORDER BY bm25` 多一层确定性平局键，整体指标略升）。
3. `fallback_reason` 与 `error` 均为错误码字符串（无敏感细节）；未降级时两者均为 `null`。
4. 空查询 / 任务不可访问（非本人、已删除、已归档）：不调用外部服务，返回空 items 的 FTS-only 结果（`used="fts"`, `degraded=false`）。
5. 候选为空（FTS 与 Dense 都无候选）时不调用 rerank，`stages` 中 rerank 记 `ok=true, n_in=0, n_out=0`，`used="hybrid_rerank"`；`ask` 侧无命中仍按契约返回 `mode="fts"` 与诚实拒答。
6. `embeddings.embed_texts` 返回 L2 归一化后的向量；`retrieval` 侧仍做一次防御性归一化（兼容测试 mock）。
7. 熔断阈值/冷却为模块常量（3 次 / 30s），未新增配置项（不改 `config.py`）。

---

## 4. 测试与验证

### 4.1 命令与结果

```bash
cd .stage1_worktrees/b2-hybrid/backend
<主仓>/backend/.venv/Scripts/python.exe -m ruff check .
# All checks passed!

<主仓>/backend/.venv/Scripts/python.exe scripts/check_contract.py
# 契约闸：通过  锚点 86 个全部在 / 待实现 0 个 / 代码里共 86 个 = 声明的 86 个

<主仓>/backend/.venv/Scripts/python.exe -m pytest -q tests/test_hybrid_retrieval.py tests/test_retrieval_fallback.py
# 37 passed

<主仓>/backend/.venv/Scripts/python.exe -m pytest -q \
  tests/test_hybrid_retrieval.py tests/test_retrieval_fallback.py \
  tests/test_ask.py tests/test_contract.py tests/test_agent_skills_read.py
# 59 passed

<主仓>/backend/.venv/Scripts/python.exe -m pytest -q \
  -p no:cacheprovider --basetemp="<仓库外临时目录>"
# 792 passed, 2 warnings（全量后端回归；仅用仓库外 basetemp 规避沙箱对系统临时目录清理的拦截）
```

> 注：`pytest` 默认会在系统临时目录 `pytest-of-*` 做垃圾清理，本次环境沙箱拦截了该批量删除；改用仓库外 `--basetemp` 后全量 792 条全部通过，不涉及代码改动。

### 4.2 故障测试证据（`test_retrieval_fallback.py`）

- embedding 429/5xx/超时/坏 JSON：分别断言 `used="fts"`, `degraded=true`, `fallback_reason` 为 `embedding_rate_limited` / `embedding_unavailable` / `embedding_timeout` / `embedding_unavailable`；429/5xx/超时 3 次 HTTP 尝试（1+2 重试）、2 次退避，坏 JSON 仅 1 次尝试不重试；`stages` 中 `dense.ok=false`；候选仅含 `fts` 分；缓存不写入失败结果。
- embedding 无 Key：0 次 HTTP，`embedding_config_missing`。
- rerank 429/5xx/超时/坏 JSON：`used="hybrid_rrf"`, `degraded=true`, 对应 `rerank_*`；候选不含 `rerank` 键；按 `rrf` 降序。
- 重试/熔断：embedding 连续 3 次失败后熔断，第 4 次调用 0 次 HTTP 快速失败；`_sleep` 被 monkeypatch，无真实 sleep；重置熔断后恢复成功；rerank 熔断同样验证。
- 无命中 + embedding 失败：`TestClient` 调 `/ask` 返回 200，`answer=_HONEST_NO_HIT`、`source_block_ids=[]`、`mode="fts"`、`retrieval.degraded=true`，`answer_question` 断言未调用。
- 开关关闭：`/ask` 走旧 FTS 路径，响应不含 `retrieval`。
- 内部异常：`retrieve` 抛异常 → 降级旧 FTS（`fallback_reason="hybrid_unavailable"`）；FTS 也抛异常 → 200 诚实无命中（`fallback_reason="fts_unavailable"`），不调 LLM。
- 日志/异常脱敏：测试中断言 fake Key 不出现在日志、`error`、`fallback_reason` 中。

---

## 5. 指标对比（同语料 / 同金标 / 同指标）

> ⚠️ **重要前提**：评测语料为阶段0 的 **15 篇文档 / 1399 个块**（其中 11 篇来自本地生产 `task_blocks`，4 篇 D5/D7/D14/D15 由源文本补齐），金标为 **300 条页级金标**（`evals/stage0/02_eval_set_samples.jsonl`，页 = 文档+人读页码集合）。**这不是生产全库规模**，以下数字仅用于同语料方法对比，**不得表述为生产准确率**。

- 评测脚本（仓库外，不提交分支）：`D:/新建文件夹/docwise-web项目/.stage1_b2_eval/run_b2_eval.py`
- 命令：`python run_b2_eval.py --workers 3 --tag full`
- 结果文件（仓库外）：`D:/新建文件夹/docwise-web项目/.stage1_b2_eval/out/metrics_b2_full_20261224_235719.json`（另有 `per_query_*.jsonl`）
- 探针：`--probe 3 --workers 1 --tag probe`（`out/metrics_b2_probe_20261224_235639.json`，3 条真实调用成功，0 失败）
- Key 处理：从主仓 `backend/.env` 只读加载 `SILICONFLOW_API_KEY` 到进程环境变量，不打印、不写入任何文件；向量磁盘缓存目录在仓库外 `.stage1_b2_eval/cache`。
- 全量真实调用统计：embedding 343 次（44 次文档批量 1399 块 + 299 次查询，1 次查询命中缓存），183,484 tokens；rerank 300 次，647,908 tokens；**0 次重试、0 次失败、0 条降级**；DeepSeek 0 次。

### 5.1 总览（300 条）

| 方法 | R@1 | R@3 | R@5 | R@8 | MRR@5 | nDCG@5 |
|---|---|---|---|---|---|---|
| FTS5-only（0.4 基线口径） | 0.4456 | 0.7122 | 0.7794 | 0.8144 | 0.6143 | 0.6470 |
| FTS5-only（本实现 `retrieve(requested="fts")`） | 0.4456 | 0.7206 | 0.7844 | 0.8161 | 0.6181 | 0.6508 |
| 本实现 `hybrid_rrf` | 0.6022 | 0.8378 | 0.9078 | 0.9211 | 0.7619 | 0.7904 |
| 本实现 `hybrid_rerank`（真实 bge-m3 + bge-reranker-v2-m3） | **0.7317** | **0.8883** | **0.9339** | **0.9406** | **0.8495** | **0.8619** |
| 参考：0.5 PoC `doc hybrid_rerank`（同语料） | 0.7317 | 0.8883 | 0.9372 | 0.9456 | 0.8495 | 0.8634 |

> 与 0.5 PoC 的细微差异来自确定性平局键（`(task_id, block_id)` 升序）与 FTS 排序平局键；`hybrid_rerank` 的 R@5 相差 0.0033（1 条样本的页排序差异），MRR@5 完全一致。与 0.4 FTS 基线的差异同样来自平局排序键，token/召回口径未变。

### 5.2 分题型（T1–T8）R@5 / MRR@5 / nDCG@5

| 题型 | n | FTS5-only（0.4） | FTS5-only（本实现） | hybrid_rrf | hybrid_rerank |
|---|---|---|---|---|---|
| T1 | 40 | 0.9500 / 0.7154 / 0.7729 | 0.9500 / 0.7154 / 0.7729 | 1.0000 / 0.7875 / 0.8382 | 1.0000 / 0.9208 / 0.9383 |
| T2 | 50 | 0.8400 / 0.7003 / 0.7308 | 0.8400 / 0.7003 / 0.7308 | 0.9100 / 0.7697 / 0.8006 | 0.9500 / 0.8350 / 0.8603 |
| T3 | 40 | 0.5500 / 0.3996 / 0.4390 | 0.5750 / 0.4154 / 0.4576 | 0.9000 / 0.6842 / 0.7388 | 0.9500 / 0.7975 / 0.8319 |
| T4 | 40 | 0.8000 / 0.3896 / 0.4947 | 0.8000 / 0.3896 / 0.4947 | 0.9000 / 0.7350 / 0.7763 | 0.9000 / 0.8625 / 0.8723 |
| T5 | 40 | 0.7500 / 0.5892 / 0.6290 | 0.7500 / 0.5892 / 0.6290 | 0.8750 / 0.6696 / 0.7216 | 0.9750 / 0.8958 / 0.9164 |
| T6 | 30 | 0.7278 / 0.8083 / 0.7052 | 0.7444 / 0.8250 / 0.7181 | 0.9056 / 0.9361 / 0.8574 | 0.8556 / 0.8778 / 0.8022 |
| T7 | 30 | 0.9000 / 0.7511 / 0.7914 | 0.9000 / 0.7511 / 0.7914 | 0.9556 / 0.8067 / 0.8437 | 1.0000 / 0.9011 / 0.9229 |
| T8 | 30 | 0.7000 / 0.6250 / 0.6414 | 0.7000 / 0.6250 / 0.6414 | 0.8000 / 0.7583 / 0.7687 | 0.8000 / 0.6889 / 0.7148 |

观察：hybrid_rerank 相对 FTS5 在全部题型 R@5 均提升或持平（T6 为 0.8556 > 0.7444）；相对 `hybrid_rrf`，T1/T2/T3/T4/T5/T7 提升，**T6、T8 出现回退**（T6 R@5 0.9056→0.8556、MRR@5 0.9361→0.8778；T8 R@5 持平 0.8000、MRR@5 0.7583→0.6889）。全量 300 条中 31 条 rerank 的 MRR@5 低于 RRF（其中 73 条高于 RRF，其余持平）。

### 5.3 失败/回退样例

- 真实调用失败：**0 条**（全量 300 条无 429/5xx/超时/坏 JSON，无降级回退）。
- 质量回退样例（rerank 相对 RRF 排序变差，非故障降级）：
  - `S02-224`（T6）：RRF R@5=1.0 / MRR@5=1.0 → rerank R@5=1.0 / MRR@5=0.25（金标页仍在前 5，但排到第 4 位）；
  - `S02-011`（T2）：RRF MRR@5=1.0 → rerank 0.3333（R@5 均 1.0）；
  - `S02-116`（T3）：RRF MRR@5=1.0 → rerank 0.3333（R@5 均 1.0）；
  - `S02-232`（T6）、`S02-297`（T8）：RRF MRR@5=1.0 → rerank 0.3333（R@5 均 1.0）。
- 结论：rerank 对 MRR@5 整体提升显著（0.7619 → 0.8495），但存在少量"金标仍在 top5、排序靠后"的样例；后续如需可评估对 T6/T8 的题型加权或 rerank 分数校准，不在本次冻结范围。

---

## 6. 性能与资源

### 6.1 各阶段耗时（全量 300 条，来自 `hybrid_rerank` 实际调用；含 3 并发评测的排队影响）

| 阶段 | n | avg (ms) | p50 (ms) | p95 (ms) | max (ms) | 合计 (s) |
|---|---|---|---|---|---|---|
| fts | 300 | 3.45 | 1.09 | 8.89 | 160.25 | 1.03 |
| dense | 300 | 114.82 | 40.91 | 460.70 | 1388.04 | 34.44 |
| rrf | 300 | 0.02 | 0.02 | 0.05 | 0.34 | 0.01 |
| rerank | 300 | 306.99 | 292.64 | 447.50 | 985.78 | 92.10 |

- `hybrid_rerank` 端到端（单条）：avg 436.78ms / p50 367.37ms / p95 990.98ms / max 1669.93ms。
- `hybrid_rrf`（rerank 强制失败桩）：avg 439.37ms / p50 326.90ms / p95 1356.10ms（含首次查询 embedding HTTP 调用）。
- 纯 FTS5-only：avg 3.13ms / 合计 0.94s。
- 说明：dense 阶段在评测中查询向量多命中内存/磁盘缓存（p50 40.9ms 为纯 Python 归一化+余弦，约 93 块/篇）；p95 偏高来自 LRU 512 上限下切换文档时从磁盘缓存读回向量；生产不设磁盘缓存时，缓存未命中的代价是 1 次查询 embedding HTTP 调用（约 150–300ms）+ 冷启动文档块批量嵌入（每 32 块 1 次）。rerank 为真实网络调用（300 次、0 重试、0 失败）。

### 6.2 调用量与缓存

- embedding：343 次 HTTP（44 次文档批量 + 299 次查询；1399 块首次批量嵌入 25.9s），183,484 tokens；缓存命中 75,970 次、未命中 1,699 次（= 1399 块 + 300 查询）。
- rerank：300 次 HTTP，647,908 tokens（平均约 2,160 tokens/次，16 候选 × ≤1200 字符截断）。
- LRU 上限：默认 512 条向量；每条 1024 维 Python float 列表约占 32KB（8B 指针 + 24B float），512 条约 **16–17MB** 上限；单篇文献（约 100 块）向量约 3MB，可常驻。磁盘缓存仅在显式设置 `DOCWISE_STAGE1_HYBRID_CACHE_DIR` 时启用，每条约 15KB JSON。
- 候选数量：RRF / rerank 平均返回 7.98 条（top_n=8；单篇文献块数多时 union 最多 16）。
- 熔断/重试：本次真实调用 0 次重试、0 次熔断。

---

## 7. 已知问题与限制

1. **指标适用范围**：所有数字来自 15 文档 / 1399 块实验语料与 300 条页级金标，非生产全库；生产全库规模、真实用户问题分布下的效果需上线后另行评估。
2. **T6/T8 的 rerank 回退**：如上 5.2/5.3，rerank 并非对每条都优于 RRF（31/300 条 MRR 下降）。
3. **无相似度阈值**：Dense 阶段始终返回 top_n 候选（与 0.5 口径一致），因此 hybrid 成功时几乎不会出现"空候选"；"无命中"主要发生在 embedding 失败回退 FTS 且 FTS 无命中时，符合契约降级矩阵。
4. **单进程缓存**：LRU 为进程内缓存，多 worker/重启后需重新嵌入；可通过 `DOCWISE_STAGE1_HYBRID_CACHE_DIR` 持久化到仓库外目录（本次评测使用，生产默认不设）。
5. **磁盘缓存读回延迟**：开启磁盘缓存且 LRU 淘汰后，读回 1024 维 JSON 约需数百毫秒（见 dense p95）；生产默认只用内存 LRU，单篇热问不受影响。
6. **评测并发**：评测为缩短时间使用 3 并发，生产 `retrieve` 为同步单请求；并发下阶段耗时含排队抖动，p50 更能代表单请求耗时。
7. **超时配置**：默认 10s（契约预置）；本次 300 次 rerank 实际最大 986ms，未触发超时。若未来网络波动导致超时，会按契约降级为 `hybrid_rrf` 并记录 `rerank_timeout`。
8. **`requested="hybrid"` 且开关关闭**：按"开关关闭不得引入关不掉的路径"原则仍走 FTS-only（`degraded=false`），不强行调用外部服务。
9. **`ask` 对归档任务**：`retrieve` 按契约排除归档/删除任务；开关开启时对已归档任务提问会得到无命中诚实拒答（开关关闭时旧 FTS 路径行为不变）。这是契约作用域要求的直接结果，如需对归档任务继续问答需 A 裁决调整作用域。

---

## 8. 回滚方法

- **开关回退（首选）**：保持 `DOCWISE_STAGE1_HYBRID_RETRIEVAL=false`（默认即 false）；关闭后 `ask` 完全走现网 FTS 路径，响应与现网一致（不带 `retrieval`），不发起任何 SiliconFlow 请求。
- **代码回退**：`git revert <本模块提交>`；本次零 schema 变更、零迁移，无数据清理需求。
- **缓存清理**：内存 LRU 随进程退出清空；若设置过外部缓存目录，删除该目录即可（不在仓库内）。

---

## 9. 是否需要负责人决策

- 无需新增付费调用审批：DeepSeek 0 次；SiliconFlow 按负责人口径属免费资源，本次全量评测共 643 次调用、831,392 tokens，已记录调用量。
- 需 A 在集成时确认：是否在验收通过后将 `DOCWISE_STAGE1_HYBRID_RETRIEVAL` 默认值打开（本分支保持默认 `false`，未改 `config.py`）；以及上述"归档任务问答作用域"是否需要调整。
