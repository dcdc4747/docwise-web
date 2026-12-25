"""DOCX Parser：纯本地解析 `.docx` → `ParseArtifact` v2（契约 §1.4）。

不调用任何模型、不做 OCR、不需要网络；只使用标准库（`zipfile` + `xml.etree`），
不新增 Python 依赖。产出与 PDF 解析同一 `ParseArtifact` v2 契约：
- `parser="docx"`、`parser_version` 必填；`parser_supports=["markdown_v2",
  "table_v2","docx"]`；
- 标题 / 段落 / 列表 / 代码 / 公式（OMML→LaTeX，失败保留文本 + warning）/
  表格（走 Table v2）/ 图片占位（只记录引用，不落二进制）；
- `structure.nodes` + `markdown_doc`（复用 `markdown_v2`，节点/保护区口径一致）。

页号口径：按**显式分页符**（`w:br w:type="page"` 与段落前 `w:pageBreakBefore`）
切分逻辑页，页号从 1 起；无分页符的文档所有内容在第 1 页。`w:lastRenderedPageBreak`
是排版缓存，不采信。

诚实失败：加密 / 旧版二进制 `.doc`、损坏 zip、缺 `word/document.xml`、空文档
一律返回 `status="unavailable"|"error"` + 中文 warnings，不伪造内容。
"""

from __future__ import annotations

import hashlib
import io
import re
import unicodedata
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from ...services.structured_parser import detect_table_header_rows, sanitize_text
from ..contracts import (
    Document,
    ParseArtifact,
    ParseOptions,
    ParsePage,
    ParseStatus,
    SourceChannel,
)
from . import markdown_v2, table_extractor, table_v2
from .base import ParserError
from .omml_latex import M_NS, omml_plain_text, omml_to_latex
from .stage1_adapter import failure_artifact, iso_now

DOCX_PARSER_NAME = "docx"
DOCX_PARSER_VERSION = "docx-parser-1.0.0"
# 契约 §15.1.1：SourceChannel.DOCX 已批准；DOCX 块/表格草稿写出真实通道
DOCX_SOURCE_CHANNEL = SourceChannel.DOCX.value

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_MONO_FONTS = {
    "consolas",
    "courier",
    "courier new",
    "lucida console",
    "menlo",
    "monaco",
    "source code pro",
    "dejavu sans mono",
    "cascadia mono",
    "cascadia code",
    "jetbrains mono",
    "fira code",
}
_HEADING_STYLE_RE = re.compile(r"heading\s*([1-9])", re.IGNORECASE)
_CJK_HEADING_RE = re.compile(r"标题\s*([1-9])")
_SKIP_WALK_TAGS = {
    "instrText",
    "delInstrText",
    "bookmarkStart",
    "bookmarkEnd",
    "commentRangeStart",
    "commentRangeEnd",
    "commentReference",
    "proofErr",
    "lastRenderedPageBreak",
    "fldChar",
    "pPr",
    "rPr",
    "sectPr",
}


def _w(tag: str) -> str:
    return f"{{{W_NS}}}{tag}"


def _m(tag: str) -> str:
    return f"{{{M_NS}}}{tag}"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _one_line(text: Any) -> str:
    return " ".join(str(text or "").split())


def _int_val(el: ET.Element | None, attr: str = "val", default: int | None = None):
    if el is None:
        return default
    raw = el.get(_w(attr))
    if raw is None:
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# 样式 / 编号 / 关系解析
# ---------------------------------------------------------------------------


def _style_kind(style_id: str, name: str, low_extra: str = "") -> dict[str, Any]:
    low_name = f"{style_id} {name} {low_extra}".lower()
    match = _HEADING_STYLE_RE.search(low_name) or _CJK_HEADING_RE.search(
        str(name or "")
    )
    if match:
        level = max(1, min(6, int(match.group(1))))
        return {"kind": "heading", "level": level}
    plain = str(name or "").strip().lower()
    if plain in ("title", "题名") or style_id.lower() in ("title", "doctitle") or (
        plain == "标题" and not match
    ):
        return {"kind": "title", "level": 1}
    if "caption" in plain or "题注" in plain or style_id.lower().startswith(
        "caption"
    ):
        return {"kind": "caption", "level": 0}
    if any(
        token in low_name
        for token in ("code", "source code", "preformatted", "macro", "代码")
    ):
        return {"kind": "code", "level": 0}
    return {"kind": "paragraph", "level": 0}


def _parse_styles(zf: zipfile.ZipFile) -> dict[str, dict[str, Any]]:
    """解析 `word/styles.xml`：styleId → `{name, kind, level, based_on}`。"""
    if "word/styles.xml" not in zf.namelist():
        return {}
    try:
        root = ET.fromstring(zf.read("word/styles.xml"))
    except ET.ParseError:
        return {}
    raw: dict[str, dict[str, Any]] = {}
    for style in root.findall(_w("style")):
        sid = style.get(_w("styleId")) or ""
        if not sid:
            continue
        name_el = style.find(_w("name"))
        name = (name_el.get(_w("val")) if name_el is not None else None) or sid
        based_el = style.find(_w("basedOn"))
        based = based_el.get(_w("val")) if based_el is not None else None
        ppr = style.find(_w("pPr"))
        outline = None
        if ppr is not None:
            outline = _int_val(ppr.find(_w("outlineLvl")), default=None)
        raw[sid] = {
            "name": name,
            "based_on": based,
            "outline": outline,
            "kind_info": _style_kind(sid, name),
        }
    # 继承 basedOn 的类别（最多两跳，避免环）
    for sid, info in raw.items():
        if info["kind_info"]["kind"] == "paragraph" and info.get("based_on"):
            parent = raw.get(info["based_on"])
            for _ in range(2):
                if parent is None:
                    break
                if parent["kind_info"]["kind"] != "paragraph":
                    info["kind_info"] = dict(parent["kind_info"])
                    break
                parent = raw.get(parent.get("based_on") or "")
    return raw


def _parse_numbering(zf: zipfile.ZipFile) -> dict[str, dict[int, str]]:
    """解析 `word/numbering.xml`：numId → {ilvl: numFmt}。"""
    if "word/numbering.xml" not in zf.namelist():
        return {}
    try:
        root = ET.fromstring(zf.read("word/numbering.xml"))
    except ET.ParseError:
        return {}
    abstract: dict[str, dict[int, str]] = {}
    for abs_el in root.findall(_w("abstractNum")):
        aid = abs_el.get(_w("abstractNumId")) or ""
        levels: dict[int, str] = {}
        for lvl in abs_el.findall(_w("lvl")):
            ilvl = _int_val(lvl, "ilvl", 0) or 0
            fmt_el = lvl.find(_w("numFmt"))
            fmt = (fmt_el.get(_w("val")) if fmt_el is not None else None) or "decimal"
            levels[ilvl] = fmt
        abstract[aid] = levels
    result: dict[str, dict[int, str]] = {}
    for num in root.findall(_w("num")):
        nid = num.get(_w("numId")) or ""
        ref = num.find(_w("abstractNumId"))
        aid = (ref.get(_w("val")) if ref is not None else None) or ""
        result[nid] = dict(abstract.get(aid, {}))
    return result


def _parse_rels(zf: zipfile.ZipFile) -> dict[str, dict[str, str]]:
    """解析 `word/_rels/document.xml.rels`：rId → {target, type}。"""
    path = "word/_rels/document.xml.rels"
    if path not in zf.namelist():
        return {}
    try:
        root = ET.fromstring(zf.read(path))
    except ET.ParseError:
        return {}
    out: dict[str, dict[str, str]] = {}
    for rel in root:
        rid = rel.get("Id") or ""
        target = rel.get("Target") or ""
        if not rid:
            continue
        if target.startswith("/"):
            target = target.lstrip("/")
        elif not re.match(r"^[a-zA-Z]+://", target):
            target = f"word/{target}" if not target.startswith("word/") else target
        out[rid] = {"target": target, "type": rel.get("Type") or ""}
    return out


# ---------------------------------------------------------------------------
# 段落内容分析（文本 / 公式 / 图片 / 分页）
# ---------------------------------------------------------------------------


def _image_rel_ids(node: ET.Element) -> list[str]:
    rids: list[str] = []
    for el in node.iter():
        local = _local(el.tag)
        rid = None
        if local == "blip":
            rid = el.get(f"{{{R_NS}}}embed") or el.get(f"{{{R_NS}}}link")
        elif local == "imagedata":
            rid = el.get(f"{{{R_NS}}}id") or el.get(_w("id"))
        if rid and rid not in rids:
            rids.append(rid)
    return rids


def _run_fonts(p: ET.Element) -> list[str]:
    fonts: list[str] = []
    for rpr in p.iter(_w("rPr")):
        rf = rpr.find(_w("rFonts"))
        if rf is None:
            continue
        for attr in ("ascii", "hAnsi"):
            val = rf.get(_w(attr))
            if val:
                fonts.append(val.strip().lower())
    return fonts


_FIGURE_CAPTION_RE = re.compile(
    r"^\s*(?:figure|fig\.?|图)\s*([A-Za-z]?\.?\d+(?:\.\d+)?)(?![A-Za-z0-9.])",
    re.IGNORECASE,
)
_TABLE_CAPTION_TAIL_RE = re.compile(
    r"^\s*(?:table|tab\.?|表)\s*([A-Za-z]?\.?\d+(?:\.\d+)?)"
    r"(?![A-Za-z0-9.])\s*(.*)$",
    re.IGNORECASE | re.DOTALL,
)
_CAPTION_SEP_CHARS = ".．:：,，、)]）】-—–(（"
# 题注编号后接这些虚词/动词时是正文句子（图 1 的说明正文 / 表 1 显示了结果）
_CJK_SENTENCE_STOP_CHARS = set(
    "的了是在中所和与及或将可会被把为由从到向比如若当则即也都还就又并而但且"
)
_CJK_SENTENCE_STOP_PREFIXES = (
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


def _caption_rest_ok(rest: str) -> bool:
    """编号后的剩余文本是否像题注（区分题注与正文句子）。"""
    rest = rest.lstrip()
    if not rest:
        return True
    first = rest[0]
    if first in _CAPTION_SEP_CHARS:
        return True
    if not first.isascii():
        if first in _CJK_SENTENCE_STOP_CHARS:
            return False
        return not any(rest.startswith(p) for p in _CJK_SENTENCE_STOP_PREFIXES)
    return first.isupper()


def _looks_like_caption_text(text: str | None) -> bool:
    """无 Caption 样式时的保守题注识别（表题/图注；正文句子不误判）。"""
    raw = unicodedata.normalize("NFKC", str(text or "")).strip()
    if not raw or len(raw) > 300:
        return False
    table_match = _TABLE_CAPTION_TAIL_RE.match(raw)
    if table_match and table_extractor.parse_table_caption_info(raw):
        return _caption_rest_ok(table_match.group(2) or "")
    match = _FIGURE_CAPTION_RE.match(raw)
    if not match:
        return False
    return _caption_rest_ok(raw[match.end():])


def _parse_footnotes(
    zf: zipfile.ZipFile, styles: dict[str, dict[str, Any]]
) -> dict[str, dict[str, str]]:
    """读取 `word/footnotes.xml`：id → {text, markdown}（跳过 -1/0 分隔符）。"""
    if "word/footnotes.xml" not in zf.namelist():
        return {}
    try:
        root = ET.fromstring(zf.read("word/footnotes.xml"))
    except ET.ParseError:
        return {}
    out: dict[str, dict[str, str]] = {}
    for fn in root.findall(_w("footnote")):
        fid = fn.get(_w("id")) or ""
        if not fid.lstrip("-").isdigit() or int(fid) <= 0:
            continue
        texts: list[str] = []
        mds: list[str] = []
        for p in fn.findall(_w("p")):
            info = analyze_paragraph(p, styles, warnings=[])
            text = _one_line(info["plain"])
            if text:
                texts.append(text)
                mds.append(info["md"].strip() or text)
        if texts:
            out[fid] = {"text": " ".join(texts), "markdown": " ".join(mds)}
    return out


def analyze_paragraph(
    p: ET.Element,
    styles: dict[str, dict[str, Any]],
    *,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """提取段落文本/Markdown/公式/图片/分页/样式；纯函数。"""
    warns = warnings if warnings is not None else []
    ppr = p.find(_w("pPr"))
    style_id = ""
    if ppr is not None:
        style_el = ppr.find(_w("pStyle"))
        if style_el is not None:
            style_id = style_el.get(_w("val")) or ""
    style = styles.get(style_id, {})
    kind_info = style.get("kind_info") or _style_kind(style_id, style_id)
    outline_lvl = None
    if ppr is not None:
        outline_lvl = _int_val(ppr.find(_w("outlineLvl")), default=None)
    if outline_lvl is None and style.get("outline") is not None:
        outline_lvl = style.get("outline")
    page_break_before = ppr is not None and ppr.find(_w("pageBreakBefore")) is not None
    num_pr = ppr.find(_w("numPr")) if ppr is not None else None
    list_info = None
    if num_pr is not None:
        num_id_el = num_pr.find(_w("numId"))
        ilvl_el = num_pr.find(_w("ilvl"))
        num_id = (
            num_id_el.get(_w("val")) if num_id_el is not None else None
        ) or ""
        ilvl = _int_val(ilvl_el, "val", 0) or 0
        if num_id and num_id != "0":
            list_info = {"num_id": num_id, "ilvl": ilvl}

    md_parts: list[str] = []
    plain_parts: list[str] = []
    outside_math: list[str] = []
    display_latex: list[str] = []
    images: list[str] = []
    footnote_refs: list[str] = []
    state = {"page_break_after": False, "math_failed": False, "inline_math": False}

    def walk(node: ET.Element) -> None:
        tag = node.tag
        local = _local(tag)
        if tag in (_w("footnoteReference"), _w("endnoteReference")):
            fid = node.get(_w("id"))
            if fid and fid.lstrip("-").isdigit() and int(fid) > 0:
                footnote_refs.append(fid)
                md_parts.append(f"[^{fid}]")
                plain_parts.append(f"[{fid}]")
            return
        if local in _SKIP_WALK_TAGS and tag.startswith(f"{{{W_NS}}}"):
            return
        if tag == _w("pPr") or tag == _w("rPr"):
            return
        if tag in (_w("del"), _w("moveFrom")):
            return
        if tag == _w("t"):
            text = node.text or ""
            md_parts.append(text)
            plain_parts.append(text)
            outside_math.append(text)
            return
        if tag == _w("tab"):
            md_parts.append("\t")
            plain_parts.append("\t")
            outside_math.append("\t")
            return
        if tag in (_w("br"), _w("cr")):
            if tag == _w("br") and node.get(_w("type")) == "page":
                state["page_break_after"] = True
                return
            md_parts.append("\n")
            plain_parts.append("\n")
            outside_math.append("\n")
            return
        if tag == _w("noBreakHyphen"):
            md_parts.append("-")
            plain_parts.append("-")
            outside_math.append("-")
            return
        if tag in (_w("softHyphen"),):
            return
        if tag in (_w("drawing"), _w("pict")):
            images.extend(_image_rel_ids(node))
            return
        if tag in (_m("oMathPara"), _m("oMath")):
            is_display = tag == _m("oMathPara")
            latex, ok = omml_to_latex(node)
            plain_txt = omml_plain_text(node)
            if ok:
                if is_display:
                    display_latex.append(latex)
                    md_parts.append(f"$${latex}$$")
                    plain_parts.append(plain_txt)
                else:
                    state["inline_math"] = True
                    md_parts.append(f"${latex}$")
                    plain_parts.append(plain_txt)
            else:
                state["math_failed"] = True
                notation = "块级" if is_display else "行内"
                warns.append(
                    f"omml_to_latex_failed: {notation}公式含未支持结构，已保留纯文本"
                )
                md_parts.append(plain_txt)
                plain_parts.append(plain_txt)
                outside_math.append(plain_txt)
            return
        for child in node:
            walk(child)

    for child in p:
        walk(child)

    md_text = "".join(md_parts)
    plain_text = "".join(plain_parts)
    has_text = bool("".join(outside_math).strip()) or bool(
        state["inline_math"]
    )
    display_only = bool(display_latex) and not has_text and not images
    return {
        "md": md_text,
        "plain": plain_text,
        "display_latex": display_latex,
        "display_only": display_only,
        "images": images,
        "page_break_before": page_break_before,
        "page_break_after": state["page_break_after"],
        "list": list_info,
        "style": kind_info,
        "outline_lvl": outline_lvl,
        "math_failed": state["math_failed"],
        "has_text": has_text,
        "fonts": _run_fonts(p),
        "footnotes": footnote_refs,
    }


# ---------------------------------------------------------------------------
# 表格解析（→ Table v2）
# ---------------------------------------------------------------------------


def _cell_content(
    tc: ET.Element,
    styles: dict[str, dict[str, Any]],
    numbering: dict[str, dict[int, str]],
    warnings: list[str],
    depth: int = 0,
) -> tuple[str, bool]:
    """单元格内容 → `(text, block_level)`；多段/列表/嵌套表/块级公式算块级。"""
    paragraphs: list[str] = []
    block = False
    nested_parts: list[str] = []
    for child in tc:
        if child.tag == _w("p"):
            info = analyze_paragraph(child, styles, warnings=warnings)
            text = info["md"].strip()
            if not text:
                continue
            paragraphs.append(text)
            if info["list"] is not None:
                block = True
            if info["display_latex"] or info["display_only"]:
                block = True
        elif child.tag == _w("tbl"):
            block = True
            if depth < 3:
                nested_parts.append(
                    _flatten_table(child, styles, numbering, warnings, depth + 1)
                )
            else:
                nested_parts.append("[嵌套表格]")
    pieces = paragraphs + nested_parts
    if len(pieces) >= 2:
        block = True
    if len(paragraphs) >= 2:
        block = True
    return "\n".join(pieces), block


def _flatten_table(
    tbl: ET.Element,
    styles: dict[str, dict[str, Any]],
    numbering: dict[str, dict[int, str]],
    warnings: list[str],
    depth: int,
) -> str:
    rows_text: list[str] = []
    for tr in tbl.findall(_w("tr")):
        cells: list[str] = []
        for tc in tr.findall(_w("tc")):
            text, _block = _cell_content(tc, styles, numbering, warnings, depth)
            if text:
                cells.append(" ".join(text.split()))
        if cells:
            rows_text.append(" / ".join(cells))
    return "[嵌套表格] " + " ; ".join(rows_text)


def parse_docx_table(
    tbl: ET.Element,
    *,
    document_id: int,
    page: int,
    table_seq: int,
    caption_info: dict[str, Any] | None,
    styles: dict[str, dict[str, Any]],
    numbering: dict[str, dict[int, str]],
    warnings: list[str],
) -> dict[str, Any] | None:
    """解析 `w:tbl` → Table v2 草稿（字段与 Table v2 契约一致）。"""
    trs = tbl.findall(_w("tr"))
    if not trs:
        return None
    row_flags: list[bool] = []
    for tr in trs:
        trpr = tr.find(_w("trPr"))
        flag = trpr is not None and trpr.find(_w("tblHeader")) is not None
        row_flags.append(flag)

    cells_global: list[dict[str, Any]] = []
    vmerge_anchors: dict[int, dict[str, Any]] = {}
    max_cols = 0
    table_warnings: list[str] = []
    for r_idx, tr in enumerate(trs):
        col = 0
        for tc in tr.findall(_w("tc")):
            tcpr = tc.find(_w("tcPr"))
            grid_span = 1
            vmerge_val: str | None = None
            if tcpr is not None:
                gs_el = tcpr.find(_w("gridSpan"))
                grid_span = max(1, _int_val(gs_el, "val", 1) or 1)
                vm_el = tcpr.find(_w("vMerge"))
                if vm_el is not None:
                    vmerge_val = vm_el.get(_w("val"), "continue") or "continue"
            text, block = _cell_content(tc, styles, numbering, warnings)
            if vmerge_val is not None and vmerge_val != "restart":
                anchor = vmerge_anchors.get(col)
                if anchor is not None:
                    anchor["rowspan"] = int(anchor.get("rowspan", 1)) + 1
                    col += grid_span
                    continue
                table_warnings.append(
                    f"vmerge_orphan: 第 {r_idx + 1} 行第 {col + 1} 列"
                    "出现无起始格的纵向合并续格，已按普通空单元格处理"
                )
            for c in range(col, col + grid_span):
                vmerge_anchors.pop(c, None)
            entry: dict[str, Any] = {
                "row": r_idx,
                "col": col,
                "rowspan": 1,
                "colspan": grid_span,
                "text": text,
                "block": block,
            }
            cells_global.append(entry)
            if vmerge_val == "restart":
                for c in range(col, col + grid_span):
                    vmerge_anchors[c] = entry
            col += grid_span
            max_cols = max(max_cols, col)
        for c in [k for k in vmerge_anchors if k >= col]:
            vmerge_anchors.pop(c, None)

    if not cells_global or max_cols <= 0:
        return None
    n_rows = len(trs)
    header_count = 0
    for flag in row_flags:
        if flag:
            header_count += 1
        else:
            break
    if header_count == 0:
        provisional = table_v2.assemble_grid(
            cells_global,
            header_row_count=0,
            n_rows=n_rows,
            n_cols=max_cols,
        )
        detected_header, _body = detect_table_header_rows(provisional["rows"])
        if detected_header:
            header_count = len(detected_header)
    header_count = max(0, min(header_count, n_rows))
    assembled = table_v2.assemble_grid(
        cells_global,
        header_row_count=header_count,
        n_rows=n_rows - header_count,
        n_cols=max_cols,
    )
    table_warnings.extend(assembled["warnings"])
    caption_text = (caption_info or {}).get("caption")
    table_number = (caption_info or {}).get("table_number")
    table_label = (caption_info or {}).get("table_label")
    v2 = table_v2.build_table_v2(
        assembled["header_rows"],
        assembled["rows"],
        spans=assembled["cell_spans"],
        block_cells=assembled["has_block_cells"],
        caption=caption_text,
        warnings=table_warnings,
    )
    warnings.extend(v2["warnings"])
    table_key = table_extractor.table_key_for(
        document_id, page, table_seq, table_number
    )
    draft: dict[str, Any] = {
        "table_id": f"docx_p{page}_t{table_seq}",
        "table_key": table_key,
        "page": page,
        "table_number": table_number,
        "table_label": table_label,
        "caption": caption_text,
        "caption_block_id": (caption_info or {}).get("caption_block_id"),
        "bbox": None,
        "header_rows": assembled["header_rows"],
        "rows": assembled["rows"],
        "raw_text": None,
        "markdown": v2["markdown"],
        "n_rows": len(assembled["rows"]),
        "n_cols": v2["n_cols"],
        "source_channel": DOCX_SOURCE_CHANNEL,
        "evidence_status": "unverified",
        "quality": v2["quality"],
        "parent_table_key": None,
        "has_spans": v2["has_spans"],
        "render_format": v2["render_format"],
        "gfm_markdown": v2["gfm_markdown"],
        "html_markdown": v2["html_markdown"],
        "cell_spans": v2["cell_spans"],
        "header_row_count": v2["header_row_count"],
        "caption_text": v2["caption_text"],
        "v2_warnings": list(v2["warnings"]),
    }
    return draft


# ---------------------------------------------------------------------------
# 文档遍历 → 块 / 页
# ---------------------------------------------------------------------------


def _iter_block_elements(parent: ET.Element):
    for child in parent:
        if child.tag in (_w("p"), _w("tbl")):
            yield child
        elif child.tag == _w("sdt"):
            content = child.find(_w("sdtContent"))
            if content is not None:
                yield from _iter_block_elements(content)
        elif child.tag == _w("customXml"):
            yield from _iter_block_elements(child)


def _fence_for(lines: list[str]) -> str:
    longest = 0
    cur = 0
    for line in lines:
        for ch in line:
            if ch == "`":
                cur += 1
                longest = max(longest, cur)
            else:
                cur = 0
    return "`" * max(3, longest + 1)


def _apply_list_marker(
    text: str, list_info: dict[str, Any], numbering: dict[str, dict[int, str]]
) -> str:
    ilvl = int(list_info.get("ilvl") or 0)
    fmt = (numbering.get(str(list_info.get("num_id"))) or {}).get(ilvl, "bullet")
    ordered = fmt not in ("bullet", "none", "")
    marker = "1. " if ordered else "- "
    indent = "  " * max(0, ilvl)
    return f"{indent}{marker}{text}"


def parse_docx_bytes(
    data: bytes,
    *,
    document: Document,
    warnings: list[str] | None = None,
) -> ParseArtifact:
    """解析已读入的 DOCX 字节流（便于测试与复用）。"""
    warns: list[str] = list(warnings or [])
    sha = hashlib.sha256(data).hexdigest() if data else document.source_sha256
    base_kwargs = {
        "parser": DOCX_PARSER_NAME,
        "parser_version": DOCX_PARSER_VERSION,
        "mode": "docx",
    }
    if not data:
        return failure_artifact(
            document,
            status=ParseStatus.ERROR.value,
            warnings=["docx_empty_file: 文件为空"],
            source_sha256=sha,
            **base_kwargs,
        )
    if data[:8] == _OLE_MAGIC:
        return failure_artifact(
            document,
            status=ParseStatus.UNAVAILABLE.value,
            warnings=[
                "docx_encrypted_or_legacy: 文件为加密 DOCX 或旧版 .doc 二进制格式，"
                "无法解析（不伪造内容）"
            ],
            source_sha256=sha,
            **base_kwargs,
        )
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return failure_artifact(
            document,
            status=ParseStatus.ERROR.value,
            warnings=["docx_corrupt: 文件不是有效的 DOCX（zip）包，无法解析"],
            source_sha256=sha,
            **base_kwargs,
        )
    with zf:
        names = set(zf.namelist())
        if "word/document.xml" not in names:
            return failure_artifact(
                document,
                status=ParseStatus.ERROR.value,
                warnings=["docx_corrupt: DOCX 缺少 word/document.xml"],
                source_sha256=sha,
                **base_kwargs,
            )
        try:
            root = ET.fromstring(zf.read("word/document.xml"))
        except ET.ParseError:
            return failure_artifact(
                document,
                status=ParseStatus.ERROR.value,
                warnings=["docx_corrupt: word/document.xml 不是合法 XML"],
                source_sha256=sha,
                **base_kwargs,
            )
        styles = _parse_styles(zf)
        numbering = _parse_numbering(zf)
        rels = _parse_rels(zf)
        footnotes = _parse_footnotes(zf, styles)
        body = root.find(_w("body"))
        if body is None:
            return failure_artifact(
                document,
                status=ParseStatus.ERROR.value,
                warnings=["docx_corrupt: DOCX 缺少 body 节点"],
                source_sha256=sha,
                **base_kwargs,
            )
        return _build_docx_artifact(
            body,
            document=document,
            styles=styles,
            numbering=numbering,
            rels=rels,
            warnings=warns,
            sha=sha,
            footnotes=footnotes,
        )


def _build_docx_artifact(
    body: ET.Element,
    *,
    document: Document,
    styles: dict[str, dict[str, Any]],
    numbering: dict[str, dict[int, str]],
    rels: dict[str, dict[str, str]],
    warnings: list[str],
    sha: str | None,
    footnotes: dict[str, dict[str, str]] | None = None,
) -> ParseArtifact:
    page = 1
    pages_blocks: dict[int, list[dict[str, Any]]] = {}
    table_drafts: list[dict[str, Any]] = []
    images_log: list[dict[str, Any]] = []
    block_counters: dict[int, int] = {}
    table_counters: dict[int, int] = {}
    pending_code: dict[str, Any] | None = None
    pending_caption: dict[str, Any] | None = None
    last_table: dict[str, Any] | None = None
    pending_figure_block: dict[str, Any] | None = None
    pending_figure_caption: dict[str, Any] | None = None
    page_footnotes: dict[int, list[str]] = {}
    footnotes = footnotes or {}

    def emit(page_no: int, block: dict[str, Any]) -> dict[str, Any]:
        n = block_counters.get(page_no, 0) + 1
        block_counters[page_no] = n
        for key in ("text", "markdown", "caption"):
            if isinstance(block.get(key), str):
                block[key] = sanitize_text(block[key])
        block["block_id"] = f"docx_p{page_no}_b{n}"
        block.setdefault("source_channel", DOCX_SOURCE_CHANNEL)
        pages_blocks.setdefault(page_no, []).append(block)
        return block

    def flush_code() -> None:
        nonlocal pending_code
        if pending_code is None:
            return
        lines = pending_code["lines"]
        fence = _fence_for(lines)
        text = "\n".join(lines)
        emit(
            pending_code["page"],
            {
                "block_type": "code",
                "text": text,
                "markdown": f"{fence}\n{text}\n{fence}",
                "level": None,
                "bbox": None,
                "table_key": None,
            },
        )
        pending_code = None

    def log_images(rids: list[str], page_no: int) -> list[dict[str, Any]]:
        logged: list[dict[str, Any]] = []
        for rid in rids:
            rel = rels.get(rid) or {}
            entry = {
                "page": page_no,
                "rel_id": rid,
                "target": rel.get("target"),
                "recorded": bool(rel.get("target")),
            }
            images_log.append(entry)
            logged.append(entry)
        return logged

    total_blocks = 0
    for el in _iter_block_elements(body):
        if el.tag == _w("tbl"):
            flush_code()
            page_no = page
            seq = table_counters.get(page_no, 0) + 1
            table_counters[page_no] = seq
            caption_info = None
            bound_caption = None
            if pending_caption is not None and pending_caption.get("table_number"):
                caption_info = {
                    "caption": pending_caption["text"],
                    "table_number": pending_caption.get("table_number"),
                    "table_label": pending_caption.get("table_label"),
                    "caption_block_id": pending_caption.get("block_id"),
                }
                bound_caption = pending_caption.get("block")
            pending_caption = None
            draft = parse_docx_table(
                el,
                document_id=document.document_id,
                page=page_no,
                table_seq=seq,
                caption_info=caption_info,
                styles=styles,
                numbering=numbering,
                warnings=warnings,
            )
            if draft is None:
                warnings.append(f"docx_empty_table: 第 {page_no} 页存在空表格，已跳过")
                last_table = None
                pending_figure_block = None
                pending_figure_caption = None
                continue
            table_drafts.append(draft)
            table_block = emit(
                page_no,
                {
                    "block_type": "table",
                    "text": draft["markdown"],
                    "markdown": draft["markdown"],
                    "level": None,
                    "bbox": None,
                    "table_key": draft["table_key"],
                    "table_number": draft.get("table_number"),
                    "table_label": draft.get("table_label"),
                    "caption": draft.get("caption"),
                    "caption_block_id": draft.get("caption_block_id"),
                    "header_rows": draft["header_rows"],
                    "rows": draft["rows"],
                    "n_rows": draft["n_rows"],
                    "n_cols": draft["n_cols"],
                    "quality": draft["quality"],
                    "parent_table_key": None,
                },
            )
            if bound_caption is not None:
                bound_caption["table_key"] = draft["table_key"]
            last_table = {"draft": draft, "block": table_block, "page": page_no}
            pending_figure_block = None
            pending_figure_caption = None
            total_blocks += 1
            continue

        # w:p
        info = analyze_paragraph(el, styles, warnings=warnings)
        if info["page_break_before"]:
            flush_code()
            pending_caption = None
            page += 1
        page_no = page

        if info["images"]:
            log_images(info["images"], page_no)

        text = _one_line(info["plain"])
        raw_md = info["md"]
        md_text = raw_md.strip()
        has_content = bool(md_text) or bool(info["images"])
        if not has_content:
            if info["page_break_after"]:
                flush_code()
                page += 1
                pending_caption = None
            continue

        kind = info["style"].get("kind", "paragraph")
        level = int(info["style"].get("level") or 0)
        if info["outline_lvl"] is not None and kind not in ("title",):
            if 0 <= int(info["outline_lvl"]) <= 5:
                kind = "heading"
                level = int(info["outline_lvl"]) + 1
        block_type = "paragraph"
        block_md = md_text
        block_text = text
        block_level: int | None = None

        if kind == "title" and md_text:
            block_type = "title"
            block_md = f"# {_one_line(md_text)}"
            block_level = 1
        elif kind == "heading" and md_text:
            block_type = "heading"
            block_level = max(1, min(6, level or 1))
            block_md = f"{'#' * block_level} {_one_line(md_text)}"
        elif info["display_only"]:
            block_type = "formula"
            latex_block = "\n\n".join(
                f"$${latex}$$" for latex in info["display_latex"]
            )
            block_md = latex_block
            block_text = " ".join(info["display_latex"])
        elif info["list"] is not None and md_text:
            block_type = "list_item"
            block_md = _apply_list_marker(md_text, info["list"], numbering)
            block_text = text
        elif kind == "caption" and md_text:
            block_type = "caption"
            block_md = text
        elif (
            kind == "paragraph"
            and md_text
            and info["list"] is None
            and _looks_like_caption_text(text)
        ):
            block_type = "caption"
            block_md = text
        elif kind == "code" and md_text:
            block_type = "code"
        elif (
            not info["has_text"]
            and info["images"]
            and not info["display_only"]
        ):
            block_type = "figure"
            targets = []
            for entry in images_log[-len(info["images"]) :]:
                target = entry.get("target") or entry.get("rel_id")
                targets.append(str(target))
            block_text = "[图片]"
            block_md = "[图] [image: " + ", ".join(targets) + "]"
        if kind == "code" and md_text and not info["display_only"]:
            if pending_code is not None and pending_code["page"] != page_no:
                flush_code()
            if pending_code is None:
                pending_code = {"page": page_no, "lines": []}
            pending_code["lines"].append(raw_md.strip("\n").rstrip())
            if info["page_break_after"]:
                flush_code()
                page += 1
                pending_caption = None
            continue

        if block_type != "code":
            flush_code()
        parsed_caption = (
            table_extractor.parse_table_caption_info(text)
            if block_type == "caption"
            else None
        )
        bind_below = bool(
            block_type == "caption"
            and parsed_caption
            and last_table is not None
            and last_table["page"] == page_no
            and not last_table["draft"].get("caption_block_id")
        )
        if block_type == "caption":
            # 只有表题才挂到待绑定表；图注不绑定表格（避免把图注误当表题）；
            # 紧跟在表后的表题走「表下方表题」绑定，不挂给下一个表
            pending_caption = (
                None
                if bind_below
                else (
                    {
                        "text": text,
                        "table_number": parsed_caption.get("table_id"),
                        "table_label": parsed_caption.get("label"),
                        "block_id": None,
                        "block": None,
                    }
                    if parsed_caption
                    else None
                )
            )
            if not bind_below and not parsed_caption:
                last_table = None
        elif block_type != "table":
            pending_caption = None
            last_table = None

        # 段落中原样保留 markdown（含行内公式 $...$ / 列表标记等）
        block = {
            "block_type": block_type,
            "text": block_text,
            "markdown": block_md,
            "level": block_level,
            "bbox": None,
            "table_key": None,
        }
        emitted = emit(page_no, block)
        if block_type == "caption" and pending_caption is not None:
            pending_caption["block_id"] = emitted["block_id"]
            pending_caption["block"] = emitted
        elif bind_below and last_table is not None:
            # 表题在表下方：绑定到紧邻的上一个表并回填表号/表键/题注
            draft = last_table["draft"]
            table_block = last_table["block"]
            seq = table_counters.get(page_no, 1)
            number = parsed_caption.get("table_id")
            label = parsed_caption.get("label")
            old_key = draft.get("table_key")
            new_key = table_extractor.table_key_for(
                document.document_id, page_no, seq, number
            )
            if new_key and new_key != old_key:
                draft["table_key"] = new_key
                table_block["table_key"] = new_key
            draft["table_number"] = number
            draft["table_label"] = label
            draft["caption"] = text
            draft["caption_text"] = text
            draft["caption_block_id"] = emitted["block_id"]
            table_block["table_number"] = number
            table_block["table_label"] = label
            table_block["caption"] = text
            table_block["caption_block_id"] = emitted["block_id"]
            table_block["caption_text"] = text
            emitted["table_key"] = draft["table_key"]
            last_table = None
        if block_type == "figure":
            if pending_figure_caption is not None:
                pending_figure_caption["caption_of_block_id"] = emitted["block_id"]
                pending_figure_caption = None
            pending_figure_block = emitted
        elif block_type == "caption":
            if parsed_caption:
                pending_figure_block = None
                pending_figure_caption = None
            elif pending_figure_block is not None:
                emitted["caption_of_block_id"] = pending_figure_block["block_id"]
                pending_figure_block = None
                pending_figure_caption = None
            else:
                pending_figure_caption = emitted
        elif block_type not in ("table",):
            pending_figure_block = None
            pending_figure_caption = None
        if info.get("footnotes"):
            page_footnotes.setdefault(page_no, []).extend(info["footnotes"])
        total_blocks += 1
        if info["page_break_after"]:
            flush_code()
            page += 1
            pending_caption = None
            last_table = None

    flush_code()

    # 页脚注：按引用页追加到页末（node_type=footnote；不改正文顺序）
    for page_no in sorted(page_footnotes):
        seen_refs: set[str] = set()
        for fid in page_footnotes[page_no]:
            if fid in seen_refs:
                continue
            seen_refs.add(fid)
            fn = footnotes.get(fid)
            if not fn:
                warnings.append(
                    f"docx_footnote_missing: 第 {page_no} 页引用脚注 {fid} 未找到内容"
                )
                continue
            emit(
                page_no,
                {
                    "block_type": "footnote",
                    "text": f"[{fid}] {fn['text']}",
                    "markdown": f"[^{fid}]: {fn['markdown']}",
                    "level": None,
                    "bbox": None,
                    "table_key": None,
                },
            )
            total_blocks += 1

    if total_blocks == 0 and not table_drafts:
        return failure_artifact(
            document,
            parser=DOCX_PARSER_NAME,
            parser_version=DOCX_PARSER_VERSION,
            mode="docx",
            status=ParseStatus.UNAVAILABLE.value,
            warnings=warnings
            + ["docx_empty: 文档为空，未发现可解析内容（不伪造内容）"],
            source_sha256=sha,
        )

    pages: list[ParsePage] = []
    for page_no in sorted(pages_blocks):
        blocks = pages_blocks[page_no]
        headings = [
            {
                "block_id": b["block_id"],
                "level": b.get("level"),
                "text": _one_line(b.get("text")),
            }
            for b in blocks
            if b["block_type"] in ("title", "heading") and b.get("text")
        ]
        pages.append(
            ParsePage(
                page=page_no,
                markdown=None,
                blocks=blocks,
                tables=[
                    b["table_key"] for b in blocks if b.get("table_key")
                ],
                headings=headings,
            )
        )
    page_count = max(pages_blocks) if pages_blocks else 0

    structure: dict[str, Any] = {
        "headings": [h for p in pages for h in p.headings],
        "references": None,
        "tables": table_drafts,
        "images": images_log,
        "nodes": [],
    }
    artifact = ParseArtifact(
        document_id=document.document_id,
        parser=DOCX_PARSER_NAME,
        parser_version=DOCX_PARSER_VERSION,
        schema_version=markdown_v2._schema_v2(),
        mode="docx",
        status=ParseStatus.OK.value,
        page_count=page_count,
        source_sha256=sha,
        markdown=None,
        pages=pages,
        structure=structure,
        warnings=_dedupe(warnings),
        created_at=iso_now(),
    )
    v2_result = markdown_v2.attach_markdown_v2(artifact)
    # 逐页 markdown 视图（契约 §1.1：pages[*].markdown 保持逐页视图）
    nodes_by_page: dict[int, list[dict[str, Any]]] = {}
    for node in v2_result["nodes"]:
        nodes_by_page.setdefault(int(node["page"]), []).append(node)
    for page_obj in artifact.pages:
        page_nodes = nodes_by_page.get(int(page_obj.page), [])
        page_obj.markdown = "\n\n".join(
            f'<a id="{n["anchor"]}"></a>\n{n["markdown"]}' for n in page_nodes
        )
    markdown_v2.set_parser_supports(artifact, ["markdown_v2", "table_v2", "docx"])
    return artifact


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        text = (item or "").strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


class DocxParser:
    """DOCX 解析器（`Parser` 协议实现；纯本地、不调模型）。"""

    name = DOCX_PARSER_NAME
    version = DOCX_PARSER_VERSION

    def parse(
        self,
        document: Document,
        source_path: str,
        options: ParseOptions | None = None,
    ) -> ParseArtifact:
        path = Path(str(source_path or ""))
        if not path.exists() or not path.is_file():
            return failure_artifact(
                document,
                parser=DOCX_PARSER_NAME,
                parser_version=DOCX_PARSER_VERSION,
                mode="docx",
                status=ParseStatus.ERROR.value,
                warnings=["docx_not_found: 源文件不存在或不可读"],
                source_sha256=document.source_sha256,
            )
        try:
            data = path.read_bytes()
        except OSError as exc:
            return failure_artifact(
                document,
                parser=DOCX_PARSER_NAME,
                parser_version=DOCX_PARSER_VERSION,
                mode="docx",
                status=ParseStatus.ERROR.value,
                warnings=[f"docx_read_error: 读取文件失败（{type(exc).__name__}）"],
                source_sha256=document.source_sha256,
            )
        try:
            return parse_docx_bytes(data, document=document)
        except ParserError as exc:  # pragma: no cover - 防御
            return failure_artifact(
                document,
                parser=DOCX_PARSER_NAME,
                parser_version=DOCX_PARSER_VERSION,
                mode="docx",
                status=ParseStatus.ERROR.value,
                warnings=[f"docx_parse_error: {exc.code}: {exc.message}"],
            )


__all__ = [
    "DOCX_PARSER_NAME",
    "DOCX_PARSER_VERSION",
    "DocxParser",
    "analyze_paragraph",
    "parse_docx_bytes",
    "parse_docx_table",
]
