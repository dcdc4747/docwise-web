# W4.6 集成与裁决 #02：C/B 交付集成 + 字段与检索提案裁决（A，2026-12-26）

- 起始核实：集成分支 HEAD = `16eb41f8745ff4f3c4597b55b11c89210612f358`（与预期一致，工作树干净，origin+gitee 同步）。
- 本批合并：**C-W4.6** `c4cb02d`（merge `c66d6c2`）；**B-W4.6 文档** `bd9c53b`（merge `b3d03c1`）；本裁决与 A 侧已批字段实现随后提交。
- D-W4.6-1（`f5d0736`）**暂不集成**，按 C→B→A→D 顺序在 B-W4.6-2 集成后由 A 最后集成并跑前端全量+build。

## 1. C-W4.6 集成复核（PASS，无返工）

| 项 | 结果 |
|---|---|
| 分支/提交 | `refactor/weknora-parser` @ `c66d6c2`（`de2a1db` 实现/fixture/关系测试 + `c66d6c2` 审计/交付单）；基线 `16ad023` |
| 改动范围 | 仅 C 授权文件：`parsers/docx_parser.py`、`parsers/stage1_adapter.py`、`services/structured_parser.py`、`evidence_builder.py`、`tests/test_weknora_c_w4_6_relations.py`（10 用例）、`test_weknora_c_w4_fixtures.py`、5 新 fixture、`C_W4_6_delivery.md`/`C_W4_6_relation_audit.md`；未改共享/schema/其他组/前端/engine/OCR |
| 合并 | `c4cb02d`（无冲突） |
| 测试 | C 专项 **295 passed**（A 复核范围；C 报 309 含更广 parser 用例）；全量后端 **1613 passed**（1603 + 新增 10）；ruff 干净；契约闸 103=103=103 |
| 审查结论 | 表题—表格（caption_of_node_id→table+table_key）、正文—图注（DOCX/显式/Markdown；PDF 文字层无图块保持 null 不猜）、标题路径传递、Evidence 图注父级指向图块、S02-212 定位（图注文本在解析产物为 paragraph，传递未丢失，属检索排序/上下文选择）结论接受；无单题特判 |
| 暂缓/backlog | PDF 文字层 figure 抽取/legacy 重建注入图块元数据（需立项，涉及 legacy 解析链）；公式—解释显式关系字段（需契约/schema）；MinerU 独立 figure_caption 绑定（unknown，不猜）——均记 backlog，不阻塞 W4.6-2 |

## 2. B-W4.6 文档集成（PASS）

- 分支 `refactor/weknora-retrieval` @ `b3d03c1`（仅 `B_W4_6_report.md` + `B_W4_6_proposals.md`，无源码改动）；合并 `bd9c53b`。
- 报告结论接受：逐阶段 FTS 0.8311 → Dense 0.9106 → 并集覆盖 0.9589 → RRF 0.9239 → Rerank 0.9389 → 最终 0.9522；18/300 失败归因（候选未命中 14、rerank 淘汰 2、多页覆盖不足 2）；候选池 8/12/16 证据；R1 图表引用补充 FTS 覆盖 0.8394→0.8728、恢复 11/55；邻居补召并集 0.9589→0.9706 但无条件 +15.85 块/题；R4/R5 无增益或需全链路；结构字段缺口清单。
- 调用量核对：DeepSeek 0、glm-4v-flash 0、bge-m3 HTTP 0；免费 rerank 诊断约 900 次 / ~2.47M tokens（如实记录，非验收运行）；未跑任何 DeepSeek 评测。

## 3. 裁决清单（逐项：批准 / 暂缓 / 拒绝 + 字段定义与兼容）

### 3.1 已批准并**由 A 落地在 `contracts.py`**（`RetrievalHit` / `StructureNode` 只追加可选字段，默认 None/空，向后兼容）

| 类型 | 字段 | 类型 / 默认 | 兼容性 |
|---|---|---|---|
| `StructureNode` | `block_id` | `str \| None = None` | JSON 级已有（W4.5-1），补类型声明 |
| `StructureNode` | `caption_of_node_id` | `str \| None = None` | 同上 |
| `StructureNode` | `column` | `int \| None = None` | 同上 |
| `RetrievalHit` | `header_context` | `str \| None = None` | 新可选；由 B 在 `_build_hit` 从 `RetrievalChunk.header_context` 填充 |
| `RetrievalHit` | `caption` | `str \| None = None` | 新可选；caption 文本（无则 None） |
| `RetrievalHit` | `caption_of_node_id` | `str \| None = None` | 新可选；由 B 从 `source_locator["caption_of_node_id"]` 或节点元数据填充 |
| `RetrievalHit` | `evidence_keys` | `list[str] = []` | 新可选；默认空列表；不改变旧字段/旧序列化（旧测试全过） |
| `RetrievalHit` | `node_ids` | `list[str] = []` | 新可选；默认空列表 |

- 旧字段 `chunk_key/document_id/text/.../parent_*` 语义与形状不变；`api_adapter` 不强制透出这些字段到 `/ask` 旧响应（只供检索/上下文打包使用；如需前端展示另提 proposal）。
- A 同步在 `ContextPacker` 直接证据循环中实现：table/table_row 命中若带 `header_context` 且正文未包含该表头 → 直接证据文本前置 `header_context + "\n"`（不重复、不编造、无新 source_id）；已加单测。

### 3.2 C/B 结构字段提案

| 提案 | 裁决 | 理由 |
|---|---|---|
| `Evidence.evidence_type` | **暂缓（维持 W4.5 裁决）** | 需 `evidence_items` 新列→迁移；与 schema 冻结一并考虑；当前可用 `node.node_type`/`chunk_type` |
| `Evidence.caption_text` / `header_context` | **拒绝本波（不进契约）** | Evidence 落库表无对应列，加 contract-only 字段会在 DB 回读丢失；表头/表题可从 `ParsedTable`/`RetrievalChunk`/节点元数据取得，无需新增 |
| `caption` chunk 透传 `table_key`/`table_number`/`caption_of_node_id` | **批准（B-W4.6-2）** | `caption` 节点已有 `table_key`；caption chunk 写 `table_key`/`table_number`（从 key 推导），`caption_of_node_id` 写入 `source_locator["caption_of_node_id"]`（现有 JSON，不改 schema）；`RetrievalHit` 暴露对应可选字段；保持 chunk 文本不变 |
| `header_context` 进入 `_embed_text` | **批准（B-W4.6-2，带条件）** | 仅对 table/table_row 且有 header_context 时前置（已在文本中不重复）；改变 embedding 输入→缓存键自然变化；须用全新副本重建 + shadow 3 次（免费模型，记录次数/tokens；DeepSeek 0），门槛不降（R@5 中位 ≥0.9472、表格 26/26、串表 0、degraded 0）；若回归则回退/报告 |
| `header_context` 进入 ask 上下文 | **批准（A 已实现）** | ContextPacker 直接证据前置表头（见 3.1），保持 source_id/页级出处 |
| `RetrievalHit.header_context/evidence_keys/node_ids/caption_of_node_id` | **批准（A 已落地类型；B 填充）** | 见 3.1 |
| `_rerank_text` 加 heading_path/表题；`_embed_text` 加 table_number/caption | **暂缓到后续批次** | 涉及更广排序/缓存语义变化，需单因素 + 全链路 shadow/最终评测；本批先做 header_context 与 R1 |
| `Evidence`/`RetrievalHit` 其它字段（如完整 evidence 列表、parent 元数据扩展） | **暂缓** | 无当前实证需求，避免契约膨胀 |

### 3.3 B 检索优化提案

| 编号 | 裁决 | 要求 |
|---|---|---|
| **R1 图表引用补充召回** | **批准做全链路验证（B-W4.6-2）** | 通用确定性规则：从问句抽 `Fig./Figure/Table/Tab./图/表 + 编号`（归一化编号），在同文档块中按文本/结构字段匹配同引用（编号边界约束、去重、受候选上限约束），作为补充候选进入现有 RRF/rerank 流程，**不得绕过排序/不得单题特判/不得针对 300 题调参**；单因素实验；全量 shadow 3 次全报（免费模型，记录调用量；DeepSeek 0）；门槛 R@5 中位 ≥0.9472、表格 26/26、串表 0、degraded 0；无增益或回归则不合入/报告 |
| **R2 低召回邻居补召** | **原则批准，仅条件触发；实现暂缓到下一批** | **拒绝无条件扩展**（+15.85 块/题代价过大）；需先做触发阈值单因素实验（低候选覆盖/低分条件、上限块数、可复现）；本批不做，W4.6-3 视 R1/header 结果再立项 |
| **R3 上下文扩展** | **部分已覆盖，其余暂缓** | 父块/邻居/关系/表头已由 A ContextPacker（W4.6-1/本批表头前置）覆盖；检索排序层不额外扩展；如需更多 ask 上下文扩展另提 proposal 并控预算 |
| **R4 候选池 12/16** | **拒绝/暂缓（保持 top_n=8）** | 证据显示确定性 RRF R@5 下降、rerank 输入 +50%/+90%；§18 已冻结 top_n=8 |
| **R5 同页去重 / MMR** | **暂缓（backlog）** | MMR 无增益；同页去重可能损害同页多证据；需全链路再议 |
| **R6 结构信息进检索文本** | **部分批准（header_context，见 3.2）；其余暂缓** | `_embed_text` 加 table_number/caption、`_rerank_text` 加 heading_path/表题等留后续批次，需全链路验证与重跑 shadow/最终评测 |
| 公式—解释显式字段 / PDF figure 抽取 / MinerU figure_caption | **暂缓（backlog）** | 需契约/schema 或 legacy 解析链改造；不做单题补丁；S02-212 类问题由 R1/上下文选择/后续语料重建解决 |

## 4. 与 B-W4.6-2 并行实现的对齐要求

- **授权文件**：仅 `backend/app/decouple/chunker.py`、`retrieval_backend.py`、`backend/tests/test_weknora_b_w4_6_*.py`、`docs/weknora/B_W4_6_*.md`；**不得改** `contracts.py`/`ask.py`/`llm.py`/C/D/前端/共享文件（已批字段由 A 在集成分支落地，B 开工先 `fetch + merge --ff-only` 到最新 HEAD，使用 `RetrievalHit` 新字段）。
- **范围**：R1 图表引用补充召回全链路验证 + caption chunk 透传 `table_key`/`table_number`/`caption_of_node_id` + `RetrievalHit` 字段填充（header_context/caption/caption_of_node_id/evidence_keys/node_ids）+ `header_context` 进 `_embed_text`（条件前置、不重复）；不做 R2/R4/R5/R6 其余项、不改契约默认参数（`top_n=8` 等）、不改 schema。
- **实验与验收**：单因素；全新副本重建 + shadow 3 次全报（免费 bge-m3/bge-reranker，记录次数/tokens；DeepSeek 0）；门槛 R@5 中位 ≥0.9472、表格 26/26、串表 0、degraded 0；不变量跨页合并 0/重复表块 0/重复 logical_key 0/orphan 0/warning 0；后端全量 ≥1613 + 新增、ruff 干净；契约闸 103=103=103；主库/受保护/默认开关不变；交付单写 SHA/改动/真实输出/调用量/限制/回退。
- **裁决优先**：若 B 并行实现与本裁决冲突，以本裁决为准，A 集成时要求返工；A 合入前先在临时 worktree 做合并预检（含 A/C 代码）。

## 5. 后续与门禁

1. B-W4.6-2 交付 → A 先测再合（C→B→A→D 顺序）→ 合并后全量后端/ruff/契约/泄漏/受保护/主库/前端（D 前）。
2. **D-W4.6-1 最终集成**：B 集成后合并 D `f5d0736`，跑前端全量（预期 69 files/865）+ build + 后端全量 + 契约/泄漏/受保护/主库。
3. **本轮不跑任何 DeepSeek 评测**；8/30/300 题链路在最终候选冻结后由助手下令启动（预算上限按负责人授权：8 题 ≤16 次、30 题 ≤75 次/8 万 tokens、300 题 ≤700 次/85 万 tokens；触上限/429/连续修复失败/trace 缺失/配置不一致即停）。
4. 未合并 `main`、未迁主库、未切默认开关、未动 `test_agent_core.py`/`style.css`/翻译 OCR/`engine/**`；子 Agent A=0。
5. 回退：C 合并 `c4cb02d`、B 文档 `bd9c53b`、本裁决与 contracts/context_packer 改动均可单独 revert；无 DB/schema/开关变更。
