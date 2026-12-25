# A-W4.6-4 修复 JSON 截断与 trace 统计 → 重新冻结 → 冒烟复测 → 30 题交付单（A，2026-12-26）

- 任务：修 W4.6-3 冒烟暴露的两个问题（问答 JSON 截断、`context_pack.stats` 角色计数 bug）→ 离线门禁全绿 → 重新冻结候选 → 复测 8 题冒烟 → 同链路跑 30 题独立小样本（停在 300 题前）
- 分支：`refactor/weknora-agent-integration`
- **新冻结候选代码 SHA：`be72a7e585801ab19bf4c8972d85c56921a7eb3c`**（已推 origin+gitee；上一候选 `581a074`）
- 本交付单文档提交后 HEAD 仅文档变化；候选代码仍为 `be72a7e`
- 子 Agent：**0**（A=0）
- 外部调用（W4.6-4 全程）：shadow 3 次免费 rerank **1956 次 / 4,923,549 tokens**、bge-m3 HTTP **0**；**DeepSeek：8 题冒烟 9 POST / 17,302 tokens + 30 题 61 POST / 71,677 tokens = 70 POST / 88,979 tokens**（均在各自硬上限内，未触闸）；glm-4v-flash 0；未跑 300 题

## 1. 与上一候选 `581a074` 的差异（`git diff 581a074..be72a7e`）

| 文件 | 改动 |
|---|---|
| `backend/app/config.py` | 新增 `docwise_qa_answer_max_tokens: int = 2000`（默认开启，仅问答输出上限，非功能开关） |
| `backend/app/llm.py` | ① `answer_question` 不再硬编码 `max_tokens=1500`，改为读 `docwise_qa_answer_max_tokens`（默认 2000）；② `_QA_SYSTEM_PROMPT` 追加输出长度约束（answer ≤300 字、claims ≤5 条每条 ≤120 字、不复述原文、整体 JSON 尽量 ≤800 字）；③ `_JSON_REPAIR_PROMPT` 改为「大幅压缩重写」（answer ≤300 字、claims ≤3 条每条 ≤80 字） |
| `backend/app/decouple/context_packer.py` | `stats` 角色计数修复：`count_key = f"n_{role}"; counts[count_key] += 1`（原 `counts[role]` 与键名 `n_<role>` 不匹配导致恒 0） |
| `backend/tests/test_weknora_a_w4_6_qa.py` | 新增 2 用例：`test_packer_stats_role_counts`（n_focus/n_direct/n_parent/n_neighbor=1、n_blocks=4）、`test_llm_answer_prompt_limits_repair_compression_and_truncation`（首次截断→repair 压缩成功→`repaired`/`request_count=2`/`max_tokens==2000`/json_mode True/提示含长度约束） |

- 未改检索/切块/解析/前端/契约/数据库 schema；未改默认功能开关；未动 `test_agent_core.py`、`style.css`、`engine/**`、翻译 OCR。

## 2. 离线门禁（全绿）

- 后端全量：**1626 passed**（基线 1624 + 2 新增；`--basetemp` 临时目录）。
- 前端全量：**69 files / 865 passed** + `vite build` 成功（未改前端，与基线一致）。
- `ruff check app tests`：**All checks passed**。
- 契约闸 `backend/scripts/check_contract.py`：**通过，锚点 103 / 待实现 0 / 代码 103 = 声明 103**。
- 泄漏扫描 `backend/scripts/scan_secrets.py --repo .`：**扫描 842 文件，发现 0 处**。
- 受保护两文件：与 `main` 的 `git diff` 为空（主仓工作区哈希 `6eeef0f3…`/`d540f9cc…` 未变）；未合并 main、未迁主库、未切默认开关。
- shadow 干净副本：从冻结源 `.w2_a_verify/eval_db_1399_a.db`（`2dc3c362…`）/`eval_db_tables_a.db`（`592b055d…`）全新复制 → 候选代码重建一次 → 3 次：
  - 重建：1399 副本 15 文档 / 1218 块 / orphan 0 / errors 0；tables 副本 15 文档 / 1232 块 / orphan 0 / errors 0；重建后副本 sha256 `528fbcd4…`（1399）、`ce084361…`（tables）。

| 运行 | chunks_auto R@1 | R@3 | R@5 | R@8 | MRR@5 | nDCG@5 | degraded | legacy_auto R@5 |
|---|---|---|---|---|---|---|---|---|
| w46_4_1 | 0.7400 | 0.9067 | **0.9572** | 0.9639 | 0.8649 | 0.8800 | 0.0 | 0.9339 |
| w46_4_2 | 0.7367 | 0.9033 | **0.9572** | 0.9639 | 0.8624 | 0.8781 | 0.0 | 0.9339 |
| w46_4_3 | 0.7400 | 0.9033 | **0.9556** | 0.9639 | 0.8647 | 0.8789 | 0.0 | 0.9339 |

  - **中位 R@5 = 0.9572（区间 0.9556–0.9572）≥ 0.9472**；确定性阶段三次一致：`chunks_fts 0.8311`、`chunks_auto_rrf 0.9306`；`chunks_fts`/`chunks_auto_rrf` 三次逐题一致。
  - 表格题三次均 **26/26、mean_rank 1.00、串表 0、degraded 0**。
  - 免费模型：rerank 3×652=1956 次 / 4,923,549 tokens；bge-m3 HTTP 0（磁盘缓存）；DeepSeek 0。

## 3. 8 题冒烟复测（候选 `be72a7e`）

- 固定 8 题 `S02-001`～`S02-008`；DB 为 `eval_db_tables_v2.db` 临时拷贝 `smoke_db.db`；进程内解耦 chunks 链路；配置基线核对一致（含 `docwise_qa_answer_max_tokens=2000`）。
- 预算：**DeepSeek HTTP POST 9 次 / 上限 16**（未触闸）；tokens **17,302**（prompt 11,095 / completion 6,207）；`stopped_reason=null`。
- 稳定标准：**error_count=0**、**json_failed_count=0**（ok 7 / repaired 1）、**trace_complete_count=8/8**、**config_matches_baseline=true** → 判定稳定，按令进入 30 题。

| 题 | HTTP 次数 | answer_status | json_status | request_count | citation_check | 备注 |
|---|---|---|---|---|---|---|
| S02-001 | 1 | answered | ok | 1 | supported | claims 3/0/0 |
| S02-002 | 1 | answered | ok | 1 | supported | |
| S02-003 | 1 | answered | ok | 1 | supported | |
| S02-004 | 1 | insufficient_evidence | ok | 1 | unsupported | 模型诚实说明符号缺失 |
| S02-005 | 1 | insufficient_evidence | ok | 1 | unsupported | 模型诚实拒答 |
| S02-006 | 2 | partial | **repaired** | 2 | unsupported | 首次截断→压缩重写修复成功 |
| S02-007 | 1 | partial | ok | 1 | unsupported | |
| S02-008 | 1 | insufficient_evidence | ok | 1 | unsupported | |

- 汇总：answered 3 / partial 2 / insufficient_evidence 3 / error 0；citation supported 3 / unsupported 5；trace 8/8；`context_pack.stats` 角色计数已正常（如 S02-001：n_direct=8、n_neighbor=7、n_dedup=3、n_blocks=15）。
- 输出：`.weknora_w4_eval/out/smoke/w46_smoke_20261226_035441.json`。

## 4. 30 题独立小样本（候选 `be72a7e`，同链路）

- 选题规则（运行前写定）：`02_eval_set_samples.jsonl` 300 题按 `question_type` 分层、按组大小比例用最大余数法分配 30 名额（平局类型名升序），组内按 `sample_id` 排序等距抽取；名额 T1:4 / T2:5 / T3:4 / T4:4 / T5:4 / T6:3 / T7:3 / T8:3；选中 `S02-032,042,052,062,067,077,087,097,107,113,123,133,143,149,159,169,179,185,195,205,215,222,232,242,249,259,269,276,286,296`（不挑题、不与调参绑定）。
- 判定：阶段 0 严格评测同一 RUBRIC（deepseek-flash，temperature 0，json_object）；答案空/error 直接 incorrect 不调判定。
- 预算：**POST 61 / 75**（30 次作答 + 30 次判定 + 1 次 S02-222 repair 重试；未触闸）；**tokens 71,677 / 80,000**（prompt 57,776 / completion 13,901）；`stopped_reason=null`；**completed 30/30**。
- 稳定性：**error_count=0**、**json_failed_count=0**（ok 29 / repaired 1）、**trace_complete_count=30/30**；未出现 429、连续 repair 失败、trace 缺失、配置不一致。
- 结果：**correct 22 / partial 1 / incorrect 7 → 严格通过率 73.33%**；表格题 **3/3 correct**（`table_recheck_d3.json` 26 条中命中样本：S02-149、S02-159、S02-169，均判 correct）。
- 分布：answer_status answered 16 / partial 7 / insufficient_evidence 7 / error 0；citation_check supported 18 / partial 4 / unsupported 8。
- 输出：`.weknora_w4_eval/out/eval30/w46_30_20261226_035518.json`；控制台日志 `out/eval30_console_be72a7e.log`。

### 非 correct 题目（8 题：partial 1 + incorrect 7；22 correct + 1 partial + 7 incorrect = 30）

| 题 | 类型 | doc | answer_status | citation | 判定 | 判定理由摘要 |
|---|---|---|---|---|---|---|
| S02-042 | T1 | D4 | insufficient_evidence | unsupported | incorrect | 参考答案 23.4 dB，候选称文中无 Quality-Efficiency Chart 拒答 |
| S02-067 | T2 | D1 | insufficient_evidence | unsupported | incorrect | 参考答案有公式与 A/B 含义，候选称符号缺失拒答 |
| S02-113 | T3 | D1 | insufficient_evidence | unsupported | incorrect | 参考答案有曲率公式，候选称未给出拒答 |
| S02-123 | T3 | D2 | partial | partial | incorrect | 核心公式答成 A⁻¹b（参考 (I+RA)⁻¹b） |
| S02-179 | T4 | D5 | insufficient_evidence | unsupported | incorrect | 参考答案 50.1，候选称 Table 1 行被截断无法确定 |
| S02-222 | T6 | D2 | answered | supported | incorrect | 未给出 R>max{2nT_A,2κ/ε} 与残差界推导，称无定理 3.1 证明 |
| S02-232 | T6 | D11 | insufficient_evidence | unsupported | incorrect | 候选称原文无依据拒答，参考给出职业起点与经历 |
| S02-259 | T7 | D11 | answered | supported | partial | 时间顺序与任职答对，缺 MLIS 全称释义 |

- 其中 5 题为模型 `insufficient_evidence` 诚实拒答但参考答案存在（042/067/113/179/232）：主要对应图表/公式/表格行在现有语料中缺失或残缺（旧语料无公式节点、无图块、部分表格行截断），属检索语料能力边界，非 JSON/链路故障。
- S02-123/222 为推理/推导内容错误（incorrect 2）；S02-259 为缺术语释义的 partial（1）。
- 计数更正：非 correct 共 **8 题** = 拒答 5 + 内容错 2 + partial 1（原写「9 题」为笔误；8 = 30 − 22，且与 1 partial + 7 incorrect 一致）。

## 5. 限制与说明

- 问题 2（跨语言引用支持校验偏严）：本波按令**不重构**，仅记录（30 题 citation unsupported 8 题，其中多题为中文 claim 对英文原文无 ASCII 词项重合；数字/表号校验正常）。
- 未对 30 题结果做任何单题补丁、未调参、未复跑刷分；30 题后已停止，未自行启动 300 题。
- 回退：修复提交 `be72a7e` 可单独 revert 回 `581a074`；`docwise_qa_answer_max_tokens` 为输出长度配置（默认 2000），无 schema/迁移/功能开关变更；旧路径默认关闭时不受影响。

## 6. 下一步（等助手下令）

- 待裁决是否启动 300 题（硬上限 ≤700 POST / 85 万 tokens）；不自行启动。
