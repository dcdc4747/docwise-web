# 阶段1 总报告（总集成与调度 A）

- **日期**：2026-12-25
- **基线**：`stage0-baseline` @ `6674a13`（**未合并 `main`**；`main` 仍为 `914b521`）
- **集成分支**：`stage1-implementation` @ `c53b628`（最终报告提交后见分支最新）
- **范围**：阶段1 全部模块（B1/B2/C1/C2/D1–D5 + 总集成/契约/验收）
- **结论**：**全部 9 个模块已交付并集成到 `stage1-implementation`；全部新模块默认关闭（仅日志脱敏默认开）；未合并 main、未改翻译线/OCR、未改受保护未提交改动、DeepSeek 真实调用 0 次。**
- **待负责人拍板**：AGPL 合规处置（阶段0 0.8 既有）；各模块是否在验收后打开默认开关；B1 是否对主库执行全库回填；是否提供真实 Zotero 授权完成真实库验收；`uv.lock` 补跑。

---

## 1. 模块交付与集成总览

| 模块 | 负责人 | 分支 / 交付提交 | 集成提交 | 测试（集成后主仓） | 默认开关 | 结论 |
|---|---|---|---|---|---|---|
| 契约/所有权/开关 | A | `35aeb2d`（v1.0）、`e671667`（v1.1）、`0fed2d0`（v1.2） | — | 契约闸 90=90 | — | 完成 |
| C1 可选结构化解析（Docling/MinerU） | C | `stage1/c1-structured-parser` @ `0830413`（403336b/ff7f9ff/0830413） | `0fed2d0` | 25 新增用例（全量含入 981） | `DOCWISE_STAGE1_STRUCTURED_PARSER=false` | 通过 |
| C2 受控视觉补读 | C | `stage1/c2-vision-read` @ `0a1a149`（ee55742/0a1a149） | `45c09a4` / `0fed2d0` | 26 新增用例；真实免费小样本 6 图 / 7,151 tokens，ok=4/失败2（如实） | `DOCWISE_STAGE1_VISION_READ=false` | 通过 |
| D1 MCP 只读适配层 | D | `stage1/d1-mcp` @ `9177f02` | `8ccf97f` / `1f8f08d` | 36 新增用例；schema 0 diff、未知参数拒绝、会话预算隔离、stdio 端到端 | `DOCWISE_STAGE1_MCP=false` | 通过 |
| B2 混合检索（Dense+FTS5+RRF+Rerank） | B | `stage1/b2-hybrid-search` @ `74bee7b`（08073f2/74bee7b） | `3870fa3` / `81f0bc6` | 37 新增用例；300 条评测 + A 独立复跑 | `DOCWISE_STAGE1_HYBRID_RETRIEVAL=false` | 通过 |
| D2 Zotero 只读连接器 | D | `stage1/d2-zotero` @ `465d281` | `f269594` / `4988e80` / `5f6986e` | 21 新增用例；无授权降级交付，真实连接 0 次 | `DOCWISE_STAGE1_ZOTERO=false` | 通过（阶段性/无授权） |
| D3 安全加固（日志脱敏/密钥/扫描） | D | `stage1/d3-security` @ `2420ed9` | `141b915` / `c7b11e6` / `e15fcfd` | 19 新增用例；全仓扫描 608 文件 0 命中 | `DOCWISE_STAGE1_LOG_REDACT=true`（防御性） | 通过（AGPL 未处置） |
| D4 Provider 降级 + DeepSeek JSON | D | `stage1/d4-resilience` @ `20e8ee5` | `5dc769a` / `93e3521` / `1464096` | 46 新增用例 + A 3 个 ask 503 集成用例 | `..._PROVIDER_RESILIENCE=false`、`..._DEEPSEEK_JSON_REPAIR=false` | 通过 |
| B1 task_blocks 证据覆盖 | B | `stage1/b1-evidence-coverage` @ `55e7783` | `5ffc42a` / `4289c60` / `ea8c9a1` | 13 新增用例（含真实 task50 回填/回滚/FTS） | `DOCWISE_STAGE1_EVIDENCE_BACKFILL=false` | 通过（主库未 apply） |
| D5 前端配套 | D | `stage1/d5-frontend` @ `7551364` | `7b145aa` / `c53b628` | 32 新增用例；前端 64 文件/792 passed；build 成功 | 读 `/api/health.features`，默认全未启用 | 通过 |

**阶段1 总改动**：84 个文件、约 +17,182 / -82 行（相对 `6674a13`）。

---

## 2. 关键验收证据（集成后主仓，2026-12-25 00:26）

| 检查项 | 真实结果 |
|---|---|
| 后端全量 pytest | **981 passed, 2 warnings**（153.87s，`--basetemp` 仓库外） |
| 前端全量 vitest | **64 files / 792 passed**（基线 760 + 32） |
| 前端构建 `vite build` | **成功**（仅既有 chunk 体积提示） |
| 契约闸 `scripts/check_contract.py` | **通过：锚点 90 = 代码 90 = 声明 90** |
| ruff（整个 backend，含 scripts） | **All checks passed** |
| 泄漏扫描 `scripts/scan_secrets.py` | **608 文件 / 0 命中**（跳过二进制 29） |
| 故障注入相关测试 | **100 passed**（B2 降级矩阵、C2 视觉失败态、D4 Provider/JSON、A ask 503、D3 脱敏） |
| 受保护未提交改动 | `backend/tests/test_agent_core.py` sha256 `6eeef0f3…`、`frontend/src/style.css` sha256 `d540f9cc…`，与基线一致；**未纳入任何提交** |
| 分支保护 | 未合并 `main`；`main` 仍 `914b521` |
| DeepSeek 真实调用 | **0 次**（阶段1全程；无需付费审批） |
| 全局子 Agent 占用 | **0 / 4**（B/C/D 全部释放） |

### 2.1 检索指标（同阶段0语料/页级金标：15 文档、1399 块、300 条；**非生产全库**）

- B2 交付（免费 SiliconFlow，643 次调用 / 831,392 tokens，0 失败/0 重试/0 降级）：
  - FTS5-only R@5 0.7844 / MRR@5 0.6181 / nDCG@5 0.6508
  - hybrid_rrf R@5 0.9078 / MRR@5 0.7619 / nDCG@5 0.7904
  - **hybrid_rerank R@5 0.9339 / MRR@5 0.8495 / nDCG@5 0.8619**
- **A 独立复跑集成代码**（`.stage1_state/out/metrics_b2_a_full_20261225_002106.json`，SiliconFlow 297 embed + 300 rerank，0 失败/0 重试）：
  - hybrid_rrf R@5 0.9078 / MRR@5 0.7624 / nDCG@5 0.7907
  - **hybrid_rerank R@1 0.7283 / R@5 0.9322 / R@8 0.9406 / MRR@5 0.8478 / nDCG@5 0.8598**
  - 与 B2 交付差异 ≤0.002（1 条样本页序差异），结论一致。
  - 阶段耗时（3 并发）：fts avg 1.96ms / dense avg 88.22ms / rrf 0.02ms / rerank avg 287.91ms；端到端 wall 68.8s。
- 已知：T6/T8 rerank 相对 RRF 有回退（B2 报告 5.2/5.3 已如实记录）；开关开启时对归档任务问答会因检索排除归档而无命中（契约 §3.1 作用域；默认关闭不影响现网）。

### 2.2 证据覆盖指标（B1，0.6b 同口径 15 页/100 题临时库副本）

| 指标 | 修复前 | 修复后 |
|---|---|---|
| num_recall | 0.1018 | **1.0000** |
| token_recall | 0.2751 | **0.7825** |
| symbol_recall | 0.0000 | **0.7941** |
| row_coverage | 0.2576 | **0.9927** |
| row_complete_rate | 0.2545 | **0.9636** |

- table-heavy num_recall 0.0074 → 1.0000；task50 p21 表体 `1.771` 等修复前全无、修复后可检索；已有块零改动、二次 apply 0 新增、rollback 恢复原状。
- 全库副本统计：15 任务 / 187 任务-页 / **2607 块**可回填（主库**未执行** apply）；7 个非 completed、3 个 OCR 任务按规则跳过。

### 2.3 安全与稳定性

- D3：日志/异常栈/uvicorn/httpx 经 handler 级 Filter 脱敏（Bearer、Authorization、`sk-*`、KV/JSON 敏感字段、URL 凭据、本地用户名路径、已配置密钥精确替换）；`ResolvedConfig.api_key` 不进 repr；无 `DOCWISE_SECRET` 拒绝落库；扫描器 `git ls-files -z` 口径；**未处置 AGPL、未声称合规**。
- D4：统一 `ProviderError` 子类、有限重试（仅 429/5xx/超时/连接，上限 `1+retry`）、熔断（3 次/30s）、JSON 严格校验（坏 JSON/缺字段/空答案抛错不返回空壳）；A 在 `ask.py` 补齐 ProviderError → 中文 503（不 500、不泄漏栈/Key）。
- C2：默认关闭零外部请求；失败 `text=""`、`evidence_status="unverified"`、`failure_state="visual_unavailable"`；真实小样本 6 图 ok=4/失败2，均如实。
- B2：embedding 失败→FTS5-only；rerank 失败→RRF；无命中不调 LLM；检索异常不 500；引用校验 `_keep_known_sources` 未放宽。

---

## 3. 成本与外部调用（如实）

| 资源 | 阶段1 调用量 | 说明 |
|---|---|---|
| DeepSeek（付费） | **0 次** | 全程未调用；无付费审批事项 |
| SiliconFlow bge-m3 / bge-reranker-v2-m3（免费） | **1,289 次 / 1,669,875 tokens**（B2 评测 643 次/831,392 + A 探针 49 次/182,204 + A 全量 597 次/656,279）；0 失败/0 重试 | 仅检索评测；生产默认开关关闭，不产生调用 |
| 智谱 glm-4v-flash（免费） | 6 图 / 7,151 tokens（C2 真实小样本） | 生产默认关闭 |
| Docling/MinerU（本地） | 0 付费 API；本地模型/venv 已在阶段0 存在 | C1 默认 pymupdf；未接问答 |
| Zotero | **0 次真实连接** | 无本机 Zotero/无 Key；仅离线 mock 测试 |
| MCP | 0 次外部调用 | 仅本地 stdio 测试 |

---

## 4. 未完成 / 未验证 / 已知限制（不得当成已完成）

1. **AGPL 合规**（阶段0 0.8 P0-AGPL-1/2/3）：仍待负责人/法务拍板，阶段1 未处置、**未声称合规**；对外分发/竞赛提交前必须解决。
2. **Zotero 真实库连接**：0 次；连接器/状态/mock/测试已交付，真实授权验收清单见 `docs/stage1/D2_zotero.md` §6；`import_items` 阶段1不落库（`persisted=false`）。
3. **C1 Docling/MinerU**：许可/供应链未做 0.8 式审查；未接入问答/Agent 上下文；仅可选服务 + 测试；真实引擎依赖独立 venv/模型，未进后端依赖表。
4. **C2 视觉补读**：未接入问答链（只提供 `read_region` 与 N52 端点）；真实模型 2/6 解析失败，按可失败设计；交叉核验仅页级文本存在性，不等同答案正确。
5. **D5 前端**：`/api/agent/chat` 与 `/stream` 尚未下发 `retrieval`/`mode`（仅 `/api/tasks/{id}/ask` 已下发），AgentChat 的降级横幅待后续接线；截图为组件状态静态预览，非真实后端 E2E；`evidence[]/answer_status` 等公共字段按契约暂缓。
6. **B1**：回填块 `translated=null`（不翻译）；worker 同步回填图密集 PDF 可达 ~23s（默认关闭）；主库未执行全库 apply（2607 块，需负责人拍板）；`row_range` 未加。
7. **`uv.lock`**：D1 新增 `mcp==2.4.1`/`jsonschema` 后未更新（本机 uv 写入受环境限制）；CI `uv sync --all-groups` 会解析新依赖，但建议在可写环境补跑 `uv lock` 并提交。
8. **真实厂商故障注入**：D4 全部本地 mock（0 付费调用）；真实限流/超时策略未验证；如需真实小样本 DeepSeek 调用，须先报预算审批。
9. **契约闸/端点**：90 个端点；N52（视觉）、N53–N55（Zotero）已注册并写入 `api.json`；N46–N51 为既有 Agent 端点，未撞号。
10. **评测口径**：检索指标为 15 文档/1399 块实验语料与页级金标，非生产全库准确率；300 条参考答案仍待人工核验（阶段0 遗留）。

---

## 5. 默认关闭与回退矩阵

| 模块 | 开关（默认） | 关闭/回退行为 | 代码回退 |
|---|---|---|---|
| B1 | `DOCWISE_STAGE1_EVIDENCE_BACKFILL=false` | 不回填，现网零额外查询 | `git revert 55e7783`；脚本 `--rollback` |
| B2 | `DOCWISE_STAGE1_HYBRID_RETRIEVAL=false` | 完全走现网 FTS 路径，无 `retrieval` 字段 | `git revert 74bee7b` |
| C1 | `DOCWISE_STAGE1_STRUCTURED_PARSER=false` | 默认 pymupdf；请求 docling/mineru 得 `unavailable` | `git revert 0830413` |
| C2 | `DOCWISE_STAGE1_VISION_READ=false` | `disabled`，零渲染/零外部请求 | `git revert ee55742` + 撤 N52 |
| D1 | `DOCWISE_STAGE1_MCP=false` | 脚本拒绝启动；基础问答零影响 | `git revert 9177f02` |
| D2 | `DOCWISE_STAGE1_ZOTERO=false` | `disabled`，0 网络请求 | `git revert 465d281` + 撤 N53–N55 |
| D3 | `DOCWISE_STAGE1_LOG_REDACT=true` | 设 false 日志原样；加密格式不变 | `git revert 2420ed9` |
| D4 | `..._PROVIDER_RESILIENCE=false`、`..._DEEPSEEK_JSON_REPAIR=false` | 1 次尝试不重试；坏 JSON 不重试；ask 仍映射 503 | `git revert 20e8ee5` + `93e3521` |
| D5 | 读 `/api/health.features` | features 全 false 无新入口/徽标 | `git revert 7551364` |

---

## 6. 需要负责人决策

1. **AGPL 合规处置**（阶段0 0.8 遗留，最高优先；未解决前不得对外分发/竞赛提交、不得声称合规）。
2. **是否把已验收模块的默认开关改为 true**：当前全部保持 false（仅日志脱敏 true）；建议先小范围启用 B2（检索收益最大）、D3（已默认开）、B1 按任务分批；C1/C2/D1/D2/D4 视场景。
3. **B1 是否对主库执行全库回填**：预计新增 2607 块（15 任务），需先备份、可 `--rollback`；建议先在副本或演示库验证。
4. **Zotero 真实授权**：是否提供本机 Zotero 7+ local API 或只读 Web API Key，按 `D2_zotero.md` §6 完成真实库验收。
5. **DeepSeek 真实小样本故障验证**（可选）：如需真实 429/超时/坏 JSON 验证，需先报调用次数/token/预算审批；当前 0 次。
6. **`uv.lock` 补跑**：在可写环境执行 `uv lock` 并提交。

---

## 7. 分支 / worktree / 协调记录

- 集成分支：`stage1-implementation`（`35aeb2d` → `e671667` → `0fed2d0` → `8ccf97f` → `3870fa3` → `4988e80` → `141b915` → `5dc769a` → `5ffc42a` → `7b145aa` → `c53b628` 等；完整 `git log 6674a13..HEAD`）。
- 任务分支与 worktree：`.stage1_worktrees/{b1-evidence,b2-hybrid,c1-parser,c2-vision,d1-mcp,d2-zotero,d3-security,d4-resilience,d5-frontend}`；全部已交付、无未提交改动，可释放/清理（保留待负责人确认）。
- 协调文件：`.stage1_coord/`（B/D/C 提案、A 裁决、各任务交付单、`agent_slots.md` 全局占用最终 0/4）。
- 契约：`docs/stage1/stage1_contract.md` v1.2；验收记录：`docs/stage1/acceptance.md` §1–§13；模块说明：`docs/stage1/{C1,C2,B1,B2,D1,D2,D3,D4,D5}_*.md`。
- 环境/能力：`docs/stage1/00_workbuddy_capability_check.md`、`00_repo_env_baseline.md`；受保护改动备份 `.stage1_state/protected_changes.patch` + sha256。

---

## 8. 阶段1 交付判定

- **进入阶段1的 9 个模块全部有交付、有测试、有开关、有回退、有验收记录并已集成到独立分支**：**达成**。
- **未合并 `main`、未改阶段0证据、未改翻译线/OCR、未改受保护未提交改动、未泄漏密钥**：**达成**。
- **外部条件受限模块（Zotero 真实库、C1/C2 问答接入、D5 agent 流字段、uv.lock）如实标注未验证/未完成**：**达成**。
- **阶段1 不宣称 AGPL 合规、不宣称生产全库准确率、不宣称 Zotero 真实连接完成**。
