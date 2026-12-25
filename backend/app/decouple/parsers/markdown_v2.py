"""结构化 Markdown v2 与可追溯结构节点（`parse_artifact.v2`，契约 §1）。

纯函数实现：不读库、不调用模型、不依赖翻译、不改 v1 渲染（`markdown_builder.py`
保持原样，默认行为不变；只有显式调用本模块/显式开关才产出 v2）。

产物结构（契约 `docs/contracts/weknora-agent-v2.md` §1）：
- `markdown_doc`：`{schema_version:"markdown.v2", markdown, anchors, protected_regions,
  node_count}`；
- `structure.nodes`：阅读顺序扁平的 `StructureNode` 列表；
- `structure.outline`：由 `nodes` 派生的树视图（不独立存事实）。

约定：
- `node_id = n:{document_id}:p{page}:{seq}`，同 artifact 重建同序号同 id；
- `anchor` 写入文档 Markdown（`<a id="{anchor}"></a>` 紧邻节点开头），
  且 `anchor == node_id`；
- `char_start/char_end` 指向 `markdown_doc.markdown` 中**节点正文片段**的 `[start, end)`
  （锚点行在 `char_start` 之前），恒有
  `markdown[char_start:char_end] == node["markdown"]`；
- 保护区 `ProtectedRegion` 的 `start/end` 指向同一份文档 Markdown，恒有
  `markdown[start:end] == region["text"]`，`inline` 区分行内/块级；
- 标题层级沿用 `markdown_builder.heading_level()` 口径（能判才给，不编造更深层级）；
  `title` 不进章节栈（`heading_path=[]`）；
- 推不出的定位字段一律 `None`，不编造。
"""

from __future__ import annotations

import dataclasses
import re
import unicodedata
from typing import Any

from ...services.structured_parser import sanitize_text
from .markdown_builder import heading_level

MARKDOWN_DOC_SCHEMA_VERSION = "markdown.v2"
PARSE_ARTIFACT_V2_SCHEMA_VERSION = "parse_artifact.v2"

# v1 块的 `block_type` → v2 节点的 `node_type`
_BLOCK_TO_NODE: dict[str, str] = {
    "title": "title",
    "heading": "heading",
    "caption": "caption",
    "figure": "figure",
    "table": "table",
    "formula": "formula",
    "body": "paragraph",
    "paragraph": "paragraph",
    "list": "list",
    "list_item": "list_item",
    "code": "code",
    "footnote": "footnote",
    "reference": "reference",
    "other": "other",
}
_NODE_TYPES = frozenset(_BLOCK_TO_NODE.values())

_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_TABLE_SEP_RE = re.compile(
    r"^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)+\|?\s*$"
)
_HTML_TABLE_OPEN_RE = re.compile(r"<\s*table\b", re.IGNORECASE)
_HTML_TABLE_CLOSE_RE = re.compile(r"</\s*table\s*>", re.IGNORECASE)
_BEGIN_ENV_RE = re.compile(r"\\begin\{([A-Za-z*]+)\}")
_MD_LINK_RE = re.compile(
    r"!?\[[^\[\]\n]{0,400}\]\(\s*<?[^()\s<>]+>?(?:\s+[\"'][^\"'\n]*[\"'])?\s*\)"
)
_BARE_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>()\[\]{}\"'，。；、）]+")
_INLINE_MATH_PURE_NUMBER_RE = re.compile(r"^\d+(?:[.,]\d+)?$")
_LIST_LINE_RE = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)")
_TABLE_CAPTION_RE = re.compile(
    r"^\s*(?:table|tab\.?|表)\s*([A-Za-z]?\.?\d+(?:\.\d+)?)"
    r"(?![A-Za-z0-9.])\s*(.*)$",
    re.IGNORECASE | re.DOTALL,
)
_CAPTION_SEP_CHARS = ".．:：,，、)]）】-—–(（"
_CJK_CAPTION_STOP_CHARS = set(
    "的了是在中所和与及或将可会被把为由从到向比如若当则即也都还就又并而但且"
)
_CJK_CAPTION_STOP_PREFIXES = (
    "展示",
    "显示",
    "说明",
    "描述",
    "给出",
    "表示",
    "表明",
    "呈现",
    "反映",
    "揭示",
    "描绘",
    "列出",
    "总结",
    "介绍",
    "讨论",
    "分析",
    "指出",
    "引用",
    "包含",
    "体现",
    "可见",
)
_TABLE_KEY_RE = re.compile(r"^tbl:\d+:(.+)$")
_TABLE_KEY_CONTINUED_RE = re.compile(r"^(.+?):p\d+(?::\d+)?$")
_TABLE_KEY_AUTO_RE = re.compile(r"^p\d+:(?:v?\d+)$", re.IGNORECASE)


def _caption_table_number(text: str | None) -> str | None:
    """从表题文本取显式表号（正文句子如 `表 1 显示了...` 返回 None）。"""
    raw = unicodedata.normalize("NFKC", str(text or "")).strip()
    if not raw or len(raw) > 300:
        return None
    match = _TABLE_CAPTION_RE.match(raw)
    if not match:
        return None
    rest = (match.group(2) or "").strip()
    if rest:
        first = rest[0]
        if first in _CAPTION_SEP_CHARS:
            pass
        elif not first.isascii():
            if first in _CJK_CAPTION_STOP_CHARS:
                return None
            if any(rest.startswith(p) for p in _CJK_CAPTION_STOP_PREFIXES):
                return None
        elif not first.isupper():
            return None
    return match.group(1).rstrip(".").upper()


def _table_key_number(table_key: str | None) -> str | None:
    """从 `table_key` 取表号；自动键 `p{page}:{seq}` / 视觉自动键返回 None。"""
    match = _TABLE_KEY_RE.match(str(table_key or "").strip())
    if not match:
        return None
    tail = match.group(1)
    continued = _TABLE_KEY_CONTINUED_RE.match(tail)
    if continued:
        tail = continued.group(1)
    if _TABLE_KEY_AUTO_RE.match(tail):
        return None
    if ":" in tail:
        return None
    return tail.rstrip(".").upper()


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _one_line(text: Any) -> str:
    """空白折成单行（标题/面包屑/节点 text 用）。"""
    return " ".join(str(text or "").split())


def _normalize_bbox(value: Any) -> list[float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        return [float(v) for v in value]
    except (TypeError, ValueError):
        return None


def _page_view(page: Any) -> dict[str, Any]:
    """兼容 `dict` 与 `ParsePage` dataclass 两种页面表示。"""
    if isinstance(page, dict):
        return page
    out: dict[str, Any] = {}
    for key in ("page", "width", "height", "markdown", "blocks", "tables"):
        out[key] = getattr(page, key, None)
    return out


def _block_view(block: Any) -> dict[str, Any]:
    if isinstance(block, dict):
        return block
    if dataclasses.is_dataclass(block):
        return dataclasses.asdict(block)
    return dict(getattr(block, "__dict__", {}) or {})


def _schema_v2() -> str:
    """优先取共享契约里 A 落地的 `parse_artifact_v2` 键值，否则用契约字面值。"""
    try:
        from .. import contracts

        return str(
            contracts.SCHEMA_VERSIONS.get(
                "parse_artifact_v2", PARSE_ARTIFACT_V2_SCHEMA_VERSION
            )
        )
    except Exception:  # pragma: no cover - 契约模块不可用时退回字面值
        return PARSE_ARTIFACT_V2_SCHEMA_VERSION


# ---------------------------------------------------------------------------
# 保护区扫描
# ---------------------------------------------------------------------------


def _line_spans(text: str) -> list[tuple[int, int, int]]:
    """返回 `[(line_start, content_end, full_end)]`（不含换行符的 content_end）。"""
    spans: list[tuple[int, int, int]] = []
    pos = 0
    for raw in text.splitlines(keepends=True):
        content_end = pos + len(raw.rstrip("\r\n"))
        spans.append((pos, content_end, pos + len(raw)))
        pos += len(raw)
    if not spans:
        spans.append((0, 0, 0))
    return spans


def _fence_regions(text: str) -> list[tuple[int, int]]:
    lines = _line_spans(text)
    out: list[tuple[int, int]] = []
    idx = 0
    while idx < len(lines):
        start, content_end, _ = lines[idx]
        line = text[start:content_end]
        match = _FENCE_RE.match(line)
        if not match:
            idx += 1
            continue
        fence = match.group(1)
        char = fence[0]
        min_len = len(fence)
        end = content_end
        j = idx + 1
        closed = False
        while j < len(lines):
            s2, e2, _ = lines[j]
            line2 = text[s2:e2].strip()
            if line2 and set(line2) == {char} and len(line2) >= min_len:
                end = e2
                closed = True
                break
            end = e2
            j += 1
        out.append((start, end))
        idx = j + 1 if closed else len(lines)
    return out


def _gfm_table_regions(text: str) -> list[tuple[int, int]]:
    lines = _line_spans(text)
    out: list[tuple[int, int]] = []
    idx = 0
    n = len(lines)
    while idx + 1 < n:
        s0, e0, _ = lines[idx]
        s1, e1, _ = lines[idx + 1]
        line0 = text[s0:e0]
        line1 = text[s1:e1]
        if (
            "|" in line0
            and line0.strip()
            and "|" in line1
            and _TABLE_SEP_RE.match(line1)
        ):
            end = e1
            j = idx + 2
            while j < n:
                sj, ej, _ = lines[j]
                lj = text[sj:ej]
                if not lj.strip() or "|" not in lj:
                    break
                end = ej
                j += 1
            out.append((s0, end))
            idx = j
            continue
        idx += 1
    return out


def _overlaps(start: int, end: int, occupied: list[tuple[int, int]]) -> bool:
    return any(start < oe and os < end for os, oe in occupied)


def _scan_gap_inline(text: str, gap_start: int, gap_end: int) -> list[dict[str, Any]]:
    """在未被块级保护区占用的区间里顺序扫描行内/公式/表格保护区。"""
    regions: list[dict[str, Any]] = []
    i = gap_start
    while i < gap_end:
        ch = text[i]
        # HTML 表格（可跨行）
        if ch == "<" and _HTML_TABLE_OPEN_RE.match(text, i):
            close = _HTML_TABLE_CLOSE_RE.search(text, i, gap_end)
            if close:
                regions.append(
                    {"kind": "table", "start": i, "end": close.end(), "inline": False}
                )
                i = close.end()
                continue
        if text.startswith("$$", i):
            close = text.find("$$", i + 2, gap_end)
            if close != -1:
                regions.append(
                    {
                        "kind": "formula",
                        "start": i,
                        "end": close + 2,
                        "inline": False,
                    }
                )
                i = close + 2
                continue
        if text.startswith("\\[", i):
            close = text.find("\\]", i + 2, gap_end)
            if close != -1:
                regions.append(
                    {
                        "kind": "formula",
                        "start": i,
                        "end": close + 2,
                        "inline": False,
                    }
                )
                i = close + 2
                continue
        if text.startswith("\\begin{", i):
            match = _BEGIN_ENV_RE.match(text, i)
            if match:
                env = match.group(1)
                end_marker = f"\\end{{{env}}}"
                close = text.find(end_marker, match.end(), gap_end)
                if close != -1:
                    end = close + len(end_marker)
                    regions.append(
                        {"kind": "formula", "start": i, "end": end, "inline": False}
                    )
                    i = end
                    continue
        if ch == "`":
            run = 1
            while i + run < gap_end and text[i + run] == "`":
                run += 1
            closer = "`" * run
            close = text.find(closer, i + run, gap_end)
            if close != -1 and (
                close + run >= gap_end or text[close + run] != "`"
            ):
                end = close + run
                regions.append(
                    {"kind": "code", "start": i, "end": end, "inline": True}
                )
                i = end
                continue
            i += run
            continue
        if ch == "$":
            if (
                i + 1 < gap_end
                and not text[i + 1].isspace()
                and text[i + 1] != "$"
            ):
                close = i + 1
                found = -1
                aborted = False
                while close < gap_end:
                    c = text[close]
                    if c == "\n":
                        break
                    if c == "$":
                        if close > i + 1 and not text[close - 1].isspace():
                            if close + 1 < gap_end and text[close + 1].isdigit():
                                aborted = True
                                break
                            found = close
                            break
                        # 不能作闭合的 $（前面是空白/紧跟数字）→ 开头 $ 当普通字符
                        aborted = True
                        break
                    close += 1
                if found != -1 and not aborted:
                    inner = text[i + 1 : found]
                    if inner and not _INLINE_MATH_PURE_NUMBER_RE.match(inner):
                        regions.append(
                            {
                                "kind": "formula",
                                "start": i,
                                "end": found + 1,
                                "inline": True,
                            }
                        )
                        i = found + 1
                        continue
            i += 1
            continue
        if ch in "[!":
            match = _MD_LINK_RE.match(text, i)
            if match and match.end() <= gap_end:
                regions.append(
                    {
                        "kind": "link",
                        "start": i,
                        "end": match.end(),
                        "inline": True,
                    }
                )
                i = match.end()
                continue
        if ch in "hw":
            match = _BARE_URL_RE.match(text, i)
            if match and match.end() <= gap_end:
                end = match.end()
                while end > i and text[end - 1] in ".,;:!?、，。；：":
                    end -= 1
                if end > i:
                    regions.append(
                        {"kind": "link", "start": i, "end": end, "inline": True}
                    )
                    i = end
                    continue
        i += 1
    return regions


def scan_protected_regions(markdown: str) -> list[dict[str, Any]]:
    """扫描一段 Markdown 里的保护区（返回相对该片段的偏移）。

    识别：fenced code、行内 code、公式（`$$…$$` / `\\[…\\]` / `\\begin{env}…` /
    行内 `$…$`）、链接（`[t](url)` 与裸 URL）、表格（GFM 管道表 / HTML `<table>`）。
    块级（fenced code / GFM 表）优先，重叠者跳过后到者（先到者优先）；无法可靠
    识别的公式/代码不硬标。
    """
    if not markdown:
        return []
    block: list[tuple[int, int, str]] = [
        (start, end, "code") for start, end in _fence_regions(markdown)
    ]
    for start, end in _gfm_table_regions(markdown):
        if not _overlaps(start, end, [(s, e) for s, e, _ in block]):
            block.append((start, end, "table"))
    block.sort()
    regions: list[dict[str, Any]] = [
        {"kind": kind, "start": start, "end": end, "inline": False}
        for start, end, kind in block
    ]
    # 块级保护区优先，其内部不再被拆成行内保护区（先到者优先）
    gap_pos = 0
    gaps: list[tuple[int, int]] = []
    for start, end, _kind in block:
        if start > gap_pos:
            gaps.append((gap_pos, start))
        gap_pos = max(gap_pos, end)
    if gap_pos < len(markdown):
        gaps.append((gap_pos, len(markdown)))
    for gs, ge in gaps:
        regions.extend(_scan_gap_inline(markdown, gs, ge))
    regions.sort(key=lambda r: (r["start"], r["end"]))
    return regions


# ---------------------------------------------------------------------------
# 节点渲染
# ---------------------------------------------------------------------------


def _render_block_markdown(block: dict[str, Any], node_type: str, level: int) -> str:
    """把块渲染成节点 Markdown 片段（保留原文，不做保护区改写）。"""
    explicit = block.get("markdown")
    if isinstance(explicit, str) and explicit.strip():
        # 保留行首缩进（列表层级/代码块），只去首尾空行与尾随空白
        return explicit.strip("\n").rstrip()
    text = str(block.get("text") or "")
    if node_type == "table":
        return (text or "").strip()
    if node_type == "formula":
        latex = block.get("latex")
        if latex:
            return f"$${str(latex).strip()}$$"
        return text.strip()
    if node_type == "code":
        stripped = text.strip("\n")
        if not stripped.strip():
            return ""
        if stripped.lstrip().startswith(("```", "~~~")):
            return stripped
        ticks = "`" * max(3, _max_backtick_run(stripped) + 1)
        return f"{ticks}\n{stripped}\n{ticks}"
    if not text.strip():
        return ""
    if node_type == "title":
        return f"# {_one_line(text)}"
    if node_type == "heading":
        lvl = max(1, min(int(level or 2), 6))
        return f"{'#' * lvl} {_one_line(text)}"
    if node_type == "caption":
        return _one_line(text)
    if node_type == "figure":
        return f"[图] {_one_line(text)}"
    if node_type == "list_item":
        if _LIST_LINE_RE.match(text):
            return text.strip()
        return f"- {_one_line(text)}"
    if node_type == "list":
        return text.strip()
    if node_type in ("footnote", "reference"):
        return _one_line(text)
    # paragraph / other：保持原文，不加伪造标记
    return text.strip()


def _max_backtick_run(text: str) -> int:
    longest = 0
    current = 0
    for ch in text:
        if ch == "`":
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest


def _node_text(block: dict[str, Any], node_type: str, markdown: str) -> str:
    text = str(block.get("text") or "")
    if node_type == "code":
        return text.strip("\n")
    if node_type == "formula":
        latex = block.get("latex")
        if latex:
            return str(latex).strip()
        return _one_line(text)
    if node_type == "list_item" and markdown.strip():
        # 列表标记（- / 1.）保留在节点 text 里，下游用 text 出块不丢标记
        return _one_line(markdown)
    if text.strip():
        return _one_line(text)
    return _one_line(markdown)


# ---------------------------------------------------------------------------
# 主构建
# ---------------------------------------------------------------------------


def build_markdown_v2(
    pages: list[Any],
    *,
    document_id: int,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """由块/页结构生成 `markdown_doc` + `nodes` + `outline`（纯函数）。

    返回 `{markdown_doc, nodes, outline, warnings}`；不修改入参。
    """
    warns: list[str] = list(warnings or [])
    records: list[dict[str, Any]] = []
    caption_targets: list[Any] = []
    heading_stack: list[tuple[int, str, str]] = []
    per_page_seq: dict[int, int] = {}

    for raw_page in pages or []:
        page = _page_view(raw_page)
        page_no = page.get("page")
        try:
            page_no = int(page_no) if page_no is not None else 1
        except (TypeError, ValueError):
            page_no = 1
        for raw_block in page.get("blocks") or []:
            block = _block_view(raw_block)
            block_type = str(block.get("block_type") or "body")
            node_type = _BLOCK_TO_NODE.get(block_type, "other")
            if node_type not in _NODE_TYPES:  # pragma: no cover - 防御
                node_type = "other"
            marked_type = str(block.get("node_type") or "")
            if marked_type in _NODE_TYPES:
                node_type = marked_type

            level = 0
            if node_type == "title":
                level = 1
            elif node_type == "heading":
                raw_level = block.get("level")
                if isinstance(raw_level, int) and 1 <= raw_level <= 6:
                    level = raw_level
                else:
                    level = heading_level(_one_line(block.get("text")), "heading")

            md = _render_block_markdown(block, node_type, level)
            if not md:
                continue

            seq = per_page_seq.get(page_no, 0) + 1
            per_page_seq[page_no] = seq
            node_id = f"n:{document_id}:p{page_no}:{seq}"

            if node_type == "title":
                heading_path: list[str] = []
                parent_node_id: str | None = None
            elif node_type == "heading":
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                parent_node_id = heading_stack[-1][2] if heading_stack else None
                title_text = _one_line(block.get("text")) or _one_line(md.lstrip("#"))
                if title_text:
                    heading_stack.append((level, title_text, node_id))
                heading_path = [item[1] for item in heading_stack]
            else:
                parent_node_id = heading_stack[-1][2] if heading_stack else None
                heading_path = [item[1] for item in heading_stack]

            raw_block_id = block.get("block_id")
            block_id = (
                str(raw_block_id).strip() if raw_block_id not in (None, "") else None
            ) or None
            raw_column = block.get("column")
            column = (
                int(raw_column)
                if isinstance(raw_column, int) and not isinstance(raw_column, bool)
                else None
            )
            records.append(
                {
                    "node_id": node_id,
                    "node_type": node_type,
                    "level": level,
                    "text": sanitize_text(_node_text(block, node_type, md)),
                    "markdown": sanitize_text(md),
                    "page": page_no,
                    "bbox": _normalize_bbox(block.get("bbox")),
                    "anchor": node_id,
                    "heading_path": heading_path,
                    "parent_node_id": parent_node_id,
                    "table_key": (
                        block.get("table_key")
                        if node_type in ("table", "caption")
                        else None
                    ),
                    "evidence_key": block.get("evidence_key") or None,
                    "protected_kinds": [],
                    "char_start": None,
                    "char_end": None,
                    # W4.5-1 已批 JSON 级可选字段（默认 null，不改 DB schema）
                    "block_id": block_id,
                    "caption_of_node_id": None,
                    "column": column,
                }
            )
            caption_targets.append(
                block.get("caption_of_block_id")
                if node_type == "caption"
                else None
            )

    # 表题↔表节点：缺 table_key 时按「同页 + 显式表号唯一匹配」补绑定（不猜）
    table_nodes_by_page_num: dict[tuple[int, str], list[str]] = {}
    for rec in records:
        if rec["node_type"] != "table" or not rec.get("table_key"):
            continue
        number = _table_key_number(rec.get("table_key"))
        page = rec.get("page")
        if number is None or not isinstance(page, int):
            continue
        table_nodes_by_page_num.setdefault((page, number), []).append(
            str(rec["table_key"])
        )
    for rec in records:
        if rec["node_type"] != "caption" or rec.get("table_key"):
            continue
        page = rec.get("page")
        if not isinstance(page, int):
            continue
        number = _caption_table_number(rec.get("text") or rec.get("markdown"))
        if not number:
            continue
        keys = set(table_nodes_by_page_num.get((page, number), []))
        if len(keys) == 1:
            rec["table_key"] = next(iter(keys))

    # caption_of_node_id：显式 caption_of_block_id 优先；否则表题按 table_key 指向表节点
    table_node_by_key: dict[str, str] = {}
    block_to_node: dict[str, str] = {}
    for rec in records:
        if rec.get("block_id"):
            block_to_node.setdefault(str(rec["block_id"]), rec["node_id"])
        if rec["node_type"] == "table" and rec.get("table_key"):
            table_node_by_key.setdefault(str(rec["table_key"]), rec["node_id"])
    for rec, target_block in zip(records, caption_targets):
        if rec["node_type"] != "caption":
            continue
        target_node: str | None = None
        if target_block not in (None, ""):
            target_node = block_to_node.get(str(target_block))
        elif rec.get("table_key"):
            target_node = table_node_by_key.get(str(rec["table_key"]))
        rec["caption_of_node_id"] = target_node

    # 拼文档：每个节点 = 锚点行 + 节点 Markdown；char_start/end 只覆盖节点正文
    document = ""
    for rec in records:
        if document:
            document += "\n\n"
        document += f'<a id="{rec["anchor"]}"></a>\n'
        rec["char_start"] = len(document)
        document += rec["markdown"]
        rec["char_end"] = len(document)

    # 保护区：按节点扫描，绝对偏移 = 节点正文起点 + 片段内相对偏移
    protected: list[dict[str, Any]] = []
    for rec in records:
        md = rec["markdown"]
        base = rec["char_start"]
        kinds: list[str] = []
        seq = 0
        for found in scan_protected_regions(md):
            seq += 1
            kind = found["kind"]
            start = base + found["start"]
            end = base + found["end"]
            table_key: str | None = None
            if kind == "table":
                table_key = rec.get("table_key")
                if not table_key:
                    warns.append(
                        f"table_region_without_table_key: 节点 {rec['node_id']} 的"
                        "表格保护区缺少 table_key 关联"
                    )
            region = {
                "kind": kind,
                "region_id": f"pr:{rec['node_id']}:{seq}",
                "node_id": rec["node_id"],
                "start": start,
                "end": end,
                "page": rec["page"],
                "table_key": table_key,
                "text": document[start:end],
                "inline": bool(found["inline"]),
            }
            protected.append(region)
            if kind not in kinds:
                kinds.append(kind)
        rec["protected_kinds"] = kinds

    protected.sort(key=lambda r: (r["start"], r["end"], r["region_id"]))
    anchors = [
        {
            "anchor": rec["anchor"],
            "node_id": rec["node_id"],
            "page": rec["page"],
            "char_start": rec["char_start"],
            "char_end": rec["char_end"],
        }
        for rec in records
    ]
    document = sanitize_text(document)
    markdown_doc = {
        "schema_version": MARKDOWN_DOC_SCHEMA_VERSION,
        "markdown": document,
        "anchors": anchors,
        "protected_regions": protected,
        "node_count": len(records),
    }
    return {
        "markdown_doc": markdown_doc,
        "nodes": records,
        "outline": build_outline(records),
        "warnings": _dedupe(warns),
    }


def build_outline(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """由扁平 nodes（`parent_node_id`）派生树视图；缺失父引用按根处理。"""
    entries: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for node in nodes:
        entry = {
            "node_id": node.get("node_id"),
            "level": node.get("level", 0),
            "text": node.get("text", ""),
            "children": [],
        }
        entries[node.get("node_id")] = entry
        order.append(node.get("node_id"))
    roots: list[dict[str, Any]] = []
    for node in nodes:
        nid = node.get("node_id")
        pid = node.get("parent_node_id")
        if pid and pid in entries and pid != nid:
            entries[pid]["children"].append(entries[nid])
        else:
            roots.append(entries[nid])
    return roots


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        text = (item or "").strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


# ---------------------------------------------------------------------------
# 挂接到 ParseArtifact（共享字段未落地时优雅降级）
# ---------------------------------------------------------------------------


def dataclass_field_names(obj: Any) -> set[str]:
    if dataclasses.is_dataclass(obj):
        return {f.name for f in dataclasses.fields(obj)}
    return set()


def set_parser_supports(artifact: Any, supports: list[str]) -> None:
    """写入 `parser_supports`（字段未落地时落到 structure 里，不报错）。"""
    fields = dataclass_field_names(artifact)
    if "parser_supports" in fields:
        current = list(getattr(artifact, "parser_supports", None) or [])
        for item in supports:
            if item not in current:
                current.append(item)
        setattr(artifact, "parser_supports", current)
        return
    structure = getattr(artifact, "structure", None)
    if not isinstance(structure, dict):
        structure = {}
        try:
            setattr(artifact, "structure", structure)
        except Exception:  # pragma: no cover
            return
    current = list(structure.get("parser_supports") or [])
    for item in supports:
        if item not in current:
            current.append(item)
    structure["parser_supports"] = current


def attach_markdown_v2(
    artifact: Any,
    *,
    synchronize_markdown: bool = True,
) -> dict[str, Any]:
    """在 ParseArtifact 上落 v2 的 `markdown_doc` / `structure.nodes` / `outline`。

    - 共享字段（`markdown_doc` / `parser_supports`）已落地时写字段；
      未落地（A 尚未合并契约增量）时写进 `artifact.structure` 并继续工作；
    - `synchronize_markdown=True` 时把 `artifact.markdown` 同步为
      `markdown_doc.markdown`（契约 §1.1：v2 时两者相等）。
    返回 `build_markdown_v2` 的结果字典。
    """
    result = build_markdown_v2(
        list(getattr(artifact, "pages", None) or []),
        document_id=int(getattr(artifact, "document_id", 0) or 0),
    )
    md_doc = result["markdown_doc"]
    fields = dataclass_field_names(artifact)
    structure = getattr(artifact, "structure", None)
    if not isinstance(structure, dict):
        structure = {}
        artifact.structure = structure
    structure["nodes"] = result["nodes"]
    structure["outline"] = result["outline"]
    structure["markdown_doc"] = md_doc
    if result["warnings"]:
        structure["markdown_v2_warnings"] = result["warnings"]
    if "markdown_doc" in fields:
        artifact.markdown_doc = md_doc
    if synchronize_markdown:
        artifact.markdown = md_doc["markdown"]
    set_parser_supports(artifact, ["markdown_v2"])
    return result


__all__ = [
    "MARKDOWN_DOC_SCHEMA_VERSION",
    "PARSE_ARTIFACT_V2_SCHEMA_VERSION",
    "attach_markdown_v2",
    "build_markdown_v2",
    "build_outline",
    "dataclass_field_names",
    "scan_protected_regions",
    "set_parser_supports",
]
