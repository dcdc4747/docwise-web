# W2-C1 交付单：表格结构 / 表头 / Markdown / 标题增强（C 组）

- 日期：2026-12-25
- 契约：`docs/contracts/decoupling-v1.md` **decoupling-v1.1**（W1-C1 追加字段已由 A 确认并记入 §4）
- 基线：`refactor/decouple-integration` @ `cc3cc81b4b88464b1f289e1a78d62148710be28f`
- 分支：`refactor/decouple-w2c1-table-markdown`
- worktree：`.decouple_worktrees/w2c1-table-markdown`
- **实现提交**：`4fa5bd97fdbd355833396e1e04612f4b86f06c8f`
- 本交付单提交：紧随 `4fa5bd9` 的 `docs(decouple): W2-C1 交付单` 提交
- 子 Agent 占用：**0**（本对话未启动子 Agent，C 组上限 1）
- 付费/外部调用：**DeepSeek 0 次、免费模型（含视觉）0 次**；全部单测为 mock payload + 本地纯函数，真实样本只跑本地 PyMuPDF

## 1. 文件清单（全部在 C 组独占范围内）

| 文件 | 类型 | 说明 |
|---|---|---|
| `backend/app/services/structured_parser.py` | 改 | PyMuPDF runner 改为只取**原始网格**（`None`=合并覆盖标记）+ `header_names/header_external`；后端新增纯函数 `normalize_table_grid` / `detect_table_header_rows` / `extend_table_header_rows` / `table_quality` / `table_markdown_from_rows`；`_normalize_pymupdf_tables` 兼容 W1 已归一化形状；**`extract_tables` 默认仍 `False`，阶段1 行为不变** |
| `backend/app/decouple/parsers/table_extractor.py` | 改 | 表题识别增强（`续表` 前缀 / `continued` / `cont.` / `续` 标记）、**全局就近表题绑定**、Docling 合并跨度展开 `expand_merged_cell_spans`、统一行/表头/质量 `finalize_table_rows`、跨页续表 `link_continued_tables`、表头补齐 `resolve_header_rows` + `index_tables_by_key`、`extract_tables` 字段自洽（table.v1） |
| `backend/app/decouple/parsers/stage1_adapter.py` | 改 | 两阶段构建（先建全部表格草稿 → 跨页续表定稿 key/parent → 再生成表格块与 `pages[].tables`）；Markdown 由归一化后的表头/行统一生成；表格块追加 `parent_table_key`；`pages[].headings[].text` 折单行与 `structure.headings` 一致 |
| `backend/app/decouple/parsers/markdown_builder.py` | 改 | 标题层级新增罗马数字 / `第X章` / `第X节` / `第X部分` / `1)`；标题、图注、面包屑单行化（多行标题不再带换行进 `heading_path`/Markdown）；锚点覆盖 标题/表格/**图注/公式**/图（`block_id`）与正文（`page-{page}`），页锚点每页只输出一次 |
| `backend/app/decouple/parsers/__init__.py` | 改 | 导出新增函数（`parse_table_caption_info` / `is_continued_caption` / `expand_merged_cell_spans` / `finalize_table_rows` / `link_continued_tables` / `resolve_header_rows` / `index_tables_by_key` 等） |
| `backend/tests/test_decouple_parser_w2.py` | 新 | **35 个单测**：网格归一化/多行表头/合并/无表头不伪造/质量、续表（同表号/链式/无父表/重复表号/页边推断/负例）、表题绑定不抢、Docling 合并跨度、MinerU 无 cells、端到端 mock、标题层级/面包屑/锚点、`extract_tables`/表头补齐/环安全、JSON 往返 |
| `docs/decoupling/C_W2C1_delivery.md` | 新 | 本交付单 |

**未改**（`git status` 核对）：`engine/**`、翻译线 OCR（`scripts/ocr_blocks.py` / `scripts/translate_blocks.py`）、`models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py/parsers/base.py`、`routers/**`、`worker.py`、`frontend/**`、B/D 独占文件、两处受保护改动。**未写任何新表、未加依赖、未加开关/路由。**

## 2. 接口（新增/增强，均为只追加）

### 2.1 `app.decouple.parsers`（对外仍以 `parse_document` / `extract_tables` 为主）

```python
# 原有（签名不变）
parse_document(document, source_path, options=None) -> ParseArtifact
extract_tables(artifact, *, parse_artifact_id=None) -> list[Table]

# 新增纯函数
parse_table_caption_info(text) -> {table_id, caption, label, continued} | None
is_continued_caption(text) -> bool
expand_merged_cell_spans(rows, cells) -> (grid, filled_count)      # Docling r0/c0/r1/c1
finalize_table_rows(raw_table) -> (header_rows, rows, quality)
link_continued_tables(tables, page_heights=None, *, document_id=None) -> list[str]
resolve_header_rows(table, tables_by_key, *, max_depth=5) -> list[list[str]]
index_tables_by_key(tables) -> dict[str, Table]
```

### 2.2 `app.services.structured_parser`（阶段1 服务增量）

```python
normalize_table_grid(raw_rows, header_names=None, header_external=False) -> dict
detect_table_header_rows(rows) -> (header_rows, rows)
extend_table_header_rows(header_rows, rows) -> (header_rows, rows)
table_quality(header_rows, rows, *, extra_issues=None, merged_cells_filled=0) -> {trust, issues}
table_markdown_from_rows(header_rows, rows) -> str
parse_document(..., extract_tables=False)   # 默认仍 False；True 时 pages[].tables 带 header_rows/quality/header_source/merged_cells_filled
```

### 2.3 表格归一化规则（PyMuPDF 文字层）

- **合并单元格**：PyMuPDF `extract()` 对被覆盖格返回 `None`（非 `""`）。`None` 先向左、再向上补成合并值；`""` 视为真实空值不动。`table.header.names` 里的 `None` 同样补齐。
- **表头判定（保守，不伪造）**：
  - 上游 `header_names` 非空且首行非「数字占比 ≥ 50%」→ 接受为首行表头；首行数字占比 ≥ 50% → 拒绝（`header_source="rejected_numeric_first_row"`，`header_rows=[]`，全部行进 `rows`）；
  - 无 `header_names` 时：仅当首行无数字、短标签（≤32 字符、至少一半列非空）且下一行含数字才认首行表头（`header_source="heuristic"`）；全文本表格不认表头；
  - `header_external=True`：表头在表格 bbox 外，`header_rows=[names]`，`rows` 全保留。
- **多行表头**：表头成立后，紧随其后的连续「无数字短标签行」**且后面紧跟数字数据行**才并入 `header_rows`（最多吃到数字行前）；全文本数据不被误吃。
- **重复表头行**：数据区出现与表头完全相同的行（连续多行表头整体重复或单行重复）会被移除并记 `repeated_header_row`（不会把整表清空）。
- **行列补齐**：原始行宽不一致 → 补空串到最大列宽并记 `ragged_rows`；表头宽与表体不一致记 `ragged_header_rows`；表头末行有空单元格记 `empty_header_cells`；无数据行记 `no_data_rows`；全空表记 `empty_table` 并跳过。
- **质量**：`quality = {trust: "structured_unverified" | "suspect", issues: [...]}`；合并展开造成的同名列重复**不**算 `duplicate_header`；任何 issue 存在即 `suspect`；永不自动 `verified`。
- **Markdown**：有表头 → GFM（表头行 + `---` 分隔 + 数据行）；无表头 → 仅数据行（不伪造表头/分隔行）；`|` 转义。

### 2.4 结构化引擎（Docling / MinerU）

- **Docling**：`cells` 的 `r0/c0/r1/c1` 跨度先展开到被覆盖格位（不覆盖已有文本，计数仅用于抑制合并造成的 `duplicate_header`）；按 `column_header` 标记拆表头/数据行，再保守扩展多行表头；质量按最终表头/数据行重算。
- **MinerU / 无 cells 或无 `column_header` 标记**：走同一保守表头启发式（数字首行不当表头；全文本不认表头）。

### 2.5 跨页续表（`parent_table_key`）

| 情形 | 处理 | warning |
|---|---|---|
| 同表号出现在后续页（含 `Table 1 (continued)` / `Table 1 (cont.)` / `续表 1` / `表 1（续）`） | `parent_table_key` 指向该表号**首张表（根表）**；续表 key 改为 `tbl:{document_id}:{table_number}:p{page}`（冲突加 `:2` 后缀）；`table_number` 保留原表号 | 记「判为表 … 的跨页续表（同表号 …）」 |
| 表题带 `continued`/`cont.`/`续` 但前面无同表号表 | 不编造 `parent_table_key`，key 不变 | 记「不编造 parent_table_key」 |
| 无表题/无表号，紧接上一页表尾（`bbox.y1 ≥ 70%` 页高）且本表在页顶（`bbox.y0 ≤ 25%` 页高）、列数相同（≥2）、表头不冲突、上一表有行 | 保守判为续表，`parent_table_key` 指向上一表的根表；key 保持自动键 `tbl:{doc}:p{page}:{seq}` | 记「无表题、紧接上一页表尾且列数一致」 |
| 同页重复表号 | 不按续表处理 | 记「重复表号」 |
| 链式（p1→p2→p3） | p2/p3 的 `parent_table_key` 都指向根表 p1 | 逐页记 |

- 续表本身 `header_rows` 只反映该页实际抽到的表头（通常 `[]`，不编造/不跨页复制）；需要表头上下文时用 `resolve_header_rows(table, index_tables_by_key(tables))` 沿 `parent_table_key` 取根表表头（环引用安全返回 `[]`）。
- 表格块（`block_type="table"`）追加 `parent_table_key` 字段；`pages[].tables` 与块 `table_key` 在续表定稿后同步（两阶段构建保证一致）。

### 2.6 标题 / 面包屑 / Markdown 锚点

- `heading_level`：在 W1 基础上新增罗马数字（`I.`/`II.`→2）、`第X章`/`第X部分`→2、`第X节`→3、`1)`→2；判不出仍保守给 2，封顶 6。
- 标题、图注、面包屑文本折单行（块原文不改）；`structure.headings[].text`、`pages[].headings[].text`、`heading_path` 一致。
- 锚点：`title`/`heading`/`table`/`caption`/`formula`/`figure` 块 `markdown_anchor = block_id`（Markdown 中有 `<a id="p0_b2"></a>` 等）；正文块 `page-{page}`；文档 Markdown 每页 `<a id="page-N"></a>` 只出现一次。`structure.headings[].anchor` 保持 W1 语义。

## 3. 测试真实结果（worktree `w2c1-table-markdown/backend`）

| 项目 | 结果 |
|---|---|
| `ruff check .`（整个 backend，含 scripts） | **All checks passed!** |
| `pytest tests/test_decouple_parser_w2.py -q` | **35 passed** |
| 定向回归（W2 35 + W1 37 + 阶段1 structured_parser 25 + vision 26 + W1-A1 5） | **128 passed**（1 warning：starlette DeprecationWarning） |
| 全量 `pytest -q`（提交 `4fa5bd9` 后最终代码，独立 `--basetemp`） | **1104 passed, 2 warnings**（129.78s；基线 1069 + 新增 35） |
| `scripts/check_contract.py` | **通过：锚点 90 = 代码 90 = 声明 90** |
| `scripts/scan_secrets.py --repo <w2c1 worktree>` | **658 文件 / 0 命中**（代码提交 `4fa5bd9`；含交付单 659 / 0，见提交后复跑） |
| 两处受保护改动 sha256 | `test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…` **未变** |
| 付费 / 免费模型调用 / 子 Agent | **0 / 0 / 0** |

## 4. 真实小样本端到端验证（本地 PyMuPDF 1.25.2，引擎 venv 子进程，0 模型调用）

- 样本：临时生成 4 页 PDF（`temp/c2_probe/multi_pages.pdf`，未提交）：
  - p1：`1. Introduction` + 正文 + `Table 1: Experimental results` + **两行表头（左上单元格合并跨两列）** 3 行数据；
  - p2：页底 `Table 1 (continued): Experimental results` + 无表头数据 2 行；
  - p3：页顶**无表题**表格 1 行（应判为 p2 表 1 的续表）+ 下方 `Table 2: Numeric first row` + **数字首行** 3 行表；
  - p4：`Table 3: Repeated header` + 数据区重复表头行。
- 结果（`PyMuPDFParser().parse` + `extract_tables` + `resolve_header_rows`）：
  - `status=ok`、`mode=text-layer`、4 页；`warnings` 3 条：`第 4 页表格 p3_t0 可疑：repeated_header_row`、`第 2 页表格 tbl:101:1:p2 判为表 tbl:101:1 的跨页续表（同表号 1）`、`第 3 页表格 tbl:101:p3:1 判为第 2 页表格 tbl:101:1 的续表（无表题、紧接上一页表尾且列数一致）`。
  - Table 1：`header_rows=[["Method Group","Method Group","Group B","Notes"],["Method","Acc","Score","Time"]]`（合并表头左补 + 多行表头）、`rows` 2 行、`quality={trust:"structured_unverified",issues:[]}`（合并造成的同名列不再误报 `duplicate_header`）。
  - `tbl:101:1:p2`：`parent_table_key="tbl:101:1"`、`table_number="1"`、`caption="Table 1 (continued): Experimental results"`、`caption_block_id="p1_b0"`、`header_rows=[]`、`rows` 2 行；`resolve_header_rows` → 继承 Table 1 两行表头。
  - `tbl:101:p3:1`（无表题）：`parent_table_key="tbl:101:1"`、`table_number=None`、`caption=None`、`header_rows=[]`（不编造）。
  - Table 2（数字首行）：`table_key="tbl:101:2"`、`header_rows=[]`、`rows` 3 行（不把数字首行当表头）；表题正确绑给下方表（修复同页无表题上表抢表题）。
  - Table 3（重复表头）：`header_rows=[["X","Y"]]`、`rows` 2 行（重复表头行已去掉）、`quality={trust:"suspect",issues:["repeated_header_row"]}`。
  - Markdown：页锚点 `page-1..4` 各一次；标题/表题/表格锚点 `p0_b0`/`p0_b2`/`p0_t0`/`p1_t0`…；表格 Markdown 含两行表头与分隔行；`to_dict()` JSON 9,221 字节可序列化。
- **C→B 冒烟**（当前集成基线 B 的 `EvidenceBuilder().build(artifact, tables)`）：不报错，产出 **11 条 evidence / 5 张 table**；观察：B 的 W1 逻辑在续表 `header_rows=[]` 时会从表格 Markdown 文本反推表头（得到 `['|','C','|',...]` 这类垃圾表头），且对无表题续表只报「缺少表题」——**供 W2-B1 消费时改用 `resolve_header_rows` / 父表表头**（B 文件不在 C 所有权内，未改）。

## 5. 已知限制 / 未解决事项

- **合并单元格**：PyMuPDF 只能识别 `find_tables()` 返回 `None` 的合并格（基于框线/结构）；纯底色/白线覆盖等不产生 `None` 的合并无法识别。Docling 按 `r0/c0/r1/c1` 跨度展开（显式结构）。表格行只做格位展开，不重排合并后的列宽/跨行语义。
- **表头识别保守**：全文本（无数字行）表格若上游未给表头候选，`header_rows=[]`（宁缺不造）；数字列名（如 `Year 2020 2021`）会被判为数字首行而不认表头；多行表头要求表头行后紧跟数字数据行才扩展。
- **续表**：只做 `parent_table_key` 关联，**不合并两页的 rows/表头**；页边推断启发式（无表题 + 上页表尾 + 本页页顶 + 列数一致 + 表头不冲突）可能漏判或罕见误判，命中/未命中都在 `warnings` 留痕；`continued` 词出现在表题标题里（如 `Table 5: continued performance`）可能误判为续表标记（仅影响无父表时的提示）。
- **真实 Docling / MinerU 子进程未复跑**（阶段1 服务未改，mock 覆盖 ok/合并跨度/无 cells 路径）；`VisionParser` 仍为占位 `unavailable`。
- **需 A 确认的新形状**：续表 `table_key = tbl:{document_id}:{table_number}:p{page}`（同表号续页需与根表 `tbl:{document_id}:{table_number}` 区分）；表格块新增 `parent_table_key` 字段（只追加）。如 A 希望改用其它键形，请告知，改动仅限 `table_extractor.link_continued_tables` 一处。
- **需 B（W2-B1）注意**：
  1. 续表 `header_rows=[]` 是诚实的「本页无表头」，请用 `resolve_header_rows`（或沿 `parent_table_key` 取父表）补齐 `header_context`，不要从表格 Markdown 文本反推表头；
  2. `evidence_builder._TABLE_KEY_NUM_RE` 回退里 `^p\d+$` 认不出契约自动键 `tbl:{doc}:p{page}:{seq}` 与续表键 `tbl:{doc}:{number}:p{page}`，可能把 `p3:1`/`1:p2` 当表号（本样本中因 `table_number` 已有值未触发，无表号的续表会触发）；建议 B 同步修正；
  3. 跨页续表按 `parent_table_key` 分组时，根表与续表的 `table_number` 相同（均保留原表号，便于按表号筛选/检索）。

## 6. 回退方式

- 纯解析器增强：**无数据库迁移、无新依赖、无配置/开关/路由/前端改动**；`structured_parser.extract_tables` 默认仍 `False`，阶段1 行为不变。
- 回退：`git revert 4fa5bd9`（实现提交），如已集成再 `git revert <交付单提交>`；或直接不合并本分支。
- 若只需回退续表 key 形状，改 `table_extractor.link_continued_tables` 的 `candidate` 一行即可（不影响其余增强）。

## 7. 是否可释放给 A 集成

**可释放**：实现 + 35 条新测 + 全量回归 1104 passed + ruff + 契约闸 90=90=90 + 泄漏扫描 0 命中 + 受保护文件未变；分支已推 origin 与 gitee（未合并集成分支、未触碰 main）。集成后建议 A 顺带把「续表 key 形状 / 块 `parent_table_key` 追加字段」记入契约 §4/§5（只追加），并把 B 的两点注意转给 W2-B1。
