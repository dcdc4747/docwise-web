"""结构化 Markdown 与标题面包屑（`decoupling-v1.1` / W1-C1，W2-C1 增强）。

只做纯结构变换，不读库、不调用任何模型、不依赖翻译：

- 标题层级（`level`）：**能明确判出来的才给**——题名固定 1 级；章节标题按编号
  深度推断（`1.` → 2 级、`1.1` → 3 级、`1.1.1` → 4 级；中文 `一、` → 2 级、
  `（一）` → 3 级；`第一章` → 2 级、`第二节` → 3 级；罗马数字 `II.` → 2 级；
  字母 `A.` → 2 级）；判不出的章节标题按 2 级处理（不瞎猜更深）；
- 标题面包屑（`heading_path`）：按层级栈维护；题名（`title`）不进入章节栈
  （它是文档标题，不是章节）；正文/图注/表格/公式块继承当前章节路径；标题文本
  折成单行（多行标题不会把换行带进面包屑）；
- 锚点（`markdown_anchor`）：标题/表格/图注/公式/图用自身 `block_id`，正文块用
  `page-{page}`；文档 Markdown 里对应位置有 `<a id="..."></a>`，方便
  `SourceLocator` 定位（页锚点 `page-{page}` 每页只输出一次）。
"""

from __future__ import annotations

import re
from typing import Any

# 西文编号：`1. Introduction` / `1.1 Background` / `1.1.1 Detail` / `1) Methods`
_NUM_HEADING_RE = re.compile(r"^\s*(\d+(?:\.\d+){0,8})[.、)．]?(?:\s+|(?=[^\d.\s]))")
# 字母编号：`A. Introduction` / `B) Methods`
_LETTER_HEADING_RE = re.compile(r"^\s*[A-Z][.)．]\s+\S")
# 罗马数字编号：`I. INTRODUCTION` / `II. Methods`
_ROMAN_HEADING_RE = re.compile(r"^\s*[IVXLC]+[.、)．]\s+\S")
# 中文编号：`一、` / `（一）` / `(1)`
_CJK_LEVEL_RE = re.compile(r"^\s*[一二三四五六七八九十]+[、.．]\s*\S")
_CJK_PAREN_RE = re.compile(r"^\s*[（(]\s*[一二三四五六七八九十\d]+\s*[）)]\s*\S")
# 章/节/部分：`第一章` → 2 级、`第二节` → 3 级、`第一部分` → 2 级
_CHAPTER_RE = re.compile(r"^\s*第\s*[一二三四五六七八九十百千\d]+\s*章\s*\S?")
_SECTION_CN_RE = re.compile(r"^\s*第\s*[一二三四五六七八九十百千\d]+\s*节\s*\S?")
_PART_CN_RE = re.compile(r"^\s*第\s*[一二三四五六七八九十百千\d]+\s*部分\s*\S?")

_MAX_LEVEL = 6


def _one_line(text: Any) -> str:
    """折成单行（空白折叠），避免多行标题/图注破坏 Markdown 与面包屑。"""
    return " ".join(str(text or "").split())


def detect_heading_level(text: str | None) -> int | None:
    """按编号形态判标题层级（1 起）；判不出来返回 None（不编造）。"""
    raw = _one_line(text)
    if not raw:
        return None
    match = _NUM_HEADING_RE.match(raw)
    if match:
        depth = match.group(1).count(".") + 1
        return min(depth + 1, _MAX_LEVEL)
    if _CJK_PAREN_RE.match(raw):
        return min(3, _MAX_LEVEL)
    if _CJK_LEVEL_RE.match(raw):
        return min(2, _MAX_LEVEL)
    if _SECTION_CN_RE.match(raw):
        return min(3, _MAX_LEVEL)
    if _CHAPTER_RE.match(raw) or _PART_CN_RE.match(raw):
        return min(2, _MAX_LEVEL)
    if _ROMAN_HEADING_RE.match(raw):
        return min(2, _MAX_LEVEL)
    if _LETTER_HEADING_RE.match(raw):
        return min(2, _MAX_LEVEL)
    return None


def heading_level(text: str | None, block_type: str | None) -> int:
    """推断标题层级（1 起）；推不出时给保守值，不编造更深层级。"""
    if block_type == "title":
        return 1
    detected = detect_heading_level(text)
    return detected if detected is not None else 2


def assign_heading_paths(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """给每页块写 `heading_path`/`level`/`markdown_anchor`，返回 structure.headings。

    直接就地修改 `pages`（页面块 dict），返回的 headings 列表按阅读顺序排列。
    """
    stack: list[tuple[int, str]] = []
    headings: list[dict[str, Any]] = []
    for page in pages:
        page_no = int(page.get("page") or 1)
        for block in page.get("blocks") or []:
            block_type = block.get("block_type") or "body"
            text = _one_line(block.get("text"))
            block_id = block.get("block_id") or ""
            if block_type == "title":
                block["level"] = 1
                block["heading_path"] = []
                block["markdown_anchor"] = block_id or f"page-{page_no}"
                if text:
                    headings.append(
                        {
                            "block_id": block_id or None,
                            "level": 1,
                            "text": text,
                            "heading_path": [],
                            "page": page_no,
                            "anchor": block.get("markdown_anchor"),
                        }
                    )
                continue
            if block_type == "heading":
                level = heading_level(text, "heading")
                while stack and stack[-1][0] >= level:
                    stack.pop()
                if text:
                    stack.append((level, text))
                path = [item[1] for item in stack]
                block["level"] = level
                block["heading_path"] = path
                block["markdown_anchor"] = block_id or f"page-{page_no}"
                if text:
                    headings.append(
                        {
                            "block_id": block_id or None,
                            "level": level,
                            "text": text,
                            "heading_path": path,
                            "page": page_no,
                            "anchor": block.get("markdown_anchor"),
                        }
                    )
                continue
            block["heading_path"] = [item[1] for item in stack]
            if block_type in ("table", "caption", "formula", "figure"):
                block["markdown_anchor"] = block_id or f"page-{page_no}"
            else:
                block["markdown_anchor"] = f"page-{page_no}"
    return headings


def _anchor(block: dict[str, Any], page_no: int) -> str:
    """块级锚点；正文块的 `page-{page}` 锚点由文档级渲染统一放一次，不重复输出。"""
    anchor = block.get("markdown_anchor")
    if not anchor or anchor == f"page-{page_no}":
        return ""
    return f'<a id="{anchor}"></a>'


def render_page_markdown(page: dict[str, Any]) -> str:
    """单页结构化 Markdown：标题/正文/图注/表格/公式按块顺序输出。"""
    page_no = int(page.get("page") or 1)
    parts: list[str] = []
    for block in page.get("blocks") or []:
        block_type = block.get("block_type") or "body"
        text = (block.get("text") or "").strip()
        if block_type == "table":
            md = (block.get("markdown") or text or "").strip()
            if not md:
                continue
            anchor = _anchor(block, page_no)
            parts.append(f"{anchor}\n{md}" if anchor else md)
            continue
        if block_type == "formula":
            latex = (block.get("latex") or text or "").strip()
            if not latex:
                continue
            anchor = _anchor(block, page_no)
            body = f"$${latex}$$" if block.get("latex") else latex
            parts.append(f"{anchor}\n{body}" if anchor else body)
            continue
        if not text:
            continue
        anchor = _anchor(block, page_no)
        if block_type == "title":
            line = f"# {_one_line(text)}"
        elif block_type == "heading":
            level = int(block.get("level") or 2)
            level = max(1, min(level, _MAX_LEVEL))
            line = f"{'#' * level} {_one_line(text)}"
        elif block_type == "caption":
            line = _one_line(text)
        elif block_type == "figure":
            line = f"[图] {_one_line(text)}"
        else:
            # body：保持原文，不加伪造标记
            line = text
        parts.append(f"{anchor}\n{line}" if anchor else line)
    return "\n\n".join(parts)


def render_document_markdown(pages: list[dict[str, Any]]) -> str:
    """整篇 Markdown：逐页拼接，每页前放 `page-{page}` 锚点。"""
    parts: list[str] = []
    for page in pages:
        page_no = int(page.get("page") or 1)
        anchor = f'<a id="page-{page_no}"></a>'
        md = (page.get("markdown") or "").strip()
        parts.append(f"{anchor}\n\n{md}" if md else anchor)
    return "\n\n".join(parts)
