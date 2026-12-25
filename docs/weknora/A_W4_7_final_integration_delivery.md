# A-W4.7-4 C→B→A→D 最终集成验收交付单（A，2026-12-26）

- 任务：完成 C→B→A→D 最终集成（D 最后合入）→ 全量门禁 → 评估 12 题 A/B 是否具备开跑条件
- 集成分支：`refactor/weknora-agent-integration`（**未合并 main**）
- **最终集成 HEAD（本交付单前）：`4be9cdb`**（合并提交见 §1；交付单提交后 HEAD 仅文档变化）
- 外部调用（本轮 D 合入与门禁）：**DeepSeek 0 POST / 0 tokens；bge-m3 0；bge-reranker 0；glm-4v-flash 0**（全离线测试/构建）
- 子 Agent：0
- 未合并 main、未迁主库、未切默认开关、未删数据、未泄漏 Key、未动 `test_agent_core.py`/`style.css`/`engine/**`/翻译 OCR

## 1. 最终合并链（C → B → A → D，全部 `--no-ff`、无冲突）

| 顺序 | 来源（远端已核对 origin+gitee 一致） | 合并提交 | 说明 |
|---|---|---|---|
| C | `refactor/weknora-parser` @ `931dc66`（`d7748f3` + `931dc66`） | `fb6751b` | 公式保真 + 无框线表格重建 + 多行表头 + 6 用例/文档 |
| B | `refactor/weknora-retrieval` @ `3dc8159`（`824ab8e` + `3dc8159`） | `cca151b` | 去重/邻居补块/续块/元数据补充召回 + 5 用例/文档 |
| A | `feat/weknora-w47-a` @ `5f03816`（`115806e` + `3b3a707` + 文档） | `e0efcc8` | 问答口径/仲裁/补召回/D 裁决字段/Agent 投影/测试/文档 |
| D | `refactor/weknora-platform` @ `9bea92e`（`52f4f7b` + `e00ba85` + `9bea92e`） | `4be9cdb` | 前端按冻结裁决接入诊断字段（`askDiagnostics.js`/`AskDiagnostics.vue`/`stage1Status.js`/`useAgent.js` + 19 用例 + 文档） |

- D 改动仅前端 5 文件 + D 文档；未改后端/共享契约/`api.json`/`style.css`/B/C 文件；与集成树无冲突。
- 合并后集成 HEAD：`4be9cdb`（D 合入前为 `8fc4ce1`）。

## 2. 最终集成门禁（真实输出）

- **后端全量：1650 passed**（1626 基线 + C 6 + B 5 + A 13；227.39s，`--basetemp` 临时目录）
- **前端全量：70 files / 884 passed**（W4.7 D 19 用例含在内）；`vite build` **成功**（`frontend/dist/index.html` 已生成；仅既有 >500kB 体积提示）
- `ruff check app tests`：**All checks passed**
- 契约闸 `check_contract.py`：**通过，锚点 103 / 待实现 0 / 代码 103 = 声明 103**
- 泄漏扫描 `scan_secrets.py --repo .`：**863 文件，发现 0 处**
- 受保护两文件：与 `main` 的 `git diff` 为空（`backend/tests/test_agent_core.py`、`frontend/src/style.css` 未动）
- 主库 `docwise.db`：sha256 前 16 位 `26faf405e192f157` 未变
- 默认开关：相对 W4.6 基线 `01b5504` 仅 `docwise_qa_answer_max_tokens` 2000→2400（W4.7 批准）；其余功能开关（`docwise_decouple_enabled=False`、`docwise_weknora_v2_enabled=False`、`docwise_stage1_hybrid_retrieval=True` 等）均未变

## 3. shadow 复核（C+B+A 集成后、D 合入前，旧语料干净副本）

- 干净副本重建（`eval_db_1399_w47int.db` / `eval_db_tables_w47int.db`，1218/1232 块，orphan 0、errors 0）→ `w47int_1`：
  - `chunks_auto` R@1 0.7500 / R@3 0.9178 / **R@5 0.9572（≥0.9472）** / R@8 0.9606 / MRR@5 0.8741 / nDCG@5 0.8884；degraded 0
  - 确定性：`chunks_fts 0.8311`、`chunks_auto_rrf 0.9272`
  - 表格：**26/26、mean_rank 1.00、串表 0、degraded 0**
  - 免费调用：rerank 652 次 / 1,844,969 tokens（重试 0）；bge-m3 HTTP 0（缓存命中 85,073）；DeepSeek 0
- D 仅前端字段消费，不改变后端检索/问答链路，shadow 口径不受影响；输出 `.weknora_w4_eval/out/w4a1_eval_w47int_1_20261226_052108.json`。

## 4. 评测副本语料重建评估（只动隔离副本；本轮未执行）

详见 `docs/weknora/W4_7_corpus_rebuild_plan.md`：
- 源 PDF 15/15 按 `doc_sha256` 命中；目标拟为 `.weknora_w4_eval/w47_corpus/` 新目录（删目录即回滚）；基础库只读、主库不动。
- 干跑（只读解析，不写库）：**14/15 篇 ok**（D1 83 公式、D3 17 表、D5 12 公式 27 表、D7 8 公式；D4 p8 单页表 7×14 与 5×4）；块数变化大（D1 212→397、D5 140→314、D7 21→170 等）。
- **阻塞（C 独占文件，A 不越权改）**：D4 p4 开启 `extract_tables=True` 时 `structured_parser.py` 内嵌 runner 写 JSON 报 `UnicodeEncodeError: surrogates not allowed`（`json.dumps(out, ensure_ascii=False)` + `write_text(utf-8)`），D4 整篇失败；最小修复在 C 侧（`ensure_ascii=True` 或代理字符清洗）。另 D1 p2 公式 `text` 仍含 `\x00/\x01`，需 C 核对。
- 未创建目标副本、未写任何 DB、未调用模型。

## 5. 12 题 A/B 评估结论：**本步不开跑，停在方案汇报（DeepSeek 0）**

- 已备协议：`docs/weknora/W4_7_AB_protocol.md`（12 题：`017,064,094,100,104,108,119,144,262,273,278,281`；单变量；硬上限 48 POST / 60,000 tokens；停闸条件齐全）。
- **不开跑理由**：离线语料重建尚未完成且被 C 侧 D4 runner bug 阻塞；12 道回归题中多题（公式/表格/图内文字缺失类，如 067/113/119/017 等）的证据基线会随新 PyMuPDF 语料重建而改变。若此时在旧语料上烧 DeepSeek 跑 A/B，语料重建后结果不可复用且会污染单变量对照的有效性；按令“若语料重建会污染单变量，就停在方案报我、不要烧 DeepSeek”，本步 **未调用 DeepSeek（0 POST / 0 tokens）**。
- 放行顺序（建议）：C 修 D4 代理字符 bug（及公式控制符核对）→ A 在 `.weknora_w4_eval/w47_corpus/` 隔离副本重建并验证 15/15、公式/表体保留、块数变化 → 按 page+anchor_quote 重映射 300 题金标与 26 表格 expected_body → 新语料 shadow 复核（免费 BGE，R@5≥0.9472、表格 26/26 串表 0）→ 再按协议跑 12 题 A/B（两臂同新语料副本，仅差 A 侧问答改动；≤48 POST/6 万 tokens）→ 过门槛再议 20 题；300 题锁定等邹州裁决。
- 20 题/300 题均未启动。

## 6. 限制与回滚

- D 前端按冻结字段与 fixture 单测完成，未做真实浏览器端到端联调/截图（本轮离线）；后端字段契约由 A 单测与集成测试覆盖。
- C 的 GLM 12 张结果因审计脚本字段读错未落盘，未引用其内容；B 的 S02-212 页级 R@5 取舍已记录；公式 LaTeX 为启发式、D4 Table 2 未重建等 C 已声明限制保留。
- 语料重建待 C 修复后执行；未动主库/受保护文件/默认开关。
- 回滚：集成合并提交可逐个 revert（`4be9cdb` D → `e0efcc8` A → `cca151b` B → `fb6751b` C）或整体回 `8fc4ce1`/`01b5504`；各实现提交可单独 revert；无 schema/迁移/默认开关变更。
- 下一步：等 C 修复 D4 bug → A 重建隔离副本+金标映射+shadow 复核 → 再按授权启动 12 题 A/B。
