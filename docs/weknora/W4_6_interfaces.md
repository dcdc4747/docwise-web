# W4.6 接口发布与任务卡（A，2026-12-26，给 B/C/D）

- 基线：`refactor/weknora-agent-integration`；W4.6 起始基线 `16ad02343279bb63bd90078748aa168f58e2ce90`；本批文档提交后最新 HEAD 见 A 推送消息（各组开工前 `git fetch origin && git merge --ff-only origin/refactor/weknora-agent-integration` 到最新 HEAD，不能快进立即停手报 A）。
- 依据：`W4_6_ownership_amendment.md`（A 唯一写 `ask.py`/`llm.py`，旧 B 授权撤回）、`W4_6_contract_draft.md`（§19 契约草案）、`W4_6_baseline_freeze.md`、`W4_6_error_taxonomy.md`。
- 集成顺序：**C → B → A → D**（每批先测再合；禁止多组同时改同一文件；共享文件仅 A）。
- 子 Agent：**A = 0**；B/C/D 各 ≤1 只读子 Agent；全局 ≤4。
- **W4.6-0..3 DeepSeek 调用 = 0**；8/30/300 题评测须负责人另行批准；免费模型（bge-m3/bge-reranker-v2-m3/glm-4v-flash）可跑但记录次数/tokens；固定模型不换。

## 1. 已发布接口（冻结给各组）

### 1.1 给 C：结构关系数据契约（只读，供 A 的 `RelationResolver` 消费）

- 已有字段（W4.5-1 已落地）：`ParseArtifact.structure.nodes[*]`：`node_id/node_type/level/text/markdown/page/bbox/heading_path/table_key/block_id/caption_of_node_id/column/char_start/char_end`；`markdown_doc`（anchors/protected_regions）；`EvidenceItem`（`evidence_key/legacy_block_id/block_id/page/table_key/table_number/heading_path/source_locator`）；`ParsedTable`（`table_key/table_number/caption/caption_block_id/caption_evidence_key/header_rows/raw_text/gfm_markdown/html_markdown/has_spans`）；`retrieval_chunks`（`chunk_type/chunk_level/parent_chunk_key/table_key/header_context/protected_kinds/source_locator/evidence_key`）。
- C 需保障（W4.6-C1）：
  1. 图注→图节点/表节点的 `caption_of_node_id` 可稳定解析（DOCX/PyMuPDF/结构化引擎；推不出保持 null，不编造）；
  2. 表题（`caption` 节点）带 `table_key` 且能与表节点/`ParsedTable` 对应；表头 `header_rows`/`header_context` 可读；
  3. 公式节点（`formula`/`protected_kinds=formula`）与同页/同章节顺序可读（供 `formula`/`neighbor` 关系）；
  4. `structure.nodes` 顺序、`page`、`heading_path` 可支持"同页/同章节相邻节点"查询（neighbor 关系）。
- 不改 DB schema、不改 `contracts.py`、不引入模型调用；可补 fixture/测试/结构审计（C 授权文件内）。

### 1.2 给 B：检索命中字段与 `QueryAnalysis` 只读消费

- 命中必须保留（A 的 ContextPacker/trace 依赖）：`text`、`source_id_of(hit)`/`legacy_block_id`、`chunk_key`、`chunk_type`、`chunk_level`、`parent_chunk_key`、`parent_text`、`table_key`、`table_number`、`header_context`、`protected_kinds`、`evidence_key`、`source_locator`、`page`、`scores`、`ranks`、`flags`、`generation`、`chunker_version`。
- `QueryAnalysis`（§19.1）由 A 在 `backend/app/decouple/query_analysis.py` 实现后，B 可**只读**消费其 dict（`intent/table_refs/figure_refs/formula_refs/numbers/terms/is_continuation`）做检索 hints 实验；不得改 A 模块、`ask.py`、`llm.py`；新增 `RetrievalQuery` 字段需先向 A 提 proposal（A 改 contracts.py）。
- B 不得改契约默认参数（`chunk_size_max=900`/`chunk_size_min=120`/`parent_child=true`/`min_paragraph_merge=true`/`top_n=8`）；如需改先 proposal。

### 1.3 给 D：冻结的 `/ask` API 追加字段（D 只读消费，不改后端）

- 请求 `AskRequest` 追加可选：`debug: bool = false`。
- 响应追加可选（旧字段 `answer/source_block_ids/mode/retrieval/verification/evidence/chunks` 不变）：
  - `answer_status: "answered"|"partial"|"insufficient_evidence"|"no_hit"|"error"`
  - `claims: [{claim_id, text, source_block_ids: [str], support: "supported"|"weak"|"unsupported", reason: str}]`
  - `citation_check: {status: "supported"|"partial"|"unsupported"|"no_claim", claims: [...], table_verification: object|null, dropped_source_ids: [str]}`
  - `json_status: "ok"|"repaired"|"failed"`；`request_count: int`；`qa_trace_id: str|null`；`qa_trace: object|null`（仅 `debug=true`）
- D 不得改 `ask.py`/`llm.py`/`api.json`/`docs/contracts/**`；不新增/删除后端路由（契约闸保持 103=103=103）；`qa_trace` 不在产品界面展示（仅诊断用）。

## 2. 任务卡（W4.6）

| 组 | 任务卡 | 授权文件（仅这些） | 交付与验收 |
|---|---|---|---|
| **C** | **C-W4.6-1（可开工）**：结构关系保障——审计并修复/补测 §1.1 五类关系（图注→图/表、表题/表头、公式、同页同章节邻居），产出 `C_W4_6_relation_audit.md` + 必要修复/测试；不改 schema/共享；不改 `Evidence.evidence_type`（暂缓） | `parsers/**`、`evidence_builder.py`、`tests/test_weknora_c_w4_6_*`、`docs/weknora/fixtures/**`、`C_W4_6_*.md` | 关系审计结论（哪些关系已可读/哪些缺口）、修复+测试真实输出；专项+全量（≥1587+新增）+ruff；DeepSeek 0；子 Agent ≤1 只读 |
| **B** | **B-W4.6-1（可先做不依赖 A 代码的部分）**：围绕 E2/E3（证据块召回：图注/表题/表头/公式/邻居召回、候选池/排序、QueryAnalysis hints 设计）做单因素实验与方案；等 A 落地 `query_analysis.py` 后再接入 hints；不改 ask.py/llm.py/契约默认参数 | `chunker.py`、`retrieval_backend.py`、`tests/test_weknora_b_w4_6_*`、`B_W4_6_*.md` | 方案 + 单因素实验报告（确定性先筛、完整 rerank ≤2 档、3 次全报）；shadow 不回归（R@5 中位 ≥0.9472、表格 26/26、串表 0、degraded 0）；DeepSeek 0；子 Agent ≤1 只读 |
| **A** | **W4.6-1（下一批）**：实现 `query_analysis.py`、`context_packer.py`、`qa_trace.py`、`answer_validation.py`、`llm.py`（JSON mode+修复≤1）、`ask.py`（接入 ContextPacker/trace/结构化响应字段）、`config.py`（§19.7 配置）、契约测试；随后按 C→B→A→D 集成；最终候选与另行批准评测 | A 独占文件（见 ownership amendment） | 单测（全 mock，无 DeepSeek）+全量+ruff+契约闸 103+泄漏/受保护/主库/开关；`W4_6_acceptance.md` |
| **D** | **D-W4.6-1（等 A 实现响应字段后联调；可先按冻结字段写前端 mock 与测试）**：问答界面展示 `answer_status`、`claims[].support/reason`、`citation_check` 提示、`json_status`（旧渲染兼容；`qa_trace` 不展示）；不改 `style.css`；不改后端 | `frontend/src/**`（除 `style.css`）、`frontend/tests/**`、`tests/test_weknora_d_w4_6_*`、`D_W4_6_*.md` | 新增 vitest + 既有 67 files/840 全过 + build；不改无关组件；DeepSeek 0；子 Agent ≤1 只读 |

## 3. 依赖与顺序

1. **C-W4.6-1**（关系数据保障）先交付 → A 集成（或与 B 并行，但 A 的 RelationResolver 依赖 C 的字段结论）。
2. **B-W4.6-1**（检索/候选/QueryAnalysis hints）交付 → A 集成。
3. **A-W4.6-1**（问答主链路：QueryAnalysis/ContextPacker/结构化答案/引用支持/trace）实现并集成 C/B 交付。
4. **D-W4.6-1**（前端消费冻结字段）最后集成（A 字段实现稳定后）。
5. 每批 A 先测再合（临时 worktree 全量/ruff/契约/泄漏/受保护/主库/前端），记录 SHA 与测试输出；不改候选检索指标或如改须重建副本+shadow 3 次全报。
6. 任何 8/30/300 题真实 DeepSeek 评测由 A 在最终候选版本上向负责人另行申请批准后执行；B/C/D 不得调用 DeepSeek。

## 4. 硬禁区（不变）

不合并 `main`、不迁主库、不切默认开关、不改 `engine/**`、翻译线 OCR、`backend/tests/test_agent_core.py`、`frontend/src/style.css`、不泄漏 Key、不做单题补丁/300 题过拟合、不把共享文件交 B/C/D 改、不把 A 的 `ask.py`/`llm.py` 交 B 改。
