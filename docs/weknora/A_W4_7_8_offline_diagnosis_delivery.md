# A-W4.7-8 离线定位 104/278/262 + 通用英文原词规则 + 20 题方案交付单（A，2026-12-26）

- 任务：DeepSeek 0 离线定位 104/278/262、通用修复（262 英文原词规则）、treatment 成本评估（只报方案）、测试门禁、20 题方案待裁决
- 集成分支：`refactor/weknora-agent-integration`（未合 main）
- 改动前 HEAD：`92d2ed9`；本次代码/文档提交见末尾（推送后报新 HEAD）
- 外部调用：**DeepSeek 0 POST / 0 tokens**；免费 BGE：rerank 3 次 / 4,838 tokens、embedding HTTP 0（离线复现 3 题）；glm-4v-flash 0
- 子 Agent：0
- 未合并 main、未迁主库、未切默认开关、未删数据、未动 `test_agent_core.py`/`style.css`/`engine/**`/翻译 OCR

## 1. 改动文件

| 文件 | 改动 |
|---|---|
| `backend/app/llm.py` | `_QA_SYSTEM_PROMPT` 追加第 8 条通用规则：英文术语、专名、缩写须原样保留（可附中文解释）；问题明确要求保留英文原词时不得只给中文译名。未做其他提示词精简/字段改动 |
| `backend/tests/test_weknora_a_w4_7_qa.py` | 提示词断言增加“英文原词保留”“不得只给中文译名” |
| `docs/weknora/W4_7_offline_diagnosis_104_278_262.md` | 104/278/262 逐题证据与定位、成本评估、处置建议 |
| `docs/weknora/W4_7_contract_addendum.md` | 提示词说明补第 8 条通用规则 |
| `docs/weknora/A_W4_7_8_offline_diagnosis_delivery.md` | 本交付单（含 20 题方案） |

## 2. 逐题离线定位结论（详见诊断文档）

方法：在 `w47_corpus2/eval_db_tables_w47corpus2.db` 上离线复现 `/ask`（解耦 chunks+hybrid+ContextPacker，debug trace，模型调用替换为离线 stub），取实际入上下文 `items` 与 `qa_trace`；不调用 DeepSeek。

| 题 | 证据在上下文？ | 拒答/错误层 | 结论与处置 |
|---|---|---|---|
| **S02-104**（D9 AALL Spectrum 起始页） | **否**：上下文 8 块均无 `20 AALL SPECTRUM \| WWW.AALLNET.ORG`；新语料 D9 page1 无页脚块（旧语料有 `ev:9:p0_b12` 等 4 个页眉页脚块）；新解析日志 `已过滤 4 个页眉/页脚/页码/无内容块` | **解析（C）**：新 PyMuPDF 页眉/页脚过滤误删期刊名+页码+URL 元数据页脚；非检索排序问题（语料已无块） | A **不做提示词硬凑**；转交 C：页眉页脚过滤增加元数据豁免（保留为 metadata/footer 块或页面块并标记），加 D9 p1 页脚回归用例；重建后复核证据入上下文。停在该题等裁决 |
| **S02-278**（D10 OCR 发文字号核对） | **否（正确写法不在文字层）**：上下文含 OCR 原文 `p0_b1=组委会发【2026]006号`，但 `〔2026〕` 在任何块/块文本中均不存在；正确写法只在原页图像 | **视觉/OCR 原图核对（C/视觉线，T8）**：文字证据缺失，纯文本模型诚实拒答（model_insufficient）合理 | A **不做提示词硬凑**；转交视觉线：glm-4v-flash 只读原页右上角补 visual 证据（标 visual_only/verified_cross_modal），或评测口径单列为应拒答/视觉核对类。停在该题等裁决 |
| **S02-262**（D13 精细化似然模型两条路径） | 中文正文证据在上下文（中心路径/边缘路径），但 **central route / peripheral route 英文原词不在 D13 语料**（D13 全量 g2：central 0、route 0、peripheral 仅参考文献标题 1 处）；原提示词未要求保留英文术语原样 | **语料/题目层（缺英文原词）+ A 提示词通用规则缺失** | A 已加**通用第 8 条英文原词保留规则**（不针对 262 特判）；对 262 因语料无原词无法凭空产生（不硬编码/不编造），若需完全修复需语料或评测口径处理 |

## 3. treatment 成本评估（只报方案，未改精简）

- 两臂 token 构成（12 题）：control 总 23,925（prompt 20,334 / completion 3,591；作答 19,301 / 判定 4,624）；treatment 总 32,146（prompt 25,055 / completion 7,091；作答 27,164 / 判定 4,982）。
- 差异：prompt +4,721（+23.2%）、completion +3,500（**+97.5%**）；作答 +7,863（+40.7%），判定 +358（+7.7%）。
- 主因：**输出字段/长度扩充**（answer 300→600、claims 5×120→8×160、新增 supporting_excerpt/unresolved_parts/question_parts、max_tokens 2000→2400）导致 completion 近乎翻倍；其次提示词变长（7 步方法+schema）；S02-100 触发补召回新增 1 块上下文（该题 3,723 vs control 2,202）；判定仅小幅增加。
- 精简方案（**本步不改，仅方案**）：A. 提示词压缩（7 步合并为 3 段、schema 一行紧凑示例）预计省 ~200–300 prompt tokens/题；B. 字段上限微调（answer 500、claims 6，保留 excerpt/unresolved/question_parts）预计省 ~100–200 completion tokens/题；合并预计单题降 ~10–15%（300–500 tokens），但会改变已验证行为，需重新验证；本次仅新增第 8 条规则（约 +50 字/题，<0.5%）。

## 4. 测试与门禁（真实输出）

- 相关测试：`tests/test_weknora_a_w4_7_qa.py` + `tests/test_weknora_a_w4_6_qa.py` → **33 passed**
- **后端全量：1660 passed**（210.37s，`--basetemp` 临时目录）
- `ruff check app tests`：**All checks passed**
- 契约闸：**通过，103 = 103 = 103**
- 泄漏扫描：**871 文件，0 命中**
- 受保护两文件与 main diff 为空；主库 `26faf405e192f157…` 未变；默认开关相对 `01b5504` 仍仅 `docwise_qa_answer_max_tokens` 2000→2400

## 5. 20 题小样本方案（只报不跑，待裁决）

- **定位**：W4.7 候选（含本次通用英文规则）在**新语料**上的独立小样本；20 题本波不跑，300 题继续锁定等邹州批准。
- **选题口径**：从 `02_eval_set_samples.jsonl` 300 题中**排除已用题**：12 道回归题（017/064/094/100/104/108/119/144/262/273/278/281）+ `S02-260`（上下文拒答观察题）+ 26 道表格复核题（table_recheck 26 个 sample_id）→ 剩余 261 题；按 `question_type` 分层、按组大小比例用最大余数法分配 20 名额（平局类型名升序），组内按 `sample_id` 排序等距抽取（同 30 题规则，不挑题、不与调参绑定）。预计名额（261 题池、确定性计算）：T1 3 / T2 4 / T3 3 / T4 1 / T5 3 / T6 2 / T7 2 / T8 2（合计 20；T4 剩余池仅 13 题故名额 1；运行前冻结并写 JSON）。
- **单臂还是 A/B**：**建议单臂（treatment 20 题）**。理由：硬上限 40 POST/8 万 tokens；20 题单臂 = 20 作答 + 20 判定 = 40 POST（预计 ~54k tokens，在 8 万内）；若 A/B 20 题需 80 POST 超限，A/B 10+10 每题仅 10 题噪声大且仍占满 40 POST。单臂覆盖 8 个题型，统计意义更好；历史对比需注明新语料不可直接横比 W4.6/W4.5。
- **执行口径**：生产 `/ask` 解耦链路 + debug trace；同新语料副本 `w47_corpus2/eval_db_tables_w47corpus2.db`（复制临时库）；`deepseek-flash`（唯一付费）、`bge-m3` + `bge-reranker-v2-m3`（免费，单独计数）、`glm-4v-flash` 0；配置与 12 题 treatment 一致（max_tokens 2400、context 12000/item 4000/relations 6、json_mode、trace_enabled=False、json_repair=True、top_n=8/rrf_k=60）；判定同 RUBRIC（temperature 0/thinking disabled/json_object）。
- **硬上限与停闸**：总 DeepSeek HTTP POST ≤**40**、tokens ≤**80,000**（每次调用前 reserve：作答 6,500 / 判定 1,800；不足即停）；任一超限/429/连续 2 题 JSON repair 失败/`qa_trace` 缺失/配置不一致/HTTP 非 200 → 立即停并报已完成题数、已用 POST/tokens、stopped_reason；不自动扩预算、不重跑已完成题。
- **成功门槛（建议）**：20/20 完成且 trace 完整、error=0、json failed=0；**strict correct ≥14/20（70%）**；`insufficient_evidence` 非 correct 拒答 ≤5/20；引用/证据字段（claims/evidence_level/unresolved/supplementary_recall）均有记录。
- **停损条件（建议）**：完成前 10 题时若 correct ≤4 或非正确拒答 ≥5，或触发任一停闸 → 立即停并汇报，不继续后 10 题；不针对单题补丁/调参。
- **逐题记录**：sample_id/doc/type、POST、tokens（作答/判定分开）、answer_status、refusal_reason、json_status、request_count、citation_check.status、claims 支持分布、evidence_level、inference_only、valid_claim_ids 数、unresolved 数、supplementary_recall（attempted/trigger/outcome/added）、trace 完整、latency、verdict/judge_reason；汇总 correct/partial/incorrect、严格通过率、拒答/引用分布、POST/tokens 总量、免费 BGE 计数、输出路径。
- **不跑项**：本步不跑 20 题、不跑 300 题；是否先等 C 修 104 页脚/278 视觉再跑 20 题，由负责人裁决（建议：20 题可先按本方案跑，同时 C 修 104/278 后在下一批验证；若要求 20 题必须含新修 104/278 则等 C 修复后再跑）。

## 6. 限制与回滚

- 104（C 页眉/页脚过滤）与 278（视觉/OCR 原图）未修，按令停在裁决；A 仅加通用英文原词规则（不针对 262 特判、未对 300 题过拟合）。
- 提示词新增规则会改变当前候选行为（未重跑 12/20/300）；成本精简未实施。
- 回滚：本次提交仅 `llm.py` 提示词 1 条 + 测试断言 + 文档，可单独 revert；无 schema/迁移/开关变更；主库/受保护文件未动。
