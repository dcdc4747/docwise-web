# C-W4.5 结构覆盖审计（ParseArtifact → Evidence → Chunker 消费）

- 组：C（解析多模态）；基线：`refactor/weknora-agent-integration @ 381a89a`（worktree `.weknora_worktrees/parser`）
- 方式：只读子 Agent（1 个，Explore，未改代码）审计 + C 主对话逐文件复核
- 审计对象：`parsers/base.py`（只读协议）、`markdown_v2.py`、`table_v2.py`、`docx_parser.py`、`stage1_adapter.py`、`services/structured_parser.py`、`evidence_builder.py`、`chunker.py`（B 只读）、现有 fixture/测试

## 1. 结构覆盖矩阵（修复前 → 修复后）

| 结构 | 修复前 ParseArtifact / Evidence / B 消费 | 修复后（W4.5） |
|---|---|---|
| 标题层级 | node `title/heading`+`level`+`heading_path`；Evidence 用文本启发（与 `markdown_builder` 口径不一致） | Evidence 改用 `structure.nodes` 的 `heading_path`/`parent_node_id` 与 `detect_heading_level` 同口径 |
| 图注 | DOCX 仅 Caption 样式；PDF `blocktypes` 可判；DOCX 图注会被误挂成待绑定表题 | DOCX 增加无样式保守题注识别（`Figure 1:`/`图 1`），图注不再绑定表 |
| 表题 | 表题绑定表体；DOCX 仅支持表上方表题，表下方表题不绑定 | DOCX 支持表上方/下方表题；表题节点携带 `table_key`（stage1/DOCX 回填） |
| 脚注 | DOCX 跳过 `footnoteReference` 且不读 `word/footnotes.xml`；docling `footnote→caption`；MinerU `header/footer→text` | DOCX 读取 `word/footnotes.xml` 产出 `node_type=footnote`；docling/mineru `footnote→footnote`；PyMuPDF 页底小字号脚注保守识别 |
| 页眉页脚 | 无识别（全部进 body）；MinerU/docling 边缘块变正文 | docling/mineru 页眉/页脚/页码丢弃并记 warning；PyMuPDF 复用 `filter_source_blocks`（边缘区重复/页码/戳记过滤） |
| 列表 | DOCX `list_item` 但节点 `text` 丢列表标记；PDF list→body | DOCX 列表节点 `text` 保留 `- `/`1. ` 标记；PyMuPDF 多行/单行 bullet 识别为 `list_item`；docling/mineru `list→list_item` |
| 代码 | DOCX code 节点+fence+保护区；PDF 不识别 | 保留；stage1 适配层不再把 `code` 强降 `body` |
| 公式 | DOCX OMML→LaTeX；行内 `$…$` 保护区；PDF 结构化公式块 | 保留；stage1 适配层不再把 `figure/footnote` 等强降 `body` |
| 跨页段落 | 每页独立 node/evidence，不跨页合并 | 不变（B 已不跨页合并；短半段仍可能同页邻段合并，见建议） |
| 双栏 | 按 PyMuPDF 原始块序，左右栏可能交错 | PyMuPDF 增加保守双栏重排（左右各 ≥2 块且纵向重叠；通栏块分带；左栏→右栏） |
| 中英混合 | 标题编号中英混排可判；无语言字段 | fixture 覆盖中英混合题注/问答/双栏；标题层级统一口径 |
| 访谈问答 | 无专用类型；短问答同页同 `heading_path` 被 B 合并 | 以 `paragraph` 保留问/答边界（fixture 示范）；建议 B 合并池按轮次边界停（见 §3） |
| 政策条款 | `第一章/第一节` heading_level 有层级；`第X条` 为正文；短条款会被合并 | fixture 覆盖章/节/条/（一）层级与短条款；建议 B 按条号边界不合并 |
| DOCX | 标题/段落/列表/代码/公式/表格/图片/分页 | 新增脚注/无样式题注/表下方题注/列表标记保留 |
| Markdown | 无 `.md` 源解析器；`markdown_v2` 仅块→Markdown 构建器 | 本波交付 Markdown 样例 artifact（`parser="markdown"`，`text-layer` 通道）；运行时 `.md` 解析器列为待 A 立项提案 |

## 2. 本波已修缺陷（均在 C 授权文件内）

1. `docx_parser.py`：读取 `word/footnotes.xml` + 正文 `footnoteReference/endnoteReference` 产出 `footnote` 节点（页末追加、去重、缺内容 warning）；图注不再误绑定表；支持表下方表题（回填 `table_key`/`caption_block_id`/`caption_text`）；无样式保守题注识别；列表标记进入节点 `text`。
2. `structured_parser.py`：`_map_block_type` 保留 `footnote/figure/list_item/code`，丢弃 `header/footer/page_number` 并记 warning；PyMuPDF 接入 `filter_source_blocks` 页眉页脚过滤、双栏重排、列表/脚注保守识别；`_BLOCK_TYPES` 扩展为契约节点类型全集。
3. `stage1_adapter.py`：`_ALLOWED_BLOCK_TYPES` 扩展为契约节点类型（不再把 `figure/footnote/list_item/code` 强降 `body`）；表题块回填 `table_key`。
4. `markdown_v2.py`：`list_item` 节点 `text` 保留 Markdown 标记；`caption` 节点可携带 `table_key`（表题↔表关联）。
5. `markdown_builder.py`：抽出 `detect_heading_level`（判不出返回 `None`），`heading_level` 行为不变。
6. `evidence_builder.py`：`parser="markdown"` 归 `text-layer` 通道；标题层级与 `markdown_builder` 同口径；按页对齐 `structure.nodes` 使用其 `heading_path`/`parent_node_id`（面包屑与父子关系更准）。

## 3. 对 B 的结构接口建议（不改 B 文件，供 B 评估）

1. **合并池按 `node_type` 分组**：`footnote/reference/list_item/figure` 不与 `paragraph` 合并；`caption` 已独立 `caption` chunk（保持）。
2. **用 `node.markdown` 出块**：`list_item` 已把标记写入 `node.text`，但保留 `markdown` 更稳（行内公式/链接/列表缩进不丢）。
3. **题注↔表关联**：表题节点现在带 `table_key`，建议 `caption` chunk 记录/关联 `table_key`（或父子关系），便于表块召回时带表题。
4. **访谈问答/政策条款边界**：同页同 `heading_path` 的短 `paragraph` 目前会被合并；建议合并时在以下边界停：行首 `问：/答：/Q:/A:`、条款号 `第X条/（一）`、或短句独立成段（`\n\n` 分隔）不跨轮次合并。
5. **跨页短段**：同页邻段合并可保留，但跨页不合并（现状已如此）；建议短段合并同时要求 `node_id` 连续且无分页标记。
6. **`evidence_key` 优先**：C 的 v2 fixture 节点 `evidence_key` 为 `null`（parse 期尚无 evidence），B 仍按文本/bbox 匹配；若 A 批 `StructureNode.block_id` 后可改为稳定映射。

## 4. 待 A 批准的共享字段提案（只追加、默认值兼容）

1. **`Evidence.evidence_type`（或 `node_type`）**：`title/heading/paragraph/list/list_item/code/formula/table/table_caption/figure/caption/footnote/reference/other`，默认 `"paragraph"`；理由：Evidence 层当前无法区分题注/脚注/列表，v1 fallback 时结构丢失。
2. **`StructureNode.block_id: str | None`**：回溯 `pages[].blocks` / `legacy_block_id` 与证据对齐（当前只能按页+文本启发对齐）；可选 `StructureNode.caption_of_node_id`（图注归属 figure/table）。
3. **可选 `StructureNode.column: int | None`**（双栏 provenance）与 **`source_type="markdown"`**（`.md` 源解析器 + 通道映射）——需 A 裁决是否本波后单独立项。

## 5. Fixture 清单（第一批：五类 + 双栏 + 中英混合）

路径：`docs/weknora/fixtures/`（均由 `backend/tests/test_weknora_c_w4_fixtures.py` 构建器确定性生成，测试逐键比对防手改）

| 文件 | 类别 | 关键断言 |
|---|---|---|
| `parse_artifact_v2_captions_sample.json` | 图注/表题（中英混合） | 图注 `table_key=null`；表题节点 `table_key=tbl:2001:1`；表 v2 GFM；偏移/保护区一致 |
| `parse_artifact_v2_footnotes_sample.json` | 脚注（真实 DOCX 解析） | 正文 `[^1]`/`[^2]` 标记；`node_type=footnote` 两条；`[^n]: ` 前缀；`parser_supports` 含 `docx` |
| `parse_artifact_v2_interview_qa_sample.json` | 访谈问答（中英混合） | 6 个短问答轮次（<120 字）独立节点；两位受访者 heading_path 正确 |
| `parse_artifact_v2_policy_clauses_sample.json` | 政策条款 | `第一章`→level 2、`第一节`→level 3；条/（一）heading_path 继承；短条款独立节点 |
| `parse_artifact_v2_docx_sample.json` | DOCX | 2 页（分页符）；title/heading/list_item/code/formula/caption/table 全出现；列表 `- ` 保留；表题↔表关联、图注不绑表 |
| `parse_artifact_v2_markdown_sample.json` | Markdown | `parser="markdown"`、`text-layer` 通道；formula/link/code 三类保护区；列表标记保留 |
| `parse_artifact_v2_two_column_sample.json` | 双栏（中英混合） | 左栏正文先于右栏正文；双语标题层级；图注 bbox 保留 |

未纳入本批（避免铺满文档类型）：跨页段落专样、纯图片/扫描件视觉补读样例、多表续表专样（已有 W1/W2 测试覆盖）。
