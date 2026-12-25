# W4.7 Ownership Amendment（A 总集成，2026-12-26）

- 依据：邹州批准 W4.7 路线；W4.6 最终验收 `204/300=68.00%`（候选 `be72a7e`，交付单 HEAD `01b5504`，分支 `refactor/weknora-agent-integration`，已推 origin+gitee）
- 路线：**不回退整个 W4.6**，保留 ContextPacker / JSON 修复 / claims / trace；修 `insufficient_evidence` 一票否决、部分回答、引用先行、证据分级、拒答前补召回；解析层公式 > 图表 > 表格
- 通用第一、论文适度强化；**禁止 300 题过拟合/单题特判**；翻译 OCR 与 `engine/**` 不动；固定模型套装 `bge-m3` + `bge-reranker-v2-m3` + `glm-4v-flash` + DeepSeek Flash（唯一付费）
- 冻结基线：代码候选 `be72a7e585801ab19bf4c8972d85c56921a7eb3c`，文档 HEAD `01b55044e923cc97734f6a6c362d51501291d5b1`；评测前已核对本地/远端一致
- 未合并 main、未迁主库、未切默认开关

## 1. 文件所有权（W4.7）

### A 独占（只有 A 可改）
- `backend/app/routers/ask.py`（问答收口、补召回编排、trace 透传、`/ask` 兼容字段）
- `backend/app/routers/agent.py`、`backend/app/agent/runtime.py`（**W4.7-2 追加 A 独占**：仅 Agent 链路结构化诊断投影的纯追加字段；已核对 B/C/D 分支均未改这两个文件；不改旧字段与场景/工具行为）
- `backend/app/llm.py`（问答提示词、JSON 结构/解析/修复、长度上限）
- `backend/app/decouple/answer_validation.py`（证据分级、仲裁、`answer_status` 推导）
- `backend/app/decouple/context_packer.py`（打包、显式引用缺失/重复候选辅助）
- `backend/app/decouple/query_analysis.py`（确定性查询理解）
- `backend/app/decouple/qa_trace.py`（trace 构造/脱敏/落盘）
- `backend/app/config.py`（仅问答相关默认值：`docwise_qa_answer_max_tokens=2400` 等）
- `backend/tests/test_weknora_a_w4_6_qa.py`、`backend/tests/test_weknora_a_w4_7_qa.py`
- `docs/weknora/W4_7_*`、`docs/weknora/A_W4_7_*`

### B 独占（只读引用，不得改）
- `backend/app/decouple/retrieval_backend.py`、`chunker.py` 及 B 测试/文档（检索/去重/邻居/续块等若在 B 范围）
- 若 B 需要新增 `contracts.py` 字段：先报 A 裁决，由 A 统一落 `contracts.py`

### C 独占
- `backend/app/decouple/parsers/**`、`backend/app/decouple/structure*` 等解析层文件与 C 测试/文档（公式/表格/图注补全）
- 不得改 `answer_validation.py` / `ask.py` / `llm.py`

### D 独占
- `frontend/src/**`、`frontend/tests/**`、D 文档（消费 W4.7 追加字段；不展示 `qa_trace` 细节）

### 共享只读 / 禁区
- `backend/app/decouple/contracts.py`：A 统一维护；B/C 需新增字段先提申请
- 禁区：`engine/**`、翻译 OCR 链路、`backend/tests/test_agent_core.py`、`frontend/src/style.css`、主库 `data/docwise.db`、`main` 分支、默认开关
- 子 Agent：全局 ≤4；**A=0**，B/C/D 各 ≤1 且只读

## 2. 集成顺序与分支

- 集成顺序：**C → B → A → D**（A 在集成分支按序合入；冲突由 A 裁决）
- A 开发分支：`feat/weknora-w47-a`（基线 `01b5504`）；集成分支仍为 `refactor/weknora-agent-integration`
- 各组交付须报：SHA、改动文件、真实测试输出、外部调用量（DeepSeek/免费模型分开）、限制、回滚方式
- 推送：origin + gitee，不强推；A 最终交付单更新后报新 SHA

## 3. W4.7 A 侧口径（本次实现，离线 fixture/mock 先行）

1. **提示词**（`llm.py`）：逐项找证据、强证据直接答、弱证据有限归纳、部分回答优先、核心全无证据才整体拒答、保留已答来源不清空、拒答前自检；新增输出字段 `supporting_excerpt` / `unresolved_parts` / `question_parts`；限长 answer ≤600 字、claims ≤8 条每条 ≤160 字、excerpt ≤180 字、JSON 约 2000 字、`max_tokens=2400`、`temperature=0.2` 不变
2. **仲裁**（`answer_validation.py`）：证据分级 strong / weak / none（词项重合不算强：需数字全中、引文逐字命中、或高覆盖近原文）；`insufficient_evidence` 不再一票否决有效 claims——有强支持部分 → `partial`，仅弱支持 → `partial` 且 `inference_only=true`，无有效支持 → `insufficient_evidence`；顶层 `source_block_ids` 从有效 claims 回填不清空
3. **补召回**（`ask.py` + `context_packer.py` 辅助）：表/图/公式明确点名但上下文缺证据，或候选重复块挤占（重复多余 ≥2 / 打包去重 ≥2）时，执行**一次**受限补召回（top_k=8），按 source_id/chunk_key/文本去重合并后重新打包；不递归；失败不影响主链路
4. **Trace**（`qa_trace.py` + `ask.py`）：记录 `model.raw_output`、`model.http_posts`、`model.tokens`（provider 未暴露时如实 null + available=false）、`answer.evidence_level`、`answer.inference_only`、`supporting_excerpt`、`unresolved_parts`、`question_parts`、`supplementary_recall`（triggered/reasons/query/added_source_ids/error）
5. **评测授权**：第一阶段离线 DeepSeek **0**；12 题 A/B 对照最多 **48 POST / 6 万 tokens**，须离线全绿后由助手按邹州授权推进；300 题锁定不刷分

## 4. 离线门禁（A 交付前）

- 新增 `tests/test_weknora_a_w4_7_qa.py`（提示词/字段解析/证据分级/仲裁/补召回/trace）
- 全量后端、ruff、契约闸 103、泄漏扫描、受保护两文件/主库/默认开关未变
- 12 题/6 题对齐文档与分类表：`docs/weknora/W4_7_question_alignment.md`
- 契约追加说明：`docs/weknora/W4_7_contract_addendum.md`
