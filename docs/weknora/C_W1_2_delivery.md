# C-W1-2 交付单：Table v2（GFM / HTML 双表示 + span）

- 组/任务：C（解析多模态）/ C-W1-2
- 分支：`refactor/weknora-parser`（基线 `81fffcd8a015c708ac2360756e2bba28170ce571`）
- 实现提交：`8930e66`；补充导出提交：`119db2b`（`parsers/__init__.py` 导出 Table v2 公共函数）
- 契约：`docs/contracts/weknora-agent-v2.md` §2（`table.v2`）、§2.3 联动字段口径

## 1. 改动文件

| 文件 | 变更 |
|---|---|
| `backend/app/decouple/parsers/table_v2.py` | 新增：GFM/HTML 渲染、单元格跨度装配、网格/跨度校验、v1 草稿升级 |
| `backend/app/decouple/parsers/table_extractor.py` | `extract_tables(..., table_v2=False)` 新增显式参数；`True` 时按 Table v2 计算并仅写入 `Table` 已声明字段（共享字段未落地不报错） |
| `backend/app/decouple/parsers/stage1_adapter.py` | 表格草稿在 `ParseOptions.extra["table_v2"]=True` 时升级为 v2 字段并记 `parser_supports=["table_v2"]`；默认不升级 |
| `backend/app/decouple/parsers/__init__.py` | 导出 `build_table_v2` / `build_table_v2_from_cells` / `upgrade_table_draft_to_v2` / `assemble_grid` / `render_gfm_table` / `render_html_table` / `escape_gfm_cell` |
| `backend/tests/test_decouple_parser_v2_table.py` | 新增 20 用例 |

未改 `models.py` / `contracts.py` / `config.py` / `main.py` / `db.py`，未挂路由、未碰检索/前端/翻译 OCR/`engine/**`。

## 2. 公开函数签名

```python
def escape_gfm_cell(value: Any) -> str
def render_gfm_table(header_rows: list[list[str]], rows: list[list[str]]) -> str
def render_html_table(header_rows: list[list[str]], rows: list[list[str]], *,
                      cell_spans: list[dict] | None = None,
                      row_header_cols: int = 0) -> str

def cell_has_block_content(cell: dict[str, Any], raw_text: str) -> bool
def assemble_grid(cells: list[dict[str, Any]], *, header_row_count: int,
                  n_rows: int, n_cols: int) -> dict[str, Any]
# 返回 {header_rows, rows, cell_spans, warnings, codes, has_block_cells}

def build_table_v2(header_rows, rows, *, spans=None, block_cells=False,
                   caption=None, quality=None, warnings=None,
                   row_header_cols=0) -> dict[str, Any]
# 返回 {has_spans, render_format, gfm_markdown, html_markdown, markdown,
#       cell_spans, header_row_count, caption_text, quality, warnings, n_rows, n_cols}

def build_table_v2_from_cells(cells, *, header_row_count=0, n_rows=None,
                              n_cols=None, caption=None, quality=None,
                              row_header_cols=0) -> dict[str, Any]

def upgrade_table_draft_to_v2(draft: dict[str, Any], *,
                              row_header_cols: int = 0) -> dict[str, Any]

# table_extractor.py
def extract_tables(artifact: ParseArtifact, *, parse_artifact_id: int | None = None,
                   table_v2: bool = False) -> list[Table]
```

`cells` 的原始单元格格式：`{row, col, rowspan?, colspan?, text?, block?, paragraphs?, list?, nested_table?, display_math?}`
（`row` 为整表 0 基行号，表头占前 `header_row_count` 行）。

## 3. 契约口径与实现要点

- 字段齐全：`has_spans / render_format / gfm_markdown / html_markdown / cell_spans / header_row_count / caption_text`；
  `markdown` 为权威渲染（`gfm` 时等于 `gfm_markdown`，`html` 时等于 `html_markdown`）。
- `render_format="html"` 当且仅当：任一 span>1（含表头跨行）、或单元格含块级内容
  （≥2 非空段 / 列表 / 嵌套表 / 块级公式 / 文本内 `\n\n` 或 `$$…$$` 或 `<table`）。
  此时 `gfm_markdown=None`，不降级伪造 GFM。
- 否则 `gfm`：`|` 转 `\|`（已转义不重复转义）、换行 `<br>`、表头后输出 `| --- |` 分隔行；
  表头 0 行时不造分隔行、多行表头时分隔行只在全部表头之后。
- 网格：`header_rows` / `rows` 保持矩形网格，被合并覆盖的从属格为 `""`，锚点文本只在锚点格。
- 跨度装配规则（`assemble_grid`）：
  - 跨 header→body 合并 → 拆为表头片段 + 表体片段（各自保留锚点文本），warning
    `span_split: …` 并记入 `quality.issues`；
  - 重叠冲突（后到锚点落在先到区域，或后到覆盖区与先到非空格冲突）→ 保留先到者，后到者退化/跳过，
    warning `cell_overlap: …`；
  - 越界跨度按网格边界截断，warning `cell_span_mismatch: …`。
- 跨度校验（`build_table_v2` 的 `spans` 入参）：越界/未知 section → `cell_span_mismatch`；
  锚点文本与网格不一致 → 以网格为准 + `cell_span_mismatch`；从属格非空 → 清空 + `cell_overlap`。
  任意此类 warning 都会把 `quality.trust` 置为 `"suspect"`（在原有 `table_quality` 上追加 `issues`）。
- HTML 要求：`<thead>/<tbody>`；表头 `<th scope="col">`；`row_header_cols>0` 时表体前 N 列输出
  `<th scope="row">`（DOCX/PDF 默认 0，不臆造行头）；所有文本 `html.escape(quote=True)`、换行 `<br>`；
  只输出 `rowspan/colspan/scope` 属性，无 `style`/`script`/事件属性/外链资源。
- 表格父块/行子块/`table_key` 联动字段留给 B/D 消费；本任务只保证 v2 草稿含 `table_key`、
  `has_spans`、`cell_spans` 并与 markdown v2 保护区的 `table_key` 对齐（单测覆盖）。
- 显式开关：`extract_tables(..., table_v2=True)` 或 `ParseOptions.extra["table_v2"]=True`；
  默认路径（不传/`False`）保持 v1 行为与既有 288 解耦测试全过。

### 与 A 共享字段的依赖

`Table` 新增字段（`has_spans/render_format/gfm_markdown/html_markdown/cell_spans/header_row_count/caption_text`）
在 `81fffcd` 基线尚未声明。`extract_tables(table_v2=True)` 用 `dataclasses.fields(Table)` 过滤后再传参：
- A 落地后自动写入这些字段；
- 未落地时结果仍可用（`markdown` 已是 v2 渲染），追加字段暂不出现，不报错。
升级草稿 dict（`upgrade_table_draft_to_v2`）始终带全 v2 字段，供 `structure["tables"]` /
后续 `chunk_store` 消费。

## 4. 真实测试输出

```
$ python -m pytest tests/test_decouple_parser_v2_table.py -q
20 passed, 1 warning in 1.37s

$ python -m pytest tests/test_decouple_parser*.py -q      # 含 C-W1-1 / C-W1-3
158 passed, 1 warning in 12.08s

$ python -m ruff check .
All checks passed!
```

单测覆盖：简单表 GFM、`|`/换行转义、0 行/多行表头、colspan/rowspan 强制 HTML 且 `gfm_markdown is None`、
表体 rowspan 还原、表头跨行、块级单元格（多段/列表/嵌套表/块级公式）、`span_split`、`cell_overlap` 保留先到者、
`cell_span_mismatch` → suspect、越界跨度、HTML 转义与无脚本/样式/事件属性、`scope="row"` 选项、
`table_key` 与 markdown v2 保护区对齐、`upgrade_table_draft_to_v2`、`extract_tables(table_v2)` 与默认 v1 对比、
stage1 显式开关、HTML 解析器还原网格/跨度。

## 5. 样本验证（只给统计）

- 17 页英文化学 arXiv PDF（文字层）：该样本表格块 0 张（现有 `pymupdf` 文字层路径未产出表），
  Table v2 在本样本未触发；表格行为由单测 + DOCX 真实样例覆盖：
  - 本地 DOCX 报告样例（7 逻辑页）：6 张表，全部 `render_format="gfm"`、`has_spans=false`
    （对应表均为无合并单元格的简单表），`html_markdown` 同步生成可还原；
  - 另一份 DOCX 样例（1 页）：7 张表，全部 `gfm`，`warnings=0`。
- 含合并单元格的 HTML 路径以单测样例验证（HTML 解析器还原网格/跨度与 `cell_spans` 一一对应）。

## 6. 限制 / 未覆盖

- HTML 行头（`<th scope="row">`）需调用方显式给 `row_header_cols`；解析层不猜测行头列；
- GFM 单元格内的 HTML 标签不做二次转义（GFM 规范允许内嵌 HTML；DOCX/PDF 文本若含 `<` 会原样进入 GFM，
  进 HTML 路径时统一转义）；对不可信输入建议消费方按 HTML 转义策略处理（本层已对 html 路径全转义）；
- 嵌套表格在 DOCX 解析阶段被扁平化为 `[嵌套表格]` 文本并强制 HTML 渲染，未生成嵌套 `<table>`；
- `quality.trust` 沿用 v1 词表（`structured_unverified`/`suspect`），未新增枚举值；
- 未接 B 的长表行子块切分（W2 范围）。

## 7. 回退方式

- 默认不启用（`table_v2=False`、未设 `extra["table_v2"]`），v1 表格渲染/抽取零改动；
- 回退 revert `8930e66`（+ `119db2b` 导出），无 DB/配置变更。

## 8. 集成说明

- 提交：`8930e66`（实现）+ `119db2b`（导出）；由 A 按序 cherry-pick；
- 推送：`origin` + `gitee` 的 `refactor/weknora-parser`（不强推）；
- 调用量：DeepSeek 0 次；未调用任何模型/网络。
