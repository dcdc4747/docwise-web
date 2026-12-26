# A-W4.7-7 补跑 treatment S02-281 与 12 题 A/B 最终交付单（A，2026-12-26）

- 任务：按裁决用原预算剩余额度（2 POST / 6,078 tokens）只补跑 treatment `S02-281`（1 作答 + 1 判定），不扩预算
- 集成分支：`refactor/weknora-agent-integration`（未合 main）；代码 HEAD 仍 `3a1dcc1`（本交付单仅文档）
- 外部调用（补跑）：**DeepSeek 2 POST / 2,149 tokens**（作答 1,669 / 判定 480）；免费 rerank 1 次 / 1,608 tokens；embedding HTTP 0；glm-4v-flash 0
- 12 题 A/B 累计：**48 POST / 56,071 tokens**（上限 48 POST / 60,000，未超）；子 Agent 0

## 1. 补跑结果（treatment S02-281）

- 配置/语料：与主 A/B 同（`w47_corpus2/eval_db_tables_w47corpus2.db` sha256 `c750d2a3…` 临时副本；`deepseek-flash`、`max_tokens=2400`、context 12000/item 4000/relations 6、json_mode、trace_enabled=False、json_repair=True、top_n=8/rrf_k=60）；trace 7 键完整；json_status=ok；无 429/repair 失败/配置不一致。
- 结果：**verdict=correct**（judge：指出“波”误识、正确为“及”，与参考答案核心一致）；`answer_status=partial`、`refusal_reason=none`、`evidence_level=weak`、`inference_only=true`、`claims 0/2/1`（supported/weak/unsupported）、`citation_check=unsupported`、`unresolved=1`、`supplementary_recall=skipped`；POST 2、tokens 2,149。
- 输出：`.weknora_w4_eval/out/w47_ab12/ab12_treatment_single_281.json`；合并后的完整对照数据 `out/w47_ab12/ab12_combined_final.json`。

## 2. 完整 12 题两臂对照（最终）

| 臂 | 完成 | DeepSeek POST | tokens（作答/判定） | correct | partial | incorrect | 严格通过率 |
|---|---|---|---|---|---|---|---|
| control（回退 A-W4.7） | 12/12 | 24（12+12） | 23,925（19,301 / 4,624） | **8** | 1 | 3 | 66.67% |
| treatment（含 A-W4.7） | 12/12 | 24（12+12） | 32,146（27,164 / 4,982） | **8** | 1 | 3 | 66.67% |
| 合计 | 24/24 | **48 / 48** | **56,071 / 60,000** | — | — | — | — |

- 免费模型合计：embedding HTTP 1 次 / 92 tokens（control 0；treatment 1/92）；rerank 26 次 / 45,716 tokens（control 12/20,311；treatment 14/25,405）；glm-4v-flash 0。
- 逐题对比：

| 题 | control | treatment | 变化 |
|---|---|---|---|
| S02-017 | correct/answered | correct/answered（none） | 持平 |
| S02-064 | correct/answered | correct/answered（none） | 持平 |
| S02-094 | correct/answered | correct/answered（none） | 持平 |
| S02-100 | correct/partial | correct/partial（none） | 持平 |
| S02-104 | incorrect/insufficient_evidence | incorrect/insufficient_evidence（model_insufficient） | 持平 |
| S02-108 | correct/answered | correct/answered（none） | 持平 |
| S02-119 | incorrect/insufficient_evidence | incorrect/answered（none） | 拒答→作答，仍 incorrect |
| S02-144 | correct/answered | correct/answered（none） | 持平 |
| S02-262 | correct/answered | **partial/answered**（none） | correct→partial（缺英文原词 central/peripheral route） |
| S02-273 | correct/answered | correct/answered（none） | 持平 |
| S02-278 | incorrect/insufficient_evidence | incorrect/insufficient_evidence（model_insufficient） | 持平 |
| S02-281 | partial/partial | **correct/partial**（none） | partial→correct |

- 结论：两臂严格通过率持平（8/12 = 66.67%），treatment 在 281 上 correct、262 上降 partial；119 由拒答转为作答但仍错；104/278 两臂仍 incorrect（treatment 均 `model_insufficient`）。A-W4.7 在 12 题上未带来净严格正确提升，未做单题特判或调参。

## 3. treatment 单题 token 成本高于 control 的原因判断

- 总量：treatment 32,146 vs control 23,925，**+8,221 tokens（+34.4%）**；其中作答 tokens 27,164 vs 19,301（**+7,863，+40.7%**），判定 tokens 4,982 vs 4,624（+358，+7.7%）——成本差主要在**作答输出/提示**，判定几乎持平。
- 单题 S02-281：treatment 2,149 tokens（作答 1,669 + 判定 480）vs control 同题 1,662 tokens，+487（+29.3%），与整体比例一致。
- 原因判断（按贡献）：
  1. **提示词更长**：W4.7 系统提示新增 7 步作答方法 + 新字段说明（约多几百字）；
  2. **输出上限/字段扩充**：answer 上限 300→600 字、claims 5×120→8×160、新增 `supporting_excerpt`/`unresolved_parts`/`question_parts`，模型实际输出更长；
  3. **max_tokens 2000→2400**（W4.7 批准项，影响截断上限与模型输出长度倾向）；
  4. 判定提示仅候选答案变长（略增 358 tokens），不是主因。

## 4. D3 p23/p24 重复表块（E.8/E.12）残留评估（只评估，未改）

- 事实：新语料 D3 中 `tbl:3:p23:1` 被赋 `table_number=E.8`（无 caption，page 23，716 字符）、`tbl:3:p24:1` 被赋 `table_number=E.12`（无 caption，page 24，716 字符）；其文本与对应 page22 E.8 / page23 E.12 表体同构但数值行不同，形态上是**跨页续表/同表续块**（C 交付称 p23/p24 无表题保持 None 不猜，实际由后续表号继承/绑定落入 E.8/E.12）。
- 影响评估：
  - 不构成“跨表号串表”：表号与父表一致（E.8/E.12），`contamination_rows=0` 口径未被绕过成异号串表；
  - E.8 6 道题：检索 top8 同时包含预期表块（rank 2）与续表块 `p22_t0`；expected_in_top8/top2 仍满足（26/26、top2 26/26）；
  - 风险：E.8/E.12 题若答案引用续表块，引用的是同号续表而非 page22/23 主表块，行数据可能不同（续表行）；表格题“单表体唯一”可信度略降，但未导致 shadow 门槛失败；
  - E.5/E.6/E.7/A.1 无同号重复，不受影响。
- 结论：**低-中风险，可接受但需后续 C/B 确认续表归属（继承表号是否应保留 caption/续表标记）**；本波不修改，不影响 26/26 门槛结论。

## 5. 下一步建议（只给建议，本步不跑 20/300）

**建议：先离线定位并做通用修复（DeepSeek 0），再跑 20 题小样本。** 理由：
1. 12 题 treatment 与 control 严格通过率持平（8/12），未显示 W4.7 净收益；已知失败点集中在 3 题：262（缺英文原词 central/peripheral route，correct→partial）、104（仍拒答，AALL Spectrum 页码）、278（仍拒答，OCR 发文字号核对）。
2. 这 3 题成本极低即可离线定位：读 trace/上下文判断 104/278 的证据是否已入上下文（在→提示词/口径通用问题；不在→检索/解析问题），262 检查新语料是否保留英文原词以及提示词是否要求“问题要求保留英文原词时原样保留”。若是通用规则（非单题特判），修复后 20 题信号更干净。
3. 直接跑 20 题（≤40 POST / 8 万 tokens）虽在预算内，但预计会重复暴露同类拒答/英文原词问题，且消耗 20 题样本预算；先 0 成本离线修一轮更划算。
4. 备选：若负责人更重视时间窗口，可直接跑 20 题（预算内），但应预期对 104/262/278 类问题无改善；无论哪种，300 题继续锁定等邹州批准。

## 6. 限制与回滚

- 12 题 A/B 总量 48 POST/56,071 tokens 未超上限；补跑未扩预算；无 429/连续 repair 失败/trace 缺失/配置不一致。
- 12 题样本小，不能外推全量；treatment 在新语料上仅差 A-W4.7 问答变量（单变量核对见 `A_W4_7_6_*`）。
- 20 题/300 题未跑；D3 续表残留未修；D4 Table 2 未重建。
- 回滚：交付单仅文档；代码仍 `3a1dcc1`；补跑结果文件在 `out/w47_ab12/`；对照臂 worktree `w47_control` 可删；无 schema/迁移/开关变更。
