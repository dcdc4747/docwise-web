# A-W4.7-1 问答口径校准离线交付单（A，2026-12-26）

- 任务：核实远端 HEAD → 发布 W4.7 ownership amendment → 对齐 12 回归题/6 上下文拒答题与统一分类表 → 提示词/证据分级仲裁/限长/一次受限补召回/trace 字段（离线 fixture/mock 先行）
- 开发分支：`feat/weknora-w47-a`（基线 `01b5504`；**尚未合入集成分支**，按 C→B→A→D 顺序待 C/B 交付后合入）
- **A-W4.7-1 代码/文档 SHA：`115806ee4a3bb1513d2d819b93076a577dfb0046`**
- 冻结基线：候选 `be72a7e585801ab19bf4c8972d85c56921a7eb3c`、交付单 HEAD `01b55044e923cc97734f6a6c362d51501291d5b1`（已核对本地/远端 origin+gitee 一致）
- 外部调用：**DeepSeek 0 POST / 0 tokens；bge-m3 0；bge-reranker 0；glm-4v-flash 0**（全部离线 mock/单测）
- 子 Agent：**0**（A=0）
- 未合并 main、未迁主库、未切默认开关

## 1. 交付文件

| 文件 | 改动 |
|---|---|
| `backend/app/llm.py` | W4.7 问答提示词（逐项找证据/强证据直答/弱证据有限归纳/部分回答优先/核心全无证据才拒答/保留已答来源/拒答前自检）；JSON 新增 `supporting_excerpt`/`unresolved_parts`/`question_parts` 解析与宽松归一；限长 answer≤600 字、claims≤8 条每条≤160 字、excerpt≤180 字、JSON 约 2000 字；`max_tokens` 默认 2400；temperature 0.2 不变；修复提示词同步压缩 |
| `backend/app/config.py` | `docwise_qa_answer_max_tokens` 默认 2000 → **2400**（唯一默认值变更，W4.7 批准） |
| `backend/app/decouple/answer_validation.py` | 证据分级 strong/weak/none（引文逐字/数字全中/高覆盖近原文为强；词项重合不算强）；`insufficient_evidence` 不再一票否决有效 claims；强支持→partial、弱支持→partial+`inference_only`、无有效支持→insufficient；顶层来源从有效 claims 回填不清空；新增 `evidence_level`/`inference_only`/`supporting_excerpt`/`unresolved_parts`/`question_parts` |
| `backend/app/decouple/context_packer.py` | 新增纯函数 `missing_explicit_refs`（表/图/公式点名但上下文缺标记）与 `duplicate_candidate_count`（重复候选多余条数） |
| `backend/app/routers/ask.py` | 补召回编排：`missing_explicit_refs` 或 `duplicate_crowding`（重复多余≥2 / n_dedup≥2）触发**一次**受限补召回（top_k=8，合并去重后重打包一次，不递归，失败不影响主链路）；trace/响应透传新字段；`_no_hit_structured` 补齐新字段 |
| `backend/app/decouple/qa_trace.py` | trace 追加 `model.http_posts`、`model.tokens`（provider 未暴露时 null+available=false）、`answer.evidence_level/inference_only/supporting_excerpt/unresolved_parts/question_parts`、`supplementary_recall` |
| `backend/tests/test_weknora_a_w4_6_qa.py` | 旧提示词限长断言更新为 2400/600 字/8 条/2000 字/修复 4 条 |
| `backend/tests/test_weknora_a_w4_7_qa.py`（新增） | 10 个离线用例：提示词与限长、新字段解析与缺省、insufficient 不一票否决、弱支持 partial+inference、无支持 insufficient、answered 回填来源与强规则、缺失引用/重复候选辅助、补召回（缺引用 + 重复挤占，各断言 retrieve 仅 2 次）、trace 新字段 |
| `docs/weknora/W4_7_ownership_amendment.md` | W4.7 文件所有权（A 独占 ask.py/llm.py/answer_validation/context_packer/query_analysis/qa_trace/config；B/C/D 边界与禁区） |
| `docs/weknora/W4_7_question_alignment.md` | 12 回归题/6 上下文拒答题交集与 13 题题目/参考映射（18 条目）、78 拒答统一分类表 |
| `docs/weknora/W4_7_contract_addendum.md` | 契约追加：JSON 字段、证据分级/仲裁、补召回、trace 字段、未变项 |

## 2. 关键对齐结果（详见 `W4_7_question_alignment.md`）

- 12 回归题（W4.5 correct → W4.6 incorrect 且 insufficient）：`017,064,094,100,104,108,119,144,262,273,278,281`
- 6 上下文拒答题：`064,094,104,108,144,260`
- **交集 5 题**：`064,094,104,108,144`；**并集 13 题**；12+6=18 条目（5 重复）；`260` 为 W4.5 correct → W4.6 partial（insufficient），不属“变 incorrect”的 12 题
- 78 拒答分类：正确拒答 16、公式/符号缺失 26、图/表/OCR 23、检索未送达 5、证据在上下文仍拒答 6、英文原词 2

## 3. 离线验证（真实输出）

- 新增用例：`pytest tests/test_weknora_a_w4_7_qa.py` → **10 passed**
- 相关回归：`tests/test_weknora_a_w4_6_qa.py`、`tests/test_weknora_b_w3_qa.py` 与全量一起通过
- **后端全量：1636 passed**（W4.6 基线 1626 + 10 新增；耗时 218.93s）
- `ruff check app tests`：**All checks passed**
- 契约闸 `backend/scripts/check_contract.py`：**通过，锚点 103 / 待实现 0 / 代码 103 = 声明 103**
- 泄漏扫描 `backend/scripts/scan_secrets.py --repo .`：**844 文件，发现 0 处**
- 受保护两文件与 `main` 的 `git diff` 为空（主仓哈希 `6eeef0f3…`/`d540f9cc…`）；主库 `docwise.db` 哈希前 16 位 `26faf405e192f157` 未变；默认开关未变（仅 `docwise_qa_answer_max_tokens` 默认 2000→2400）
- 前端未改（基线 69 files / 865 passed + build 仍适用；W4.7 前端字段消费由 D 负责）

## 4. 限制与未做项

- 本次仅离线实现与单测；**未运行 12 题 A/B 对照**（需离线全绿后由助手按邹州授权推进，硬上限 48 POST / 6 万 tokens），**未重跑 300 题**（锁定不刷分）。
- provider 层当前不暴露 token usage，trace 的 `model.tokens` 如实写 `null + available=false`；`model.http_posts` 记录本次问答模型 POST 数（含 repair）。评测脚本侧仍单独统计真实 POST/tokens。
- 补召回为一次受限尝试（top_k=8），触发条件为确定性规则；是否显著挽回检索未送达题需 12 题对照验证，不在本单声称收益。
- 解析层公式/图表/表格缺失（49/78 拒答）不在 A 本次范围，由 C 组按公式>图表>表格推进；B 组检索/去重/邻居改进待交付后按 C→B→A→D 合入。
- `tests/test_agent_core.py`、`frontend/src/style.css`、`engine/**`、翻译 OCR 未动；未合并 main、未迁主库、未切默认开关；子 Agent 0。

## 5. 回滚

- `feat/weknora-w47-a` 仅 1 个提交 `115806e`，可单独 revert 回基线 `01b5504`（未合入集成分支，回滚不影响其他组）。
- 无 DB schema/迁移；无默认功能开关变更；唯一配置默认值变更 `docwise_qa_answer_max_tokens=2400` 可随提交回退。
- 补召回仅在解耦 `/ask` 路径内生效，旧路径（默认开关关闭）不受影响。

## 6. 下一步（等指示）

1. 等 C/B/D 交付，按 **C → B → A → D** 合入 `refactor/weknora-agent-integration` 并复跑离线门禁。
2. 离线全绿后，经助手按邹州授权再做 12 题 A/B 对照（≤48 POST / 6 万 tokens），不自行启动。
3. 300 题锁定不刷分，是否重跑等负责人裁决。
