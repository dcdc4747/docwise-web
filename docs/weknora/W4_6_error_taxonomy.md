# W4.6 错误分类与验收清单（A，2026-12-26）

## 1. 基线错误分类（基于 W4.5 严格评测 300 题，冻结基线）

> 计数来源：`.weknora_w4_eval/out/strict/judge_results_w4strict.jsonl` 与 `answers_locked_w4strict.jsonl`；按 judge reason 文本初步归类（需人工复核，标注"初步"）。总计：correct 226、partial 23、incorrect 51（含 6 条模型非 JSON）。

| 编号 | 类别 | 基线计数 | 典型表现 | 主要归因（待 W4.6 验证） | 责任组 |
|---|---|---|---|---|---|
| **E1** | 模型 JSON/结构失败 | 6（incorrect） | `ProviderBadResponseError: 模型返回的内容不是合法 JSON`；空答案判 incorrect | 未启用 JSON mode/无修复重试（`_json_repair_enabled` 默认路径/开关） | A（llm.py） |
| **E2** | 上下文缺证据（页命中但证据块未入 top-k 上下文） | 归入 E3 拒答（如 S02-212） | 页级 R@5 命中但 top8 为同页邻块；图注/表题/表头/公式未随关系补齐 | ContextPacker 未按显式关系补图注/表题/表头/公式/邻居；候选池/排序未区分证据角色 | A（ContextPacker）+ C（关系字段）+ B（检索） |
| **E3** | 有证据却拒答（模型称原文没有/无法确定） | **32**（incorrect，初步） | 参考答案明确给数值/符号/机构/定义，候选答"文本未给出/无法确定" | E2 上下文缺证据为主；也可能提示词/结构化输出约束不足或截断 | A（ContextPacker/提示词）+ B/C |
| **E4** | 答案不完整/含糊 | partial 16 + 1 含糊 + incorrect 2（初步） | 多子问只答一部分；缺关键符号/系数/数值；"答对一部分" | 上下文截断/预算分配、claim 未拆分导致漏点、模型行为 | A（ContextPacker/claims） |
| **E5** | 数值/单位/符号错误 | 3（incorrect，初步） | 21.35 dB 缺失、Õ vs O 记号、数值错 | 证据块缺失/数字未约束、支持校验缺失（未发现 claim 数字不在来源） | A（answer_validation）+ B/C |
| **E6** | 表格/页码归属错误 | 2（incorrect，初步） | 表格行/列/表号错、串表 | 表题/表头未随表行补齐；表号校验仅覆盖部分 | A（ContextPacker）+ C（表题/表头关系） |
| **E7** | 引用不支持/伪造出处 | 基线未单独统计（严格评测按答案判分，未判引用） | source_ids 存在但 claim 无支撑；未知 source_id | 当前仅"存在校验"（`_keep_known_sources`），无确定性支持校验 | A（answer_validation） |
| **E8** | 上下文预算/截断/去重损失 | 基线未单独统计 | 直接证据被父块/重复文本挤占；超预算丢证据 | 无统一 ContextPacker；父块重复淹没子块 | A（ContextPacker） |
| **E9** | 查询理解错误（表号/图号/实体/意图） | 归入 E3/E4（待 30/300 题复核） | 问"图1/表E.5"但检索/关系补充未针对 | 无确定性 QueryAnalysis；表号/图号/续问线索未贯通 | A（query_analysis）+ B |
| **E10** | Provider/网络/超时/限流 | 0（基线 answer_errors 全为 JSON） | 503/超时/限流 | Provider 层既有韧性 | A（llm.py 保留） |
| **E11** | 检索未命中/降级（非答案层） | 基线 shadow 已知（R@5 0.9522） | 金标页未进 top5 / degraded | 检索/切块（B/C） | B/C |

- 结构信号：**incorrect 51 中 32 为拒答（63%）**、6 为 JSON 失败（12%）、数值/表格/不完整合计 7（14%）、其他 6（12%）；partial 23 中 16 为不完整（70%）。W4.6 重点应落在 **E2/E3（证据进入上下文 + 关系补齐）**、**E1（JSON mode+修复一次）**、**E7（引用支持校验）**、**E4/E5（claims 拆分与数字约束）**。
- 归类口径：E2 与 E3 需在获批的 30/300 题评测中结合 trace（context_pack 是否含正确证据、证据角色）区分；未测前不把"归因"当结论。

## 2. W4.6 验收清单

### 2.1 通用门禁（每批）
- 后端全量 pytest 全过（基线 1587 + 新增；旧断言不删减）；`ruff check .` 干净。
- 前端（动前端时）：vitest ≥840 + 新增全过 + `vite build` 成功；`style.css` 未改。
- 契约闸 **103 = 103 = 103**（不新增/删除路由；仅 `/ask` 请求/响应追加字段不改端点数）；泄漏扫描 0；受保护两文件/主库哈希未变；默认开关全 `false`。
- **DeepSeek 调用 0**（W4.6-0..3；任何 8/30/300 题运行须负责人另行批准）；免费模型调用如实记录次数/tokens；固定模型不换。
- 交付单含 SHA、改动文件、测试真实输出、外部调用量、限制与回退；不合并 main、不迁主库、不强推。

### 2.2 W4.6-0（本批，文档/接口）
- [x] 核实远端 HEAD = `16ad023`；工作树干净。
- [x] `W4_6_ownership_amendment.md`（ask.py/llm.py A 唯一写入，旧 B 授权撤回；共享文件 A 独占）。
- [x] `W4_6_contract_draft.md`（§19：QueryAnalysis / ContextPacker / 结构化答案 / 引用支持 / QA Trace / API 字段 / 配置）。
- [x] `W4_6_baseline_freeze.md`（SHA/副本/指标/文件哈希/调用量/协议）。
- [x] `W4_6_error_taxonomy.md`（错误分类 + 验收清单）。
- [x] `W4_6_interfaces.md`（给 B/C/D 的接口发布与任务卡）。
- 无代码改动、无 DeepSeek 调用、无主库/开关/受保护文件变更。

### 2.3 W4.6-1（A 核心，实现 + 单测，全 mock 无 DeepSeek）
- [ ] `query_analysis.analyze_query`：键/枚举与 §19.1 一致；纯函数确定性；单测覆盖中英文、表号/图号/公式/续问。
- [ ] `ContextPacker.pack`：direct 优先；focus；父块不重复淹没子块（同 parent 仅 1 次、`parent_delta`/`parent_covered_by_child`）；关系补充（table_caption/table_header/figure_caption/formula/neighbor，≤`max_relations`，无关系不编造）；去重（source_id/文本）；统一预算不超；截断按句末并记 `truncated/original_chars/kept_chars/reasons`；excluded 原因枚举；相同输入相同输出；单测覆盖预算边界/空命中/重复文本/未知 source。
- [ ] `qa_trace`：每次 `/ask` 构造 trace（query、候选、排序、上下文包、source_ids、原始输出、json_status、request_count、latency）；`docwise_qa_trace_enabled=false` 默认不写盘；开启写 JSONL 且无 Key；`debug=true` 响应内联；单测校验字段完整性与脱敏。
- [ ] `llm.answer_question`：JSON mode 开启（`json_mode=True`）；解析失败**最多修复 1 次**（`request_count=2`）；两次失败返回结构化 `answer_status="error"`/`json_status="failed"`（HTTP 200 诚实提示，不 500、不编造）；provider 错误保持 503；单测 mock provider 覆盖 ok/repaired/failed。
- [ ] `answer_validation`：存在校验（未知 source 丢弃记 `dropped_source_ids`）+ 确定性支持校验（数字缺失→weak/unsupported；词项/引号重合；表号三态复用 `citation_check`）；`claims[].support` 与 `answer_status` 推导一致（answered/partial/insufficient_evidence/no_hit/error）；旧 `verification` 形状不变。
- [ ] `/ask` 响应追加字段：`answer_status/claims/citation_check/json_status/request_count/qa_trace_id/qa_trace`（旧字段语义不变）；`AskRequest.debug` 可选；契约闸仍 103；旧测试全过 + 新单测。
- [ ] 测试真实输出、ruff、契约闸、泄漏、受保护/主库/开关检查；DeepSeek 0。

### 2.4 W4.6-2（C→B→A 集成，检索/结构侧）
- [ ] C-W4.6-1（关系数据保障）：图注/表题/表头/公式/邻居可由 `nodes`/`evidence`/`tables`/`chunks` 只读查询；不改 schema；单测/fixture；全量回归。
- [ ] B-W4.6-1（检索侧，可选）：只读消费 `QueryAnalysis` 做 hints/候选池实验（单因素；确定性先筛；完整 rerank ≤2 档；3 次全报）；**不改 ask.py/llm.py**；不改契约默认参数（需 proposal）；shadow 3 次：`chunks_auto R@5` 中位 ≥0.9472、表格 26/26、串表 0、degraded 0；DeepSeek 0。
- [ ] A 集成 C→B→A：先测再合；最终代码重建副本与基线 chunk_hash/指标对照；记录模型调用量（免费）；全量/ruff/契约/泄漏/受保护/主库/前端。

### 2.5 W4.6-3（最终候选与评测，另行批准）
- [ ] 冻结最终候选 SHA；干净副本重建 + shadow 3 次（免费模型，记录次数/tokens）；DeepSeek 0。
- [ ] 8 题冒烟 / 30 题 / 300 题 QA 评测：**仅负责人在每档另行批准后执行**；记录实际 DeepSeek 调用次数/tokens（按批准上限，触闸即停）、严格通过率/partial/incorrect、JSON 失败率、引用支持率、拒答率、context_pack 统计、逐题 trace 与错误分类（E1–E11 前后对比）；不挑单次最优、不 300 题过拟合。
- [ ] `W4_6_acceptance.md`；合并 main / 主库迁移 / 影子 / 切开关仍按 `W5_applications.md` 逐项另行批准（W4.6 不自动执行）。

### 2.6 质量验收指标（冻结目标；量化以获批评测为准）
1. **确定性**：ContextPacker 预算 100% 遵守、excluded 原因 100% 记录、相同输入相同输出（单测）；trace 字段完整率 100%（单测）；未知 source 0 进入 `source_block_ids`。
2. **结构化答案**：JSON mode 生效；JSON 修复最多 1 次且 `request_count` 准确；两次失败 `answer_status="error"` 而非空答案/500；`answer_status` 与 `claims[].support` 一致。
3. **引用支持**：每条 claim 有 support 判定；含数字 claim 若数字不在引用来源中必须 `unsupported`/`weak`（单测）；`table_mismatch` 旧语义不变；`citation_check` 覆盖 100% claims。
4. **检索不回退**：shadow `chunks_auto R@5` 3 次中位 ≥0.9472；表格 26/26、串表 0；确定性阶段三次一致。
5. **答案质量（需批准评测）**：严格通过率相对基线 75.33%（226/300）不下降且目标提升；E1 JSON 失败率下降；E3 拒答率下降；引用支持率提升；具体目标在批准 30/300 题评测前由负责人确认（不得用评测集调参）。
6. **纪律**：无单题补丁、无 300 题过拟合（diff 审查 + 通用机制说明）；无主库/开关/main/受保护/OCR/engine 改动；无 Key 泄漏。
