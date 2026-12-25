# C-W4.6 结构关系覆盖审计（ParseArtifact → Evidence → Chunk → 打包/引用）

- 组：C（解析多模态）；基线：`refactor/weknora-agent-integration @ 16ad023`
- 范围：正文—图注、表题—表格、公式—解释、标题路径；PDF/DOCX/Markdown/表格/图像通用样例
- 方法：读代码 + 13 个 fixture 逐层跑通（ParseArtifact → EvidenceBuilder → ChunkerV2 → `hits_to_ask_items`）+ 评测副本只读核对（`eval_db_1399_v2.db` D11 p3）

## 1. 结构关系覆盖表

图例：`✅ 有且传递`；`◐ 部分/仅某层`；`— 不建模（unknown，不猜）`；`✗ 缺失（缺失清单）`

| 关系 | ParseArtifact 节点/Table | Evidence | Chunk（B） | 打包/引用（A/B） | 说明 |
|---|---|---|---|---|---|
| 标题路径（heading_path / parent） | ✅ node `heading_path`/`parent_node_id`/`level` | ✅ 按 `structure.nodes` 对齐写 `heading_path`/`parent_evidence_key` | ✅ chunk `heading_path` + section 父块 | ✅ `RetrievalHit.heading_path` / ask items | 四种 parser（pymupdf/docx/markdown/结构化）同一口径；fixture 不变量测试覆盖 |
| 表题—表格（caption↔table） | ✅ `caption_of_node_id → table node_id`；caption/table 均带 `table_key`；Table `caption_block_id/evidence_key` | ✅ 表题 Evidence `table_key/table_number`；表体 `parent_evidence_key = 表题` | ◐ 表块 `table_key/table_number` 保留；**caption chunk 当前不带 `table_key`** | ◐ 命中表块带 `table_key`；caption chunk 无表键关联 | 解析/证据层关系完整；chunk 层表题→表关联丢失（见缺失 #3，B 侧） |
| 正文—图注（figure↔caption） | ◐ DOCX/显式/Markdown 图块相邻可绑定 `caption_of_node_id`；PDF 文字层无图块、图注 `caption_of_node_id=null`（unknown） | ◐ 图注 Evidence `parent_evidence_key → figure evidence`（本波修复）；PDF 无图块时回退标题父级 | ◐ caption chunk 保留文本/页/证据键；无 figure↔caption 关联字段 | ◐ 命中图注 chunk 可进上下文；页命中其它 chunk 不会自动带图注 | 无可靠图块/相邻信号时标 unknown，不猜绑定 |
| 公式—解释 | — 无显式关系字段（不猜绑定）；formula 节点/`$$…$$` 保护区保留 | ✅ 文本与 `heading_path` 保留；无关系字段 | ✅ `chunk_type="formula"`、`protected_kinds=["formula"]`、原文不改写 | ✅ 命中可进上下文；解释为独立 paragraph | 显式「公式↔解释」关系需契约字段（未批准），本波按 unknown 处理 |
| 脚注/列表/代码（附带） | ✅ DOCX 脚注节点/列表标记/代码 fence；页眉页脚过滤 | ✅ 文本/heading_path/保护区 | ✅ 列表标记保留、code `protected_kinds`、footnote 文本保留 | ✅ | W4.5 已覆盖，本波回归 |
| 不同 parser 一致性 | ✅ 节点键集完全一致（新增 `block_id`/`caption_of_node_id`/`column` 默认 null）；docling/mineru 表题/图片题注本波归一 | ✅ | ✅ | ✅ | `test_all_fixtures_relation_invariants_and_stability` + `test_same_parser_family_node_key_sets_identical` |

## 2. 缺失清单

1. **PDF 文字层图块缺失（解析层）**：`scripts/extract_blocks._page_blocks` 只取 `type==0` 文本块（跳过图片），`PyMuPDF` 路径不产出 `figure` 节点；PDF 图注即使被 `blocktypes` 判为 `caption`，也无图可归属 → `caption_of_node_id=null`（unknown，不猜）。
   - 影响：PDF 的「图—图注」关系在 ParseArtifact 层即缺失；不影响图注文本进入 Evidence/Chunk。
   - 建议（待 A 立项）：PyMuPDF runner 增加图片块（`get_image_info`/dict type=1 bbox）→ `figure` 节点；或 legacy 重建时注入图块元数据；再由布局就近规则绑定图注。
2. **S02-212 类「页命中但图注未进最终上下文」——定位结论：解析层缺少图注识别/图块关系，传递层未丢失；最终 top8 选择属检索排序（B/A 侧）**。
   - 现场（只读 `eval_db_1399_v2.db` D11 p3）：`p2_b26` 文本 `LIZ REPPE / State Law Librarian / Minnesota State Law Library / St. Paul, Minnesota` 是人物照片图注，但源块来自 legacy task_blocks（`parser="w4-v2-rebuild"`，无 bbox、无图块、无 `Figure 1` 前缀），`structure.nodes` 中为 `paragraph`、`caption_of_node_id=null`；`evidence_items` 与 `retrieval_chunks`（`chk2:11:g2:paragraph:3:31:cea1aed4`）均保留该文本。
   - 严格评测冒烟（`.weknora_w4_eval/out/strict`）：top8 未含该 chunk，模型据上下文诚实拒答。
   - 结论：不是 Evidence/Chunk 传递丢失；是「无图块+无题注前缀」导致解析层无法判定为 caption/figure（不猜绑定），且检索 top8 未选中该块（B/A 检索排序/上下文选择）。
   - 可复现测试：`tests/test_weknora_c_w4_6_relations.py::test_s02_212_caption_text_survives_parse_evidence_chunk`（解析→证据→chunk 文本不丢；node 为 paragraph、关系 unknown）与 `::test_s02_212_page_hit_without_caption_chunk_does_not_enter_context`（同页其它 chunk 命中时上下文不含图注；命中图注 chunk 时包含）。
3. **Chunk 层表题关系丢失（B 侧）**：`chunker.py` 对 `caption` 节点 `_make_draft` 未传 `table_key/table_number`，caption chunk 的 `table_key=None`、`parent_chunk_key` 为章节；表体/行块不挂表题。解析层 `caption_of_node_id`/`table_key` 已就绪，建议 B 透传并在 `caption`↔`table` 间建父子或 `logical_key` 关联。
4. **公式—解释无显式关系**：契约无字段；本波不猜绑定；如需关系需 proposal（如 `StructureNode.explains_node_id` 或段落 `refs_node_ids`）。
5. **结构化引擎图注归一（本波已修部分）**：docling 图片 `captions` 原先被折进 figure 文本（无 caption 节点/关系）、docling/mineru 表块 `captions` 原先未落 caption 块/未绑定表题；本波已归一为 figure + caption（`caption_of_block_id` 显式绑定）与表题块+表题绑定。MinerU 独立 `figure_caption` 块与 figure 块仍无显式绑定（unknown，未猜）。
6. **Evidence.evidence_type**：按 W4.5 裁决暂缓落库；Evidence 层仍无题注/脚注类型字段（图注关系仅通过 `parent_evidence_key→figure` 传递）。

## 3. 本波 C 侧修复

| 文件 | 修复 |
|---|---|
| `backend/app/services/structured_parser.py` | 结构化引擎表块 `captions` → 产出 caption 块并写入 `table_ref.caption/caption_block_id`；图片块 → figure 块 + 独立 caption 块（`caption_of_block_id` 显式绑定）；空图片保持跳过（旧行为不变） |
| `backend/app/decouple/parsers/stage1_adapter.py` | 表题绑定在无 bbox 邻近绑定时回退到表对象显式 `caption/caption_block_id`；块透传 `caption_of_block_id` |
| `backend/app/decouple/parsers/docx_parser.py` | 收紧无样式题注启发式：中文编号后接虚词/动词（`图 1 的说明正文`、`表 1 显示了结果`）判正文，不误当题注；表题同样做剩余文本判定 |
| `backend/app/decouple/evidence_builder.py` | 图注节点 `caption_of_node_id → figure` 时，Evidence `parent_evidence_key` 指向图块证据（表题仍保持表体→表题方向，不反转） |

## 4. 新增通用 fixture（5 个，累计 13 个含 W2 样例）

路径 `docs/weknora/fixtures/`（构建器在 `backend/tests/test_weknora_c_w4_fixtures.py`，逐键一致、LF）：

| 文件 | 类别 | 关系断言 |
|---|---|---|
| `parse_artifact_v2_pdf_general_sample.json` | PDF 通用（真实 stage1_adapter 产出） | 表题→表节点；PDF 图注无图块 `caption_of_node_id=null`；公式+解释 heading_path；标题层级 |
| `parse_artifact_v2_image_figures_sample.json` | 图像/图注（真实 DOCX 解析器） | 2 图块↔2 图注绑定；孤立图注 `null`；正文句子不误判题注 |
| `parse_artifact_v2_table_relations_sample.json` | 表格关系 | 两表表题↔表节点；无表题表不猜绑定；Table 草稿 caption 字段一致 |
| `parse_artifact_v2_markdown_general_sample.json` | Markdown 通用 | 图+图注绑定；标题层级/列表标记/代码保护区/公式+解释 |
| `parse_artifact_v2_formula_explanation_sample.json` | 公式—解释 | 公式节点/解释段落 heading_path；无关系字段（unknown） |
