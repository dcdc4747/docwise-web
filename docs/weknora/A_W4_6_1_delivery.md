# A-W4.6-1 交付单：问答主链路（QueryAnalysis / ContextPacker / 结构化答案与引用支持 / QA Trace / JSON mode）

- 组别/任务：A 总集成 · W4.6-1（负责人 2026-12-26 授权自主推进）
- 分支：`refactor/weknora-agent-integration`；基线 `9fe5ad8`（W4.6 首轮文档 + D 裁决；起始基线 `16ad023`）
- 代码提交：**`19ebb1d3d8ae9979db6d6441d4e0a42ffe09065d`**
- 契约依据：`docs/weknora/W4_6_contract_draft.md` §19、`W4_6_ownership_amendment.md`、`W4_6_baseline_freeze.md`、`W4_6_error_taxonomy.md`
- 子 Agent：**0**（A=0）；模型调用：**DeepSeek 0、glm-4v-flash 0、bge-m3 0、bge-reranker 0**（全离线 mock 测试；未跑任何评测）
- 状态：**DONE（离线完成；未跑任何 DeepSeek 评测，等 C/B/D 集成后由助手下令启动冒烟）**

## 1. 改动文件

| 文件 | 变更 |
|---|---|
| `backend/app/decouple/query_analysis.py`（新增） | `analyze_query()` 纯函数确定性查询理解（normalized/language/intent/table_refs/figure_refs/formula_refs/numbers/units/terms/focus_block_ids/is_continuation） |
| `backend/app/decouple/context_packer.py`（新增） | `ContextPacker`/`ContextBlock`/`ContextPack`/`truncate_at_sentence`/`RelationResolver`/`NullRelationResolver`/`DictRelationResolver`/`DbRelationResolver`：focus→direct→relation→parent→neighbor 优先级、去重、父块 delta、显式关系补充、统一预算、句末截断、excluded 原因枚举、确定性 |
| `backend/app/decouple/answer_validation.py`（新增） | 存在校验 + 确定性支持校验（数字/单位一致、词项/引号重合、表号三态复用 `citation_check`）、`answer_status` 五态推导、`apply_table_verification`、`build_structured_payload` |
| `backend/app/decouple/qa_trace.py`（新增） | `build_trace`/`record_trace`/`trace_response_fields`/`trace_dir`：§19.5 trace 全字段、脱敏（无 Key/请求头）、`docwise_qa_trace_enabled` 开关写 JSONL、`debug` 内联 |
| `backend/app/llm.py` | 问答 JSON mode（contextvar → `provider.chat(json_mode=True)`）；`_parse_answer_json` 校验 `claims/insufficient_evidence`；`_chat_json` 返回 meta（`json_status ok/repaired/failed`、`request_count`、`repair_attempts`、`raw_output`）；修复最多 1 次；两次失败 `return_meta=True` 返回结构化 error（`answer_status="error"`/`json_status="failed"`/`request_count=2`），`return_meta=False` 保持旧抛错语义；`answer_question` 默认返回旧 2 键（兼容），`return_meta=True` 返回结构化 meta |
| `backend/app/routers/ask.py` | `AskRequest.debug`；`_run_answer` 统一收口（pack → `answer_question(return_meta=True)` → 支持校验 → trace → 旧字段兼容）；各路径（full_context/hybrid/fts/decoupled/fallback）接入 ContextPacker；`_finish_ask` 追加结构化字段与表号校验合并；`_pack_from_decoupled` 用 `DbRelationResolver` 与 §16.2 父块兼容；no-hit 返回 `answer_status="no_hit"` |
| `backend/app/config.py` | 新增 `docwise_qa_context_max_chars=12000`、`docwise_qa_context_item_max_chars=4000`、`docwise_qa_context_max_relations=6`、`docwise_qa_trace_enabled=False`、`docwise_qa_json_mode=True` |
| `backend/tests/test_weknora_a_w4_6_qa.py`（新增，16 用例） | QueryAnalysis 确定性/引用抽取/意图；ContextPacker 直接优先/去重/focus/父块 delta/关系与上限/续问邻居/未知来源/预算截断与排除；answer_validation 支持判定/五态/表号 mismatch；qa_trace 完整字段与落盘；llm JSON mode ok/repaired/failed（request_count=1/2）；/ask 结构化字段+debug trace+no-hit |

未改：B/C/D 独占文件、`engine/**`、翻译线 OCR、`test_agent_core.py`、`frontend/src/style.css`、`api.json`/路由端点（契约闸仍 103=103=103）、主库、默认开关。

## 2. 实现口径与契约对照（关键说明）

1. **ContextPacker**：按 §19.2 实现全部规则与 `excluded` 原因枚举；父块包含子文本时只补前后缀 delta（`parent_delta`），完全覆盖则 `parent_covered_by_child`；关系补充仅用显式数据（表题 `table_key`/`caption_of_node_id`、图注→figure、公式节点、续问邻居），无关系不编造；统一预算不超、句末截断记录 `truncated/original_chars/kept_chars/reasons`；相同输入相同输出（单测覆盖）。
2. **decoupled 路径兼容 §16.2**：`_pack_from_decoupled` 对带 `parent_text` 的 v2 命中按既有 §16.2 `compose_hit_context` 规则并入直接证据文本（不重复再挂父块），出处 id 仍为原 hit——保持旧 B-W3 测试与"每条结论点得回原块"语义，避免父块键（chunk_key）污染顶层 `source_block_ids`；ContextPacker 的独立 `parent` 角色/去重逻辑在模块与单测中保留（合成 hits 路径）。
3. **结构化答案**：JSON mode 由 `docwise_qa_json_mode=True` 开启；解析失败最多修复 1 次（`docwise_stage1_deepseek_json_repair` 默认 True；关时 0 次）；两次失败返回 `answer_status="error"`、`json_status="failed"`、`request_count=2`、诚实提示、不 500；provider 网络/限流仍按旧 503。`answer_status` 五态：`answered/partial/insufficient_evidence/no_hit/error`。
4. **引用支持**：未知 source 丢弃记 `dropped_source_ids`；数字 token 必须在其引用块原文中（缺失→`weak`/`number_not_in_source`）；无词项/引号重合→`unsupported`；引号内容不实→`unsupported`；表号沿用 `citation_check` 三态（`table_mismatch` 保持旧替换答案/清 source 语义并降级 `partial`）。
5. **API 兼容**：旧字段 `answer/source_block_ids/mode/retrieval/verification/evidence/chunks` 形状语义不变；新字段仅在真实结构化 meta 返回时追加（旧 fake/legacy 返回保持旧键集合，既有精确键断言测试全过）；`qa_trace` 仅 `debug=true` 内联；`docwise_qa_trace_enabled=false` 默认不落盘；不新增/删除路由端点。
6. **no-hit**：返回 `answer_status="no_hit"`、`request_count=0`、`claims=[]`、`citation_check.status="no_claim"`（`json_status=null`，无模型调用）。

## 3. 真实测试输出

```text
$ python -m pytest -q tests/test_weknora_a_w4_6_qa.py
16 passed, 1 warning in 1.30s

$ python -m pytest -q --basetemp=<workspace tmp>     # 全量后端
1603 passed, 2 warnings in 209.45s (0:03:29)         # 基线 1587 + 新增 16

$ python -m ruff check .
All checks passed!

$ python scripts/check_contract.py
契约闸：通过（103 = 103 = 103）

$ python scripts/scan_secrets.py --repo ..           # 813 文件
0 处
```
- 既有问答/LLM 相关测试（ask/llm_json*/decouple_adapters_api/hybrid_retrieval/b_w3_qa/b_w3_e2e/memory/table_binding/ledger/retrieval_fallback 等）全部通过（含 B-W3 父块 §16.2 断言、精确响应键断言）。
- 受保护两文件 `6eeef0f3…`/`d540f9cc…` 与主库 `26faf405…` 未变；默认开关全 false；前端未改（67 files/840 基线不变）。

## 4. 限制 / 未覆盖

1. `DbRelationResolver.table_header` 暂返回空（无独立表头块可作真实 source_id，不伪造）；表题/图注/公式/邻居基于当前 `ParseArtifact.structure.nodes` 推导，真实语料效果待 C-W4.6-1 关系审计与集成后验证。
2. `ContextPacker` 关系补充在 ask decoupled 路径受 §16.2 父块兼容影响（父块不另起块）；`table_caption` 等关系在 ask 中依赖节点 `table_key`/`caption_of_node_id`（C 侧数据）。
3. `answer_status` 对"模型诚实拒答但上下文有证据"与"模型未拒答但 claims 空"为启发式判定；真实质量以获批准的 8/30/300 题评测为准（当前未跑）。
4. 6 条基线严格评测非 JSON 失败未重试（负责人指示，余 15 次额度不用）；W4.6-1 新增 JSON mode+修复≤1 后效果待评测验证。
5. 未做前端（D-W4.6-1 待 A 集成后联调）；未改 schema/迁移/开关/主库。

## 5. 回退方式

- `git revert 19ebb1d`（仅 3 个修改文件 + 4 个新模块 + 1 个测试文件；无 DB schema/迁移/开关/路由变更；回退后旧问答行为完全保持）。
- 运行期：`docwise_qa_trace_enabled=false`（默认）不写 trace；`docwise_qa_json_mode=false` 可关闭 JSON mode（仍保留解析与修复逻辑）；默认开关全 false 时旧链路不受影响。

## 6. 下一步

- 等 B/C 交付（B 分阶段诊断/检索、C 结构关系测试）传话后按 **C→B→A→D** 集成；D 最终集成在 A 之后（D 已交付诊断 UI，未单独合并）。
- 离线全过 + C/B/D 集成后，由助手下令按批准链路启动：8 题冒烟（DeepSeek POST ≤16）→ 30 题（≤75 次/8 万 tokens）→ 300 题（≤700 次/85 万 tokens）；当前**未发起任何评测**。
