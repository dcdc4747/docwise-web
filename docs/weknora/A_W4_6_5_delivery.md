# A-W4.6-5 最终验收 300 题严格评测交付单（A，2026-12-26）

- 任务：候选冻结核对 → 同一生产 `/ask` 解耦链路 + debug trace 跑完整 300 题严格评测（只跑一次）→ 汇报（不合并 main、不迁主库、不切默认开关）
- 分支：`refactor/weknora-agent-integration`
- **候选代码 SHA：`be72a7e585801ab19bf4c8972d85c56921a7eb3c`**（评测时 HEAD `d80aa07a097841eb95533d2b5d0e331920e810ab` 为其交付单提交；评测前已核对本地 HEAD、origin、gitee 三者一致）
- 本交付单提交后 HEAD 仅文档变化；候选代码仍为 `be72a7e`
- 子 Agent：**0**（A=0）
- 外部调用（300 题）：**DeepSeek HTTP POST 605 / 上限 700；tokens 734,818 / 上限 850,000**（未触闸）；免费 rerank 300 次 / 826,707 tokens、bge-m3 HTTP 0（磁盘缓存命中 1212）、glm-4v-flash 0

## 1. 评测前冻结核对（全部一致）

- 本地 HEAD `d80aa07a…`（父提交 `be72a7e585…`），`origin` 与 `gitee` 的 `refactor/weknora-agent-integration` 均指向 `d80aa07a…`；工作区干净。
- 配置基线（脚本内断言，不一致即停）：`docwise_qa_context_max_chars=12000`、`docwise_qa_context_item_max_chars=4000`、`docwise_qa_context_max_relations=6`、`docwise_qa_json_mode=True`、`docwise_qa_answer_max_tokens=2000`、`docwise_qa_trace_enabled=False`、`docwise_stage1_deepseek_json_repair=True`、`deepseek_model=deepseek-flash`、`docwise_stage1_hybrid_top_n=8`、`docwise_stage1_hybrid_rrf_k=60`。
- 固定模型套装：`BAAI/bge-m3`、`BAAI/bge-reranker-v2-m3`、`glm-4v-flash`、`deepseek-flash`（唯一付费）。
- 评测期间未改代码/参数、未做单题补丁；工作区在评测后仍为 `d80aa07a…` 干净。

## 2. 离线门禁与 shadow（沿用 W4.6-4 冻结态，评测前复核）

- 后端全量 **1626 passed**；前端 **69 files / 865 passed** + `vite build` 成功；`ruff` 干净；契约闸 **103=103=103**；泄漏扫描 **842 文件 0 命中**。
- 受保护两文件与 `main` 的 `git diff` 为空（主仓哈希 `6eeef0f3…`/`d540f9cc…` 未变）；主库 `docwise.db` sha256 前 16 位 `26faf405e192f157` 未变；默认开关未变；未合并 main、未迁主库。
- shadow（干净副本重建 3 次）：`chunks_auto` R@5 **0.9572 / 0.9572 / 0.9556（中位 0.9572 ≥ 0.9472）**，R@8 0.9639；确定性三次一致 `chunks_fts 0.8311`、`chunks_auto_rrf 0.9306`；表格 **26/26、mean_rank 1.00、串表 0、degraded 0**；免费 rerank 1956 次 / 4,923,549 tokens、bge-m3 HTTP 0。

## 3. 300 题最终验收结果（候选 `be72a7e`）

- 评测集 `evals/stage0/02_eval_set_samples.jsonl` 全量 300 题（按 sample_id 排序，不抽样）；DB 为 `eval_db_tables_v2.db` 临时拷贝 `eval300_db.db`；生产 `/api/tasks/{id}/ask`（解耦 chunks + hybrid + ContextPacker + 结构化答案 + 引用校验 + debug trace）；判定 RUBRIC 与 W4.5 严格评测一致（deepseek-flash，temperature 0，thinking disabled，json_object）。
- 完成度：**300/300 题，`stopped_reason=null`**；300/300 HTTP 200；无 429、无连续 repair 失败、无 trace 缺失、配置一致。
- 预算：**POST 605 / 700**（作答 305 = 300 + 5 次 repair 重试；判定 300）；**tokens 734,818 / 850,000**（prompt 599,779 / completion 135,039；作答 607,861 / 判定 126,957）。
- 稳定性：**json_status ok 295 / repaired 5 / failed 0**；**answer_status error 0**；**trace 完整 300/300**；`request_count` 1 次 295 题、2 次 5 题。
- 严格判定：**correct 204 / partial 35 / incorrect 61 → 严格通过率 68.00%**（204+35+61=300）。
- 分布：
  - answer_status：answered 159 / partial 63 / insufficient_evidence 78 / error 0
  - citation_check：supported 181 / partial 16 / unsupported 103
  - 表格题（`table_recheck_d3.json` 26 题）：**correct 25 / partial 0 / incorrect 1（S02-009）**；串表 0
  - 分类型严格通过率：T1 31/40、T2 34/50、T3 16/40、T4 31/40、T5 28/40、T6 19/30、T7 22/30、T8 23/30
- 免费调用：rerank 300 次 / 826,707 tokens / 重试 0；embedding HTTP 0（缓存命中 1212、miss 0）；DeepSeek 之外无付费调用。

## 4. 与 W4.5 严格评测基线逐项对比

| 项 | W4.5 基线 | W4.6 最终验收（`be72a7e`） | 变化 |
|---|---|---|---|
| correct | 226 | **204** | −22 |
| partial | 23 | **35** | +12 |
| incorrect | 51 | **61** | +10 |
| 严格通过率 | 75.33% | **68.00%** | −7.33pp |
| 非法 JSON / 答案 error | 6 题（answer_errors=6） | **0 题**（json failed 0 / error 0） | −6 |
| 实际 POST | 603（落盘摘要 budget.calls；交付单记 605） | **605 / 700** | +2 |
| tokens | 713,042（落盘摘要；交付单记 713,825） | **734,818 / 850,000** | +21,776 |
| 作答 / 判定 tokens | 589,502 / 123,540 | 607,861 / 126,957 | +18,359 / +3,417 |
| shadow R@5 中位 | 0.9522 | **0.9572** | +0.0050 |
| shadow 表格 | 26/26 串表 0 | **26/26 串表 0** | 持平 |
| 300 题表格题 | 26/26（按 W4.5 交付记录） | **25/26（S02-009 incorrect）** | −1 |
| answer_status / citation 分布 | 未记录（W4.5 严格评测脚本无此字段） | answered 159/partial 63/insufficient 78；supported 181/partial 16/unsupported 103 | — |

逐题判定迁移（W4.5 → W4.6，300 题）：
- W4.5 correct 226 → 保持 correct 199、转 partial 13、转 incorrect 14
- W4.5 partial 23 → 保持 18、转 correct 3、转 incorrect 2
- W4.5 incorrect 51 → 保持 45、转 correct 2、转 partial 4
- 净变化：correct = 226 −14 −13 +3 +2 = **204**；partial = 23 +13 −3 +4 −2 = **35**；incorrect = 51 +14 −2 −4 +2 = **61**。
- W4.5 的 6 题非法 JSON/error（S02-006/008/072/073/074/222）在 W4.6 全部有结构化答案：5 题 incorrect、1 题 partial（S02-222）。

## 5. 非 correct 分类汇总（96 题 = 35 partial + 61 incorrect，计数自洽）

| 类别 | 题数 | 构成 |
|---|---|---|
| 拒答类（answer_status=insufficient_evidence 且非 correct） | **62** | incorrect 54 + partial 8 |
| 内容错类（answer_status=answered/partial 且非 correct） | **34** | incorrect 7（answered 4 + partial 3）+ partial 27（answered 23 + partial 4） |
| JSON failed 类 | **0** | json_status failed 0 |
| 合计 | **96** | 62 + 34 = 96 = 35 + 61 |

- JSON repaired 5 题（S02-005/016/220/221/236）：其中 correct 2、partial 2（S02-220/221）、incorrect 1（S02-005）。
- 内容错 incorrect 7 题：S02-006（T3，条件关系答错）、S02-009（T4，表格题，未取到 Table A.1 表体并给出正文值 0.79）、S02-073（T2，下界与返回值含糊）、S02-076（T2，S 下界答错）、S02-240（T6，推导链缺失）、S02-272（T7，未答出核心职责）、S02-283（T8，编造地址邮编）。
- 拒答 62 题：模型输出 `insufficient_evidence=true` 并说明文本不足，但参考答案存在答案（图表/公式/表格行缺失或残缺、上下文未覆盖）；其中 16 题参考答案本身为拒答/无法作答且模型诚实拒答，判 correct（已计入 204）。
- 表格题唯一错题 S02-009：候选称文本未包含 Table A.1 表体块、只给正文 f=0.79，未答出 0.805±0.043 与 Merger Stage 3；shadow 表格复核仍 26/26 且串表 0，属 /ask 上下文组装/检索命中差异，非串表。
- 30 题汇报计数更正：30 题非 correct 为 **8 题**（partial 1 + incorrect 7；22+1+7=30），其中拒答 5（042/067/113/179/232）、内容错 2（123/222）、partial 1（259）；原「9 题」为笔误，已在 `A_W4_6_4_delivery.md` 更正。

## 6. 结论与观察（不改代码、不调参）

- 检索/切块/影子指标相对 W4.5 提升（R@5 中位 0.9522 → 0.9572），JSON 截断/非法 JSON 问题已清零（6 → 0，error 0），trace 300/300 完整。
- 严格通过率 75.33% → 68.00%：主要来自 14 题原 correct 转 incorrect（其中 12 题新 answer_status 为 `insufficient_evidence` 拒答）与 13 题原 correct 转 partial；收益仅 5 题（2 incorrect→correct、3 partial→correct）。拒答类共 62 题，说明新链路在上下文不足时更倾向诚实拒答，而非编造。
- 未对任何单题做补丁、未调参、未复跑刷分；300 题只跑一次。

## 7. 输出与回退

- 输出：
  - `.weknora_w4_eval/out/eval300/w46_300_20261226_041029.json`（汇总 + 逐题记录）
  - `.weknora_w4_eval/out/eval300/answers_locked_20261226_041029.jsonl`（逐题锁定记录）
  - `.weknora_w4_eval/out/eval300_console_be72a7e.log`（控制台日志）
  - 脚本 `.weknora_w4_eval/run_w46_300.py`（仓库外）
- 限制：W4.5 严格评测与 W4.6 `/ask` 链路的上下文组装不同（W4.5 直接 top8+父块；W4.6 走 ContextPacker 预算 12000 + 关系扩展 + 结构化答案/校验），差异原因仅作分布观察，未做因果实验；跨语言引用校验偏严（unsupported 103 题）按令仅记录不重构；表格题 25/26 的 S02-009 未定位到具体原因（未改代码排查）。
- 回退：候选修复 `be72a7e` 可单独 revert 回 `581a074`；无 schema/迁移/默认功能开关变更；评测只写仓库外副本，主库与主仓未动。

## 8. 状态

- 未合并 `main`、未迁主库、未切默认开关、未删数据、未泄漏 Key、未动 `test_agent_core.py`/`style.css`/`engine/**`/翻译 OCR；子 Agent 0。
- 等待负责人对最终验收结果的裁决。
