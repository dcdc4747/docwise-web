# C-W1-1 交付单：Markdown v2 结构节点与保护区（`parse_artifact.v2`）

- 组/任务：C（解析多模态）/ C-W1-1
- 分支：`refactor/weknora-parser`（基线 `81fffcd8a015c708ac2360756e2bba28170ce571`）
- worktree：`D:/新建文件夹/docwise-web项目/.weknora_worktrees/parser`
- 实现提交：`5e9b0bf`（本交付单为紧随其后的文档提交）
- 契约：`docs/contracts/weknora-agent-v2.md` §1（`markdown.v2` / `parse_artifact.v2`）、`ownership_v2.md`

## 1. 改动文件

| 文件 | 变更 |
|---|---|
| `backend/app/decouple/parsers/markdown_v2.py` | 新增：结构化 Markdown v2 + `StructureNode` + `ProtectedRegion` 纯函数 |
| `backend/app/decouple/parsers/stage1_adapter.py` | 仅新增显式开关：`ParseOptions.extra["markdown_v2"]=True` 且 `markdown=True` 时调用 `attach_markdown_v2`（默认不调用，v1 行为不变） |
| `backend/app/decouple/parsers/__init__.py` | 导出 `build_markdown_v2` / `attach_markdown_v2` / `build_outline` / `scan_protected_regions` |
| `backend/tests/test_decouple_parser_v2_markdown.py` | 新增 14 用例 |

未改 `models.py` / `contracts.py` / `config.py` / `main.py` / `db.py`，未挂路由、未碰检索/前端/翻译 OCR/`engine/**`。

## 2. 公开函数签名

```python
def build_markdown_v2(pages: list[Any], *, document_id: int,
                      warnings: list[str] | None = None) -> dict[str, Any]
# 返回 {markdown_doc, nodes, outline, warnings}

def scan_protected_regions(markdown: str) -> list[dict[str, Any]]
# 返回 [{kind:"code|formula|link|table", start, end, inline}, ...]（相对该片段）

def build_outline(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]

def attach_markdown_v2(artifact: Any, *, synchronize_markdown: bool = True) -> dict[str, Any]

def dataclass_field_names(obj: Any) -> set[str]
def set_parser_supports(artifact: Any, supports: list[str]) -> None
```

## 3. 契约口径与实现说明

- `markdown_doc = {schema_version:"markdown.v2", markdown, anchors:[{anchor,node_id,page,char_start,char_end}], protected_regions:[...], node_count}`。
- `StructureNode` 字段与契约 §1.2 一致：`node_id,node_type,level,text,markdown,page,bbox,anchor,heading_path,parent_node_id,table_key,evidence_key,protected_kinds,char_start,char_end`。
- `node_id = n:{document_id}:p{page}:{seq}`，`seq` 按页从 1 递增；同一份页/块重建得到相同 id 与相同 Markdown。
- `anchor == node_id`，以 `<a id="{anchor}"></a>` 紧邻节点开头写入文档 Markdown。
- **偏移约定**：`char_start` 指向锚点行之后的节点正文首字符、`char_end` 指向正文末尾（`[start,end)`），恒有
  `markdown[char_start:char_end] == node["markdown"]`；保护区 `start/end` 指向同一份文档 Markdown，恒有
  `markdown[start:end] == region["text"]`。锚点行位于 `char_start` 之前（单测断言前缀以 `<a id="..."></a>` 结束）。
- `heading_path`：章节栈沿用 `markdown_builder.heading_level()` 口径；`title` 不进栈（`heading_path=[]`、
  `parent_node_id=None`）；无标题时不造层级（全部 `heading_path=[]`、`level=0`、`parent_node_id=None`）。
- `parent_node_id`：标题挂最近上级标题，其余节点挂当前栈顶标题；`outline` 由节点派生（可选视图，不独立存事实）。
- 保护区识别：
  - 块级优先：fenced code（``` / ~~~，未闭合到片段末尾）、GFM 管道表（表头行+分隔行 `---`+后续管道行）、
    HTML `<table>…</table>`；
  - 行内/公式：`$$…$$`、`\[…\]`、`\begin{env}…\end{env}`（`inline=False`）、行内 code、`[t](url)`/图片、
    裸 URL、行内 `$…$`（单行、首尾非空白、拒绝纯数字与 `$5 and $10` 类货币误判）；
  - 块级区块内部不再被拆成行内保护区（先到者优先）；无法可靠识别的不硬标；
  - 表格节点保护区带节点 `table_key`；无 `table_key` 时不编造（`table_key=None`）并写 warning
    `table_region_without_table_key`。
- 公式/代码不做任何改写：`$$…$$`、`$…$`、fenced/inline code 原文进入节点 Markdown 与保护区文本；正文段落保持原文不折行。
- 推不出的定位字段为 `None`：无 `bbox`/非法 `bbox` → `bbox=None`；非表格节点 `table_key=None`；无 `evidence_key` → `None`。

### 与 A 共享字段的依赖（**重要**）

基线 `81fffcd` 的 `contracts.py` 尚无 `ParseArtifact.markdown_doc` / `parser_supports` 字段（A-W1-0 进行中）。
本提交采用**优雅降级**：

- `attach_markdown_v2` 总是把 `markdown_doc` / `nodes` / `outline` 写进 `artifact.structure`，并用
  `artifact.markdown = markdown_doc.markdown` 同步全文；
- 若 `ParseArtifact` 已声明 `markdown_doc` / `parser_supports` 字段（A 落地后），同时写入顶层字段；
  否则 `parser_supports` 落到 `artifact.structure["parser_supports"]`，不报错。

A 合并后建议集成验证：构造 `ParseOptions(engine="pymupdf", extra={"markdown_v2": True})`，确认
`artifact.markdown_doc["node_count"] == len(artifact.structure["nodes"])`、`"markdown_v2" in artifact.parser_supports`。
（预计无需改 C 代码；若 A 的 `MarkdownDoc` dataclass 需要实例化而非 dict，可另开共享补丁，所有权归 A。）

## 4. 真实测试输出

```
$ python -m pytest tests/test_decouple_parser_v2_markdown.py -q
14 passed, 1 warning in 0.98s

$ python -m pytest tests/test_decouple_parser*.py -q      # 含 C-W1-2 / C-W1-3 新增后
158 passed, 1 warning in 12.08s

$ python -m ruff check .
All checks passed!
```

（全量后端回归在 C-W1-3 完成后统一执行，见 `C_W1_3_delivery.md`。）

## 5. 样本验证（只给统计，不贴原文）

- 样本：17 页英文化学 arXiv 论文，走现有 `pymupdf` 解析（引擎 `.venv` 通过环境变量指向已有环境），
  `ParseOptions(extra={"markdown_v2": True, "table_v2": True})`：
  - `status=ok`，17 页，耗时约 8.1s；
  - 节点 **507**：`paragraph 485 / heading 13 / caption 8 / title 1`；
  - 保护区 **1**：`link 1`（该 PDF 走文字层时公式未产出独立块，链接来自正文裸 URL）；
  - 偏移一致性：`507/507` 节点 `markdown[char_start:char_end] == node.markdown`，`1/1` 保护区
    `markdown[start:end] == region.text`，`warnings=0`；
  - 同一样本默认选项（不传 `markdown_v2`）时 `structure` 不含 `nodes`，v1 行为零变化。
- 合成样例（单测）：覆盖标题栈、公式/代码/链接/GFM 表/HTML 表保护区、货币美元不误判、缺失 `table_key` 警告、
  空块跳过、`attach_markdown_v2` 挂载与 stage1 显式开关。

## 6. 限制 / 未覆盖

- 参考式链接 `[text][id]`、HTML 内联标签（除 `<table>`）、行间公式跨节点不被识别为保护区（保守不标）；
- 行内 `$…$` 启发式：单行、拒绝纯数字/货币形态，个别特殊排版可能漏标（宁漏不误切）；
- `ParseArtifact.markdown_doc` / `parser_supports` 顶层字段依赖 A-W1-0 落地（见 §3 降级说明）；
- 搜索到嵌套表格（表格内含 `<table>`）只在表格节点整体标记，不拆嵌套；
- 未接 B 的 Chunker v2 消费逻辑（W2 范围）。

## 7. 回退方式

- 所有 v2 行为仅在显式 `extra["markdown_v2"]` 或直接调用新模块时触发，默认解析链路零改动；
- 回退直接 revert `5e9b0bf`（及文档提交）即可，无 DB/表结构/配置改动；
- 不改 `markdown_builder.py` 既有函数，v1 渲染/契约测试零回归。

## 8. 集成说明

- 任务起始 SHA：`81fffcd`；任务提交：`5e9b0bf`；由 A 按序 cherry-pick 到 `refactor/weknora-agent-integration`；
- 推送：`origin` + `gitee` 的 `refactor/weknora-parser`（不强推）；
- 调用量：DeepSeek 0 次；未调用任何模型/网络。
