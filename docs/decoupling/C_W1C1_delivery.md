# W1-C1 交付单：Parser → ParseArtifact 最小实现（C 组）

- 日期：2026-12-25
- 契约：`docs/contracts/decoupling-v1.md` **decoupling-v1.1**（§13 已拍板）
- 基线：`refactor/decouple-integration` @ `daaeb4c5b91ee0c723372da6225d057cd0a37b2b`
- 分支：`refactor/decouple-w1c1-parser`
- worktree：`.decouple_worktrees/w1c1-parser`
- **实现提交**：`07382fa9357638de0316b595df456a319d83cba9`
- 本交付单提交：紧随 `07382fa` 的 `docs(decouple): W1-C1 交付单` 提交
- 子 Agent 占用：**0**（本对话未启动任何子 Agent，C 组上限 1）
- 付费/外部调用：**DeepSeek 0 次、免费模型（含视觉）0 次**；全部单测为 mock 小样本 + 本地纯函数

## 1. 文件清单（全部在 C 组独占范围内）

| 文件 | 类型 | 说明 |
|---|---|---|
| `backend/app/decouple/parsers/__init__.py` | 改 | 包入口：`parse_document` / `get_parser` / `available_parsers` / 导出各解析器与纯函数 |
| `backend/app/decouple/parsers/pymupdf_parser.py` | 新 | `PyMuPDFParser`（主通道，复用阶段1 `structured_parser`） |
| `backend/app/decouple/parsers/ocr_parser.py` | 新 | `OcrParser`（复用阶段1 本地 OCR 兜底；有文字层则如实 `unavailable`） |
| `backend/app/decouple/parsers/docling_parser.py` | 新 | `DoclingParser`（复用阶段1 Docling 适配；未开开关/无解释器 → `unavailable`） |
| `backend/app/decouple/parsers/mineru_parser.py` | 新 | `MinerUParser`（同上，MinerU） |
| `backend/app/decouple/parsers/vision_parser.py` | 新 | `VisionParser`（占位：固定 `unavailable`，不调模型、不编造） |
| `backend/app/decouple/parsers/stage1_adapter.py` | 新 | 阶段1 ParseResult → `ParseArtifact` 适配（表格/公式/阅读顺序/失败产物/`Stage1EngineParser` 基类） |
| `backend/app/decouple/parsers/markdown_builder.py` | 新 | 结构化 Markdown + 标题层级/面包屑（`heading_path`）+ 锚点（纯函数） |
| `backend/app/decouple/parsers/table_extractor.py` | 新 | 表题识别（与 B1 `evidence_coverage.parse_table_caption` 同口径）、同页就近绑定、表头/数据行拆分、`extract_tables()` → `Table` 对象 |
| `backend/app/services/structured_parser.py` | 改 | PyMuPDF runner 增加 `--tables`（`page.find_tables()`）与 `extract_tables` 归一化；**默认 `extract_tables=False`，阶段1 行为不变** |
| `backend/tests/test_decouple_parser.py` | 新 | 37 个单测（协议/形状/表格/面包屑/失败/适配器/不写库/JSON/开关） |
| `docs/decoupling/C_W1C1_delivery.md` | 新 | 本交付单 |

**未改**（核对过 `git status`）：`engine/**`、翻译线 OCR（`scripts/ocr_blocks.py` / `scripts/translate_blocks.py`）、`models.py/db.py/main.py/config.py`、`worker.py`、`routers/**`、`frontend/**`、`parsers/base.py`、`contracts.py`、`retrieval_service.py`、`conftest.py`、`frontend/src/mock/contract.js`、阶段0/1 证据、两处受保护改动。

## 2. 接口

### 2.1 对外入口（`app.decouple.parsers`）

```python
parse_document(document: Document, source_path: str, options: ParseOptions | None = None) -> ParseArtifact
get_parser(name: str) -> Parser          # pymupdf / ocr / docling / mineru / vision；未知抛 ParserError
available_parsers() -> list[str]
extract_tables(artifact: ParseArtifact, *, parse_artifact_id: int | None = None) -> list[Table]
```

- 所有解析器实现 `decouple.parsers.base.Parser` 协议（`name` / `version` / `parse(document, source_path, options)`；`base.py` 未改，`isinstance(parser, Parser)` 通过）。
- 默认引擎 `options.engine="pymupdf"`；`options.pages` 透传 1 起页码；`options.tables`（默认 True）控制 PyMuPDF 表格提取；`options.markdown`（默认 True）控制是否生成 Markdown（关掉仍保留 `heading_path`/`structure`）。

### 2.2 ParseArtifact 形状（`parse_artifact.v1`）

- 顶层：`document_id / parser / parser_version / schema_version="parse_artifact.v1" / mode ∈ {text-layer, ocr, structured} / status ∈ {ok, partial, unavailable, error} / page_count / source_sha256 / markdown / pages / structure / warnings / created_at`（UTC ISO，秒精度）；`parse_artifact_id=None`、`version=1`、`is_current=True`（**不写库**，由 A/B 持久化时赋值）。
- `pages[]`（`ParsePage`）：`page`（1 起）/`width`/`height`/`markdown`/`blocks`/`tables`（`table_key` 列表）/`formulas`/`headings`。
- `blocks[]`：契约字段 `block_id / text / bbox / block_type(title|heading|caption|body|table|formula|figure) / source_channel / table_key / heading_path`；另追加 `markdown_anchor`、`level`（标题块），表格块追加 `table_number/table_label/caption/caption_block_id/markdown/header_rows/rows/n_rows/n_cols/quality`，公式块追加 `latex/quality`。
- `structure`：`{headings: [{block_id, level, text, heading_path, page, anchor}], references: null, tables: [表格草稿]}`。
  - `headings` 按阅读顺序；`level`：题名=1，章节标题按编号推断（`1.`→2、`1.1`→3、`1.1.1`→4、`一、`→2、`（一）`→3、`A.`→2；判不出按 2，封顶 6）。
  - `heading_path`：按层级栈维护，**包含当前标题自身**；题名（`title`）不进入章节栈（题名 `heading_path=[]`）；正文/图注/表格/公式继承当前章节路径；跨页延续。
  - `markdown_anchor`：标题/表格 = 自身 `block_id`（文档 Markdown 里有 `<a id="p0_b0"></a>` / `<a id="p0_t0"></a>`）；正文块 = `page-{page}`（文档 Markdown 每页一个 `<a id="page-1"></a>`）。
  - `structure["tables"]`（**追加字段**，契约 structure 原只列 headings/references）：每表含 `table_id/table_key/page/table_number/table_label/caption/caption_block_id/bbox/header_rows/rows/raw_text/markdown/n_rows/n_cols/source_channel/evidence_status="unverified"/quality/parent_table_key`。
- 表键：`tbl:{document_id}:{table_number}`；无表题时 `tbl:{document_id}:p{page}:{seq}`（seq 页内 1 起）。
- 表题绑定：仅 `block_type="caption"` 且文本匹配 `Table E.5 / Tab. 2 / 表 1` 才参与；同页按 y 就近（优先上方、其次下方，距离 ≤750pt，口径同 B1 `compute_page_table_bindings`），一个表题只绑一张表；**缺表题 → `table_number=null`，缺表头 → `header_rows=[]`，不编造**。
- 表格提取（PyMuPDF）：`page.find_tables()`；表头取 `table.header`（`external=false` 且首行与 header 名一致时把首行拆进 `header_rows`，数据行不重复表头）；落在表格 bbox 内的文字块（重叠 ≥50% 或中心在表内）不再作为正文重复输出；表格块按 bbox y0 插回阅读顺序。`quality` 复用阶段1 `_check_table`（`trust ∈ {structured_unverified, suspect}`），`evidence_status` 恒 `unverified`。
- 公式：阶段1 结构化引擎的公式进入 `pages[].formulas`（`block_id/latex/bbox/quality`）并以 `block_type="formula"` 块出现在 `blocks`（同一 `block_id`）；PyMuPDF 文字层不产公式（`formulas=[]`，不编造）。
- 失败：`status="unavailable"` 或 `"error"`，`page_count=0`、`pages=[]`、`markdown=null`、`structure=null`，中文 `warnings`（源文件不存在 / 引擎不可用 / 开关未开启 / 解释器缺失 / 解析异常等）。
- OCR：文档无文字层时沿用阶段1 本地 OCR 兜底，`mode="ocr"`、`source_channel="ocr"`、`bbox=null`（不冒充点坐标），`warnings` 写明「文字由 OCR 识别，可能有个别错字」。

### 2.3 解析器行为矩阵

| 解析器 | `parser` | 复用 | 不可用时 |
|---|---|---|---|
| `PyMuPDFParser` | `pymupdf` | 阶段1 `parse_document(engine="pymupdf", extract_tables=options.tables)` | `status=unavailable/error` + 中文 warnings |
| `OcrParser` | `ocr` | 同上（`extract_tables=False`） | 有文字层 → `unavailable`（「无需 OCR」）；无文字层 → `parser=ocr, mode=ocr` |
| `DoclingParser` | `docling` | 阶段1 `parse_document(engine="docling")`（需开关 + `DOCWISE_STAGE1_DOCLING_PYTHON`） | 开关未开/解释器缺失 → `unavailable` |
| `MinerUParser` | `mineru` | 阶段1 `parse_document(engine="mineru")`（需开关 + `DOCWISE_STAGE1_MINERU_PYTHON`） | 同上 |
| `VisionParser` | `vision` | 无（占位） | 固定 `unavailable`（不调模型） |

### 2.4 `structured_parser` 增量（向后兼容）

```python
parse_document(pdf_path, *, engine="pymupdf", pages=None, extract_tables=False) -> dict
```

- 默认 `extract_tables=False`：**与阶段1 完全一致**（不跑 `find_tables`、`pages[].tables` 仍为 `[]`、不丢文字块）。
- `extract_tables=True`（仅 PyMuPDF）：runner 增加 `--tables 1`，`pages[].tables` 返回与 Docling/MinerU 同形状的 TableRef（含 `header_rows`）；`_normalize_pymupdf` 过滤表内文字块并复用 `_check_table` 质量检查/告警。
- 已有阶段1 测试（`test_structured_parser.py` 25 条）与 `test_vision_read.py` 全部通过。

## 3. 测试真实结果（worktree `w1c1-parser/backend`）

| 项目 | 结果 |
|---|---|
| `ruff check .`（整个 backend，含 scripts） | **All checks passed!** |
| `pytest tests/test_decouple_parser.py -q` | **37 passed**（1 warning：starlette DeprecationWarning） |
| 定向回归 `test_decouple_parser.py + test_structured_parser.py + test_decouple_w1a1.py` | **67 passed** |
| 全量 `pytest -q` | **1032 passed, 2 warnings**（115.17s；基线 995 + 新增 37） |
| `scripts/check_contract.py` | **通过：锚点 90 = 代码 90 = 声明 90** |
| `scripts/scan_secrets.py --repo <w1c1 worktree>` | **636 文件 / 0 命中**（实现提交 `07382fa` 口径）；含本交付单 **637 文件 / 0 命中** |
| 两处受保护改动 sha256 | `test_agent_core.py` = `6eeef0f3…`、`style.css` = `d540f9cc…`，**未变** |
| 付费调用 / 免费模型调用 / 子 Agent | **0 / 0 / 0** |

> 说明：第一次全量 pytest 因沙箱对 `pytest-of-*/garbage-*`（>50 文件）的清理拦截导致进程退出码 1、无汇总行；改用 `--basetemp` 指向工作区外临时目录后重跑得到上述 `1032 passed`（EXIT=0）。测试本身无失败。

## 4. 真实小样本端到端验证（本地 PyMuPDF 1.25.2，无模型调用）

- 样本：临时生成的 1 页 PDF（`temp/c1_probe/sample.pdf`，未提交）：`1. Introduction`（16pt）、正文一段、`Table 1: Experimental results`、3×3 表格（Method/Accuracy/Time + 两行数据）、`1.1 Background`（14pt）、正文一段。
- 运行方式：`PyMuPDFParser().parse(document, sample.pdf, ParseOptions())`，子进程用 `engine/.venv` 的 Python（`DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON` 指向主仓引擎 venv，`DOCWISE_PARSER_BACKEND_SCRIPTS` 指向本 worktree `backend/scripts`）。
- 结果：`status=ok`、`mode=text-layer`、`page_count=1`、`warnings=[]`；6 块（`p0_b0 title`（16pt 被阶段1 `blocktypes` 判为题名）、`p0_b1 body`、`p0_b2 caption`、`p0_t0 table`、`p0_b6 heading`、`p0_b7 body`）；表内 3 个文字块被剔除；表格绑定 `Table 1`（`table_number=1`、`caption_block_id=p0_b2`、`table_key=tbl:101:1`、`header_rows=[["Method","Accuracy","Time"]]`、`rows=[["A","0.91","12s"],["B","0.87","9s"]]`、`quality={trust:"structured_unverified",issues:[]}`）；`1.1 Background` 为 level 3、`heading_path=["1.1 Background"]`（因 `1. Introduction` 被阶段1 判成题名，不进入章节栈——如实记录，非本模块改分级）；Markdown 含页锚点/标题/表格/表题；`extract_tables(artifact, parse_artifact_id=1)` 产出 1 个契约 `Table`；`to_dict()` JSON 序列化 4,187 字节；`OcrParser` 对同一样本如实返回 `unavailable`（「该文档存在可提取文字层，无需 OCR」）。
- 未做：真实扫描件 OCR 端到端复跑（OCR 路径沿用阶段1，未改；本波次仅 mock payload 覆盖 `mode=ocr` 产物形状）；Docling/MinerU 真实子进程复跑（沿用阶段1，单测覆盖 ok/unavailable 两条路径）。

## 5. 单测覆盖点（`backend/tests/test_decouple_parser.py`，37 条）

- 协议/工厂：5 个解析器 `isinstance(..., Parser)`、未知名字抛 `ParserError`、`parse_document` 按 engine 分发。
- PyMuPDF 主通道：ParseArtifact 全字段、`schema_version`、时间戳、块顺序（表内块剔除 + 表格块按 y 插回）、标题面包屑、`structure.headings`、Markdown 锚点/标题/表格/表题；`markdown=False` 保留结构；`to_dict()` JSON 往返。
- 表格：表题解析 5 种写法 + 非表题拒绝 + 与 `evidence_coverage.parse_table_caption` 对照一致；同页就近绑定（上/下/去重/无 bbox）；`table_key_for` 回退；`split_header_rows`（Docling `column_header`）；`extract_tables` → `Table` 字段。
- 失败/降级：源文件不存在、阶段1 `unavailable`、`unsupported`→`unavailable`、解析异常、OCR 兜底 `mode=ocr` + 诚实 warning、`OcrParser` 有文字层不可用/扫描件 ok/阶段1 失败保持 `mode=ocr`、`VisionParser` 固定不可用、Docling 开关关闭不可用、Docling 结构化 ok（表题绑定/表头来自 cells/公式块/Markdown）、MinerU 无解释器不可用。
- 边界：不写 `parse_artifacts/tables/evidence_items/retrieval_chunks` 表（前后计数一致且为 0）。
- `structured_parser` 增量：默认关闭保持 `tables=[]` 与全部文字块；开启后返回表格、剔除表内块、保留表题块；`_run_engine` 仅在开启时追加 `--tables 1`。

## 6. 回退方式

- 纯新增 + 一个默认关闭的增量参数：**无数据库迁移、无新依赖、无配置/开关改动、不接任何路由/worker/前端**。
- 回退：`git revert 07382fa`（实现提交）；如已集成，再 `git revert <交付单提交>`。
- 因为 `extract_tables` 默认 `False`，即使不 revert 代码，阶段1 解析行为与旧链路也保持不变。
- 删除分支/worktree：`git worktree remove .decouple_worktrees/w1c1-parser` + 删除本地/远端 `refactor/decouple-w1c1-parser`（A 集成后执行）。

## 7. 是否可释放给 A 集成

**可释放**：代码、测试、契约闸、泄漏扫描、受保护文件核对全部通过；分支已推 origin 与 gitee（未合并集成分支、未触碰 main）。

### 给 A / B 的接入说明

- **B（EvidenceBuilder/Indexer）**：
  - 可直接消费 `artifact.pages[].blocks`（`block_type/table_key/heading_path/bbox/source_channel`）与 `artifact.structure["tables"]`，或调用 `extract_tables(artifact, parse_artifact_id=<持久化后的主键>)` 得到契约 `Table` 列表；
  - 所有表格草稿 `evidence_status="unverified"`、`quality.trust ∈ {structured_unverified, suspect}`；`rows` 为空时不会伪造（PyMuPDF 抽到空表会跳过）；
  - 表格块 `block_id` 形如 `p{page-1}_t{n}`、公式块 `p{page-1}_f{n}`，与 `pages[].tables` / `pages[].formulas` 对应。
- **A（持久化/接线）**：`artifact.to_dict()` 全部 JSON 可序列化（`pages`/`structure` 可直接写 `parse_artifacts` 表 JSON 列）；`parse_artifact_id` 由持久化后回填，再调用 `extract_tables`；默认开关/旧链路未动。
- **需 A 确认的追加字段（不改契约语义，仅追加）**：`structure["tables"]`、`structure.headings[].page/anchor`、块上的 `markdown_anchor/level/表格字段/公式字段`、`pages[].formulas[].quality`。如认为 `structure` 不应含 `tables`，可让 B 直接从表格块读取（字段一致）。

### 本波次未做（留后续波次）

- 未写任何新表（ParseArtifact/Table 持久化留给 A/B 接线）；
- 未接 `/ask`、worker、前端、Agent、MCP；
- W2-C1 增强未做：跨页续表 `parent_table_key`、多行表头复杂合并、表格质量增强、公式 OCR/LaTeX 还原、标题层级版面模型融合；
- `VisionParser` 仅占位（整篇视觉解析未设计/未调用模型）；OCR 仅复用阶段1 本地兜底，未新增 OCR 引擎；
- 翻译线 OCR（结构保留型）**原样未动**。
