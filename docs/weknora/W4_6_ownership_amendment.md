# W4.6 所有权修正（Ownership Amendment，A，2026-12-26）

- 基线：`refactor/weknora-agent-integration` @ `16ad02343279bb63bd90078748aa168f58e2ce90`（已核实 origin+gitee 同步、工作树干净）。
- 依据：负责人 W4.6 开工令；`docs/weknora/ownership_v2.md` 总原则（一文件同一时间一个写入者；共享文件仅 A）。
- 生效：负责人转发给 B/C/D 后生效；**本修正优先于 ownership_v2.md 与 W3 的旧授权**（尤其撤回 B 对 `routers/ask.py` 的 W3 单写者授权）。

## 1. A 独占文件（B/C/D 不得改；需要变更先提 proposal 给 A）

- 原有共享：`backend/app/models.py`、`backend/app/decouple/contracts.py`、`backend/app/config.py`、`backend/app/main.py`、`backend/app/db.py`、`backend/app/decouple/retrieval_service.py`、`backend/.contract/api.json`、`docs/contracts/**`、`backend/tests/conftest.py`、公共契约测试、`docs/weknora/**` 总调度文档、`backend/scripts/migrate_decouple_v1.py`。
- **本轮新增 A 唯一写入**：
  - `backend/app/routers/ask.py`（**撤回 W3 对 B 的单写者授权，旧授权不延续**）
  - `backend/app/llm.py`
  - 新增 A 独占模块：`backend/app/decouple/context_packer.py`、`backend/app/decouple/qa_trace.py`、`backend/app/decouple/query_analysis.py`、`backend/app/decouple/answer_validation.py`
  - A 自有测试：`backend/tests/test_weknora_a_w4_6_*.py`
  - `backend/app/decouple/citation_check.py` 本轮**冻结只读**（A 的新支持校验在 `answer_validation.py` 中组合调用，不改其表号三态行为）
  - `docs/weknora/W4_6_*.md`（总调度/契约/基线/接口文档；各组只写自己的 `B_W4_6_*.md`/`C_W4_6_*.md`/`D_W4_6_*.md`）

## 2. 各组授权文件（W4.6）

| 组 | 授权文件（仅这些） | 说明 |
|---|---|---|
| B 检索证据链 | `backend/app/decouple/chunker.py`、`backend/app/decouple/retrieval_backend.py`、`backend/tests/test_weknora_b_w4_6_*.py`、`docs/weknora/B_W4_6_*.md` | 不得改 `ask.py`/`llm.py`/共享/契约/其他组文件；不得改契约默认参数（需先 proposal） |
| C 解析多模态 | `backend/app/decouple/parsers/**`、`backend/app/decouple/evidence_builder.py`、`backend/tests/test_weknora_c_w4_6_*.py`、`docs/weknora/fixtures/**`（C 独占）、`docs/weknora/C_W4_6_*.md` | 只做结构关系/证据边界支持；不改共享/schema/其他组 |
| D 平台配套 | `backend/app/routers/chunks.py`、`backend/app/routers/vision_jobs.py`、`frontend/src/**`（**除 `style.css`**）、`frontend/tests/**`、`backend/tests/test_weknora_d_w4_6_*.py`、`docs/weknora/D_W4_6_*.md` | **API 字段由 A 在 `W4_6_contract_draft.md` 冻结**；D 不改 `ask.py`/`llm.py`/`api.json`/`docs/contracts/**`；前端只消费 A 冻结字段 |
| A 总集成/问答主链路 | 上述 A 独占 + 新增 A 模块 | 按 C→B→A→D 顺序集成 |

## 3. 子 Agent 配额与禁止

- 子 Agent：**A = 0**（不启动）；B/C/D 各最多 **1 个只读子 Agent**；全局同时运行 ≤4；汇报写明峰值。
- 固定模型：`bge-m3`、`bge-reranker-v2-m3`、`glm-4v-flash`、`deepseek-flash`（不换模型/版本）。
- **DeepSeek 调用：W4.6-0 至 W4.6-3 一律为 0**；8 题冒烟 / 30 题 / 300 题评测均须负责人**另行批准**后才能跑（未批准不得发起任何 DeepSeek 请求）。
- 禁止：合并 `main`、迁移主库、切换默认开关、改 `engine/**`、翻译线 OCR、`backend/tests/test_agent_core.py`、`frontend/src/style.css`、泄漏 Key、批量删除共享目录、单题补丁/300 题过拟合。
- 交付规范：每组交付单必须写 **代码 SHA、改动文件、测试真实输出、外部调用量（DeepSeek/免费模型/glm）、限制与回退**；不合并 `main`/集成分支、不强推、普通推送 origin+gitee。

## 4. 本轮接口/文档（A 已发布）

- 契约草案与接口：`docs/weknora/W4_6_contract_draft.md`
- 基线冻结清单：`docs/weknora/W4_6_baseline_freeze.md`
- 错误分类与验收清单：`docs/weknora/W4_6_error_taxonomy.md`
- 给 B/C/D 的接口发布与任务卡：`docs/weknora/W4_6_interfaces.md`
