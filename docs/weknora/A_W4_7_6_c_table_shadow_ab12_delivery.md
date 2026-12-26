# A-W4.7-6 C 表题绑定集成 + 新语料 shadow + 12 题 A/B 交付单（A，2026-12-26）

- 任务：核验 C-W4.7-2 → 合并 → 隔离副本重建 → 金标重映射 → shadow 复核 → 单变量核对 → 12 题 A/B（硬上限 48 POST / 60,000 tokens）
- 集成分支：`refactor/weknora-agent-integration`（未合 main）
- **集成 HEAD（本交付单前）：`3a1dcc1791cc471f8530f6df475859d5b290d0eb`**（C-W4.7-2 合并提交；已推 origin+gitee）
- 外部调用：
  - DeepSeek：**46 POST / 53,922 tokens**（总上限 48 POST / 60,000；control 24 POST / 23,925 tokens；treatment 22 POST / 29,997 tokens，**treatment 在 11/12 题后因 token 预留闸停止**）
  - 免费 BGE：新语料 shadow 1 次：embedding HTTP 1 次 / 95 tokens、rerank 652 次 / 1,493,957 tokens；12 题 A/B：embedding HTTP 1 次 / 92 tokens、rerank 25 次 / 44,108 tokens；glm-4v-flash 0
- 子 Agent：0
- 未合并 main、未迁主库、未切默认开关、未删数据、未动 `test_agent_core.py`/`style.css`/`engine/**`/翻译 OCR

## 1. C 修复核验与集成

- 远端核验：集成原 HEAD `2c3363d`、C 分支 `2016950bd08679576269c43d579f4081664ff667`（origin+gitee 一致）；父链 `2016950 → 53fdc1a → 2c3363d`；改动仅 `backend/app/decouple/parsers/table_extractor.py`、`stage1_adapter.py`、新增 `tests/test_weknora_c_w4_7_2_table_caption.py`、C 交付单。
- 合并：`git merge --no-ff refactor/weknora-parser` → **`3a1dcc1`**，无冲突；已推 origin+gitee。
- 集成门禁（真实输出）：
  - 后端全量：**1660 passed**（1654 + C 新增 6；286.77s）
  - `ruff check app tests`：**All checks passed**；契约闸 **103=103=103**；泄漏扫描 **869 文件 0 命中**
  - 主库 `docwise.db` 前 16 位 `26faf405e192f157` 未变；默认开关相对 `01b5504` 仍仅 `docwise_qa_answer_max_tokens` 2000→2400；受保护两文件与 main diff 为空

## 2. 隔离副本重建（`.weknora_w4_eval/w47_corpus2/`，不动主库/旧副本）

- 源只读：`.w2_a_verify/eval_db_1399_a.db`（`2dc3c362…`）、`eval_db_tables_a.db`（`592b055d…`）；目标为全新复制；源 PDF 15/15 命中。
- 重建结果：**15/15 ok，blocks 2490，formulas 105，tables 54，chunks 1883，orphaned 0，errors 0**（上轮 70 表 → 54 表：误检表/重复表减少，真实表绑定完成）。
- D3 / D4 表号绑定实测：
  - D3 18 个表块中 **16 个有 table_number**（仅 p4/p9 图内误检保持 None）；E.1–E.8、E.10–E.12、E.14–E.15 均有 `table_number`/`caption`/`caption_block_id`，**E.5（S02-010）与 E.7（S02-165）表块已带表号并带表题 caption chunk**；A.1 仍为最小表对象但表块有 A.1 表号；p23/p24 各有一个重复表块被赋 E.8/E.12 表号（残留，见限制）。
  - D4 2 个表对象：`tbl:4:1` 7×14 → `table_number=1`、`caption=Table 1. Quantitative…`、`caption_block_id=p7_b1`；`tbl:4:3` 5×4 → `table_number=3`、`caption=Table 3. Ablation…`、`caption_block_id=p7_b8`；D4 g2 产出 2 个 table chunk（table_number 1/3）+ 表题 caption chunk（Table 1/3 带 table_key/table_number；Table 2 无表体仍 caption 无表号，符合 C 声明限制）。
- D1 p2 公式块保留 LaTeX/原文；全库 1883 chunks 控制符/代理字符扫描 0 命中。

## 3. 金标重映射与 shadow 复核（新语料）

- 金标重映射（`remap_w47_gold.py`，输出 `w47_corpus2/gold_remap_w47corpus2.json`、`table_recheck_w47corpus2.json`）：
  - 300 题：gold page 覆盖 **300/300**；anchor_quote exact/prefix **178/300（59.3%）**（公式/跨块原因未命中，不影响 shadow 页级金标口径）。
  - 表格 26 题：**26/26 映射**；`expected_table_number` 全部非空（E.5 7 题、E.6 6、E.7 6、E.8 6、A.1 1），串表口径可验证；新语料 D3 18 表块中 16 个有表号。
- shadow（`run_w4_shadow_eval_w47.py --tag w47corpus2_1`，输出 `out/w4a1_eval_w47corpus2_1_20261226_083303.json`）：
  - `chunks_auto` R@1 0.7817 / R@3 0.9389 / **R@5 0.9517（≥0.9472 达标）** / R@8 0.9550 / MRR@5 0.8969 / nDCG@5 0.9063；degraded 0
  - 确定性：`chunks_fts 0.8078`、`chunks_auto_rrf 0.9406`；legacy_auto R@5 0.9339
  - 表格 26 题：**expected_in_top8 26/26、expected_in_top2 26/26、mean_rank 1.23（20 题 rank1、6 题 rank2）、contamination_rows 0、degraded 0**；table_number 覆盖 16/18（仅图内误检 2 个 None）
  - 免费调用：embedding HTTP 1 次 / 95 tokens；rerank 652 次 / 1,493,957 tokens（重试 0）
- **门槛全过**：R@5 ≥0.9472；表格 26/26；contamination_rows=0 且串表口径可验证（26 题 expected 表块均有表号）；degraded 0。

## 4. 单变量口径核对（成立）

- 对照臂：临时 worktree `.weknora_worktrees/w47_control`（分支 `w47-control`，提交 `8a8aaaf`），基线 `3a1dcc1`，`git revert` A-W4.7 两个代码提交（`3b3a707`、`115806e`）；实验臂：集成分支 `3a1dcc1`。
- 两臂差异仅 A 独占文件（`llm.py`、`answer_validation.py`、`ask.py`、`context_packer.py`、`qa_trace.py`、`config.py`（max_tokens 2000 vs 2400）、`agent/runtime.py`、`routers/agent.py`），共 8 文件；C/B/D 代码完全一致。
- 语料/证据基线：两臂均从同一新语料副本 `w47_corpus2/eval_db_tables_w47corpus2.db`（sha256 `c750d2a3172ba2d8d9215dba58a9db226644f09aa1497184ed16eb7064773acc`）各自复制临时库；模型 `deepseek-flash`、判定 RUBRIC/温度 0/thinking disabled/json_object、检索 top_n=8/rrf_k=60、context 12000/item 4000/relations 6/json_mode/trace_enabled=False/json_repair=True 均一致；仅 A 侧问答变量不同。
- trace：两臂均 `debug=true`，完成题 `qa_trace` 完整（trace_id/query_analysis/retrieval/context_pack/model/answer/citation_check 全在）；json_status 全 ok；无 429/连续 repair 失败/配置不一致。

## 5. 12 题 A/B 对照结果（按 `W4_7_AB_protocol.md`）

- 题号：`017,064,094,100,104,108,119,144,262,273,278,281`；顺序执行 control → treatment；总硬上限 48 POST / 60,000 tokens。
- **control（回退 A-W4.7）**：12/12 完成；24 POST（12 作答 + 12 判定）/ 23,925 tokens（作答 19,301 / 判定 4,624）；**correct 8 / partial 1 / incorrect 3 → 66.67%**；trace 12/12；免费 rerank 12 次 / 20,311 tokens、embedding HTTP 0。
- **treatment（含 A-W4.7）**：**11/12 完成**（S02-281 未跑）；22 POST（11 作答 + 11 判定）/ 29,997 tokens（作答 25,495 / 判定 4,502）；**correct 7 / partial 1 / incorrect 3（11 题口径 63.64%；12 题计划口径 58.33%）**；trace 11/11；json_status 全 ok；免费 rerank 13 次 / 23,797 tokens、embedding HTTP 1 次 / 92 tokens。
- **停止原因**：`token_cap_reserve_exceeded:29997`（treatment 剩余 token 预算 6,078 < 作答预留 6,500，按协议触闸即停；非 429、非 repair 失败、非 trace 缺失、非配置不一致）。总用量 **46 POST / 53,922 tokens**，未超 48/60,000；未自动扩预算、未重跑已完成题。

### 逐题对比

| 题 | control 判定/状态 | treatment 判定/状态（refusal_reason） | 变化 |
|---|---|---|---|
| S02-017 | correct / answered | correct / answered（none） | 持平 |
| S02-064 | correct / answered | correct / answered（none） | 持平 |
| S02-094 | correct / answered | correct / answered（none） | 持平 |
| S02-100 | correct / partial | correct / partial（none） | 持平 |
| S02-104 | incorrect / insufficient_evidence | incorrect / insufficient_evidence（model_insufficient） | 持平 |
| S02-108 | correct / answered | correct / answered（none） | 持平 |
| S02-119 | incorrect / insufficient_evidence | incorrect / answered（none） | 拒答改作答但仍错 |
| S02-144 | correct / answered | correct / answered（none） | 持平 |
| S02-262 | correct / answered | **partial / answered**（none） | correct→partial（缺英文原词） |
| S02-273 | correct / answered | correct / answered（none） | 持平 |
| S02-278 | incorrect / insufficient_evidence | incorrect / insufficient_evidence（model_insufficient） | 持平 |
| S02-281 | partial / partial | **未运行**（触闸停止） | — |

- 共同完成的 11 题：control 8 correct / 0 partial / 3 incorrect；treatment 7 correct / 1 partial / 3 incorrect（S02-262 由 correct 降 partial；S02-119 由拒答转为作答但仍 incorrect；其余持平）。
- 说明：12 题在新语料 + C/B 修复后，control（W4.6 问答口径）本身已恢复 8/12；A-W4.7 在本组未带来严格正确提升（−1 correct、+1 partial），拒答原因字段在 treatment 生效（104/278=model_insufficient）；未做任何单题特判或调参。

## 6. 限制与待裁决

- treatment 第 12 题 S02-281 未跑（触闸）；如需完成，需负责人/助手授权追加 **≤2 POST / ≤3,000 tokens**（1 作答 + 1 判定），或接受 11/12 结果；本单不自动续跑。
- 新语料残留：D3 p23/p24 各有一个重复表块被赋 E.8/E.12 表号（来自表体跨页/重复块）；D4 Table 2 表体未重建（caption 无表号）；A.1 表对象 n_rows=0（表体块存在但未结构化行）。D4/D5 表题未入表体 Markdown（C 已声明）；公式 LaTeX 为启发式。
- 金标 anchor_quote 重映射 178/300（59.3%）未全量；shadow 使用页级金标与重映射表格 expected_body（chunk_key）不受影响。
- 20 题未跑（等 12 题结果裁决）；300 题锁定等邹州批准。

## 7. 回滚

- 集成合并 `3a1dcc1` 可 `git revert -m 1 3a1dcc1` 回 `2c3363d`；C 实现 `53fdc1a` 可单独 revert；对照臂 worktree `w47_control`（`8a8aaaf`）可删除。
- 新语料仅在 `.weknora_w4_eval/w47_corpus2/`，删除目录即回滚；主库/旧副本未动；无 schema/迁移/默认开关变更。
