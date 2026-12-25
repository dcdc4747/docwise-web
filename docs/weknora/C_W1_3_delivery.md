# C-W1-3 交付单：DOCX Parser（`parse_artifact.v2`）

- 组/任务：C（解析多模态）/ C-W1-3
- 分支：`refactor/weknora-parser`（基线 `81fffcd8a015c708ac2360756e2bba28170ce571`）
- 实现提交：`63256eb`（DOCX Parser + OMML→LaTeX + 注册）；关联修正：`bbee4cd`
  （`markdown_v2` 显式片段保留行首缩进，修复列表层级/代码缩进）
- 契约：`docs/contracts/weknora-agent-v2.md` §1.4、§1、§2

## 1. 改动文件

| 文件 | 变更 |
|---|---|
| `backend/app/decouple/parsers/docx_parser.py` | 新增：`DocxParser`（实现 `Parser` 协议）+ 段落/表格/图片/分页解析 |
| `backend/app/decouple/parsers/omml_latex.py` | 新增：OMML→LaTeX 最小转换（纯 stdlib） |
| `backend/app/decouple/parsers/__init__.py` | 导入并注册 `PARSER_CLASSES["docx"] = DocxParser`，导出 `DocxParser` |
| `backend/app/decouple/parsers/markdown_v2.py` | 显式 Markdown 片段保留行首缩进（`bbee4cd`） |
| `backend/tests/test_decouple_parser.py` | 更新 `available_parsers()` 断言（注册 docx，契约 §1.4） |
| `backend/tests/test_decouple_parser_v2_docx.py` | 新增 17 用例（测试内动态生成最小 DOCX） |

**未新增任何 Python 依赖**：DOCX 用标准库 `zipfile` + `xml.etree.ElementTree` 解析（环境里虽有
python-docx，但未在 `pyproject.toml` 声明，不引入隐式依赖；无需 A 审批依赖）。
未改 `models.py` / `contracts.py` / `config.py` / `main.py` / `db.py`，未挂路由、未碰翻译 OCR/`engine/**`。

## 2. 公开签名

```python
class DocxParser:
    name = "docx"
    version = "docx-parser-1.0.0"
    def parse(self, document: Document, source_path: str,
              options: ParseOptions | None = None) -> ParseArtifact

def parse_docx_bytes(data: bytes, *, document: Document,
                     warnings: list[str] | None = None) -> ParseArtifact

def analyze_paragraph(p: ET.Element, styles: dict, *,
                      warnings: list[str] | None = None) -> dict[str, Any]

def parse_docx_table(tbl: ET.Element, *, document_id: int, page: int,
                     table_seq: int, caption_info: dict | None,
                     styles: dict, numbering: dict,
                     warnings: list[str]) -> dict[str, Any] | None

# omml_latex.py
def omml_to_latex(element: ET.Element) -> tuple[str, bool]   # (latex, ok)
def omml_plain_text(element: ET.Element) -> str

# 工厂
get_parser("docx"); parse_document(doc, path, ParseOptions(engine="docx"))
```

## 3. 契约口径与实现要点

- 输出 `ParseArtifact` v2：`parser="docx"`、`parser_version="docx-parser-1.0.0"`、
  `schema_version="parse_artifact.v2"`、`mode="docx"`；`structure.nodes` / `structure.outline` /
  `structure.markdown_doc` / `markdown` 均由 `markdown_v2.attach_markdown_v2` 生成，
  节点/保护区/锚点口径与 C-W1-1 完全一致；`pages[*].markdown` 同步为逐页 Markdown 视图。
- `parser_supports` 声明 `["markdown_v2","table_v2","docx"]`（字段未落地时落 `structure["parser_supports"]`）。
- 解析能力：
  - 标题：Word 样式 `Title` → `title`（level 1）；`Heading N`/`标题 N` → `heading` level N（1..6）；
    段落 `w:outlineLvl`（0 基）→ heading level = val+1（样式非 Title 时）；`title` 不进章节栈；
  - 段落：保留文本、`\t`、软换行 `w:br`→`\n`、不换行连字符；跳过删除修订 `w:del`/`w:moveFrom`/域代码；
  - 列表：`w:numPr`（`ilvl` + `numbering.xml` 的 `numFmt`）→ `list_item`，项目符号 `- `、
    有序 `1. `，按 `ilvl` 缩进 2 空格；
  - 代码：样式名/id 含 `code/source/preformatted/macro/代码` → `code`；连续代码段落合并为一个 fenced 代码块
    （围栏长度 > 内容中反引号最大连续长度，至少 3）；
  - 公式：`m:oMathPara`（块级）→ `formula` 节点 + `$$…$$`；`m:oMath`（行内）→ `$…$`；
    OMML→LaTeX 覆盖分式/上下标/根式/括号/大型运算符/函数/重音/上划线/方程组/矩阵/极限等；
    遇未支持结构返回 `ok=False` → **保留纯文本 + warning `omml_to_latex_failed: …`**，不编造公式；
  - 表格：走 Table v2（`parse_docx_table` → `table_v2.assemble_grid` + `build_table_v2`）：
    `w:tblHeader` 连续行数作表头行数；无标记时用保守 `detect_table_header_rows`（可能 0 行）；
    `w:gridSpan`→colspan、`w:vMerge restart/continue`→rowspan（续格文本忽略、从属格 `""`）；
    单元格 ≥2 段/列表/块级公式/嵌套表 → 块级 → 强制 HTML；否则简单表 GFM；
    跨表头-表体合并、重叠、越界等 warning 沿用 C-W1-2 口径；
    表题：前一个 `caption` 样式段落若命中 `parse_table_caption_info` → 绑定表号/标签/`caption_text`；
    `table_key` 用 `table_key_for(document_id, page, seq, table_number)`；
  - 图片：只记录引用（`structure.images=[{page, rel_id, target, recorded}]`），不内嵌二进制、不落盘；
    纯图片段落产出 `figure` 占位节点（`[图] [image: target]`）；
  - 页号口径：**逻辑页**——按显式分页符（`w:br w:type="page"` / 段落 `w:pageBreakBefore`）切分，
    页号从 1 起；不采信 `w:lastRenderedPageBreak`（排版缓存）；无分页符文档全部在第 1 页；
    `page_count = max(页号)`，`pages` 仅含非空逻辑页；段内分页符在该段之后换页。
- 诚实失败（返回 `status="error"|"unavailable"` + 中文 warning，`markdown=None`、`pages=[]`）：
  - 文件不存在/不可读 → `error` + `docx_not_found` / `docx_read_error`；
  - 空文件 → `error` + `docx_empty_file`；
  - OLE 魔数（加密 DOCX 或旧版 `.doc` 二进制）→ `unavailable` + `docx_encrypted_or_legacy`；
  - 非 zip / 缺 `word/document.xml` / 非法 XML / 缺 body → `error` + `docx_corrupt: …`；
  - zip 合法但无任何正文/表格/图片 → `unavailable` + `docx_empty: …`；
  - 空表格跳过并写 `docx_empty_table` warning；纵向合并孤立续格写 `vmerge_orphan` warning。

### 需要 A 裁决/知会的点（不阻塞本波）

1. `SourceChannel` 枚举无 `docx` 值（契约未要求新增）；DOCX 表格草稿未写 `source_channel`，
   `extract_tables` 兜底为 `text-layer`。若 W2 需要把 DOCX 通道如实写入 Evidence/Chunk，
   建议 A 在共享契约追加 `SourceChannel.DOCX="docx"`（proposal：字段 `SourceChannel.DOCX`，
   默认值不影响旧数据；影响面：evidence/chunk 序列化、契约闸）。当前无编造。
2. `ParseArtifact.markdown_doc` / `parser_supports` 顶层字段依赖 A-W1-0（同 C-W1-1 降级方案，
   写 `structure` 并在字段存在时同步顶层）；`Table` v2 字段同理（`extract_tables` 按字段过滤写入）。
3. `available_parsers()` 现有测试断言已按契约 §1.4 追加 `"docx"`（`tests/test_decouple_parser.py`，C 独占测试文件）。

## 4. 真实测试输出

```
$ python -m pytest tests/test_decouple_parser_v2_docx.py -q
17 passed

$ python -m pytest tests/test_decouple_parser_v2_markdown.py \
    tests/test_decouple_parser_v2_table.py tests/test_decouple_parser_v2_docx.py -q
54 passed, 1 warning in 2.98s

$ python -m pytest tests/test_decouple_parser*.py -q
158 passed, 1 warning in 12.08s

$ python -m ruff check .
All checks passed!

$ python -m pytest -q        # 全量后端（1327 = 基线 1278 + 新增 49）
1327 passed, 2 warnings in 213.72s (0:03:33)
```

（全量跑于 `63256eb`；之后 `119db2b` 仅导出函数、`bbee4cd` 仅保缩进，均重跑了 `tests/test_decouple_parser*.py` 158 passed 与 ruff。）

## 5. 样本验证（只给统计，不贴原文）

- 本地 DOCX 报告样例 A（只读、仅统计）：`status=ok`，7 个逻辑页，286 节点
  （`paragraph 182 / heading 38 / list_item 32 / figure 28 / table 6`），
  表格 6 张全部 `gfm`（均无合并单元格），`warnings=0`，`parser="docx"`、`parser_version="docx-parser-1.0.0"`。
- 本地 DOCX 报告样例 B：`status=ok`，1 个逻辑页，279 节点
  （`paragraph 205 / heading 38 / figure 29 / table 7`），表格 7 张全部 `gfm`，`warnings=0`。
- 17 页英文化学 arXiv PDF（文字层，作为同契约 v2 对照）：507 节点（`paragraph 485 / heading 13 /
  caption 8 / title 1`），节点/保护区偏移一致性 `507/507`、`1/1`，`warnings=0`。
- 合并单元格 HTML 路径 / 跨区合并 `span_split` / 重叠 `cell_overlap` / OMML 失败回退：单测覆盖（零模型调用）。

## 6. 限制 / 未覆盖

- 未解析页眉/页脚/批注/脚注正文/文本框/SmartArt/图表（仅正文 `w:body` 的段落/表格/图片/SDT 内容）；
- 页码是**逻辑页**（显式分页符），非 Word 实际排版页；无分页符文档统一第 1 页；
- OMML 为常用子集：未支持的罕见结构按“保留纯文本 + warning”降级（不编造 LaTeX）；
- 嵌套表格降级为单元格内 `[嵌套表格] …` 文本并强制 HTML（不输出嵌套 `<table>`）；
- 单元格内代码/多段保留换行，HTML 路径用 `<br>`；GFM 路径仅简单表（无块级/跨度）；
- 图片只记录关系目标（`word/media/...`），不验证媒体文件存在性；`w:pict` 旧式 VML 仅取 `r:id`；
- 公式中 Word 域/书签等非数学标签被忽略；`omml_to_latex` 对 Unicode 希腊字母保留原字符不做宏替换；
- `SourceChannel` 缺 docx 枚举（见 §3 待裁决点）；未接 Evidence/Chunk 落库（W2 范围）。

## 7. 回退方式

- 新增解析器与模块均为新增文件；注册仅追加 `PARSER_CLASSES["docx"]` 与 `available_parsers()` 列表项；
  默认引擎仍 `pymupdf`，PDF/OCR 路径零改动；
- 回退：revert `63256eb`（+ `bbee4cd`、`119db2b`），或仅摘除 `PARSER_CLASSES["docx"]` 注册即可隐藏 DOCX；
  无 DB/配置/依赖变更需回滚。

## 8. 集成说明

- 提交顺序：`5e9b0bf`（C-W1-1）→ `8930e66`（C-W1-2）→ `63256eb`（C-W1-3）→ `119db2b`（导出）→ `bbee4cd`（缩进修正）；
  由 A 按序 cherry-pick 到 `refactor/weknora-agent-integration`；
- 推送：`origin` + `gitee` 的 `refactor/weknora-parser`（不强推）；
- 调用量：DeepSeek 0 次；免费模型 0 次；未联网。
