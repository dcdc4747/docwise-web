# A-W4.7-3 C→B→A 集成验收与语料重建方案交付单（A，2026-12-26）

- 任务：只读核 B/C 交付 → 按 C→B→A 合入 `refactor/weknora-agent-integration` → 集成门禁 → shadow 复核 → 评测副本语料重建方案与干跑
- 集成分支：`refactor/weknora-agent-integration`（**未合入 main**）
- **集成后 HEAD（本交付单前）：`e0efcc8`**（合并提交见 §1；交付单提交后 HEAD 仅文档变化）
- 外部调用：**DeepSeek 0 / glm-4v-flash 0**；shadow 复核免费 bge-reranker 652 次 / 1,844,969 tokens、bge-m3 HTTP 0（磁盘缓存命中 85,073）；干跑 PyMuPDF 解析本地 0 模型调用
- 子 Agent：0
- 未合并 main、未迁主库、未切默认开关、未删数据、未动 `test_agent_core.py`/`style.css`/`engine/**`/翻译 OCR

## 1. 只读核对与合并链（C → B → A）

| 步骤 | 来源分支/提交（已核对远端 origin+gitee 一致） | 合并提交 | 说明 |
|---|---|---|---|
| C-W4.7 | `refactor/weknora-parser` @ `931dc66`（实现 `d7748f3` + 文档 `931dc66`） | `fb6751b` | `structured_parser.py`（PyMuPDF span→LaTeX 公式保真、无框线文字表格重建、多行表头）、`parsers/stage1_adapter.py`（公式原文/LaTeX 透传）、6 新用例 + 2 文档；文件边界属 C 独占 |
| B-W4.7 | `refactor/weknora-retrieval` @ `3dc8159`（实现 `824ab8e` + 文档 `3dc8159`） | `cca151b` | `retrieval_backend.py`（重复长文本/同父子窗去重回填、邻居补块、最终续块/元数据补充召回、页码提示）、5 新用例 + 文档；仅 B 独占文件 |
| A-W4.7 | `feat/weknora-w47-a` @ `5f03816`（`115806e` + `3b3a707` + 文档） | `e0efcc8` | 问答提示词/证据分级仲裁/部分回答/补召回/D 裁决字段/Agent 投影/测试/文档；仅 A 独占文件 |

- 三次合并均 `--no-ff`、**无冲突**；未改共享契约/schema/默认开关；未在 A ownership 外改代码。
- 合并前远端：parser `931dc66c…`、retrieval `3dc8159…`、integration `01b5504…`、feat `5f03816…`；合并后本地 integration `e0efcc8`（待推）。

## 2. 集成后门禁（真实输出）

- **后端全量：1650 passed**（1626 基线 + C 6 + B 5 + A 13；耗时 241.18s，`--basetemp` 临时目录）
- `ruff check app tests`：**All checks passed**
- 契约闸 `check_contract.py`：**通过，锚点 103 / 待实现 0 / 代码 103 = 声明 103**
- 泄漏扫描 `scan_secrets.py --repo .`：**857 文件，发现 0 处**
- 受保护两文件与 main diff 为空；主库 `docwise.db` 前 16 位 `26faf405e192f157` 未变；默认开关未变
- 前端未改（D 按冻结裁决接入后最后集成；W4.6 基线 69 files/865 不变）

## 3. shadow 复核（至少一次，免费 BGE 计数）

- 干净副本：`.w2_a_verify/eval_db_1399_a.db` / `eval_db_tables_a.db` 全新复制为 `eval_db_1399_w47int.db` / `eval_db_tables_w47int.db` → 集成代码重建一次（1218 / 1232 块，orphan 0、errors 0）→ `run_w4_shadow_eval.py --workers 3 --tag w47int_1`。
- 结果（w47int_1）：
  - `chunks_auto` R@1 0.7500 / R@3 0.9178 / **R@5 0.9572（≥0.9472）** / R@8 0.9606 / MRR@5 0.8741 / nDCG@5 0.8884；degraded 0.0
  - 确定性：`chunks_fts 0.8311`、`chunks_auto_rrf 0.9272`（与 B 交付一致；S02-212 页级降为 0 为已知取舍）
  - 表格：**26/26、mean_rank 1.00、串表 0、degraded 0**
  - 免费调用：rerank 652 次 / 1,844,969 tokens / 重试 0；bge-m3 HTTP 0（缓存命中 85,073）；DeepSeek 0
- 输出：`.weknora_w4_eval/out/w4a1_eval_w47int_1_20261226_052108.json`。

## 4. 评测副本语料重建：干跑完成，停在方案汇报（未重建、未改数据）

详见 `docs/weknora/W4_7_corpus_rebuild_plan.md`：
- 源 PDF：按 eval set `doc_sha256` 匹配 `test_samples/` + `uploads/`，15/15 全部命中；基础库只读哈希、目标新目录 `.weknora_w4_eval/w47_corpus/`、回滚（删目标目录即可）已写清。
- 干跑（只读解析，不写库）：**14/15 篇 ok**（公式/表体保留：D1 83 公式、D3 17 表、D5 12 公式 27 表、D7 8 公式等；D4 p8 单页成功，表 7×14 与 5×4）；块数变化大（D1 212→397、D5 140→314、D7 21→170、D8 12→91、D14 9→54、D15 5→28 等）。
- **阻塞（C 独占文件 bug，A 不越权改）**：D4 p4 开启 `extract_tables=True` 时 C 的 `structured_parser.py` 内嵌 runner 写 JSON 报 `UnicodeEncodeError: surrogates not allowed`（`json.dumps(out, ensure_ascii=False)` + `write_text(utf-8)`），导致 D4 整篇失败；最小修复在 C 侧（`ensure_ascii=True` 或代理字符清洗）。另 D1 p2 公式 `text` 仍含 `\x00/\x01`，需 C 核对。
- **金标影响**：新语料块编号/表结构变化，旧 eval set `block_ids`/`evidence_keys` 与 `table_recheck_d3.json` expected_body 需按 page+anchor_quote 重映射后才能跑 shadow/300；12 题 A/B 单变量仍成立（两臂同用新语料副本），但不可与 W4.6/W4.5 旧语料数字直接横比。
- 未创建目标副本、未写任何 DB、未调用模型；放行条件：C 修 bug → A 隔离副本重建+验证 → 金标重映射+shadow 复核 → 另行授权 12 题 A/B。

## 5. 限制与回滚

- 未跑 12 题 A/B、未重跑 300 题（DeepSeek 0）；未合入 D（D 最后集成，待其按冻结字段更新后）。
- C 的 GLM 12 张结果因审计脚本字段读错未落盘，本集成未引用其内容；B 的 S02-212 页级 R@5 取舍已记录（完整 rerank 档 R@5 0.9572 未回退）。
- 回滚：集成合并提交可逐个 revert（`e0efcc8` A → `cca151b` B → `fb6751b` C）；C/B/A 各自实现提交也可单独 revert；无 schema/迁移/默认开关变更；评测/解析干跑均在仓库外，主库与受保护文件未动。

## 6. 下一步

1. 等 C 修复 D4 runner 代理字符 bug（及公式控制符核对）；A 再按方案重建隔离评测副本并做金标映射/验证。
2. 等 D 按 `W4_7_D_adjudication.md` 更新前端后最后合入（C→B→A→D 完成）。
3. 集成+D 完成后，由助手按授权另行开工 12 题 A/B（≤48 POST / 6 万 tokens）与是否重跑 300 题（300 锁定不刷分）。
