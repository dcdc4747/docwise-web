# B-W4.6 报告：检索与证据链离线诊断与单因素实验

- 组别：B 检索证据链；分支：`refactor/weknora-retrieval`（worktree `D:/新建文件夹/docwise-web项目/.weknora_worktrees/retrieval`）
- 基线：`refactor/weknora-agent-integration @ 16ad02343279bb63bd90078748aa168f58e2ce90`（`git fetch && git merge --ff-only` 快进）
- 子 Agent 峰值：**1**（只读审计：检索/上下文结构字段可用性与缺口；未改文件）
- 本波代码改动：**无**（仅新增本报告与 `docs/weknora/B_W4_6_proposals.md`；未改共享/契约/路由/前端/C/D 文件，未改 chunk 默认参数，未调 DeepSeek/glm-4v-flash，未动主库/开关/翻译 OCR）
- 评测副本（仓库外 `b_w46/`，未改 A 的源库）：从 `.w2_a_verify/eval_db_1399_a.db` / `eval_db_tables_a.db` 全新复制 → 集成分支 `rebuild_v2_generations.py` 重建一次 → `base1399.db`（g2，1218 块，FTS 行 2617）/ `base_tables.db`（g2，1232 块，FTS 行 2648）；不变量同 W4.5（跨页 0、重复表块 0、orphan 0、warning 0）；本波基线复现 `chunks_fts R@5=0.8311`、`chunks_auto_rrf=0.9239`、`chunks_auto R@5=0.9522`（与候选一致）；表格 26/26、串表 0 未回退（未改代码/块，沿用基线）。

## 1. 结论先行

- **逐阶段**（300 题，固定 bge-m3 + bge-reranker-v2-m3，top_n=8，base1399.db）：FTS 候选 `R@5=0.8311` → Dense 候选 `0.9106` → 并集候选覆盖（任意位置）**0.9589** → RRF top8 `0.9239` → Rerank top8 chunks `0.9389` → 最终 top8（含同父子窗折叠）**0.9522**（R@8 0.9556，MRR@5 0.8624，nDCG@5 0.8765）。
- **最终 R@5<1 共 18/300**：**14 题候选未命中**（金标页不在并集候选内）、**2 题被 rerank 淘汰**（S02-100、S02-225，金标页在候选但不在 rerank top8 chunks）、**2 题多页覆盖不足**（S02-222、S02-239，金标含 2 页只覆盖 1 页）。无单题特判。
- **同父块挤占真实存在且已被现有折叠缓解**：rerank top8 chunks 中 33 题有重复父块（多占 38 个名额）；最终 `child` 子窗折叠把页级 R@5 从 0.9389 提升到 0.9522（+0.0133），最终结果重复父块为 0。
- **候选池 8/12/16**：候选覆盖 0.9506 / 0.9750 / 0.9817（FTS 0.8394/0.8722/0.8972，Dense 0.9272/0.9583/0.9583），但确定性 RRF R@5 0.9239 / 0.9178 / 0.9211（R@8 0.9306/0.9411/0.9411）——放宽池子提高覆盖但 top5 不升、rerank 输入/成本上升；保持 `top_n=8`。
- **零成本补充召回**：常开短 CJK LIKE 无增益（覆盖 0.8394→0.8394）；**图表引用补充**（从问句抽 `Fig./Table/图/表 + 编号` 匹配同文档块）使 FTS 候选覆盖 0.8394→**0.8728**，88 条含引用题中 75 条引用块落在金标页，恢复 11/55 条 FTS 未满覆盖题（需接入候选+rerank 验证，见 proposal）；**邻居扩展**（union 块的前后 ordinal 块）使并集覆盖 0.9589→**0.9706**，恢复 4/14 条候选未命中，但无条件扩展平均多 15.85 块/题（建议仅低召回条件触发）。
- **结构信息**：图注/表题/章节标题字段多数**已有但未贯通**（见 §6 与 `B_W4_6_proposals.md`）；重建语料中 `Table 1.`/`Fig. 6:` 仍为 `paragraph`（无 `table_key/table_number/caption` 节点类型），是候选未命中集中在表格/图注/元数据题的共同原因。

## 2. 逐阶段指标（300 题，base1399.db）

| 阶段 | 口径 | R@1 | R@3 | R@5 | R@8 | MRR@5 | nDCG@5 |
|---|---|---|---|---|---|---|---|
| FTS 候选（top8 chunks，子窗去重） | 文本+译文视图 | 0.5783 | 0.7556 | 0.8311 | 0.8561 | 0.7132 | 0.7306 |
| Dense 候选（top8 chunks） | bge-m3 余弦 | 0.5967 | 0.8344 | 0.9106 | 0.9272 | 0.7606 | 0.7882 |
| 并集候选（任意位置页覆盖） | FTS∪Dense，平均 11.28 块（5–16） | — | — | — | 覆盖 **0.9589** | — | — |
| RRF top8 chunks | k=60 融合 | 0.6206 | 0.8533 | 0.9239 | 0.9306 | 0.7786 | 0.8055 |
| Rerank top8 chunks | bge-reranker-v2-m3 | 0.7183 | 0.8883 | 0.9389 | 0.9456 | 0.8444 | 0.8604 |
| **最终 top8（生产选择）** | rerank+table scope+子窗折叠 | **0.7367** | **0.9050** | **0.9522** | **0.9556** | **0.8624** | **0.8765** |

- 口径说明：评测页级 R@k 取返回块去重页序列前 k；并集候选覆盖按候选集合内任意位置计；rerank 行按 rerank 排序前 8 块计算（非全候选页序列）。诊断脚本 `diag_stages.py` 复刻生产检索（含 table scope、子窗去重），最终指标与 shadow `chunks_auto` 0.9522 一致。
- 阶段转化：FTS→最终 +0.1211；候选并集覆盖 0.9589 是最终 R@5 的上界（候选漏掉的 14 题最终必然 0.0/部分）。

## 3. 失败归因与负向样例（最终 R@5<1，共 18/300）

| 归因 | 题数 | 说明 | 样例 |
|---|---|---|---|
| 候选未命中（candidate_miss） | **14** | 金标页不在 FTS∪Dense 并集候选（含全部位置） | S02-013/085/176/177/286（D4 p8，Table 1/2/3 题）；S02-197（D3 p10 Fig. 6）；S02-106（D9 p2 期刊期号/页码）；S02-287/296（D5 p1/p2 T8）；S02-294（D3 p1 T8）；S02-300（D11 p1 T8）；S02-008/226/237（多页 T6 部分金标页缺失） |
| Rerank 淘汰（rerank_eliminated） | **2** | 金标页在并集候选，但不在 rerank 前 8 块 | S02-100（D4 p7+p8，p8 未进 rerank top8）；S02-225（D3 p8+p11，p8 未进 rerank top8） |
| 多页 top5 覆盖不足（topk_coverage） | **2** | 金标 2 页，rerank 前 8 含两页但去重页前 5 只含 1 页 | S02-222（D2 p10+p11）；S02-239（D11 p1+p2） |

- 负向样例特征：14 条候选未命中里 11 条为 T2/T4/T5/T6/T8 的表格/图注/期刊元数据/全文档问题；D4 p8 的 `Table 1./2./3.` 与 D3 p10 的 `Fig. 6:` 在重建语料中是 `chunk_type=paragraph`、`table_key=None`、`table_number=None`（表体缺失或题注未结构化），查询词「Table 1 / Fig. 6」与正文块缺乏结构信号；T8 多为全文档/不可答问题（金标页为首页）。
- 表格专项未回退：26/26、串表 0（本波未改代码/块，基线保持）。

## 4. 同父块挤占与多样性实验（固定 rerank 结果离线模拟）

- 挤占统计（300 题）：RRF top8 有重复父块 23 题（多占 24 名额）；Rerank top8 有重复父块 **33 题（多占 38 名额）**；最终选择（child 子窗按父块折叠）后重复父块 **0**。即：同父块（长段切窗）在候选/重排阶段仍会重复占位，现有最终折叠把它们压成 1 个并换来 **+0.0133 页级 R@5**（0.9389→0.9522）。
- 离线多样性模拟（从 `rerank_items` 重新选择 top8；未复刻 table scope 前缀，仅看相对趋势）：

| 选择策略 | 页级 R@5 | 页级 R@8 |
|---|---|---|
| 当前（child 子窗按父折叠） | 0.9389 | 0.9456 |
| 所有层级同父折叠 | 0.9389 | 0.9456 |
| 同页去重（每页 1 块） | 0.9406 | 0.9539 |
| MMR 风格惩罚（同父/同页二值相似，λ=0.1/0.2/0.4） | 0.9389 | 0.9456 |

- 结论：现有 child 折叠已覆盖绝大部分同父重复；同页去重在离线模拟略升 R@5/R@8，但会牺牲同页多证据覆盖（对多页金标题/多要点问答不利），需在 rerank 全链路验证后再议；MMR 二值惩罚在 top8 上无可测增益（rerank 前 8 已较分散）。

## 5. 候选池、父子/邻居扩展与零成本补充召回（单因素）

### 5.1 候选池 8 / 12 / 16（固定 base 块；确定性阶段）

| top_n | FTS 候选覆盖 | Dense 候选覆盖 | Union 候选覆盖 | Union 平均块数 | 确定性 RRF R@5 | R@8 |
|---|---|---|---|---|---|---|
| **8（当前）** | 0.8394 | 0.9272 | 0.9506 | 11.46 | **0.9239** | 0.9306 |
| 12 | 0.8722 | 0.9583 | 0.9750 | 16.74 | 0.9178 | 0.9411 |
| 16 | 0.8972 | 0.9583 | 0.9817 | 21.45 | 0.9211 | 0.9411 |

- 放宽池子显著提高候选覆盖（union +0.024/+0.031），但确定性 RRF R@5 不升、rerank 文档数/token 增加（约 +50%/+90% 输入）；若后续重排预算允许可作为第二档验证，本波不改默认 `top_n=8`。

### 5.2 父子/邻居扩展（离线，无模型调用）

| 变体 | 指标 | 结果 | 代价 |
|---|---|---|---|
| 上下文扩展：最终 top8 + 父块 + 前后 ordinal 邻居 | 页覆盖（去重页） | 0.9556 → **0.9639**（+0.0083） | 每命中额外 2–3 块上下文，仅用于答案上下文打包不改变排序 |
| 候选低召回补召：union 块 + 前后邻居 | 候选覆盖（任意位置） | 0.9589 → **0.9706**（+0.0117）；14 条候选未命中恢复 **4** 条 | 无条件平均 +15.85 块/题 rerank 输入；建议仅低分/低覆盖时触发 |
| 同页扩展（union 页全部块） | 候选覆盖 | 0.9589（无增益） | 无 |

### 5.3 零成本关键词变体与低召回补召（FTS 侧，无模型调用）

| 变体 | FTS 候选覆盖（任意位置） | top8 页 R@5 | 额外块/题（均值） | 说明 |
|---|---|---|---|---|
| 基线（FTS+译文视图，top8 子窗去重） | 0.8394 | 0.8394 | — | 与 `chunks_fts` 口径近似 |
| + 常开短 CJK LIKE 兜底 | 0.8394 | 0.8394 | 0.45 | 无增益，维持仅无强命中时兜底 |
| **+ 图表引用补充**（问句抽 `Fig./Table/图/表+编号` 匹配同文档块） | **0.8728**（+0.0334） | 0.8394（追加在 top8 之后未改变 top8） | 0.34（88 条含引用题均 ~1.16） | 88/300 题含引用，75/88 引用块含金标页，恢复 **11/55** 条 FTS 未满覆盖题；需接入候选池/rerank 验证 |
| 低召回邻居补召 | — | — | 见 5.2 | 14 条 union 未命中恢复 4 条 |

## 6. 图注/表格/标题结构信息可用性审计（只读子 Agent + 主对话复核）

| 层 | 已有 | 检索/上下文未用或缺失 |
|---|---|---|
| 解析/契约 | `StructureNode` JSON 含 `block_id`/`column`/`caption_of_node_id`（W4.5 C 落地，类型未声明）；`Table.caption/header_rows/caption_block_id`；`Evidence.heading_path/table_key/table_number/parent_evidence_key` | `contracts.StructureNode` 未声明上述字段；`Evidence` 无 `evidence_type/caption/header_context`；`RetrievalHit` 无 `header_context/caption/evidence_keys/完整 node_ids` |
| 切块 | `caption` 节点单独成 `chunk_type=caption`；表块带 `table_key/table_number/header_context`；`heading_path` 来自节点 | 图注/表题与表/图的 `table_key`/`caption_of_node_id` 关联未写入 caption chunk；重建语料中 `Table 1./Fig. 6:` 仍是 `paragraph`（非 `caption`）；`node_ids` 只保留首个 |
| 检索 | `_embed_text` 用 heading_path+text+译文；`_rerank_text` 仅 table/table_row 加 `[Table n 表体]`+`header_context`；`_build_hit` 输出 table_number/heading_path/node_id/protected_kinds | `_embed_text` 未用 `header_context/table_number/caption`；`_rerank_text` 对 caption/图注未加标题/表号；`_build_hit` 不输出 `header_context/evidence_keys` |
| 上下文打包 | `compose_hit_context` 仅 parent_text/text；`hits_to_ask_items` 有 parent_text 时无结构标注 | `heading_path/header_context/caption` 未进入 LLM 上下文；agent `search_library` 仅 240 字 snippet，无标题/表头 |

- 结构缺口与提案见 `docs/weknora/B_W4_6_proposals.md`（只提 proposal，不自加公共字段）。

## 7. 模型调用量、测试与限制

- 外部调用（本波全部为离线诊断/确定性实验；**DeepSeek 0 次、glm-4v-flash 0 次**）：
  - `bge-m3`：所有实验 HTTP **0 次**（磁盘缓存命中；单次诊断 pass 缓存命中 36,129 次、miss 0）。
  - `bge-reranker-v2-m3`（免费）：诊断阶段 2 次成功 pass 共 **600 次 / 1,645,918 tokens**（其中 1 次 pass 含 1 次重试：601 HTTP）；另 1 次在汇总阶段脚本报错前的诊断 pass 已发出约 300 次（tokens 未落盘，按同量级估算 ~0.82M）→ 合计约 **900 次 / ~2.47M tokens**；未跑 legacy 对照/完整 shadow（本波无代码变更，基线 0.9522 沿用）。
- 测试：本波无源码改动；`ruff check .` All checks passed；B 组相关 27 passed（`test_weknora_b_w4_chunker.py`、`test_weknora_b_w4_retrieval.py`、`test_weknora_b_retrieval_v2.py`、`test_weknora_b_chunker.py`）；基线全量 1587 passed 由 A 验收记录，本波未改代码故未重跑全量。
- 限制：`diag_stages.py` 首次运行因指标字段过滤缺 `hit@k` 在汇总处报错（rerank 调用已发生），已修正并重跑；本报告数据取自修正后的 `diag_base_detail.json`（最终指标与 shadow 0.9522 一致）。离线多样性模拟未复刻 table scope 前缀，仅作相对比较。未执行 A-W4-3/任何 DeepSeek 调用；未做 8/30/300 题冒烟或严格评测（需负责人另行批准）。
- 回退：本波仅新增 2 个文档文件，无代码/数据/schema 变更；回退 = `git revert <docs commit>`；主库/受保护两文件/默认开关未动；评测副本与脚本在仓库外 `b_w46/`（未提交）。
