# W4.7 12 题 A/B 对照协议（A，2026-12-26；本步不执行，待 C/B 集成后由助手另行开工）

- 目的：在**不污染口径**的前提下，验证 W4.7 A 侧改动（提示词/证据分级仲裁/部分回答/一次受限补召回）对 12 道回归题的影响；不重跑 300 题（300 题锁定不刷分）。
- 本步状态：**仅备协议，不调用 DeepSeek、不写/不跑评测脚本**；等 C→B→A 集成完成、离线门禁全绿后，由助手按邹州授权另行开工。
- 题号以 `docs/weknora/W4_7_question_alignment.md` 为准。

## 1. 题号（12 道回归题，固定顺序）

`S02-017, S02-064, S02-094, S02-100, S02-104, S02-108, S02-119, S02-144, S02-262, S02-273, S02-278, S02-281`

- 口径：W4.5 严格评测判 correct → W4.6 判 incorrect 且 `answer_status=insufficient_evidence`。
- 备注：6 道上下文拒答题中的 5 题（064/094/104/108/144）已包含在这 12 题内；`S02-260` 为 W4.5 correct → W4.6 partial（insufficient），作为观察项单列，不计入 12 题主指标（若追加会多 1 题×2 臂×2 调用，需另行批准预算）。

## 2. 单变量口径

- **同一基线代码树**：两臂均来自同一集成提交（C→B→A 合入后的集成分支）；控制臂（B）为“该树 revert A-W4.7 改动（提示词/仲裁/补召回/trace 字段）”，实验臂（A）为“该树含 A-W4.7 改动”。两臂仅 A 侧问答逻辑不同，检索/切块/解析/DB/配置完全相同。
- **同一数据副本**：从冻结基础库 `.w2_a_verify/eval_db_tables_a.db`（sha256 `592b055d…`）全新复制 → 集成分支代码重建一次（不叠加旧代）→ 两臂各自复制同一重建库的临时副本（`ab12_control.db` / `ab12_treatment.db`），不写主库。
- **同一模型与参数**：`deepseek-flash`（唯一付费）、`bge-m3` + `bge-reranker-v2-m3`（免费，磁盘缓存）；`temperature=0.2`；`docwise_qa_json_mode=True`、`docwise_qa_trace_enabled=False`、`docwise_stage1_deepseek_json_repair=True`、`docwise_qa_context_max_chars=12000`、`item_max_chars=4000`、`max_relations=6`、`hybrid_top_n=8`、`rrf_k=60`；A 臂 `docwise_qa_answer_max_tokens=2400`（B 臂按基线 2000，仅随 A 改动差异）。
- **同一链路**：生产 `/api/tasks/{id}/ask`（解耦 chunks + hybrid + debug trace）；A 臂启用补召回，B 臂无补召回。
- **同一判定**：阶段 0 严格评测同一 RUBRIC（`deepseek-flash`，temperature 0，thinking disabled，json_object，max_tokens 700）；答案空/error 直接 incorrect 不调判定。
- **同一顺序**：先跑完 B 臂 12 题答案并锁定，再跑 A 臂 12 题答案并锁定，最后统一判定；两臂题目顺序一致（按 sample_id 升序），不做单题重跑或挑题。

## 3. 预算与硬上限

- **DeepSeek 实际 HTTP POST ≤ 48 次**（预算分解：B 臂 12 次作答 + A 臂 12 次作答 = 24；判定 24 = 48；任何 JSON repair 重试、判定重试均计入 POST，触顶即停；判定预算不足时先停并汇报，不超发）。
- **tokens ≤ 60,000**（prompt + completion 累计；每次调用前按 reserve 预留：作答预留 6,500、判定预留 1,800；剩余额度不足即停，不自动扩预算）。
- 免费模型（bge-m3 / bge-reranker-v2-m3）单独计数（次数/tokens/重试/缓存命中），不占 DeepSeek 预算。
- 不自动扩预算、不重跑已完成部分刷分、不换模型/参数。

## 4. 停闸条件（任一触发立即停并汇报）

1. DeepSeek HTTP POST 达到 48 或 tokens 达到 60,000（或预留后不足）；
2. 任一调用返回 429 / 限流；
3. 连续 2 题 `json_status=failed`（连续 JSON repair 失败）；
4. 任一题 `qa_trace` 缺失（`debug=true` 返回无 `qa_trace`）；
5. 配置与基线不一致（脚本启动断言）；
6. HTTP 状态非 200（除限流外亦停，记录 detail）；
7. 检索/补召回异常导致无上下文且无法如实记录。

触发后保留已完成题目的锁定 JSONL，汇报：已完成题数、已用 POST/tokens、`stopped_reason`、逐题记录；不自行续跑。

## 5. 记录与汇报

- 逐题记录：`sample_id, arm, http_status, http_posts_delta, tokens_delta, answer_status, refusal_reason, json_status, request_count, citation_check.status, claims 支持分布, evidence_level, inference_only, valid_claim_ids 数, unresolved 数, supplementary_recall.{attempted,trigger,outcome,added_count}, trace 完整, latency_ms, verdict, judge_reason`。
- 汇总：两臂 `correct/partial/incorrect` 与严格通过率（分母 12）、拒答题数（`answer_status=insufficient_evidence`）、`refusal_reason` 分布、`citation_check` 分布、`json_status` 分布、`error` 数、trace 完整数、POST/tokens（作答/判定分开）、免费模型调用量、输出文件路径。
- 对照解读：逐题列出 A/B 判定变化（correct↔partial↔incorrect）与 `answer_status`/`refusal_reason` 变化；主指标为 12 题严格通过率差，次指标为拒答率与 citation 分布；不因单题结果调参/补丁。
- 输出目录（计划）：`.weknora_w4_eval/out/w47_ab12/`（汇总 JSON + 锁定 JSONL + 控制台日志）。

## 6. 与 300 题的关系

- 本协议只跑 12 题 A/B；**300 题锁定不刷分**，是否重跑 300 题等负责人裁决；本协议不自动启动 300 题。
