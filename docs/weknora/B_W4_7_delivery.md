# B-W4.7 检索送达交付单（B，2026-12-26）

- 任务：W4.7-B 检索送达——重复块挤占 top8、同父块多名额、候选多样性、表格行/续块送达、邻居补块
- 分支：`refactor/weknora-retrieval`
- 基线：`01b55044e923cc97734f6a6c362d51501291d5b1`（A 核实，已 ff-only 快进并普通推送 origin+gitee）
- 代码提交：`824ab8e`（`backend/app/decouple/retrieval_backend.py`、`backend/tests/test_weknora_b_w4_7_retrieval.py`）
- 本交付单提交后 HEAD 仅文档变化；代码 SHA 仍为 `824ab8e`
- 子 Agent：0（本波未启动子 Agent）
- DeepSeek：0；glm-4v-flash：0；正式 shadow 3 次免费 bge-reranker 1956 次 / 5,534,907 tokens；bge-m3 HTTP 0（全部磁盘缓存命中）

## 1. 改动文件

| 文件 | 改动 |
|---|---|
| `backend/app/decouple/retrieval_backend.py` | W4.7 检索送达机制（见 §2）；仅 B 独占文件，未改 chunker/契约/schema/默认配置/共享/路由/llm/前端/engine/OCR |
| `backend/tests/test_weknora_b_w4_7_retrieval.py` | 新增 5 个用例：重复文本/同父子窗去重回填、邻居补块（跳过切窗父块）、最终锚点/表格续块、元数据补充召回（含负向）、页码提示解析（含 `p6_b2` 块号排除） |
| `docs/weknora/B_W4_7_delivery.md` | 本交付单 |

## 2. 实现机制（通用规则，非单题特判；未改契约默认参数）

1. **同文档重复长文本去重 + 同父块子窗去重（全链路回填）**
   - `_dedup_text_key`：同文档内 `len>=30` 的块按空白归一化后去重（**跨文档不去重**，保留多文档独立证据；短标题/短句不去重）。
   - `_diverse_ids`：同父块 `child` 只留 1 个 + 重复长文本只留 1 个；应用于：
     - FTS：hybrid 拉取 `top_n*2` 行，先 diverse 取前 `top_n` 个不同块（再追加 R1 图表引用补充，不截断补充）；
     - Dense：对全部 scoped 块打分排序后 diverse 取前 `top_n`（回填被重复文本/同父子窗挤掉的名额）；
     - Union：去重后再进 RRF/rerank（`rerank` 输入 ≤16 验证通过，300 题最大 16）；
     - Final：rerank 顺序 diverse 取 `top_k`。
2. **邻居补块（union 阶段，仍走 RRF + rerank，不直达 top8）**
   - 种子：RRF 前 4 名（短锚点 ≤160 字优先），按同文档 `ordinal ±3` 补邻块；跳过切窗父块、重复文本、同父子窗；预算受 `union ≤ 2*top_n` 限制（每查询最多补 8 块）。
3. **最终选择补块（rerank 之后，仅替换尾部低秩块，top-k 数量不变）**
   - 短锚点（40–160 字，仅 final 前 4 位）：向后取内容更长的邻块（跳过更短的过渡句/问句），最多 2 块；
   - 表格数值续块：仅在问句有表格意图（Table/表/表号）且相邻块未入选时，补 1 个同页、以数字开头的续块；
   - 元数据补充召回：问句有 URL/邮箱/代码仓库、期刊页眉页脚/期号页码、机构/作者单位意图时，按正则匹配强度取前 2 个候选进 union（走 rerank）；若强元数据命中未进 top8 且 rerank 名次 ≤ `top_k+4`，替换最低位进 final；
   - 显式页码提示：解析“第 X 页 / 第 X–Y 页 / page X / pX”（排除 `p6_b2` 块号），final 内将提示页命中稳定前置（仅影响顺序，不增删块）。
4. **未改**：契约字段/默认参数/schema/chunker/翻译 OCR/engine/路由/llm/前端；无新增公共字段，无需 A proposal。

## 3. 目标拒答/送达题验证（离线只读探针，候选代码 `824ab8e`）

| 题 | 原 W4.6 问题 | W4.7 结果（final top8 / context） |
|---|---|---|
| **S02-232** D11 | 5 条跨页重复问题挤占 top8；Mary 职业段未进候选 | final：`p0_b8`、`p0_b10`、`p0_b11`、`p1_b14` 全部进入并前置（页码提示 1/2 页）；证据完整（起点/纽约市律师协会+硕士/1998 回 NYCDA+现职） |
| **S02-041** D4 | 作者单位 `p0_b1/p0_b5` 未进 top8 | final 含 `p0_b1`（State Key Laboratory of CAD&CG, Zhejiang University）；context 8 块含单位 |
| **S02-045** D5 | GitHub 链接块 `p0_b3` 未进 top8 | 元数据 URL 补充召回 `p0_b3` 进候选，rerank #1，final #1（“Code is available at https://github.com/YangYangGirl/ParVL”） |
| **S02-106** D9 | 期号/页码页脚 `p1_b7` 未进 top8 | 元数据期刊页眉页脚补充召回 `p1_b7`（JULY/AUGUST2026\|AALLSPECTRUM21）+ `p0_b10`（20AALLSPECTRUM）进 final/context |
| **S02-017** D5 | Table 1 行续块 `p4_b1` 未进 top8 | 表格续块补入 `p4_b1`（“50.1 ParVL-1B…”），与 `p4_b0` 同上下文；Table 1 仍无表块（解析层限制） |
| **S02-179** D5 | 证据已在上下文但模型未跨块对齐 | 检索侧保持 `p4_b1` #1、`p4_b0` #3 同上下文；行对齐需 A 提示词/表格结构，B 侧无更多可做 |
| **S02-212** D11 | 基线页级 R@5 依赖重复问句块（非答案） | 去重后该题页级 R@5 1.0→0.0（重复问句块不再计入；S02-212 真实答案为图注/图内信息，语料缺失，仍属解析层）；全量 R@5 仍达标 |

## 4. 验收：干净副本全量 shadow 3 次（全报，不挑最优）

副本：从 `.weknora_w4_eval/eval_db_1399_v2.db` / `eval_db_tables_v2.db` 复制为 `b_w47/final1399.db` / `final_tables.db`（未重建 chunk；chunk_hash 与 W4.6 候选一致）；候选代码 `824ab8e`；脚本 `b_w47/shadow_local.py`（与 A 标准 shadow 同口径：300 题 + 26 表格 + legacy 对照）。

| 运行 | chunks_auto R@1 | R@3 | R@5 | R@8 | MRR@5 | nDCG@5 | degraded | legacy_auto R@5 |
|---|---|---|---|---|---|---|---|---|
| w47final1 | 0.7500 | 0.9178 | **0.9572** | 0.9606 | 0.8741 | 0.8884 | 0.0 | 0.9322 |
| w47final2 | 0.7500 | 0.9178 | **0.9572** | 0.9606 | 0.8741 | 0.8884 | 0.0 | 0.9339 |
| w47final3 | 0.7500 | 0.9228 | **0.9572** | 0.9606 | 0.8747 | 0.8888 | 0.0 | 0.9339 |

- **中位 R@5 = 0.9572（区间 0.9572–0.9572）≥ 门槛 0.9472**；相对 W4.6 候选（0.9556/0.9556/0.9572）持平/略优；R@1 0.7400→0.7500、R@3 0.9033–0.9067→0.9178–0.9228、MRR@5 0.8647–0.8672→0.8741–0.8747、nDCG@5 0.8789–0.8808→0.8884–0.8888。
- 确定性阶段三次一致：`chunks_fts 0.8311`；`chunks_auto_rrf 0.9272`（较 W4.6 的 0.9306 低 0.0034，唯一差异 S02-212：重复问句块不再计入页级命中；完整 rerank 档 R@5 0.9572 未回退）。
- 表格：三次均 **26/26、mean_rank 1.00、串表 0、degraded 0**。
- 延迟（chunks_auto）：平均 475–527ms，p95 579–696ms（W4.6 约 432–514ms；邻居/候选填充至 16 带来小幅上升）。
- 逐题差异（w47final1 vs W4.6 w46_4_1）：S02-106 0.0→1.0；S02-212 1.0→0.0；S02-220 1.0→0.5（rerank 抖动）；S02-232 1.0→1.0（页码提示后恢复）。

## 5. 测试与门禁

- `ruff check .`：All checks passed。
- 新增测试：`tests/test_weknora_b_w4_7_retrieval.py` **5 passed**；B 组相关既有测试（chunker/retrieval_v2/w3/w4/w4_6）全部通过（49+5）。
- 后端全量：**1631 passed**（基线 1626 + 新增 5；`--basetemp` 临时目录；含 `test_decouple_retrieval_hybrid.py` 跨文档重复文本回归修复）。
- 未改受保护文件/主库：主库 sha256 `26faf405…`、`frontend/src/style.css` `d540f9cc…` 未变；`backend/tests/test_agent_core.py` 工作区版本未动（worktree 提交版本 `a8387dd…`，与基线一致）。
- 契约/开关：未改契约字段/默认参数/schema/默认开关（全 false 不变）；未合并 main、未迁主库、未切开关、未动翻译 OCR/engine。

## 6. 调用量（如实计数）

- **正式验收 shadow 3 次**：bge-reranker 3×652 = **1956 次 / 5,534,907 tokens**（每次 652 次 / 1,844,969 tokens；免费模型）；bge-m3 HTTP **0**（3 次各 83,270 次缓存命中，miss 0）；DeepSeek **0**、glm-4v-flash **0**。
- 相对 W4.6 每次 shadow rerank tokens 1,641,183 → 1,844,969（+12.4%），因 union 更多被补到 16；调用次数不变（每 query 1 次）。
- 开发期只读探针（`probe_new/probe_base/debug_rerank` 等）：另约 35 次免费 rerank、少量 bge-m3 query 嵌入（≤5 次 HTTP）；均为免费模型，未调 DeepSeek/glm。

## 7. 限制与风险

1. **解析层缺口仍在**：S02-042/067/113 等公式/图表/表格/OCR 内容未入语料（D4 无 table 块、公式符号被剥离），B 检索无法恢复；需 C/A 解析层修复（公式 > 图表 > 表格）。
2. **模型已入上下文仍拒答**（064/094/108/144/260 等）属 A 提示词/`insufficient_evidence` 口径问题，本波未改 llm/ask；需 W4.7 A 侧修。
3. **rerank 候选/token 上升**：union 更常填满 16，rerank tokens +12.4%、延迟 p95 +~50–100ms；均为免费模型，若 A 关注延迟可下调 `_NEIGHBOR_MAX`/`_NEIGHBOR_SEEDS`（代码内常量，不改契约）。
4. **元数据补充/页码提示为通用规则但需观察误触**：仅特定意图/显式页码触发；负向测试已覆盖（无意图/跨文档/`p6_b2` 块号）；后续可在 300 题严格评测中看是否引入噪声。
5. **S02-212 页级 R@5 降为 0**：基线命中来自重复问句块（非答案证据）；去重后不再计入，但该题真实答案（图1图注/图内信息）本就缺失，需解析层补图注/图内文字。
6. **字段需求**：无新增公共字段；未改契约/共享定义，无需 A proposal。

## 8. 回滚

- 代码：`git revert 824ab8e`（单提交，仅 `retrieval_backend.py` + 新测试文件；无 schema/迁移/默认参数变更）。
- 数据：未改主库/评测原库；评测副本与探针文件在仓库外 `b_w47/`、`b_refusal_ro/`。
- 若只需关闭某一因素：代码内常量 `_DEDUP_TEXT_CANDIDATES` / `_NEIGHBOR_EXPAND` / `_FINAL_NEIGHBOR_ENABLED` / `_META_SUPPLEMENT_ENABLED` 可临时置 False（默认 True；无需改契约）。
