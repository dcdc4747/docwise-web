# B-W4.6 提案：结构字段贯通与检索证据链优化（提交 A/D 裁决）

- 组别：B 检索证据链；基线：`16ad023`；本波仅提案与离线实验，未改公共字段/契约/schema。

## 1. 公共契约缺口（需 A 批准，B 不自加字段）

1. **`StructureNode` 类型声明补齐**：`contracts.py` 的 `StructureNode` 未声明 `block_id: str | None`、`column: int | None`、`caption_of_node_id: str | None`（W4.5 C 已在 JSON 级落地，JSON 多写兼容）。建议 A 在契约类型补可选字段（默认 None），便于 B/C 类型安全消费。
2. **`Evidence` 增加结构字段**（可选）：`evidence_type`（`paragraph/caption/table/table_row/figure/heading/list_item/footnote/code/formula/reference` 等，默认 `"paragraph"`）、`caption_text: str | None`、`header_context: str | None`、`parent_evidence_key` 已有；用途：v1 fallback 与检索侧在不解析文本的情况下识别图注/表题/表头。
3. **`RetrievalHit` 增加只读输出字段**（可选，不改既有字段）：`header_context: str | None`、`caption: str | None`、`evidence_keys: list[str]`、`node_ids: list[str]`、`caption_of_node_id: str | None`；用途：上下文打包可把"章节标题 + 表题/表头 + 图注"交给模型，同时保持页级出处。
4. **`Chunker` 侧（B 授权，需 A 确认是否本波实施）**：caption 节点若带 `table_key`/`caption_of_node_id`，caption chunk 记录 `table_key/table_number` 并建立与表/图块父子关联；表块 `header_context` 已有，但未进入 `_embed_text` 与 `hits_to_ask_items`。

## 2. 检索侧可实施优化（B 授权文件；建议按序小步立项 + 全链路验证）

| 编号 | 方案 | 离线证据（W4.6） | 风险/成本 | 建议 |
|---|---|---|---|---|
| R1 | **图表引用补充召回**：问句识别 `Fig./Figure/Table/图/表 + 编号`，同文档匹配含同引用的块（文本/结构字段），作为候选补充进入 RRF/rerank（零模型成本） | FTS 候选覆盖 0.8394→0.8728（+0.0334）；88 条含引用题中 75 条引用块含金标页；恢复 11/55 条 FTS 未满覆盖题；额外块/题均值 0.34 | 需 rerank 验证是否提升最终 R@5；可能引入误匹配（需同文档+编号边界约束） | 优先做离线全链路（候选+rerank）验证；不改 chunk 大小 |
| R2 | **低召回邻居补召**：当候选覆盖/得分低时，对 top 块补同文档前后 ordinal 邻居（或父块） | 并集覆盖 0.9589→0.9706，恢复 4/14 候选未命中；无条件 +15.85 块/题 | 必须条件触发（阈值需定，避免成本/噪声） | 先做触发阈值实验，再决定是否立项 |
| R3 | **上下文扩展（不改变排序）**：最终 top8 的答案上下文加父块/前后邻居/章节标题/表头/图注 | 页覆盖 0.9556→0.9639（+0.0083），只影响 ask 上下文 | 上下文 token 增加；需与 W4.6-1/2 的上下文打包方案对齐 | 推荐在 ask 上下文层做，不动检索排序 |
| R4 | **候选池放宽（top_n 12/16）** | 候选覆盖 0.9506→0.9750/0.9817，但确定性 RRF R@5 0.9239→0.9178/0.9211，rerank 输入/token 约 +50%/+90% | 成本与延迟升；需全链路 rerank 两档验证 | 暂缓，保持 top_n=8（已冻结 §18） |
| R5 | **多样性（同页去重/MMR）** | 同页去重离线 R@5 0.9389→0.9406、R@8 0.9456→0.9539；MMR 二值惩罚无增益；当前 child 折叠已贡献 +0.0133 | 同页去重可能损害同页多证据覆盖；需 rerank 全链路 | 暂缓，仅作 backlog |
| R6 | **结构信息进检索文本**（`_embed_text` 加 `header_context/table_number/caption`；`_rerank_text` 加 `heading_path/表题`；`_build_hit` 暴露 `header_context/evidence_keys`；ask 上下文加标题/表头/图注） | 重建语料中 D4 p8 Table 1/2/3、D3 p10 Fig. 6 均为普通 paragraph（无表号/图注类型），候选未命中 14 条中 11 条属表格/图注/元数据/全文档题 | 改 `_embed_text` 会改变 embedding 缓存键与检索分数，需全量重建/重评；建议先用 R1 零成本方案验证方向 | 中优先级；需 A 批字段后实施并重跑 shadow/严格评测（另行批准） |

## 3. 需 A/D 裁决点

1. 是否批准 §1 的 `StructureNode` 类型声明与 `Evidence`/`RetrievalHit` 可选字段（只追加、默认值兼容）；B 不自改共享文件。
2. 是否立项 R1（图表引用补充召回）做全链路（候选+rerank）验证；如通过需 B 改 `retrieval_backend.py` 并补测试/重跑 shadow（不调 DeepSeek）。
3. R2/R3/R6 是否进入 W4.6 后续批次；R4/R5 建议保留 backlog。
4. 任何后续全链路验证若需 DeepSeek（8/30/300 题）须负责人另行批准，B 本波调用 DeepSeek 0 次。
