# A-W4-2 真实 v2 重建 + shadow 对比报告（2026-12-25）

- 结论：**shadow 门槛未通过（FAIL）** —— 15 文档真实 v2 重建后 `chunks_auto R@5` 三次中位 **0.9267**（门槛 ≥0.9472，g1 基线 0.9472，同轮 `legacy_auto` 0.9339）；表格题 **26/26、串表 0** 通过。已定位根因（跨页短段合并 + 超短段合并 + 长段父块/子窗切分），建议 **立项 B-W4-1** 修复后复跑；未放宽阈值、未挑选单次最优。
- 环境：仓库外副本 `.weknora_w4_eval/`（主库零写入，`docwise.db` sha256 `26faf405…` 未变）；脚本 `rebuild_v2_generations.py`、`run_w4_shadow_eval.py`（沿用 `.w2_a_verify/run_a_verify_eval.py` 口径，仅替换 DB 路径与跳过复制/迁移）。

## 1. 重建结果（15 文档，真实 v2 parse artifact + ChunkerV2 generation）

评测语料是 15 文档 v1 解析快照（`D1–D15`，无 PDF 源文件；`eval_db_1399_a.db` 1399 块 / `eval_db_tables_a.db` 1416 块含 D3 表体补块 17）。重建方法：由现有 `pages/blocks` 经生产 `markdown_v2.build_markdown_v2` 生成 v2 `markdown_doc`（nodes / protected_regions / outline）→ 新 ParseArtifact（version+1, `parse_artifact.v2`, `parser_supports=["markdown_v2"]`）→ `EvidenceBuilder` + `persist_evidence` → `generation.build_generation`（ChunkerV2 `weknora-chunker-2.0.0`，g1 为只读来源 carry，原子激活 `active_generation=g2`）。

| 副本 | g1 块数 | g2 块数 | 结构 | evidence | orphan | warning | integrity |
|---|---|---|---|---|---|---|---|
| `eval_db_1399_v2.db` | 1399 | **1189** | paragraph 1031 / child 157 / table 1 | 1399 新证据 | 0 | 0 | ok |
| `eval_db_tables_v2.db` | 1416 | **1206** | paragraph 1031 / child 157 / table 18 | 1416 新证据 | 0 | 0 | ok |

- 15/15 文档 `active_generation=g2`；v2 块 1189/1206 中仅 1 块无 `evidence_key`（证据匹配率 >99.9%）；无 orphan、无 warning。
- 语料块长分布（1399 块）：<120 字符 721 块、>900 字符 66 块（>1200 34 块）→ 触发大量合并与切窗。
- 已知小缺陷：`eval_db_tables_v2` 中 D3 表 `A.1` 两个表节点（b9001/b9002）各建一块相同整表块（17 表块来自 15 张表，重复块逻辑键 fallback `lk:3:ordinal:table:181`），不影响本次表格 26/26。

## 2. shadow 结果（3 次运行，`w4shadow1/2/3`，同语料同脚本）

| 运行 | 阶段 | R@1 | R@3 | R@5 | MRR@5 | nDCG@5 | degraded |
|---|---|---|---|---|---|---|---|
| #1 | chunks_auto（v2 g2） | 0.7100 | 0.8872 | **0.9267** | 0.8374 | 0.8483 | 0.0 |
| #2 | chunks_auto（v2 g2） | 0.7100 | 0.8872 | **0.9283** | 0.8372 | 0.8491 | 0.0 |
| #3 | chunks_auto（v2 g2） | 0.7100 | 0.8889 | **0.9267** | 0.8374 | 0.8483 | 0.0 |
| 3 次 | legacy_auto（同轮对照） | 0.7283 | 0.885–0.890 | 0.9339 / 0.9339 / 0.9322 | 0.8474–0.8477 | 0.8593–0.8605 | 0.0 |
| 3 次 | chunks_fts（确定性） | 0.5367 | 0.7406 | 0.7894 | 0.6769 | 0.6932 | 0.0 |
| 3 次 | chunks_auto_rrf（强制降级） | 0.5906 | 0.8500 | 0.9089 | 0.7593 | 0.7856 | 1.0 |

- **chunks_auto R@5 中位 = 0.9267 < 0.9472（FAIL，−0.0205）**；确定性阶段 `chunks_fts` 由 g1 的 0.8228 降至 0.7894、`chunks_auto_rrf` 0.9311→0.9089，三次完全一致（非抖动）。
- 逐题对比（vs W3 `w3a_final1` g1）：**10 题变差、1 题变好**；4 题从 1.0→0.0（S02-015 D4p8、S02-202 D3p16、S02-212 D11p3、S02-299 D10p4），多页金标题（T6）如 S02-025/220/236/224/232/265 部分掉出 top5。
- 表格题：3 次均 **26/26、mean_rank 1.00、串表 0、degraded 0**；embedding 缓存 `persisted_all=true`、`candidate_total_sum=6032`、命中 6032、miss 0。
- 免费模型调用量（shadow 3 次）：rerank 3×652=1956 次 / 5,013,369 tokens（每次 1,671,123）；bge-m3 HTTP 0（重建预热阶段 20 次/150,279 tokens 后全缓存命中）；DeepSeek 0、glm-4v-flash 0。

## 3. 根因定位（对照实验，均为仓库外诊断副本、单次运行）

| 变体 | 说明 | g2 块数 | chunks_auto R@5 | 结论 |
|---|---|---|---|---|
| 默认（3 次中位） | `parent_child=true` + `min_paragraph_merge=true` + `chunk_size_max=900` | 1189 | **0.9267** | FAIL |
| A | `parent_child=false`（不合并、不切窗，逐节点块） | 1400 | **0.9489** | 达标（证明 v2 元数据/证据链本身无回归） |
| B | `chunk_size_max=5000`（合并保留、不切窗） | 1034 | 0.9406 | 合并单独造成 ≈−0.008 |
| C | `min_paragraph_merge=false`（切窗保留、不合并） | 1557 | 0.9367 | 切窗单独造成 ≈−0.012 |
| D | 默认 + 父段落块不参与检索（叶子块检索） | — | 0.9311 | 减少重复命中但不足以达标 |
| E | 无合并 + 叶子块检索 | — | 0.9411 | 仍不足 |

- **缺陷 1（明确 bug，B）**：`chunker.py` 短段合并未限制同页——20 个合并块跨页（`heading_path` 为空时"同一章节"跨整篇文档）。合并块 `page` 取首块页，跨页内容被记到前一页：如 D3 p15「Fig. B.1」+ p16「Fig. B.2」合并为 page=15 的块，p16 整页无块（S02-202 1.0→0.0）；D10 p4 页脚与 p5 内容合并（S02-299 1.0→0.0）。破坏页级出处/引用。
- **缺陷 2（B）**：超短段合并（186 个合并块，语料 721 块 <120 字符）把标题行/图注行/页脚等 legacy `body` 块并入邻块，改变 FTS/embedding 粒度（`chunks_fts` −0.033）。
- **缺陷 3（B，设计/检索口径）**：超长段（66 块 >900）切为父段落 + 157 个子窗（`chunk_level=child`），父子同时 active 且都参与检索/rerank；同页重复命中挤占 top8，多页金标题题掉召回；叶子块检索可部分缓解（D 0.9311）但不够。
- **缺陷 4（B，小）**：同 `table_key` 的多个表节点各建一次整表块（A.1 重复块），未按 `emitted_tables` 去重。
- **结论**：只有"逐节点块（不合并、不切窗）"能回到 0.9472 以上；v2 契约默认参数（`chunk_size_max=900`、`min_paragraph_merge=true`、`parent_child=true`）在该语料上必然触发合并/切窗。需 B 修复缺陷 1/3/4 并重新评估合并/切窗策略（是否改默认参数属契约变更，须 A/负责人裁决，不在本报告自行放宽）。

## 4. 立项建议：B-W4-1（待负责人传令）

- **任务**：修复 v2 切块/检索在真实重建语料上的回归，使 shadow 达标。
- **授权文件**：`backend/app/decouple/chunker.py`、`backend/app/decouple/retrieval_backend.py`、`backend/tests/test_weknora_b_w4_*.py`、`docs/weknora/B_W4_1_delivery.md`（不改共享/契约/前端/C/D 文件；不改契约默认值须先经 A 裁决）。
- **要求**：
  1. 短段合并**不得跨页**（同页 + 同章节 + 非保护区；合并块 `page` 与 `evidence_keys` 页面一致）；补测试。
  2. 同 `table_key` 表节点不重复建表块（`emitted_tables` 生效）；补测试。
  3. 长段切窗与父子检索口径：避免父子重复命中挤占 top-k（如检索仅叶子块/父块仅作上下文，或按父块去重；不得改页级出处）；结合合并策略评估，使真实重建语料 `chunks_auto R@5` 恢复 ≥0.9472。
  4. 若需调整 `chunk_size_max`/`min_paragraph_merge`/`parent_child` 等契约默认参数，先向 A 提 proposal（A 裁决并更新契约 §18）。
- **验收**：`rebuild_v2_generations.py` 重建 `.weknora_w4_eval/eval_db_1399_v2.db`/`eval_db_tables_v2.db` 后 shadow 3 次 `chunks_auto R@5` 中位 **≥0.9472**（报区间 + 同轮 `legacy_auto` 对照，不挑单次最优）；表格 26/26 串表 0；无跨页合并/重复表块；后端全量 pytest ≥1531 + 新增、ruff 干净；不改共享/受保护/主库/默认开关；DeepSeek 0。

## 5. A-W4-3 严格评测报量（未执行，等负责人批准）

- 口径：阶段0 300 题严格通过率（对照阶段0 严格 71% 基线），答案 + 判定各 1 次调用（同 `run_ask_baseline.py`/`judge_baseline.py` 口径，模型仅 `deepseek-flash`）。
- 预计调用：**600–620 次**（300 答案 + 300 判定 + 少量重试）；tokens 估算：答案输入按检索上下文（约 4–12k/题）≈1.2–3.7M prompt + 输出 ≈0.11M，判定 ≈0.13M，**合计约 1.5–4.0M tokens**（上界按阶段0基线 3.91M 报）。
- 当前未发起任何 DeepSeek 调用；**等批准后执行**（获批前 A-W4-3 标 `BLOCKED`）。
