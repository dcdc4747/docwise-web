# A-W4.7-5 C 返工集成 + 隔离语料重建 + 新语料 shadow 复核交付单（A，2026-12-26）

- 任务：核验 C-W4.7-1 → 合并进集成分支 → 隔离副本新语料重建 → 金标重映射 → 新语料 shadow 复核 → 按门槛决定是否进 12 题 A/B
- 集成分支：`refactor/weknora-agent-integration`（未合 main）
- **集成 HEAD（本交付单前）：`a0dc45bdeadb87c77cd14ddf6529beb233840cac`**（C 修复合并提交；已推 origin+gitee）
- 外部调用：**DeepSeek 0 POST / 0 tokens**（未跑 12 题 A/B）；免费 BGE：embedding HTTP 64 次 / 255,275 tokens、rerank 652 次 / 1,542,833 tokens（新语料 shadow 一次）；glm-4v-flash 0
- 子 Agent：0
- 未合并 main、未迁主库、未切默认开关、未删数据、未动 `test_agent_core.py`/`style.css`/`engine/**`/翻译 OCR

## 1. 远端核验与 C 修复集成

- 核验一致：集成分支 `0e2a4be`（origin+gitee）；C 分支 `8c76d6f810c88d6fb96d77e1af4384d21f804941`（origin+gitee）；父链 `8c76d6f → eadb0d2 → 0e2a4be`。
- C 改动文件（均在 C 独占解析文件内）：`backend/app/decouple/parsers/docx_parser.py`、`markdown_v2.py`、`stage1_adapter.py`、`backend/app/services/structured_parser.py`、新增 `tests/test_weknora_c_w4_7_1_sanitize.py`、`docs/weknora/C_W4_7_1_delivery.md`；未动受保护文件/engine/翻译 OCR/共享/worker。
- 合并方式：`git merge --no-ff refactor/weknora-parser` → **`a0dc45b`**，无冲突；已推 origin+gitee。
- 集成后门禁（真实输出）：
  - **后端全量：1654 passed**（1650 + C 新增 4；214.30s）
  - `ruff check app tests`：**All checks passed**
  - 契约闸：**通过，103 = 103 = 103**
  - 泄漏扫描：**866 文件，0 命中**
  - 主库 `docwise.db` 前 16 位 `26faf405e192f157` 未变；默认开关相对 `01b5504` 仍仅 `docwise_qa_answer_max_tokens` 2000→2400（无开关变化）

## 2. 隔离评测副本语料重建（只动隔离副本，未写主库）

- 源（只读）：`.w2_a_verify/eval_db_1399_a.db`（sha256 `2dc3c362…`）、`eval_db_tables_a.db`（`592b055d…`）。
- 目标（全新复制，位于仓库外）：`.weknora_w4_eval/w47_corpus/eval_db_1399_w47corpus.db`（重建后 sha256 前 16 位 `fe82f36bad32b7b8`）、`eval_db_tables_w47corpus.db`（`3a94529e079cf380`）。
- 源 PDF：按 eval set `doc_sha256` 在 `test_samples/` + `docwise-web/backend/data/uploads/` 匹配，**15/15 命中**；`DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON` 指向主仓只读 `engine/.venv`。
- 重建结果（两副本一致）：**15/15 ok，blocks 2490，formulas 105，tables 70，chunks 1882，orphaned 0，errors 0**；旧语料为 1218/1232 chunks。
- 逐文档变化（blocks / formulas / tables / chunks，旧→新）：
  - D1 212→480 / 0→82 / 0→0 / 193→351；D2 183→269 / 0→1 / 0→0 / 147→201；D3 180→314 / 0→1 / 15→31 / 230→321；**D4 108→210 / 0→0 / 0→2 / 134→166**；D5 140→353 / 0→12 / 1→37 / 141→301；D6 41→37 / 39；D7 21→178 / 0→8 / 21→91；D8 12→92 / 0→1 / 17→45；D9 46→42 / 35→40；D10 72→65 / 36→49；D11 110→96 / 117→102；D12 20→22 / 17→18；D13 257→250 / 88→116；D14 9→54 / 9→28；D15 5→28 / 5→14。
- D4 / D1 复现：
  - D4 整篇 11 页 **ok**（210 blocks、2 表、0 公式；表 7×14 与 5×4 已持久化）；Table 1 表体含 `Ours 23.38 / 28.86 / 20.68 / 26.94 …`，Table 3 含 `A6 24.43`、`Ours 26.46`。
  - D1 p2 公式块（`p1_b7/p1_b12/p1_b13/p1_b15/p1_b16` 等）LaTeX/原文保留；全库 1882 chunks 扫描控制符/孤立代理字符 **0 命中**。
- **发现的解析层元数据缺口（如实记录，非本次修改范围）**：
  1. D4 Table 1/3 表体正确重建，但 `table_number`/`caption` 为 None（`parse_table_caption_info` 未识别 `Table 1.` 点号表题，且 D4 表题块 `caption` 未绑定到表）；
  2. D3 新语料 18 个表块中仅 1 个（A.1）有 `table_number`；E.5–E.8 表体存在但 `table_number=None`（表题块为 `body`、同页多表未绑定），仅生成了有表号无表体的最小表对象；
  3. 因此 `table_number` 口径的串表检测在新语料上大幅弱化（大量表块 table_number 为 None）。

## 3. 金标重映射（page + anchor_quote；只读新副本）

- 脚本：`.weknora_w4_eval/remap_w47_gold.py`；输出 `w47_corpus/gold_remap_w47corpus.json`、`w47_corpus/table_recheck_w47corpus.json`。
- 300 题：**gold page 覆盖 300/300**；`anchor_quote` 在新块中 exact/prefix 命中 **178/300（59.3%）**（未命中主要为公式/数学字体 Unicode 与跨块 anchor，不影响 shadow 的页级金标口径）；逐题保留 old→new block_ids 映射。
- 表格 26 题：**26/26 映射成功**（A.1 → 新 A.1 表块 chunk_key；E.5–E.8 → 新 D3 page22 `p21_t0..t3` 对应表块 chunk_key）；但其中 25 题的预期表块 `table_number=None`（见 §2 缺口）。

## 4. 新语料 shadow 复核（一次，免费 BGE）

- 命令：`run_w4_shadow_eval_w47.py --workers 3 --tag w47corpus_1`（同口径 300 题 + 26 表格 + legacy 对照；`W47_TABLE_RECHECK` 指向重映射表）；输出 `out/w4a1_eval_w47corpus_1_20261226_075826.json`。
- 结果：
  - `chunks_auto` R@1 0.7717 / R@3 0.9361 / **R@5 0.9489（≥0.9472，达标）** / R@8 0.9539 / MRR@5 0.8908 / nDCG@5 0.8994；degraded 0.0
  - 确定性：`chunks_fts 0.8067`、`chunks_auto_rrf 0.9144`；legacy_auto R@5 0.9339
  - 表格 26 题：**expected_in_top8 24/26（未达 26/26）**，expected_in_top2 14/26，mean_rank 3.12，**漏 2 题**：`S02-010`（E.5，预期表块未进 top8，top 中出现同页其他 E 表）、`S02-165`（E.7，预期表块 chunk 未命中，同页 E 表混排）；`contamination_rows=0` 但受 §2 表号缺失影响该指标弱化；degraded 0
  - 免费调用：embedding HTTP 64 次 / 255,275 tokens（新语料缓存 miss 1909 条）；rerank 652 次 / 1,542,833 tokens（重试 0）；DeepSeek 0

## 5. 门槛判定：**不达标，停在 DeepSeek 之前（未跑 12 题 A/B）**

- 门槛要求：R@5 ≥0.9472、表格 26/26 串表 0。本次：R@5 0.9489 达标；**表格 24/26 不达标**；且表号缺失导致串表检测口径弱化。
- 按开工令“**不达标就停在 DeepSeek 之前汇报，不要烧题**”：
  - **未启动 12 题 A/B（DeepSeek POST 0 / tokens 0）**；
  - 单变量核对（步骤 5）与 12 题对照（步骤 6）均未执行；20 题/300 题未执行。
- 建议修复方向（需 C 侧，A 不越权改解析文件）：
  1. `parse_table_caption_info` 支持 `Table 1.`（点号）表题；
  2. 表题绑定不依赖 `block_type=="caption"`（D3 表题为 body）并支持同页多表按 y 顺序绑定表题/表号；
  3. 让新语料表块正确携带 `table_number`/`caption`，再做隔离副本重建 + 金标重映射 + shadow 复核；待表格 26/26 且串表口径可验证后再开 12 题 A/B。

## 6. 限制与回滚

- 本次新语料 shadow 只在隔离副本（`.weknora_w4_eval/w47_corpus/`）；旧语料集成副本（`eval_db_1399_w47int.db` 等）与主库未动；主库哈希未变。
- 金标 anchor 重映射 59.3% 未全量映射（数学公式字体差异/跨块）；shadow 采用页级金标不受影响，表格 expected_body 已 26/26 映射到新 chunk_key。
- 回滚：集成分支 `a0dc45b` 为 C 修复合并提交，可 `git revert -m 1 a0dc45b` 回 `0e2a4be`；删除 `.weknora_w4_eval/w47_corpus/` 即丢弃隔离副本；C 修复可 `git revert eadb0d2`；无 schema/迁移/默认开关变更。
