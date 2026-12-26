# A-W4.7-9 C 页脚修复集成 + 新语料 shadow + 单臂 20 题交付单（A，2026-12-26）

- 任务：核验集成 C-W4.7-3 → 隔离副本重建（corpus3）→ 104 证据离线验证 → shadow 复核 → 278 视觉裁决 → 门槛全过后跑单臂 treatment 20 题
- 集成分支：`refactor/weknora-agent-integration`（未合 main）
- **集成 HEAD（本交付单前）：`a3abb4881f1633f161387c27d50b5a34648a9dec`**（C-W4.7-3 合并提交；已推 origin+gitee）
- 外部调用：**DeepSeek 40 POST / 70,075 tokens**（仅 20 题，硬上限 40 POST / 80,000，POST 触顶停止）；免费 BGE：embedding HTTP 7 次 / 3,367 tokens、rerank 676 次 / 1,549,219 tokens；glm-4v-flash 0（A 本波未调用；C 交付探针 3 次不计入 A）
- 子 Agent：0
- 未合并 main、未迁主库、未切默认开关、未删数据、未动 `test_agent_core.py`/`style.css`/`engine/**`/翻译 OCR

## 1. C-W4.7-3 核验与集成

- 远端核验：集成原 HEAD `e86f726`、C 分支 `11f33cff2787d107814f01b96edd900a18974775`（origin+gitee 一致）；父链 `11f33cf → a553ab9 → e86f726`；改动仅 `backend/app/services/structured_parser.py`、新增 `tests/test_weknora_c_w4_7_3_margin_metadata.py`、`docs/weknora/C_W4_7_3_delivery.md`。
- 合并：`git merge --no-ff refactor/weknora-parser` → **`a3abb48`**，无冲突；已推 origin+gitee。
- 集成门禁（真实输出）：
  - 后端全量：**1665 passed**（1660 + C 新增 5；290.16s）
  - `ruff`：**All checks passed**；契约闸 **103=103=103**；泄漏扫描 **875 文件 0 命中**
  - 主库 `docwise.db` 前 16 位 `26faf405e192f157` 未变；默认开关相对 `01b5504` 仍仅 `docwise_qa_answer_max_tokens` 2000→2400；受保护两文件与 main diff 为空

## 2. 隔离副本语料重建（`.weknora_w4_eval/w47_corpus3/`，不动主库/旧副本）

- 源只读 `.w2_a_verify/eval_db_1399_a.db` / `eval_db_tables_a.db` 全新复制；源 PDF 15/15 命中。
- 结果：**15/15 ok，blocks 2524（+34 vs corpus2 2490）、formulas 105、tables 54、chunks 1903（+20 vs 1883）、orphaned 0、errors 0**；两副本一致（tables 副本 sha256 前 16 位 `28b1ee607920a84f`）。
- D9 页脚实测：4 个页脚元数据块全部保留为 `block_type=other` 并进入 chunk：
  - p0_b12 `20AALLSPECTRUMIWWW.AALLNET.ORG`（并入 page1 chunk `ev:9:p0_b8`）
  - p1_b8/`p1_b7` 21、p2_b6 22、p3_b15/`p3_b13` 23 均在语料中
- **S02-104 离线验证（不跑 DeepSeek）**：离线复现 `/ask` 解耦链路（stub 模型）实际入上下文 8 块含页脚证据：`p2_b6`（`22AALLSPECTRUM…`，rank1）、`p3_b13`（23）、`p1_b7`（21）、`p0_b8`（含 `20AALLSPECTRUMIWWW.AALLNET.ORG`，rank8）；top8/上下文均拿到起始页证据（20）→ 门槛③通过。免费 BGE：embedding 1 次 / 296 tokens、rerank 1 次 / 2,235 tokens。

## 3. 金标重映射与 shadow（corpus3）

- 重映射：300 题 gold page 覆盖 300/300；anchor_quote exact/prefix **180/300（60.0%）**；表格 26/26 映射，`expected_table_number` 全部非空（D3 18 表块 16 个有表号）。
- shadow（`w47corpus3_1`，输出 `out/w4a1_eval_w47corpus3_1_20261226_093052.json`）：
  - `chunks_auto` R@1 0.7783 / R@3 0.9389 / **R@5 0.9550（≥0.9472 达标）** / R@8 0.9583 / MRR@5 0.8944 / nDCG@5 0.9057；degraded 0
  - 确定性：`chunks_fts 0.8128`、`chunks_auto_rrf 0.9422`；legacy_auto R@5 0.9339
  - 表格 26 题：**expected_in_top8 26/26、expected_in_top2 26/26、mean_rank 1.23、contamination_rows 0、degraded 0**
  - 免费 BGE：embedding HTTP 2 次 / 2,885 tokens；rerank 652 次 / 1,494,621 tokens（重试 0）
- 与上一基线对比：R@5 corpus2 0.9517 → corpus3 **0.9550**（旧语料 w47int 0.9572）；表格 26/26 持平；串表 0 持平；degraded 0 持平。
- **门槛判定：①②③全过**（测试全过；R@5 0.9550≥0.9472、表格 26/26、串表 0；104 证据在 top8/上下文）→ 按授权开跑 20 题。

## 4. S02-278 视觉提案裁决（只裁决不接入）

详见 `docs/weknora/W4_7_278_vision_adjudication.md`：
- **共享契约裁决**：独立视觉键 **`ev:{doc}:{block_id}@vision`** 与 OCR 证据 `ev:{doc}:{block_id}` **并存、不 supersede 覆盖**；`source_channel=vision`、`evidence_status=visual_only`；`source_locator` 保留 page/bbox 并记录 `parent_ocr_evidence_key`/`parent_ocr_text`；不新增共享字段/schema 列。
- **触发规则**：仅 `mode="ocr"` 页边块，确定性异常（不配对括号/重复模式冲突/乱码替换符等）才触发；不泛化全页、不按题号/问题文本触发；沿用视觉预算。
- **检索/ContextPacker**：视觉 chunk 用独立 `source_id={block_id}@vision` 与 OCR 并存入上下文（避免同 source_id 去重丢失），前端映射回原块高亮；`visual_only` 保留标注。
- **成本**：`persist_vision_drafts` 写 Evidence（现有表）+ 对触发文档重建 generation（本地秒级，1 次免费 bge-m3）；无 schema 迁移；主库不动。
- 本波不改 QA/共享字段/契约，避免 20 题多变量；停等下一波。

## 5. 单臂 treatment 20 题小样本（按 09:00 方案执行）

- 选题（运行前冻结，`w47_corpus3/eval20_selection.json`）：排除已用 39 题（12 回归 + S02-260 + 26 表格复核）→ 261 题池；分层最大余数 20 名额：T1 3 / T2 4 / T3 3 / T4 1 / T5 3 / T6 2 / T7 2 / T8 2；选中 `033,046,059,067,079,090,105,114,128,140,177,186,200,213,224,239,250,266,279,294`。
- 配置：新语料 corpus3 临时副本；`deepseek-flash`、`max_tokens=2400`、context 12000/item 4000/relations 6、json_mode、trace_enabled=False、json_repair=True、top_n=8/rrf_k=60；同 RUBRIC；含通用英文原词规则；硬上限 40 POST / 80,000 tokens。
- **执行结果**：**completed 18/20，stopped_reason=`http_post_cap_reached:40`**；**POST 40/40**（作答 22 = 18 题 + 3 次 repair + 1 次未判定第 19 题作答；判定 18）；**tokens 70,075/80,000**（作答 62,622 / 判定 7,453）；无 429、无连续 JSON repair 失败（json ok 15 / repaired 3 / failed 0）、trace 18/18 完整、配置一致。
- 判定：**correct 15 / partial 1 / incorrect 2**（已完成 18 题口径 **83.33%**；计划 20 题口径 75.00%）；**非正确拒答 0/18（≤5 达标）**；前 10 题 correct 9 / refusal 0 → 未触发停损。
- 门槛核对：`strict correct ≥14` 已满足（15）；`非正确拒答 ≤5` 已满足（0）；但**完成度 18/20**（第 19 题 S02-279 作答已发出、判定被 40 POST 硬上限拦截；第 20 题 S02-294 未跑），**不能宣布 20/20 完整通过**；POST 预算已 40/40 用尽（剩余 token 9,925 但无 POST 额度），按协议停报，不自动扩预算。
- 逐题结果：

| # | 题 | 类型 | 判定 | answer_status | refusal_reason | json_status | POST | tokens | 备注 |
|---|---|---|---|---|---|---|---|---|---|
| 1 | S02-033 | T1 | correct | partial | none | ok | 2 | 2,299 | |
| 2 | S02-046 | T1 | correct | partial | none | ok | 2 | 5,192 | |
| 3 | S02-059 | T1 | correct | partial | none | ok | 2 | 1,882 | |
| 4 | S02-067 | T2 | correct | partial | none | ok | 2 | 2,657 | 新语料公式保留后答对 |
| 5 | S02-079 | T2 | correct | partial | none | ok | 2 | 3,329 | |
| 6 | S02-090 | T2 | correct | partial | none | ok | 2 | 1,581 | |
| 7 | S02-105 | T2 | correct | partial | none | ok | 2 | 2,152 | |
| 8 | S02-114 | T3 | correct | partial | none | ok | 2 | 2,333 | |
| 9 | S02-128 | T3 | correct | partial | none | ok | 2 | 2,834 | |
| 10 | S02-140 | T3 | partial | partial | none | ok | 2 | 3,808 | OCR 乱码未给具体符号 |
| 11 | S02-177 | T4 | correct | answered | none | ok | 2 | 2,134 | |
| 12 | S02-186 | T5 | incorrect | partial | none | repaired | 3 | 6,674 | 以截断为由未答核心结论 |
| 13 | S02-200 | T5 | correct | partial | none | ok | 2 | 2,589 | |
| 14 | S02-213 | T5 | correct | partial | none | ok | 2 | 2,495 | |
| 15 | S02-224 | T6 | correct | partial | none | repaired | 3 | 10,934 | |
| 16 | S02-239 | T6 | incorrect | answered | none | repaired | 3 | 7,527 | 称无职业经历续段，未答 Piper & Marbury |
| 17 | S02-250 | T7 | correct | partial | none | ok | 2 | 4,378 | |
| 18 | S02-266 | T7 | correct | answered | none | ok | 2 | 3,312 | 补召回 added 2 块 |
| — | S02-279 | T8 | 未判定 | — | — | — | （作答 1，计入总 tokens 1,965） | — | 判定被 40 POST 上限拦截 |
| — | S02-294 | T8 | 未运行 | — | — | — | 0 | 0 | — |

- 免费 BGE（20 题）：embedding HTTP 4 次 / 186 tokens；rerank 23 次 / 52,363 tokens；glm-4v-flash 0。
- 输出：`out/w47_eval20/w47_20_20261226_093410.json`；控制台 `out/w47_eval20_console.log`。

## 6. 限制与待裁决

- 20 题因 40 POST 硬上限停在 18/20（3 次 repair 占用额外 POST；第 19 题作答后判定被拦）；如需补齐剩余（S02-279 判定 1 POST + S02-294 作答+判定 2 POST = **3 POST / 预计 ~4k tokens**），需新授权；本步未扩预算、未重跑。
- 104 证据已在 top8/上下文，但本波未跑 DeepSeek 验证 104 实际作答（只查证据在场）；278 视觉未接入（proposal 待下一波）；262 通用英文原词规则已加但 D13 语料仍无 central/peripheral route 原词。
- D3 p23/p24 同号续表残留仍在（低-中风险，未修）；D4 Table 2 未重建；表题未入表体 Markdown。
- 20 题中 3 题触发 JSON repair（186/224/239），均为 `repaired` 成功；token 成本仍高于旧基线（单题 ~3.5k tokens，含 repair 与补召回）。
- 300 题锁定未跑；无单题特判/过拟合。

## 7. 回滚

- 集成合并 `a3abb48` 可 `git revert -m 1 a3abb48` 回 `e86f726`；C 实现 `a553ab9` 可单独 revert。
- 新语料/评测库在 `.weknora_w4_eval/w47_corpus3/` 与 `out/w47_eval20/`，删除目录即回滚；主库/旧副本/受保护文件未动；无 schema/迁移/开关变更。
