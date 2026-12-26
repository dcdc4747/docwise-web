# A-W4.7-10 最终验收 300 题交付单（2026-12-26）

## 1. 结论

- 在冻结基线 `refactor/weknora-agent-integration` @ `bec1fe3c370284388d6e6011caa627bf3e3795fe` + `w47_corpus3` 隔离语料副本上，完整 300 题严格评测**一次跑完**：**300/300 完成、`stopped_reason=null`**，未调参、未重跑、未针对题目过拟合。
- **correct 271 / partial 16 / incorrect 13 → 严格通过率 90.33%**（W4.5 226/300=75.33%、W4.6 204/300=68.00%；语料已重建，**非纯提示词单变量**，详见 §5）。
- **DeepSeek 实际 617 POST / 1,164,253 tokens**（上限 750 POST / 1,250,000 tokens）；**json ok 283 / repaired 17 / failed 0**；**error 0**；**trace 完整 300/300**；无 429、无连续 repair 失败、无配置不一致。
- 表格题 **26/26 correct**；shadow 口径串表 0（corpus3 复核值，本次未重跑 shadow）。
- 拒答：`insufficient_evidence` 共 25 题，其中 18 题判定 correct（诚实拒答与参考答案一致）、**非正确拒答 7 题**。

## 2. 冻结与配置核对（评测前）

- 本地/远端 HEAD 一致：`bec1fe3c370284388d6e6011caa627bf3e3795fe`（origin + gitee），工作区干净。
- 语料：`.weknora_w4_eval/w47_corpus3/eval_db_tables_w47corpus3.db`，sha256 `28b1ee607920a84f…`；评测使用临时拷贝 `w47_corpus3/eval300_run.db`，源副本只读，主库 `docwise.db` `26faf405e192f157…` 未动。
- 配置与 20 题 treatment 基线完全一致：`docwise_qa_answer_max_tokens=2400`、`docwise_qa_context_max_chars=12000`、`docwise_qa_context_item_max_chars=4000`、`docwise_qa_context_max_relations=6`、`docwise_qa_json_mode=True`、`docwise_qa_trace_enabled=False`、`docwise_stage1_deepseek_json_repair=True`、`deepseek_model=deepseek-flash`、`docwise_stage1_hybrid_top_n=8`、`docwise_stage1_hybrid_rrf_k=60`。
- 模型套装：`deepseek-flash` + `bge-m3` + `bge-reranker-v2-m3` + `glm-4v-flash`（GLM 本波 0 次调用）；判定 RUBRIC 与 W4.5/W4.6 严格评测一致（deepseek-flash，temperature 0，json_object）。
- 脚本：`.weknora_w4_eval/run_w47_300.py`（全量 300、生产 `/api/tasks/{id}/ask` + `debug=true`、逐题锁定 JSONL、作答/判定 POST 与 tokens 分别累计、作答前预留 6,500 tokens / 判定前预留 1,800 tokens）。

## 3. 评测结果

### 3.1 总览

| 指标 | 值 |
|---|---|
| 计划 / 完成 | 300 / **300** |
| stopped_reason | null |
| HTTP 200 | 300/300 |
| correct / partial / incorrect | **271 / 16 / 13** |
| 严格通过率 | **90.33%**（271/300） |
| answer_status | answered 96 / partial 179 / insufficient_evidence 25 |
| refusal_reason | none 275 / model_insufficient 15 / claims_unsupported 10 |
| citation_check | supported 96 / partial 80 / unsupported 109 / no_claim 15 |
| evidence_level | strong 96 / weak 179 / none 25 |
| inference_only | true 53 / false 247 |
| supplementary_recall | 触发 92（added 80 / no_change 12）/ skipped 208 |
| json_status | ok 283 / repaired 17 / failed 0 |
| request_count | 1 次 283 / 2 次 17 |
| error | 0 |
| trace 完整 | 300/300 |
| 表格题（table_recheck 26 题） | **26/26 correct**（partial 0 / incorrect 0） |
| 串表 | 0（corpus3 shadow 口径） |

### 3.2 调用量

| 项 | 实际 | 上限 |
|---|---|---|
| DeepSeek POST | **617**（作答 317 = 300 + 17 次 repair；判定 300） | 750 |
| DeepSeek tokens | **1,164,253**（prompt 894,728 / completion 269,525；作答 1,030,871 / 判定 133,382） | 1,250,000 |
| 免费 bge-m3 | HTTP 87 次 / 4,678 tokens（cache hits 1,754） | 少量计数 |
| 免费 bge-reranker-v2-m3 | HTTP 392 次 / 948,173 tokens（retries 0） | 少量计数 |
| glm-4v-flash | 0 | — |

### 3.3 分题型

| 题型 | 题数 | W4.5 correct | W4.6 correct | W4.7 correct | W4.7 非 correct |
|---|---|---|---|---|---|
| T1 | 40 | 31 | 31 | **40** | 0 |
| T2 | 50 | 39 | 34 | **47** | 3（074 I、089 P、106 P） |
| T3 | 40 | 20 | 16 | **34** | 6（112 I、118 P、119 I、137 P、139 P、140 I） |
| T4 | 40 | 33 | 31 | **40** | 0 |
| T5 | 40 | 27 | 28 | **33** | 7（012 P、020 P、186 P、188 I、190 I、208 P、212 I） |
| T6 | 30 | 24 | 19 | **23** | 7（025 P、220 P、230 P、231 P、232 P、239 I、242 I） |
| T7 | 30 | 26 | 22 | **29** | 1（261 P） |
| T8 | 30 | 26 | 23 | **25** | 5（277 P、278 I、279 I、280 I、283 I） |

（非 correct 合计 0+3+6+0+7+7+1+5 = 29 = 16 partial + 13 incorrect；I=incorrect，P=partial。）

## 4. 非 correct 分类（29 题 = 16 partial + 13 incorrect，计数自洽）

- **拒答类 7 题**（`answer_status=insufficient_evidence` 且非 correct）：
  - `S02-074`（D2/T2，claims_unsupported，repaired）数值结论答“至少为 2”与参考 (2−ε)/ε≥1/ε 不符
  - `S02-112`（D1/T3，model_insufficient）称文本无依据，未给出 τ:=Bt/ℏ
  - `S02-119`（D2/T3，model_insufficient）称原文未定义 τ，参考为 τ=max(B, log κ, log(1/ε))
  - `S02-140`（D7/T3，model_insufficient）以 OCR 乱码为由拒答，未给出 G_k 表达式
  - `S02-188`（D1/T5，claims_unsupported）称文本未给出轴标签/颜色，未答出 τ、χ̂ 与图 5/6 颜色
  - `S02-212`（D11/T5，model_insufficient）称文本无图 1 描述，未答出 Liz Reppe 头像与图注
  - `S02-278`（D10/T8，model_insufficient）未给出正确字号写法〔2026〕（视觉/OCR 缺口，视觉方案未接入）
- **内容错/不完整 22 题**（`answered/partial` 且非 correct；incorrect 6 + partial 16）：
  - incorrect 6：`S02-190`（T5 称无法确定且拒答）、`S02-239`（T6 未答 Piper & Marbury 与 1998 任职）、`S02-242`（T6 把 PBMs 作者答错且否认三类方程）、`S02-279`（T8 未给邮箱 mail@cmit.cn）、`S02-280`（T8 未给“订阅号：CMIT”）、`S02-283`（T8 编造通信地址与邮编）
  - partial 16：`S02-012`、`S02-020`、`S02-025`、`S02-089`、`S02-106`、`S02-118`、`S02-137`、`S02-139`、`S02-186`、`S02-208`、`S02-220`、`S02-230`、`S02-231`、`S02-232`、`S02-261`、`S02-277`
- 其中 `json_status=repaired` 的非 correct 6 题：020、025、074、231、232、242（其余 11 题 repaired 仍 correct）；`json failed` 0 题。
- 交叉核对：7 + 22 = 29 = 16 + 13。

## 5. 与 W4.5 / W4.6 基线对比

> 口径声明：W4.5/W4.6 使用旧语料（旧 task_blocks 重建，公式/表体/页边缺失）；W4.7 使用新 PyMuPDF 重建的 `w47_corpus3`，并叠加 C 解析修复（公式保真、无框线表格、表题绑定、页脚元数据）、B 检索送达、A 问答口径/仲裁/补召回、D 前端诊断。**这是“语料重建 + 全链路升级”对比，不是纯提示词单变量**。

| 项 | W4.5（旧语料） | W4.6（旧语料） | W4.7（corpus3） |
|---|---|---|---|
| correct / partial / incorrect | 226 / 23 / 51 | 204 / 35 / 61 | **271 / 16 / 13** |
| 严格通过率 | 75.33% | 68.00% | **90.33%** |
| 非法 JSON / error | 6（W4.5 记录） | 0 | **0** |
| json ok / repaired / failed | — | 295 / 5 / 0 | 283 / 17 / 0 |
| POST | 603–605 | 605 | **617 / 750** |
| tokens | 713,042–713,825 | 734,818 | **1,164,253 / 1,250,000** |
| shadow chunks_auto R@5 中位 | 0.9522 | 0.9572 | **0.9550**（corpus3 单次） |
| 表格题（300 题内） | 26/26 | 25/26 | **26/26** |
| 串表 | 0 | 0 | 0（shadow 口径） |

逐题迁移：

- **W4.5 → W4.7**：原 correct 215 保持、7 转 partial、4 转 incorrect；原 partial 19 转 correct、3 保持、1 转 incorrect；原 incorrect 37 转 correct、6 转 partial、8 保持。净增 +45 correct（271−226）。
- **W4.6 → W4.7**：原 correct 196 保持、7 转 partial、1 转 incorrect；原 partial 29 转 correct、4 保持、2 转 incorrect；原 incorrect 46 转 correct、5 转 partial、10 保持。净增 +67 correct（271−204）。
- 原 W4.6 的 78 道拒答在 W4.7 中：多数转 correct（T1/T3/T4 提升最明显：T1 31→40、T3 16→34、T4 31→40），剩余拒答 25 题（其中 18 题与参考答案一致判 correct）。

## 6. 输出与复现

- 结果：`.weknora_w4_eval/out/w47_eval300/w47_300_20261226_134404.json`
- 逐题锁定：`.weknora_w4_eval/out/w47_eval300/answers_locked_20261226_134404.jsonl`
- 控制台日志：`.weknora_w4_eval/out/w47_eval300_console.log`（无 429/EvalStop；17 次 JSON repair 与 json_repaired 一致）
- 脚本：`.weknora_w4_eval/run_w47_300.py`
- 运行耗时约 32 分钟；`stopped_reason=null`。

## 7. 限制

- 语料已重建：`w47_corpus3` 与旧语料不可直接横比；shadow R@5 0.9550 为 corpus3 单次复核值（未在 300 题前重跑多次取中位）。
- 引用支持校验仍偏严（citation unsupported 109 / partial 80），属确定性词项/数字/引文校验口径，本波未重构。
- 残余解析问题：D3 p23/p24 同号续表块（E.8/E.12）仍在（低-中风险，非异号串表）；D4 Table 2 表体未重建；A.1 表对象 n_rows=0；金标 anchor 重映射 59–60%（页级金标与表格 expected_body 已重映射）。
- S02-278 视觉提案仅裁决未接入；本波未改 QA/共享字段。
- 未对失败题做任何单题补丁、调参或重跑刷分；300 题结果锁定，等邹州/助手裁决。

## 8. 回滚

- 本波评测未改代码（HEAD 仍 `bec1fe3`）；仅新增文档提交。
- 回滚代码：`git revert -m 1 a3abb48` 回 `e86f726`（或按需逐提交 revert）。
- 丢弃隔离语料：删除 `.weknora_w4_eval/w47_corpus3/` 与 `out/w47_eval300/`；主库、旧副本、受保护文件未动。
- 无 schema/迁移/默认开关变更；子 Agent 0。
