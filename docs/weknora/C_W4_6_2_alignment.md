# C-W4.6-2 对接核对：ContextPacker / DbRelationResolver × C 解析与 Evidence

- 组/任务：C / C-W4.6-2（只读核对 A 文件，不改 A/B/D 独占文件）
- 分支：`refactor/weknora-parser`；本波基线说明：开工 `git fetch` 后 `origin/refactor/weknora-agent-integration` 为 `16eb41f`，**不包含 C-W4.6（`c66d6c2`）**，`merge --ff-only` 失败（分叉），按规则**未合并/未 rebase/未强推**；A 的 `context_packer.py`/`query_analysis.py`/`ask.py` 等从集成 worktree（`16eb41f` + A 本地 C-W4.6 合并 `c4cb02d`）**只读**核对；C 侧改动提交在本分支 `c66d6c2` 之上，待 A 合并。
- 核对依据：`backend/app/decouple/context_packer.py`（`DbRelationResolver`/`ContextPacker`）、`query_analysis.py`、`routers/ask.py::_pack_from_decoupled`、`docs/weknora/W4_6_interfaces.md`、`W4_6_contract_draft.md` §19；真实语料只读统计：`.weknora_w4_eval/eval_db_1399_v2.db`、`eval_db_tables_v2.db`。
- 约束：模型 0 调用（DeepSeek/glm 均 0）；子 Agent 0；未改共享/路由/前端/engine/翻译 OCR；主库/默认开关未动。

## 1. 对接表（期望字段 → C 产出 → 是否贯通 → 缺口归谁）

| # | A 期望字段/行为 | C 解析层 / Evidence 实际产出 | 是否贯通 | 缺口归属 |
|---|---|---|---|---|
| 1 | `structure.nodes[*]`：`node_id/node_type/text/markdown/page/heading_path/level/block_id/column` | `markdown_v2` 全量产出（`block_id`/`caption_of_node_id`/`column` W4.5-1 已批）；四 parser 键集一致 | ✅ | — |
| 2 | `caption_of_node_id → figure`（figure_caption 依据） | DOCX（图块相邻）/docling 图片 captions/Markdown 显式：✅；PDF 文字层无图块：`null`（不猜）；真实重建语料无 figure 节点、16 个 caption 节点 `caption_of_node_id` 全 `null` | ⚠️ 真实语料未贯通 | A/B（legacy 重建无图块元数据）+ C（PDF 文字层无图块，不猜） |
| 3 | `caption.table_key`（table_caption 依据） | 新解析路径（stage1_adapter/DOCX/docling/mineru）：✅ 表题带 `table_key`；真实旧产物 16/16 caption 节点 `table_key=null`（重建 artifact 未带 Table 草稿）→ **本波 C 修复**：`markdown_v2` 按「同页 + 显式表号唯一匹配」补 `table_key`/`caption_of_node_id`（tables 副本 16 表题可绑 **13**：10 单节点 + 3 同表键拆表；3 无对应表节点不绑） | ⚠️ 需重建或用 C 新代码 | C（已修绑定逻辑）+ A（重建/或 resolver 回退 Evidence/ParsedTable） |
| 4 | `table_caption(table_key)`：读 `caption` 节点 `table_key` | 节点表键：新路径/重建后 ✅；Evidence 层：真实语料 16 个表题 Evidence 已有 `table_key`、表体 `parent→表题`；`ParsedTable.caption_block_id/caption_evidence_key` 已有 | ⚠️ 旧产物节点缺键 | A（`DbRelationResolver` 回退到 `ParsedTable`/`EvidenceItem`，或重跑重建） |
| 5 | `hit.table_key`（触发 table_caption/table_header） | B 表块 32/32 带 `table_key`；**caption chunk 32/32 `table_key=null`**（B R1 在做透传） | ✅ 表块触发；caption 命中暂不触发 | B（R1 caption chunk 透传 `table_key`） |
| 6 | `table_header(table_key)` | C 提供 `ParsedTable.header_rows`（真实 30 表：14 非空）与 B chunk `header_context`（17 个表块，`chunk.text` 以 `header_context` 开头 17/17）；**无独立表头块/node/evidence**（`task_blocks` 的 `layout.table_header` 是表体块元数据，非独立 source_id） | ✅ 事实存在但无独立来源 | **结论：`table_header` 保持空正确**（不伪造 source_id）；见 §2 |
| 7 | `figure_caption(hit, qa)`：hit.page + `caption_of_node_id→figure` 页集合 + `figure_refs`/intent | 真实语料 `_figure_caption_pages` 为空（无 figure 节点）→ 永不触发；且 resolver 对同页多图只取 `[:1]`，未按 `figure_refs` 编号过滤（多图页有误绑风险） | ⚠️ 真实语料不触发 + 多图误绑风险 | A（resolver 确定性回退/编号过滤）+ B（R1 召回） |
| 8 | `formula(hit, qa)`：`hit.protected_kinds` 含 `formula` 或 intent=formula + 同页 `formula` 节点 | 新解析：DOCX OMML/docling/mineru 产出 `formula` 节点、保护区 `formula`、chunk `protected_kinds=["formula"]`；**真实重建语料 0 个 formula 节点**（legacy task_blocks 无公式抽取） | ⚠️ 真实语料无公式节点 | A/B（旧语料无公式元数据）；C 新解析路径 ✅ |
| 9 | `neighbor(hit, qa)`：`is_continuation` + `hit.legacy_block_id` 匹配 node.block_id + 同页同 `heading_path` ±1 | C 节点顺序/`page`/`heading_path`/`block_id` ✅；真实语料 chunk→EvidenceItem `legacy_block_id` 映射可用（2645/2648 有 evidence_key，抽样映射 `p0_b0` 正确；caption/table chunk evidence_key 非空） | ✅（重建语料） | 小建议：resolver 用 node_id 索引替代 `.index(node)`；`legacy_block_id` 空时可经 evidence_key 回退（A） |
| 10 | 关系候选 `{source_id, text, relation, page, chunk_key?}` 且 `source_id ∈ known_source_ids` | resolver 用 `node.block_id or node_id`；真实重建语料 node.block_id == task_blocks.block_id（如 `p2_b26`）✅；**新解析 DOCX block_id（`docx_p1_b*`）/Markdown（`md_b*`）可能与 task_blocks 不一致** → 可能被 `unknown_source` 排除 | ⚠️ 新解析路径需核对 | A/B（经 Evidence `legacy_block_id` 映射或确认 task_blocks 对齐）；C 无法改 task_blocks |
| 11 | `_pack_from_decoupled` 传入 hit 字段：`table_key/page/protected_kinds/legacy_block_id/chunk_key/parent_chunk_key` | pack_hits 均带齐；`header_context` 未单传但已并入 `hit.text`（B 表块/行块 text 以 header_context 开头） | ✅ | — |
| 12 | `markdown_doc.nodes` 兜底（`structure.nodes` 缺失时） | C `markdown_doc` 契约只有 `markdown/anchors/protected_regions/node_count`，无 `nodes`；但 C 产物始终有 `structure.nodes` | ✅（死路径，不影响） | — |
| 13 | Evidence 层关系字段 | 表题 Evidence `table_key/table_number`、表体 `parent=表题`；图注 Evidence `parent→figure`（W4.6 修复）；`heading_path` 全量 | ✅ | — |

## 2. `table_header` 结论（真实语料）

- **有可确定性识别的表头「行」**：`ParsedTable.header_rows`（真实 tables 副本 30 表中 14 个非空，如 `[["Size","Ionization","3.3/6.2",...]]`）与 B 的 `retrieval_chunks.header_context`（17 个表块；`chunk.text` 已以 `header_context + "\n"` 开头 17/17）。
- **没有独立的表头块/节点/Evidence**：`task_blocks` 中 17 条 `layout.table_header` 只是表体块的 layout 元数据（`source=text-layer-backfill` 的表体块），不是可引用的独立 `block_id`；表头文本已并入直连表块/行块文本（v2）或 `_annotate_text` 的 `表头:` 前缀（legacy）。
- **结论**：`DbRelationResolver.table_header` **保持返回空是正确的**，不应伪造 source_id（用表块自身 `block_id` 会被 `ContextPacker` 以 `duplicate_source` 去重；造新 id 会违反 `known_source_ids` 约束）。若未来要独立表头证据块，需契约/切块方案变更，由 A 裁决；本波无需改 C。
- 固化测试：`tests/test_weknora_c_w4_6_relations.py::test_table_header_rows_exist_only_in_table_object_and_chunk_context`（表头只在 Table 对象与 chunk `header_context`，无独立节点/证据）。

## 3. S02-212 类建议（给 B R1 / A ContextPacker）

事实：D11 p3 图注文本 `LIZ REPPE / State Law Librarian / ...` 在 legacy task_blocks 重建产物中是 `paragraph`（无图块、无 `Figure 1` 编号、`caption_of_node_id=null`）；Evidence 与 chunk（`chk2:11:g2:paragraph:3:31:cea1aed4`）均保留该文本；严格冒烟 top8 未选中该 chunk。

**给 B（R1 检索/召回）**
1. 保持结构化短块不合并（W4.5 已做）；图注/题注块独立 chunk，不要把短图注并入相邻段落。
2. `caption` chunk 透传 `table_key`（已在计划）并保留 `legacy_block_id`/`evidence_key`；若命中表块，配合 A 的 `table_caption` 回填表题。
3. 用 `QueryAnalysis.figure_refs/table_refs/formula_refs` 作为**只读 hints** 做候选召回：命中页内文本显式含对应编号（`图 N`/`Figure N`/`表 N`/`Table N`）的 caption/段落块可进候选池（交给 rerank 排序，不直接绑定关系）。
4. S02-212 类无编号人物照片图注：候选召回可按「同页 + 短多行（≥2 行、每行短、无句末标点、含职务/机构类行）」作为候选参与 rerank（不生成关系绑定），或依赖重建时注入图块元数据；不要按题目特判。

**给 A（ContextPacker / DbRelationResolver）**
1. `figure_caption`：增加确定性回退——hit 页存在 `caption` 节点且文本显式匹配 `qa.figure_refs`（如 `图\s*1`/`Figure\s*1`）时允许返回（即使 `caption_of_node_id=null`，覆盖 PDF/legacy 无图节点路径）；并按 `figure_refs` 过滤，**不要直接取同页第一个**（多图页会误绑）；无编号且无图关联的普通 paragraph 不补（保持 unknown）。
2. `table_caption`：节点 `caption.table_key` 缺失时，回退读 `ParsedTable`（`caption_block_id`/`caption_evidence_key`/`caption_text`）或 `EvidenceItem(table_key, block_id, text)`（真实旧产物 16/16 节点缺 `table_key`，但 Evidence/ParsedTable 均有）；或重跑重建使用 C 新绑定（13/16 可绑）。
3. `formula`：建议同 `heading_path` 优先/过滤（当前同页 `[:2]` 可能跨章节）；与 hit 同 `source_id` 的公式由去重覆盖即可；无公式节点时不补。
4. `neighbor`：`self._nodes.index(node)` 改为按 `node_id` 建索引；`hit.legacy_block_id` 为空时可用 `chunk.evidence_key → EvidenceItem.legacy_block_id` 回退（新解析路径更稳）。
5. `table_header` 保持空（见 §2）。
6. `known_source_ids`：关系候选 `source_id=node.block_id` 需与 task_blocks 对齐；重建语料已对齐（`p2_b26`），新解析 DOCX/Markdown 的 `block_id`（`docx_p1_b*`/`md_b*`）若不在 task_blocks 会被 `unknown_source` 排除——建议经 Evidence `legacy_block_id` 映射或确认任务块编号一致。

## 4. C 侧本波修复（仅 C 授权文件）

- `backend/app/decouple/parsers/markdown_v2.py`：表题节点缺 `table_key` 时，按「**同页 + 显式表号唯一匹配**」补 `table_key` 并解析 `caption_of_node_id → 表节点`；同页同号多个表节点但 `table_key` 相同（拆表）可补；不同表键/跨页/正文句子（`Table 1 shows...`、`表 1 显示了...`）不绑定（不猜）。
  - 真实 tables 副本验证：16 个表题可绑定 13 个（10 单节点 + 3 同表键多节点），3 个无对应表节点不绑；1399 副本无 table 节点，保持 0。
  - 作用：新解析/重建使用 C `markdown_v2` 时，`caption.table_key` 直接可读，`DbRelationResolver.table_caption` 在 tables 语料可命中 13/16。
- `backend/tests/test_weknora_c_w4_6_relations.py`：新增 3 用例（表题同页编号绑定、歧义/跨页不猜、表头仅在 Table/header_context）。
- 未改 A/B/D 文件、共享文件、路由、前端、engine、翻译 OCR；无 schema/配置变更。

## 5. 真实测试输出

```
$ python -m pytest tests/test_weknora_c_w4_6_relations.py tests/test_weknora_c_w4_fixtures.py \
    tests/test_weknora_c_w4_5_1_fields.py tests/test_weknora_c_w4_structures.py \
    tests/test_decouple_parser_v2_markdown.py tests/test_decouple_evidence*.py \
    tests/test_structured_parser.py -q
97 passed, 1 warning in 4.95s

$ python -m pytest -q --basetemp=<fresh workspace tmp>     # 全量后端（本分支 c66d6c2 之上）
1600 passed, 2 warnings in 232.83s (0:03:52)               # c66d6c2 的 1597 + 新增 3

$ python -m ruff check .
All checks passed!
```

## 6. 外部调用量 / 红线 / 回退

- DeepSeek 0、glm-4v-flash 0、HTTP 0（仅本地测试与只读 sqlite 副本查询）；子 Agent 0。
- 主库 `docwise.db` sha256 `26faf405…` 未变；`test_agent_core.py` `a8387dd5…`、`style.css` `89d2fba7…` 未变；默认开关全 false；泄漏扫描 0 命中；翻译 OCR / `engine/**` 零修改。
- 回退：revert 本卡提交（`markdown_v2.py` 回退、3 个新测试删除）；无 DB/schema/配置/路由/依赖变更。
- 交付：对接表（§1）、`table_header` 结论（§2）、给 B/A 建议（§3）、C 修复与 SHA/测试/回退（§4/§5/§6）。
