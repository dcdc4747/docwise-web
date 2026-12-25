# W4.5 验收报告（A，2026-12-26）

- **结论：W4.5 候选版本验收通过（`INTEGRATED` 候选）**。干净副本 shadow `chunks_auto R@5` 三次中位 **0.9522 ≥ 0.9472**（区间 0.9506–0.9522）；表格 **26/26、串表 0**；严格评测 **226/300 = 75.33%**（partial 23、incorrect 51、6 条模型 JSON 解析失败计 incorrect）；全部门禁通过。
- 候选版本：`refactor/weknora-agent-integration` @ **`037dd731573a18d3bf726c6db98398240bc46f87`**（`e61a82e` 合并 B-W4.5 + 裁决 #02 文档；已推 origin+gitee）。
- 前序：W4 = `INTEGRATED_WITH_BLOCKERS`；W4.5 已解决其两项阻塞（干净副本 R@5 未达标、FTS 不可复现）；W3 为 `INTEGRATED`。
- 未合并 `main`；未迁移主库（`docwise.db` `26faf405…` 未变）；默认开关全 `false`；未触碰受保护两文件；翻译线 OCR / `engine/**` 未动。

## 1. 集成内容

| 批次 | 提交 | 内容 |
|---|---|---|
| C-W4.5 | `850bebb`（merge `29d9ec6`） | 通用文档结构修复（脚注/题注/表下题注/页眉页脚过滤/双栏保守重排/富节点类型保留/Evidence 对齐）+ 7 fixture + 26 用例 |
| D-W4.5 文档 | `dbcb9ff`（merge `242bcef`） | 迁移风险清单 H1–H4、active-only FTS 迁移回滚 proposal、四道门禁材料（仅文档） |
| B-W4.5 | `e61a82e`（merge `77912b1`） | 查询期 active-only FTS 语料隔离（`temp.retrieval_chunks_fts_scope`，不改 schema）+ 结构化短块不参与短段合并 + 2 用例 + 报告/方案 |
| 裁决 | `c5f7c93`、`037dd73` | 裁决 #01/#02 + 契约 §18 冻结 |

## 2. 干净副本重建与 shadow（协议口径：全新复制基础库 → 候选代码重建一次）

| 副本 | sha256 | active gen | 块数 | chunk_hash | FTS 行数 | 不变量 |
|---|---|---|---|---|---|---|
| `eval_db_1399_v2.db` | `357ebc4cd894fdf42474389e6aed038caf7b36b7c9aa21bca419c7a1256e0eb3` | g2 | 1218 | `771851e1c0fc15d4f614b63821931a990ba3540469726b6c55b8f9a3d6768c13` | 2617 | 跨页合并 0、重复表块 0、重复 logical_key 0、orphan 0、warning 0 |
| `eval_db_tables_v2.db` | `5a3e8e5976681a84d0224ec639ca3911bb0554d384e22d5ee7f01ebb258f61f9` | g2 | 1232 | `78d5a79e3cdee02e085dddb5cd20808d91fb1aba9faab5126a646d7a02de41f5` | 2648 | 同上 |

shadow 三次（`w45_1/2/3`，`workers=3`，`TOP_N=8`，固定 bge-m3 + bge-reranker-v2-m3）：

| 运行 | chunks_auto R@1 | R@3 | R@5 | MRR@5 | nDCG@5 | degraded | legacy_auto R@5（同轮） |
|---|---|---|---|---|---|---|---|
| #1 | 0.7400 | 0.9050 | **0.9506** | 0.8641 | 0.8768 | 0.0 | 0.9322 |
| #2 | 0.7400 | 0.9033 | **0.9522** | 0.8638 | 0.8775 | 0.0 | 0.9322 |
| #3 | 0.7367 | 0.9033 | **0.9522** | 0.8622 | 0.8763 | 0.0 | 0.9339 |

- **中位 0.9522（区间 0.9506–0.9522）≥ 0.9472**；#1 与 #2 仅差 `S02-232` 0.5→1.0（已披露免费 rerank 抖动）；#2/#3 完全一致。
- 确定性阶段三次一致：`chunks_fts R@5 = 0.8311`、`chunks_auto_rrf = 0.9239`（强制降级）。
- 表格题三次均 **26/26、mean_rank 1.00、串表 0、degraded 0**。
- 关键题：S02-212 0.0→1.0（结构化短块保护）；S02-144 0.0→1.0（查询期 active-only FTS，干净与叠加旧代副本 p1 均排 #4）；S02-227 1.0。
- 模型调用（3 次）：rerank 3×652 次 / 4,912,068 tokens（免费）；bge-m3 HTTP 0；DeepSeek 0、glm-4v-flash 0。
- 规模性能实测（55 文档主库副本，2802 active 块）：查询期临时 FTS 构建 60–90 ms/次、查询 <1 ms。

## 3. 严格评测（A-W4-3，批准额度内；模型仅 `deepseek-flash`）

- 口径：300 题（阶段0评测集），候选链路复刻生产 `/ask` 解耦路径（`ChunksRetrievalService.retrieve(mode=auto, top_k=8, include_parent=True, max_parent_chars=4000)` → `hits_to_ask_items` → `llm.answer_question`）；答案先锁定再判定，判定同 `judge_baseline.py` RUBRIC。
- **结果：严格通过 226/300 = 75.33%**（partial 23 = 7.67%、incorrect 51 = 17.00%；含 6 条模型返回非合法 JSON 的 answer error，按规则计 incorrect）。对照阶段0严格基线 71%（注意：基线为旧全量上下文问答口径，本候选为检索 top8 上下文，口径不同，仅作参考）。
- 实际调用与 token（记录口径：DeepSeek 官方 `deepseek-flash` 输入/输出 token 分别记录，费用以账单为准）：
  - 全量运行：**603 次**（answer 309 含重试、judge 294；6 条空答案未调判定），tokens **713,042**（answer prompt 492,449 + completion 97,053；judge prompt 113,396 + completion 10,144）；`budget_exceeded=false`。
  - 单题冒烟：2 次 / 783 tokens（S02-212：检索 top8 未含图注块，模型诚实拒答判 incorrect，暴露页级 R@5 与证据入上下文差异）。
  - **合计 605 次 / 713,825 tokens**，在批准额度（600–620 次、1.5–4.0M tokens；硬上限 620 次 / 3.9M 检查线）内，未触闸；未调用其他付费模型。
- 限制/观察：6 条模型 JSON 解析失败未重试（如实计 incorrect；额度尚余 15 次，如负责人要求可对 6 条重试后重算）；S02-212 等题显示页级召回命中不等于证据块进入 top8 上下文（通用检索上下文问题，非单题补丁，留待 W5 评估）。

## 4. 门禁

| 检查 | 结果 |
|---|---|
| 后端全量 pytest | **1564 passed**（W4 1536 + C 26 + B 2；合并前临时 worktree 实测，合并后代码一致） |
| ruff | All checks passed |
| 前端 vitest + build | 67 files / **840 passed** + build 成功（W4.5 未改前端） |
| 契约闸 | **103 = 103 = 103** |
| 泄漏扫描 | 800 文件 **0 命中** |
| 受保护两文件 / 主库 | `test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…`、`docwise.db` `26faf405…` 未变 |
| 默认开关 | 全 `false`，backend `legacy` |

## 5. 裁决落点（契约 §18）

查询期 active-only FTS（不改持久 schema、不删历史代、显式 `generation=` 可用）；切窗父块仅上下文+子窗去重；跨页不合并+同表键表块去重；结构化短块合并边界（通用版面启发式）；候选池默认 `top_n=8`；schema 级常驻 active FTS 表/迁移、`Evidence.evidence_type`、组合块派生视图、`.md` 运行时解析器均**不立项/暂缓（backlog）**；`StructureNode.block_id`/`caption_of_node_id`/`column` 批准（JSON 级，C-W4.5-1 落地）。

## 6. 后续（均需另行批准/交付）

1. C-W4.5-1（JSON 级字段落地）与 D-W4.5-1（迁移安全加固 H1/H2/M1/M2/M3）交付后由 A 按批集成复核（不改候选检索指标）。
2. 合并 `main` 申请（需 W4.5 验收 + 负责人确认，PR 由管理员审批，不直接推 main）。
3. W5：主库迁移申请（两步链 `migrate_decouple_v1.py` → `migrate_weknora_v2.py`，含 D-W4.5-1 加固）→ 影子/双跑观察 → 逐项切流申请；均单独批准。
4. W6 验收清单按 `W4_5_gates.md` §D 执行。

## 7. 补记（C/D 交付合入后，2026-12-26）

- C-W4.5-1（`2968fac` merge `ed1d127`：节点 JSON 字段 `block_id`/`caption_of_node_id`/`column`，不改 schema）与 D-W4.5-1（`24d2434` merge `ae96115`：迁移安全加固 H1/H2/M1/M2/M3/L1/L3 + 13 用例）已按批合入；合并预检（最终树）全量后端 **1587 passed**、ruff 干净、契约闸 103=103=103；合并后泄漏 805 文件 0 命中、受保护/主库/前端未变。
- 用最终代码全新重建两副本：块数 1218/1232、FTS 行 2617/2648、**active 代 chunk_hash 与候选完全一致**（`771851e1…`/`78d5a79e…`），`chunker.py`/`retrieval_backend.py` 未被改动 → 候选 shadow（中位 0.9522）与严格评测（75.33%）结果保持有效，无需重跑（本批模型调用 0）。
- **W4.5 全部完成：`INTEGRATED`（候选）**；后续仅准备申请（`W5_applications.md`：合并 main / W5 主库迁移 / 影子观察 / 切开关），均需负责人逐项批准，不自动执行。
