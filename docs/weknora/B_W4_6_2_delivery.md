# B-W4.6-2 交付单：R1 图表引用补充召回 + caption chunk 透传 + header_context 贯通

- 组别：B 检索证据链；分支：`refactor/weknora-retrieval`；基线：`b3d03c1`（未合并集成分支，按令继续）
- 代码提交：`e6c5522`（chunker caption 透传）、`f664aae`（R1 图表引用补充召回 + header_context 透传）；文档提交见本单提交 SHA
- 子 Agent 峰值：**0**（本波未启动子 Agent；配额 ≤1 未用）
- 模型：固定 bge-m3 + bge-reranker-v2-m3；**DeepSeek 0、glm-4v-flash 0**；bge-m3 HTTP **0**（缓存命中）
- 改动文件（仅 B 独占）：`backend/app/decouple/chunker.py`、`backend/app/decouple/retrieval_backend.py`、`backend/tests/test_weknora_b_w4_6_chunker.py`（新增 2 用例）、`backend/tests/test_weknora_b_w4_6_retrieval.py`（新增 4 用例）、本交付单；未改共享/契约/`ask.py`/`llm.py`/路由/前端/C/D 文件；未改契约默认参数（top_n=8 保持）；未动主库/开关/翻译 OCR/受保护两文件

## 1. 三项实现

### 1.1 R1 图表引用补充召回（`retrieval_backend.py`）

- 通用规则（纯函数，零模型）：`_extract_reference_refs` 从问句提取 `Table/Tab./Table X.Y`、`Fig./Figure/Fig X`、中文 `表X`/`图X`（支持空格、字母前缀如 `A.1`、中英混排）；`_reference_match_strength` 仅匹配：
  - 表体/表行块（`chunk_type in table/table_row` 且 `table_number`/表键派生号匹配）强度 0；
  - `caption` 块（表号匹配）或**题注前缀**块（文本去除 `#*>` 等前缀后以 `Table N`/`Tab. N`/`表 N`/`Fig. N`/`Figure N`/`图 N` 开头，兼容 `Table 1.`、`Table 1:`、`图 1：` 等变体）强度 1。
  - **不匹配正文顺带提及**（如 "As shown in Table 2..." 不在块首 → 不补充）；**仅在同文档作用域**（`document_ids`；未指定时取 FTS 命中块所属文档）内匹配，跨文档同编号不误召。
- 接入位置：`_retrieve_in_session` 在 FTS 候选与 table scope 过滤后，把补充块 id 追加到 `fts_order` 末尾（每查询上限 8，去重；**不直达最终 top-k**），随后与 dense 候选一起进入正常 `rrf_fuse` → `union_ids` → `rerank` → 最终选择。无图表引用时提前返回空，**零额外块**。
- 实测：生产作用域内 21/300 题触发补充（共 23 块，均值 **0.08 块/题**，单题最多 2 块；无引用题 0 块）；FTS 候选覆盖 0.8394→**0.8894**（目标 0.8728 量级）；最终 R@5 0.9522→**0.9556**。

### 1.2 caption chunk 透传（`chunker.py`）

- `caption` 节点成块时透传节点字段（不猜绑定）：
  - `chunk.table_key = node.table_key`（无则 None）；
  - `chunk.table_number = _table_number_of({"table_key": table_key})`（可由表键派生时；否则 None）；
  - `source_locator["table_key"]` 同步；`source_locator["caption_of_node_id"] = node.caption_of_node_id`（仅非空时写入；无关系保持缺省/None）。
- 重建验证：新重建 `new1399.db`/`new_tables.db` 共 1218/1232 块，其中 16 个 `caption` chunk 均为 legacy 重建（源节点无 `table_key`/`caption_of_node_id`）→ 元数据保持 null/unknown（**0 个猜测绑定**）；带关系场景由 `test_weknora_b_w4_6_chunker.py` 用 fixture（`figure` + `caption` + `caption_of_block_id`/`table_key`）验证：`table_key="tbl:7:1"`、`table_number="1"`、`source_locator["caption_of_node_id"]==figure node_id`。
- 不变量：跨页合并 0、重复表块 0（15 表 15 块）、重复 logical_key 0、orphan 0、warning 0；active 代 chunk_hash 与 W4.6 基线一致（文本/键未变，仅 caption 元数据补全）。

### 1.3 header_context 贯通（`retrieval_backend.py`）

- `_embed_text`：当 `chunk.header_context` 非空且未已包含在正文中时，前置 `表头: {header_context}\n`（表块/表行文本已含表头时不重复；heading_path 面包屑保持原顺序）；`_rerank_text` 既有表体表头逻辑不变。
- 检索命中：`_build_hit` 在 B 独占代码内把 `chunk.header_context` 透传为 `hit.header_context`（动态属性，默认 None；不修改共享 `RetrievalHit` 定义）。
- **待 A 裁决冻结的共享字段提案**：`RetrievalHit.header_context: str | None = None`（可选，默认 None，向后兼容；仅追加；`to_dict()` 序列化待 A 加字段后自动生效）。在 A 冻结前动态属性可被 `getattr(hit, "header_context", None)` 读取，但不会出现在 `hit.to_dict()`/旧响应键中。

## 2. 全链路逐阶段指标对比（300 题，new1399.db，固定 bge-m3 + bge-reranker-v2-m3，top_n=8）

基线口径：同重建副本 `new1399.db`（新代码但不启用 R1 的逐阶段诊断 `diag_new.json`，最终与 W4.5 候选 0.9522 一致）；R1 口径：逐阶段由 `r1_stage.json`（仅 21 条受影响题补 rerank，其余复用基线；最终另列完整生产 pass `w462full1` 0.9556）。所有页级 R@k 取返回块去重页前 k。

| 阶段 | 基线 | R1 | 变化 |
|---|---|---|---|
| FTS top8 chunks R@5 | 0.8311 | 0.8311 | 0（补充不挤占 FTS top8） |
| FTS+补充候选覆盖（任意位置，`r1_metrics`） | 0.8394 | **0.8894** | **+0.0500** |
| FTS+补充 R@8（`r1_stage` fts_with_sup） | 0.8561 | **0.8861** | **+0.0300** |
| Dense top8 R@5 | 0.9106 | 0.9106 | 0 |
| Union 候选 R@8（含补充） | 0.9522 | **0.9739** | **+0.0217** |
| RRF top8 R@5 | 0.9239 | **0.9306** | **+0.0067** |
| Rerank top8 页 R@5（`r1_stage`） | 0.9406 | **0.9456** | **+0.0050** |
| **最终 top8 R@5（完整 pass `w462full1`）** | 0.9522 | **0.9556** | **+0.0034** |

- 完整生产 pass（`shadow_chunks.py`，chunks 路径 + 26 表格题，1 次）：`chunks_auto` R@1 0.7433 / R@3 0.9067 / R@5 **0.9556** / R@8 0.9639 / MRR@5 0.8672 / nDCG@5 0.8808，degraded 0；`chunks_fts` R@5 0.8311、`chunks_auto_rrf` R@5 0.9306（确定性一致）；同轮基线（W4.6 报告/`diag_new`）R@5 0.9522、R@1 0.7400、R@8 0.9556、MRR 0.8641、nDCG 0.8777。
- 表格专项：**26/26（top8）**、top2 26/26、mean_rank **1.00**、**串表 0**、degraded 0（未回退）。
- 额外块/题：生产作用域 21/300 题补充、共 23 块、均值 **0.08 块/题**（最大 2）；无图表引用题 **0 额外块**（含 `r1_metrics` 未过滤 table scope 时 26 题/29 块，仅作上界参考）。

### 2.1 正/负向样例

| 类型 | 样例 | 结果 |
|---|---|---|
| 正向（表格题） | S02-100（D4 T2，gold p7+p8） | 0.5→**1.0**（补充 p8 表题/表体候选后 rerank 进入 top5） |
| 正向（图注题） | S02-197（D3 T5，gold p10，Fig. 6 图注） | 0.0→**1.0** |
| 抖动（非 R1） | S02-232（D11 T6） | 1.0→0.5；不在 21 条受影响题内，属免费 rerank 已知抖动（W4.5 验收亦记录 S02-232 0.5↔1.0） |
| 负向：正文提及编号 | 块文本 "As shown in Table 2, ..."（非块首） | 不补充（测试 `test_reference_match_rejects_body_mention_and_matches_table_body`） |
| 负向：跨文档同编号 | docA 查询 Table 2，docB 同编号题注 | 不补充 docB（测试 `test_reference_supplement_matches_caption_not_body_or_other_doc`） |
| 负向：无引用 | 查询无图/表编号 | 返回 []，零额外块（测试 `test_reference_supplement_zero_when_no_reference_and_chinese_variants`） |

## 3. 邻居补召：条件触发设计 + 离线验证（本波不开启）

- 设计（仅文档/离线，不写代码默认开启）：仅当可观测低召回信号触发时才做邻居补召，避免无条件每查询扩展；候选信号为 **top rerank 分数 < 0.10**（或 FTS/dense 无强命中时），触发后对 top 块补同文档前后 ordinal 邻居（各至多 1）再进入候选/重排（不计入默认 top_n=8）。
- 离线验证（`diag_new.json` 300 题，无模型调用）：14 条 union 候选未命中题中，`top_rerank < 0.10` 触发 26/300 题、覆盖 **4/14** 条候选未命中（S02-106/286/287/300），估算额外邻居 ~412 块（仅触发题平均 ~15.85 块/题，整体 1.37 块/题）；若 `union_n<=8` 触发 45 题仅覆盖 2/14（更差）；无条件触发将增加 ~4755 块（本波不采用）。结论：条件触发可行，待 A 批准后另立项实现 + 全链路验证。

## 4. 测试与门禁（真实输出）

```text
$ python -m ruff check .        # 整个 backend
All checks passed!

$ python -m pytest -q tests/test_weknora_b_w4_6_chunker.py tests/test_weknora_b_w4_6_retrieval.py
6 passed, 1 warning in 0.44s

$ python -m pytest -q --basetemp="D:/新建文件夹/docwise-web项目/.weknora_worktrees/_bw462_tmp"
1593 passed, 2 warnings in 211.57s (0:03:31)   # 基线 1587 + 新增 6
```

- 专项：B 组相关 49 passed（含新增 6 + 既有 W3/W4 chunker/retrieval/w3_e2e/w3_qa）。
- 评测副本/脚本：仓库外 `b_w46_2/`（`new1399.db`/`new_tables.db` 全新复制自 `.w2_a_verify` 源库并用新代码重建一次；未改 A 的源库/脚本）。
- 不变量/禁区：跨页合并 0、重复表块 0、重复 logical_key 0、orphan 0、warning 0；主库 `docwise.db` `26faf405…`、`test_agent_core.py` `a8387dd5…`、`style.css` `d540f9cc…` 未变；默认开关全 false；无 Key 泄漏。

## 5. 模型调用量（外部）

- **DeepSeek 0、glm-4v-flash 0**；bge-m3 HTTP **0**（缓存命中；完整 pass 中 table 统计 cache_misses 279 由 DB/磁盘持久缓存解析，外部 HTTP 0）。
- bge-reranker-v2-m3（免费）：完整 pass 1 次（`w462full1`）**326 次 / 903,151 tokens**；逐阶段诊断 `diag_new` **300 次 / 822,959 tokens**；受影响 21 题补算 `r1_stage` **21 次 / 90,635 tokens**；合计 **647 次 / 1,816,745 tokens**（≤ 2 个完整 pass 预算 652 次）。

## 6. 与 A 裁决待对齐项

1. `RetrievalHit.header_context` 可选字段：`str | None = None`，请 A 裁决是否加入共享 `contracts.py`；当前 B 以动态属性透传，`to_dict()` 不含该键，A 的 `ContextPacker` 可用 `getattr(hit, "header_context", None)` 读取。
2. `caption_of_node_id` 在 chunk 侧存放于 `source_locator["caption_of_node_id"]`（`source_locator` 为既有 JSON 列，未改 schema）；如 A 希望提升为 `RetrievalChunk`/`RetrievalHit` 显式字段或加入 `Evidence`，需 A 裁决后统一加（B 不自行改共享定义）。
3. R1 引用抽取为本模块纯函数（`_extract_reference_refs`，支持中英图表编号变体）；A-W4.6-1 的 `query_analysis.analyze_query` 已有 `table_refs/figure_refs`，集成时由 A 裁决是否改为只读复用 QueryAnalysis 或保持本地纯函数（当前分支未含 A 模块，未 import）。
4. 邻居补召条件触发（top_rerank<0.10）未开启，等 A 是否立项。
5. 本分支基线 `b3d03c1` 未合并 A-W4.6-1/集成分支（按令）；集成时若 `retrieval_backend.py`/`chunker.py` 与 A 改动冲突由 A 统一处理，B 可配合返工。

## 7. 回退方式

- `git revert <本次 3 个提交>`（2 个源文件 + 2 个测试文件 + 交付单）；无 schema/数据/契约默认参数变更；默认开关全 false 时旧链路不受影响；`header_context` 动态属性与 R1 补充逻辑随代码回退消失，无需 DB 回滚。
