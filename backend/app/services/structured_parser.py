"""Docling / MinerU 可选结构化解析服务（阶段1 / C1）。

契约：`docs/stage1/stage1_contract.md` §5。要点：

- **PyMuPDF 仍是默认文本层主通道**（`engine="pymupdf"`，零新依赖，复用现有
  `backend/scripts/extract_blocks.py` 的逐页切块与 OCR 兜底口径）；
- `docling` / `mineru` 是可选结构化引擎：仅在已安装且可用时启用，跑在独立虚拟环境
  子进程里（不在后端依赖表里加重型依赖、不自动下载模型）；
- 开关：`DOCWISE_STAGE1_STRUCTURED_PARSER`（默认 `false`，由 `app.config.settings`
  预置）；引擎选择 `DOCWISE_STAGE1_STRUCTURED_PARSER_ENGINE`（默认 `pymupdf`）；
- 失败/不可用如实返回 `status ∈ {ok, unavailable, unsupported, error}`，**不静默
  退回后声称用了 Docling**；调用方（A 的适配层）可继续使用 PyMuPDF 现网结果；
- 表格/公式带质量标记（`quality.trust ∈ {structured_unverified, suspect}`），
  **结构化结果永不标 verified**；
- 输出仅作可选结构化通道（表格/公式/标题层级补充），不写 `task_blocks`、不改库。
"""

from __future__ import annotations

# ruff: noqa: E501 - 内嵌子进程 runner 脚本按原样保留，不按 88 列硬折
import hashlib
import json
import os
import re
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from ..blocktypes import classify_blocks
from ..config import settings
from ..engine.paths import engine_python
from .evidence_coverage import filter_source_blocks

SCHEMA_VERSION = "stage1.parse.v1"
SUPPORTED_ENGINES = ("pymupdf", "docling", "mineru")
_BLOCK_TYPES = (
    "title",
    "heading",
    "caption",
    "body",
    "paragraph",
    "list",
    "list_item",
    "code",
    "formula",
    "figure",
    "footnote",
    "reference",
    "other",
)
_STRUCTURED_TIMEOUT_SECONDS = 240.0
_PYMUPDF_TIMEOUT_SECONDS = 600.0


def sanitize_text(value) -> str:
    """结构化解析文本清洗（通用，不针对具体文档）。

    - 孤立代理字符（U+D800–U+DFFF，无法按 UTF-8 编码）→ U+FFFD（保留占位，不删内容）；
    - C0 控制符（除 \n / \t / \r 外）与 DEL（U+007F）→ 删除（PDF 公式/版式标记常见 \x00/\x01）；
    - 其余字符（中文、希腊字母、上下标、数学符号等有效内容）原样保留。
    """
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    if not text:
        return text
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0xD800 <= code <= 0xDFFF:
            out.append("\ufffd")
        elif (code < 0x20 and ch not in "\n\t\r") or code == 0x7F:
            continue
        else:
            out.append(ch)
    return "".join(out)


def sanitize_value(value):
    """递归清洗 JSON 兼容值（str/list/tuple/dict）。"""
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, list):
        return [sanitize_value(v) for v in value]
    if isinstance(value, tuple):
        return tuple(sanitize_value(v) for v in value)
    if isinstance(value, dict):
        return {k: sanitize_value(v) for k, v in value.items()}
    return value

# ---------------------------------------------------------------------------
# 配置读取（只读 settings / 环境变量，不改 config.py）
# ---------------------------------------------------------------------------


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off", ""):
        return False
    return default


def switch_enabled() -> bool:
    """可选结构化解析总开关（默认关）。"""
    default = bool(getattr(settings, "docwise_stage1_structured_parser", False))
    return _env_bool("DOCWISE_STAGE1_STRUCTURED_PARSER", default)


def configured_engine() -> str:
    """当前配置的引擎（开关关闭时回退 pymupdf）。"""
    raw = os.environ.get("DOCWISE_STAGE1_STRUCTURED_PARSER_ENGINE")
    if raw is None:
        raw = getattr(
            settings, "docwise_stage1_structured_parser_engine", "pymupdf"
        )
    engine = (raw or "pymupdf").strip().lower()
    if engine not in SUPPORTED_ENGINES:
        return "pymupdf"
    if engine != "pymupdf" and not switch_enabled():
        return "pymupdf"
    return engine


def _python_for(engine: str) -> str | None:
    if engine == "pymupdf":
        return os.environ.get("DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON") or (
            engine_python()
        )
    if engine == "docling":
        return os.environ.get("DOCWISE_STAGE1_DOCLING_PYTHON") or os.environ.get(
            "DOCWISE_STAGE1_STRUCTURED_PARSER_DOCLING_PYTHON"
        )
    if engine == "mineru":
        return os.environ.get("DOCWISE_STAGE1_MINERU_PYTHON") or os.environ.get(
            "DOCWISE_STAGE1_STRUCTURED_PARSER_MINERU_PYTHON"
        )
    return None


# ---------------------------------------------------------------------------
# 子进程运行器（脚本内容内嵌，运行时写到临时目录；不在仓库新增脚本文件）
# ---------------------------------------------------------------------------

_RUNNER_COMMON = r'''
import json, sys, time, traceback
from pathlib import Path

def peak_rss_mb():
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            class C(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
            c = C(); c.cb = ctypes.sizeof(C)
            k = ctypes.windll.kernel32; p = ctypes.windll.psapi
            k.GetCurrentProcess.restype = wintypes.HANDLE
            p.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(C), wintypes.DWORD]
            p.GetProcessMemoryInfo.restype = wintypes.BOOL
            if p.GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb):
                return round(c.PeakWorkingSetSize / 1048576, 1)
            return None
        import resource
        u = resource.getrusage(resource.RUSAGE_SELF)
        return round(u.ru_maxrss / (1048576 if sys.platform == "darwin" else 1024), 1)
    except Exception:
        return None

def parse_pages(spec):
    return [int(x) for x in (spec or "").split(",") if x.strip()]
'''

_PYMUPDF_RUNNER = r'''
import argparse, json, os, sys, time
from pathlib import Path
sys.path.insert(0, os.environ.get("DOCWISE_PARSER_BACKEND_SCRIPTS", ""))
import fitz
import extract_blocks

def _cell_text(value):
    if value is None:
        return None
    return " ".join(str(value).split())

def page_tables(pg, page_no):
    """只取原始网格（None=被合并单元格覆盖）+ 表头候选；表头判定在后端统一做。"""
    out = []
    try:
        finder = pg.find_tables()
    except Exception:
        finder = None
    for raw in getattr(finder, "tables", []) or []:
        try:
            rows = [[_cell_text(c) for c in row] for row in (raw.extract() or [])]
        except Exception:
            continue
        if not rows or not any(any(c for c in row) for row in rows):
            continue
        header_names = None
        header_external = False
        try:
            header = getattr(raw, "header", None)
            raw_names = getattr(header, "names", None)
            if raw_names is not None:
                header_names = [_cell_text(n) for n in raw_names]
            header_external = bool(getattr(header, "external", False))
        except Exception:
            header_names, header_external = None, False
        try:
            bbox = [round(float(v), 1) for v in raw.bbox]
        except Exception:
            bbox = None
        out.append({"table_id": f"p{page_no - 1}_t{len(out)}", "bbox": bbox,
                    "raw_rows": rows, "header_names": header_names,
                    "header_external": header_external})
    return out

def block_spans(pg):
    """逐块保留 span 级字体/字号/基线信息（与 extract_blocks._page_blocks 同序）。"""
    out = []
    for block in pg.get_text("dict")["blocks"]:
        if block.get("type") != 0:
            continue
        lines = []
        spans = []
        for line in block["lines"]:
            line_text = "".join(span["text"] for span in line["spans"])
            if line_text.strip():
                lines.append(line_text)
            spans.extend(span for span in line["spans"] if span["text"].strip())
        if not lines or not spans:
            continue
        text = extract_blocks._join_lines([ln.strip() for ln in lines if ln.strip()])
        if not text:
            continue
        items = []
        for span in spans:
            origin = span.get("origin") or [0.0, 0.0]
            items.append({
                "text": span.get("text") or "",
                "font": span.get("font") or "",
                "size": round(float(span.get("size") or 0.0), 2),
                "flags": int(span.get("flags") or 0),
                "bbox": [round(float(v), 1) for v in (span.get("bbox") or [])],
                "origin_y": round(float(origin[1]), 2),
            })
        out.append(items)
    return out

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--pages", default="")
    ap.add_argument("--tables", default="0")
    a = ap.parse_args()
    t0 = time.perf_counter()
    out = {"engine": "pymupdf", "version": getattr(fitz, "VersionBind", "unknown"),
           "mode": "text-layer", "pages": [], "errors": {}, "elapsed_ms": 0, "peak_rss_mb": None}
    try:
        pages = parse_pages(a.pages)
        with fitz.open(a.input) as doc:
            total = doc.page_count
            sel = [p for p in pages if 1 <= p <= total] if pages else list(range(1, total + 1))
            rects = {}
            for p in sel:
                pg = doc.load_page(p - 1)
                rects[p] = (round(float(pg.rect.width), 1), round(float(pg.rect.height), 1))
            raw_pages = []
            any_text = False
            want_tables = a.tables == "1"
            for p in sel:
                pg = doc.load_page(p - 1)
                blocks = []
                raw_blocks = extract_blocks._page_blocks(pg, p - 1)
                span_lists = block_spans(pg)
                if len(span_lists) != len(raw_blocks):
                    span_lists = [None] * len(raw_blocks)
                for raw, spans in zip(raw_blocks, span_lists):
                    lay = raw.get("layout") or {}
                    bbox = [lay.get("x0"), lay.get("y0"), lay.get("x1"), lay.get("y1")] \
                        if all(k in lay for k in ("x0", "y0", "x1", "y1")) else None
                    blocks.append({"block_id": raw["block_id"], "text": raw["text"],
                                   "layout": lay or None, "bbox": bbox, "spans": spans})
                if blocks:
                    any_text = True
                entry = {"page": p, "width": rects[p][0], "height": rects[p][1], "blocks": blocks}
                if want_tables:
                    entry["tables"] = page_tables(pg, p)
                    entry["words"] = [
                        [round(float(w[0]), 1), round(float(w[1]), 1),
                         round(float(w[2]), 1), round(float(w[3]), 1), str(w[4])]
                        for w in pg.get_text("words")
                    ]
                raw_pages.append(entry)
            if not any_text:
                out["mode"] = "ocr"
                ocr_blocks, reason = extract_blocks._ocr_fallback(Path(a.input))
                if not ocr_blocks:
                    out["errors"]["_doc"] = reason or "OCR 未识别出文字"
                grouped = {p: [] for p in sel}
                for raw in ocr_blocks:
                    bid = raw.get("block_id") or "p0_b0"
                    try:
                        pno = int(bid.split("_")[0][1:]) + 1
                    except Exception:
                        pno = 1
                    grouped.setdefault(pno, []).append({"block_id": raw["block_id"], "text": raw["text"],
                                                         "layout": raw.get("layout"), "bbox": None})
                new_pages = []
                for p in sel:
                    item = {"page": p, "width": rects[p][0], "height": rects[p][1],
                            "blocks": grouped.get(p, [])}
                    if want_tables:
                        item["tables"] = []
                    new_pages.append(item)
                raw_pages = new_pages
            out["pages"] = raw_pages
    except Exception as exc:
        out["errors"]["_doc"] = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    out["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
    out["peak_rss_mb"] = peak_rss_mb()

    def _clean_text(value):
        text = value if isinstance(value, str) else str(value)
        buf = []
        for ch in text:
            code = ord(ch)
            if 0xD800 <= code <= 0xDFFF:
                buf.append("\ufffd")
            elif (code < 0x20 and ch not in "\n\t\r") or code == 0x7F:
                continue
            else:
                buf.append(ch)
        return "".join(buf)

    def _clean_obj(value):
        if isinstance(value, str):
            return _clean_text(value)
        if isinstance(value, list):
            return [_clean_obj(v) for v in value]
        if isinstance(value, tuple):
            return [_clean_obj(v) for v in value]
        if isinstance(value, dict):
            return {k: _clean_obj(v) for k, v in value.items()}
        return value

    out = _clean_obj(out)
    payload_text = json.dumps(out, ensure_ascii=False)
    Path(a.output).write_bytes(payload_text.encode("utf-8", errors="replace"))
    return 0 if not out["errors"].get("_doc") else 1

if __name__ == "__main__":
    sys.exit(main())
'''

_DOCLING_RUNNER = r'''
import argparse, json, sys, time, traceback
from pathlib import Path

def bbox_of(prov):
    for item in prov or []:
        box = item.get("bbox") or {}
        if box:
            return [round(float(box.get(k, 0.0)), 2) for k in ("l", "t", "r", "b")]
    return None

def table_rows(tbl):
    data = tbl.get("data") or {}
    n_rows = int(data.get("num_rows") or 0)
    n_cols = int(data.get("num_cols") or 0)
    rows = [["" for _ in range(n_cols)] for _ in range(n_rows)]
    cells = []
    for c in data.get("table_cells") or []:
        r0 = int(c.get("start_row_offset_idx", 0)); c0 = int(c.get("start_col_offset_idx", 0))
        r1 = int(c.get("end_row_offset_idx", r0 + 1)); c1 = int(c.get("end_col_offset_idx", c0 + 1))
        txt = (c.get("text") or "").strip()
        cells.append({"text": txt, "r0": r0, "c0": c0, "r1": r1, "c1": c1,
                      "column_header": bool(c.get("column_header")),
                      "row_header": bool(c.get("row_header"))})
        if 0 <= r0 < n_rows and 0 <= c0 < n_cols:
            rows[r0][c0] = txt
    return n_rows, n_cols, rows, cells

def walk_body(d):
    refs = {"#/texts/": "text", "#/tables/": "table", "#/pictures/": "picture", "#/groups/": "group"}
    def resolve(ref):
        for pre, kind in refs.items():
            if ref.startswith(pre):
                return kind, int(ref[len(pre):])
        return None, None
    texts = d.get("texts") or []; tables = d.get("tables") or []
    pictures = d.get("pictures") or []; groups = d.get("groups") or []
    out = []; seen = set()
    def visit(ref):
        if not ref or ref in seen:
            return
        seen.add(ref)
        kind, idx = resolve(ref)
        if kind == "group" and idx < len(groups):
            for ch in groups[idx].get("children") or []:
                visit(ch.get("$ref"))
        elif kind == "text" and idx < len(texts):
            out.append(("text", idx))
        elif kind == "table" and idx < len(tables):
            out.append(("table", idx))
        elif kind == "picture" and idx < len(pictures):
            out.append(("picture", idx))
    for ch in (d.get("body") or {}).get("children") or []:
        visit(ch.get("$ref"))
    return out

def kind_of(label):
    if label == "formula":
        return "formula"
    if label in ("caption", "footnote"):
        return "caption"
    if label == "section_header":
        return "heading"
    if label == "title":
        return "title"
    if label == "table":
        return "table"
    if label in ("picture", "figure"):
        return "figure"
    return "text"

def parse_page(converter, pdf_path, page_no):
    t0 = time.perf_counter()
    res = converter.convert(pdf_path, page_range=(page_no, page_no))
    raw = res.document.export_to_dict()
    pages_obj = raw.get("pages") or {}
    pg = next(iter(pages_obj.values()), {}) if pages_obj else {}
    size = pg.get("size") or {}
    width, height = size.get("width"), size.get("height")
    texts = raw.get("texts") or []; tables = raw.get("tables") or []
    pictures = raw.get("pictures") or []
    by_ref = {t.get("self_ref"): t for t in texts}
    blocks = []
    def add_text(item, idx):
        label = item.get("label") or "text"
        kind = kind_of(label)
        text = item.get("text") or ""
        item_out = {"raw_index": idx, "label": label, "kind": kind, "text": text,
                    "bbox": bbox_of(item.get("prov")), "captions": [], "table": None, "formula": None}
        if kind == "formula":
            item_out["formula"] = {"latex": text}
        blocks.append(item_out)
    for kind, idx in walk_body(raw):
        if kind == "text":
            add_text(texts[idx], idx)
        elif kind == "table":
            tb = tables[idx]
            n_rows, n_cols, rows, cells = table_rows(tb)
            caps = []
            for cref in tb.get("captions") or []:
                ct = by_ref.get(cref.get("$ref"))
                if ct:
                    caps.append(ct.get("text") or "")
            md = "\n".join("| " + " | ".join(c.replace("|", "\\|") for c in row) + " |" for row in rows)
            blocks.append({"raw_index": idx, "label": tb.get("label") or "table", "kind": "table",
                           "text": md, "bbox": bbox_of(tb.get("prov")), "captions": caps,
                           "table": {"n_rows": n_rows, "n_cols": n_cols, "rows": rows,
                                     "cells": cells, "markdown": md}, "formula": None})
        elif kind == "picture":
            pb = pictures[idx]
            caps = []
            for cref in pb.get("captions") or []:
                ct = by_ref.get(cref.get("$ref"))
                if ct:
                    caps.append(ct.get("text") or "")
            blocks.append({"raw_index": idx, "label": pb.get("label") or "picture", "kind": "figure",
                           "text": " ".join(caps), "bbox": bbox_of(pb.get("prov")), "captions": caps,
                           "table": None, "formula": None})
    if height:
        ph = float(height)
        for b in blocks:
            bb = b.get("bbox")
            if bb and bb[1] > bb[3]:
                b["bbox"] = [bb[0], round(ph - bb[1], 2), bb[2], round(ph - bb[3], 2)]
    return {"page": page_no, "width": round(float(width), 1) if width else None,
            "height": round(float(height), 1) if height else None, "blocks": blocks,
            "elapsed_ms": int((time.perf_counter() - t0) * 1000)}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True); ap.add_argument("--output", required=True)
    ap.add_argument("--pages", default="")
    a = ap.parse_args()
    t0 = time.perf_counter()
    out = {"engine": "docling", "version": None, "mode": "structured", "pages": [],
           "errors": {}, "elapsed_ms": 0, "peak_rss_mb": None}
    try:
        import docling
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption
        out["version"] = getattr(docling, "__version__", None) or "unknown"
        opts = PdfPipelineOptions()
        opts.do_ocr = False
        opts.ocr_options.force_full_page_ocr = False
        opts.do_table_structure = True
        opts.table_structure_options.do_cell_matching = True
        opts.do_formula_enrichment = True
        opts.do_code_enrichment = False
        opts.do_picture_classification = False
        opts.do_picture_description = False
        opts.do_chart_extraction = False
        opts.generate_page_images = False
        opts.generate_picture_images = False
        opts.enable_remote_services = False
        opts.allow_external_plugins = False
        converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})
        pages = parse_pages(a.pages) or [1]
        for p in pages:
            try:
                out["pages"].append(parse_page(converter, a.input, p))
            except Exception as exc:
                out["errors"][str(p)] = f"{type(exc).__name__}: {exc}"
                traceback.print_exc()
    except Exception as exc:
        out["errors"]["_doc"] = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    out["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
    out["peak_rss_mb"] = peak_rss_mb()
    Path(a.output).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return 0 if not out["errors"].get("_doc") else 1

if __name__ == "__main__":
    sys.exit(main())
'''

_MINERU_RUNNER = r'''
import argparse, json, re, sys, time, traceback
from html.parser import HTMLParser
from pathlib import Path

class TableHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []; self._row = None; self._cell = None
    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append("".join(self._cell).strip()); self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row); self._row = None
    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

def html_rows(html):
    p = TableHTML(); p.feed(html or "")
    rows = p.rows; n_cols = max((len(r) for r in rows), default=0)
    for r in rows:
        r.extend([""] * (n_cols - len(r)))
    return rows, n_cols

def flatten(content, inline):
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for item in content:
        if isinstance(item, str):
            parts.append(item); continue
        ctype = item.get("type"); inner = item.get("content")
        if ctype in ("equation_inline", "equation_block"):
            if isinstance(inner, str):
                inline.append(inner)
                parts.append((" $" + inner + "$ ") if ctype == "equation_inline" else (" $$" + inner + "$$ "))
            else:
                parts.append(flatten(inner, inline))
        elif ctype == "text":
            parts.append(inner if isinstance(inner, str) else flatten(inner, inline))
        elif ctype in ("image", "figure"):
            parts.append("")
        else:
            parts.append(flatten(inner, inline) if inner is not None else "")
    return "".join(parts)

KIND_MAP = {"paragraph_title": "heading", "title": "title", "header": "header", "footer": "footer",
            "page_number": "page_number", "figure": "figure", "image": "figure", "caption": "caption",
            "list": "list", "list_item": "list_item", "table_caption": "caption",
            "figure_caption": "caption", "footnote": "footnote", "endnote": "footnote",
            "code": "code", "code_block": "code",
            "equation": "formula", "formula": "formula", "table": "table"}

def parse_page(parser, pdf_path, page_no):
    t0 = time.perf_counter()
    res = parser.parse(pdf_path, page_range=str(page_no))
    raw = res.to_dict()
    pages = raw.get("pages") or []
    pg = pages[0] if pages else {"blocks": []}
    blocks = []
    for raw_index, blk in enumerate(pg.get("blocks") or []):
        btype = blk.get("type") or "text"
        kind = KIND_MAP.get(btype, "text")
        bbox = blk.get("bbox")
        content = blk.get("content")
        item = {"raw_index": raw_index, "label": btype, "kind": kind, "text": "",
                "bbox": bbox, "captions": [], "table": None, "formula": None}
        if kind == "formula":
            latex = content if isinstance(content, str) else flatten(content, [])
            item["text"] = latex; item["formula"] = {"latex": latex}
        elif kind == "table":
            caps = []; htmls = []
            for part in content or []:
                if not isinstance(part, dict):
                    continue
                pt = part.get("type")
                if pt == "table_caption":
                    caps.append(flatten(part.get("content"), []).strip())
                elif pt == "table_body":
                    body = part.get("content")
                    htmls.append(body if isinstance(body, str) else flatten(body, []))
            html = "\n".join(htmls)
            rows, n_cols = html_rows(html)
            md = "\n".join("| " + " | ".join((c or "").replace("|", "\\|") for c in row) + " |" for row in rows)
            item["captions"] = caps; item["text"] = md
            item["table"] = {"n_rows": len(rows), "n_cols": n_cols, "rows": rows,
                             "cells": [], "markdown": md}
        else:
            inline = []
            text = flatten(content, inline).strip()
            item["text"] = re.sub(r"data:image/[^;)\"']+;base64,[A-Za-z0-9+/=]+",
                                  "data:image/<omitted>;base64,<omitted>", text)
        blocks.append(item)
    return {"page": page_no, "bbox_space": "normalized", "width": None, "height": None,
            "blocks": blocks, "elapsed_ms": int((time.perf_counter() - t0) * 1000)}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True); ap.add_argument("--output", required=True)
    ap.add_argument("--pages", default=""); ap.add_argument("--tier", default="basic")
    a = ap.parse_args()
    t0 = time.perf_counter()
    out = {"engine": "mineru", "version": None, "mode": "structured", "pages": [],
           "errors": {}, "elapsed_ms": 0, "peak_rss_mb": None}
    try:
        import importlib.metadata
        import mineru
        from mineru.parser import MinerUParser
        try:
            out["version"] = importlib.metadata.version("mineru")
        except Exception:
            out["version"] = getattr(mineru, "__version__", None) or "unknown"
        parser = MinerUParser(tier=a.tier, parse_mode="auto", image_analysis=False)
        for p in (parse_pages(a.pages) or [1]):
            try:
                out["pages"].append(parse_page(parser, a.input, p))
            except Exception as exc:
                out["errors"][str(p)] = f"{type(exc).__name__}: {exc}"
                traceback.print_exc()
    except Exception as exc:
        out["errors"]["_doc"] = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    out["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
    out["peak_rss_mb"] = peak_rss_mb()
    Path(a.output).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return 0 if not out["errors"].get("_doc") else 1

if __name__ == "__main__":
    sys.exit(main())
'''


_SIZES_RUNNER = r'''
import argparse, json, sys
from pathlib import Path

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True); ap.add_argument("--output", required=True)
    ap.add_argument("--pages", default="")
    a = ap.parse_args()
    out = {"sizes": {}, "error": None}
    try:
        import fitz
        with fitz.open(a.input) as doc:
            for p in [int(x) for x in a.pages.split(",") if x.strip()]:
                if 1 <= p <= doc.page_count:
                    r = doc.load_page(p - 1).rect
                    out["sizes"][str(p)] = [round(float(r.width), 1), round(float(r.height), 1)]
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    Path(a.output).write_text(json.dumps(out), encoding="utf-8")

if __name__ == "__main__":
    main()
'''


def _page_sizes(pdf_path: Path, page_nos: list[int]) -> dict[int, tuple]:
    """用 PyMuPDF 子进程取页尺寸（MinerU 的 0–1 归一化 bbox 需要换算成点）。"""
    python = _python_for("pymupdf")
    if not python or not Path(python).exists() or not page_nos:
        return {}
    with tempfile.TemporaryDirectory(prefix="docwise_sizes_") as tmp:
        runner = Path(tmp) / "sizes.py"
        out = Path(tmp) / "sizes.json"
        runner.write_text(_SIZES_RUNNER, encoding="utf-8")
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        try:
            subprocess.run(
                [
                    python,
                    str(runner),
                    "--input",
                    str(pdf_path),
                    "--output",
                    str(out),
                    "--pages",
                    ",".join(str(p) for p in page_nos),
                ],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=60,
                check=False,
            )
            data = json.loads(out.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 取不到尺寸就不换算，绝不编坐标
            return {}
    return {
        int(k): (v[0], v[1]) for k, v in (data.get("sizes") or {}).items()
    }


class _ParseFailure(RuntimeError):
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind  # "unavailable" | "error"
        self.message = message


def _runner_code(engine: str) -> str:
    body = {
        "pymupdf": _PYMUPDF_RUNNER,
        "docling": _DOCLING_RUNNER,
        "mineru": _MINERU_RUNNER,
    }[engine]
    return _RUNNER_COMMON + "\n" + body


def _run_engine(
    engine: str,
    pdf_path: Path,
    pages: list[int] | None,
    python: str,
    extract_tables: bool = False,
) -> dict:
    """把内嵌 runner 写到临时目录并执行；返回 runner 的 JSON。"""
    script = _runner_code(engine)
    page_arg = ",".join(str(p) for p in pages) if pages else ""
    timeout = (
        _PYMUPDF_TIMEOUT_SECONDS
        if engine == "pymupdf"
        else _STRUCTURED_TIMEOUT_SECONDS * max(1, len(pages) if pages else 1)
    )
    with tempfile.TemporaryDirectory(prefix="docwise_parse_") as tmp:
        tmp_dir = Path(tmp)
        runner_path = tmp_dir / "runner.py"
        out_path = tmp_dir / "result.json"
        runner_path.write_text(script, encoding="utf-8")
        cmd = [
            python,
            str(runner_path),
            "--input",
            str(pdf_path),
            "--output",
            str(out_path),
        ]
        if page_arg:
            cmd.extend(["--pages", page_arg])
        if extract_tables and engine == "pymupdf":
            cmd.extend(["--tables", "1"])
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["DOCWISE_PARSER_BACKEND_SCRIPTS"] = str(
            Path(__file__).resolve().parents[2] / "scripts"
        )
        if engine == "docling":
            env.setdefault("HF_HUB_OFFLINE", "1")
            env.setdefault("TRANSFORMERS_OFFLINE", "1")
        try:
            proc = subprocess.run(
                cmd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise _ParseFailure(
                "error", f"{engine} 解析超时（>{timeout:.0f}s）"
            ) from exc
        except OSError as exc:
            raise _ParseFailure("unavailable", f"无法启动 {engine} 子进程：{exc}") from exc
        output = (proc.stdout or b"").decode("utf-8", errors="replace")
        if not out_path.exists():
            tail = output[-400:].strip()
            kind = "unavailable" if "No module named" in tail else "error"
            raise _ParseFailure(
                kind, f"{engine} 未产出结果（退出码 {proc.returncode}）：{tail}"
            )
        try:
            payload = json.loads(out_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise _ParseFailure("error", f"{engine} 结果不是合法 JSON：{exc}") from exc
    if not isinstance(payload, dict):
        raise _ParseFailure("error", f"{engine} 结果不是 JSON 对象")
    doc_error = (payload.get("errors") or {}).get("_doc")
    if doc_error:
        kind = (
            "unavailable"
            if any(
                token in doc_error
                for token in ("ModuleNotFoundError", "ImportError", "ProxyError")
            )
            else "error"
        )
        raise _ParseFailure(kind, f"{engine} 引擎报错：{doc_error}")
    return payload


# ---------------------------------------------------------------------------
# 质量检查（浅层、可解释；永不产出 verified）
# ---------------------------------------------------------------------------

_NUM_CELL_RE = re.compile(r"^[+-]?[\d,]+(?:\.\d+)?(?:\s*[%％])?$|^[+-]?\.\d+$")


def _is_numeric_cell(text: str) -> bool:
    cleaned = text.replace("−", "-").replace("–", "-").strip()
    if not cleaned or cleaned.lower() in ("-", "—", "–", "n/a", "na", "null"):
        return False
    return bool(_NUM_CELL_RE.match(cleaned))


def _check_table(rows) -> dict:
    """检查表格网格：返回 `{n_rows, n_cols, quality}`。"""
    if not isinstance(rows, list):
        rows = []
    grid: list[list[str]] = []
    for row in rows:
        if isinstance(row, list):
            grid.append(["" if c is None else str(c).strip() for c in row])
        elif row is None:
            grid.append([])
        else:
            grid.append([str(row).strip()])
    n_rows = len(grid)
    n_cols = max((len(r) for r in grid), default=0)
    issues: list[str] = []
    if n_rows == 0 or n_cols == 0:
        return {
            "n_rows": n_rows,
            "n_cols": n_cols,
            "quality": {"trust": "suspect", "issues": ["empty_table"]},
        }
    if n_cols == 1 and n_rows >= 3:
        issues.append("single_column")
    for r, row in enumerate(grid):
        if len(row) != n_cols:
            if "ragged_rows" not in issues:
                issues.append("ragged_rows")
            issues.append(
                "header_missing_cells" if r == 0 else f"missing_cells_row:{r}"
            )
        if r > 0 and n_cols > 1 and all(not c for c in row):
            issues.append(f"empty_row:{r}")
    for c in range(n_cols):
        column = [grid[r][c] if c < len(grid[r]) else "" for r in range(n_rows)]
        if all(not cell for cell in column):
            issues.append(f"empty_column:{c}")
            continue
        body = column[1:] if n_rows > 1 else column
        non_empty = [cell for cell in body if cell]
        if len(non_empty) >= 4:
            numeric = sum(1 for cell in non_empty if _is_numeric_cell(cell))
            outliers = [
                cell
                for cell in non_empty
                if not _is_numeric_cell(cell) and len(cell) >= 12
            ]
            if numeric / len(non_empty) >= 0.6 and outliers:
                issues.append(f"numeric_column_outlier:{c}")
    if n_rows >= 2 and n_cols >= 2:
        header = [cell for cell in grid[0] if cell]
        if len(header) != len(set(header)):
            issues.append("duplicate_header")
    return {
        "n_rows": n_rows,
        "n_cols": n_cols,
        "quality": {
            "trust": "suspect" if issues else "structured_unverified",
            "issues": issues,
        },
    }


def _check_formula(latex: str | None) -> dict:
    text = (latex or "").strip()
    issues: list[str] = []
    if not text:
        issues.append("empty_formula")
    else:
        if text.count("{") != text.count("}"):
            issues.append("unbalanced_braces")
        if text.count("$") % 2 != 0:
            issues.append("unbalanced_dollar")
        if len(text) > 2000:
            issues.append("formula_too_long")
    return {
        "latex": text,
        "quality": {
            "trust": "suspect" if issues else "structured_unverified",
            "issues": issues,
        },
    }


def _check_bbox(bbox, width, height) -> list[str]:
    if bbox is None:
        return []
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return ["bbox_invalid"]
    try:
        x0, y0, x1, y1 = (float(v) for v in bbox)
    except (TypeError, ValueError):
        return ["bbox_invalid"]
    issues: list[str] = []
    if x1 < x0 or y1 < y0:
        issues.append("bbox_inverted")
    tol = 1.0
    if x0 < -tol or y0 < -tol:
        issues.append("bbox_out_of_page")
    elif width and x1 > float(width) + tol:
        issues.append("bbox_out_of_page")
    elif height and y1 > float(height) + tol:
        issues.append("bbox_out_of_page")
    return issues


_DROPPED_LABELS = {
    "header",
    "footer",
    "page_header",
    "page_footer",
    "page_number",
    "page-number",
}
_FOOTNOTE_LABELS = {"footnote", "endnote"}
_FIGURE_LABELS = {"figure", "picture", "image"}
_LIST_LABELS = {"list", "list_item", "list-item"}
_CODE_LABELS = {"code", "code_block", "codeblock"}


def _map_block_type(label: str | None, kind: str | None) -> str | None:
    """结构化引擎块类型映射；返回 None 表示页眉/页脚/页码（不进入正文）。"""
    label = (label or "").strip().lower()
    kind = (kind or "").strip().lower()
    if label in _DROPPED_LABELS or kind in ("header", "footer", "page_number"):
        return None
    if label in _FOOTNOTE_LABELS or kind == "footnote":
        return "footnote"
    if kind == "title" or label == "title":
        return "title"
    if kind == "heading" or label in ("section_header", "paragraph_title"):
        return "heading"
    if label in ("table_caption", "figure_caption", "caption"):
        return "caption"
    if label in _FIGURE_LABELS or kind == "figure":
        return "figure"
    if label in _LIST_LABELS or kind in ("list", "list_item"):
        return "list_item"
    if label in _CODE_LABELS or kind == "code":
        return "code"
    if kind == "caption":
        return "caption"
    return "body"


# ---------------------------------------------------------------------------
# 归一化：runner 原始输出 → 契约 ParseResult 的 pages
# ---------------------------------------------------------------------------


def _block_inside_table(bbox, table_bbox, ratio: float = 0.5) -> bool:
    """文字块是否落在表格区域内（面积重叠 ≥ ratio 或块中心在表内）。"""
    if not bbox or not table_bbox:
        return False
    try:
        bx0, by0, bx1, by1 = (float(v) for v in bbox)
        tx0, ty0, tx1, ty1 = (float(v) for v in table_bbox)
    except (TypeError, ValueError):
        return False
    bw, bh = bx1 - bx0, by1 - by0
    if bw <= 0 or bh <= 0:
        return False
    ix = max(0.0, min(bx1, tx1) - max(bx0, tx0))
    iy = max(0.0, min(by1, ty1) - max(by0, ty0))
    if (ix * iy) / (bw * bh) >= ratio:
        return True
    cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2
    return tx0 <= cx <= tx1 and ty0 <= cy <= ty1


# ---------------------------------------------------------------------------
# 表格网格归一化（W2-C1：多行表头 / 合并单元格 / 质量检查；纯函数可单测）
# ---------------------------------------------------------------------------


def _grid_text(value) -> str:
    if value is None:
        return ""
    return " ".join(sanitize_text(value).split())


def _row_has_numeric(row) -> bool:
    return any(_is_numeric_cell(_grid_text(c)) for c in row if _grid_text(c))


def _row_header_like(row) -> bool:
    """表头候选行：无数字、单元格短、至少一半列非空。"""
    cells = [_grid_text(c) for c in row if _grid_text(c)]
    if not cells:
        return False
    if any(_is_numeric_cell(c) for c in cells):
        return False
    if any(len(c) > 32 for c in cells):
        return False
    return len(cells) * 2 >= max(len(row), 1)


def _fill_merged_grid(raw_rows) -> tuple[list[list[str]], int]:
    """把 PyMuPDF 的 None（被合并单元格覆盖）向左/向上补成合并值；空串保留。"""
    grid: list[list[str | None]] = []
    for row in raw_rows or []:
        if isinstance(row, (list, tuple)):
            grid.append([None if c is None else _grid_text(c) for c in row])
        elif row is None:
            grid.append([])
        else:
            grid.append([_grid_text(row)])
    if not grid:
        return [], 0
    width = max(len(r) for r in grid)
    filled = 0
    for r, row in enumerate(grid):
        if len(row) < width:
            row.extend([""] * (width - len(row)))
        for c in range(width):
            if row[c] is not None:
                continue
            left = row[c - 1] if c > 0 else None
            above = grid[r - 1][c] if r > 0 else None
            if left:
                row[c] = left
                filled += 1
            elif above:
                row[c] = above
                filled += 1
            else:
                row[c] = ""
    return [[str(c) for c in row] for row in grid], filled


def _strip_repeated_header_rows(header_rows, rows):
    """去掉数据区里重复出现的表头行（不把整张表清空）。"""
    if not header_rows or not rows:
        return rows, 0
    hdr_len = len(header_rows)
    out = []
    removed = 0
    i = 0
    while i < len(rows):
        if rows[i : i + hdr_len] == header_rows:
            removed += hdr_len
            i += hdr_len
            continue
        if rows[i] == header_rows[-1]:
            removed += 1
            i += 1
            continue
        out.append(rows[i])
        i += 1
    if removed and not out:
        return rows, 0
    return out, removed


def table_markdown_from_rows(header_rows, rows) -> str:
    """由表头/数据行生成表格 Markdown；无表头时不加分隔行（不伪造表头）。"""
    def line(cells):
        return "| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |"

    header_rows = [[_grid_text(c) for c in row] for row in (header_rows or [])]
    rows = [[_grid_text(c) for c in row] for row in (rows or [])]
    out = []
    if header_rows:
        for hr in header_rows:
            out.append(line(hr))
        width = max(len(hr) for hr in header_rows)
        out.append("| " + " | ".join("---" for _ in range(width)) + " |")
    for row in rows:
        out.append(line(row))
    return "\n".join(out)


def table_quality(
    header_rows, rows, *, extra_issues=None, merged_cells_filled: int = 0
) -> dict:
    """增强质量检查：在 `_check_table` 基础上补表头/表体结构问题（不编造表头）。"""
    header_rows = [[_grid_text(c) for c in row] for row in (header_rows or [])]
    rows = [[_grid_text(c) for c in row] for row in (rows or [])]
    check = _check_table(header_rows + rows)
    issues = list(check["quality"]["issues"])
    if merged_cells_filled and "duplicate_header" in issues:
        # 合并表头展开后同名列会重复出现，这是结构事实，不算可疑
        issues = [issue for issue in issues if issue != "duplicate_header"]

    def add(issue: str) -> None:
        if issue and issue not in issues:
            issues.append(issue)

    for issue in extra_issues or []:
        add(issue)
    n_cols = max([len(r) for r in header_rows + rows] or [0])
    if header_rows:
        if not rows:
            add("no_data_rows")
        if any(len(r) != n_cols for r in header_rows):
            add("ragged_header_rows")
        if any(not c for c in header_rows[-1]):
            add("empty_header_cells")
    if rows and any(len(r) != n_cols for r in rows):
        add("ragged_rows")
    return {
        "trust": "suspect" if issues else "structured_unverified",
        "issues": issues,
    }


def detect_table_header_rows(rows) -> tuple[list[list[str]], list[list[str]]]:
    """无显式表头信息时的保守表头识别；判不出来返回 `([], rows)`，不编造。"""
    grid = [
        [_grid_text(c) for c in row]
        for row in (rows or [])
        if isinstance(row, (list, tuple))
    ]
    if not grid:
        return [], []
    first = grid[0]
    non_empty = [c for c in first if c]
    numeric = sum(1 for c in non_empty if _is_numeric_cell(c))
    if not non_empty or numeric * 2 >= len(non_empty):
        return [], grid
    if len(grid) < 2 or not _row_header_like(first):
        return [], grid
    header_count = 1
    while header_count < len(grid) and _row_header_like(grid[header_count]):
        header_count += 1
    if header_count >= len(grid) or not _row_has_numeric(grid[header_count]):
        return [], grid
    return grid[:header_count], grid[header_count:]


def extend_table_header_rows(header_rows, rows):
    """已有表头时，把紧随其后、无数字且后面有数字行的连续短行并入表头。"""
    header_rows = [[_grid_text(c) for c in row] for row in (header_rows or [])]
    rows = [[_grid_text(c) for c in row] for row in (rows or [])]
    if not header_rows:
        return header_rows, rows
    while len(rows) >= 2 and _row_header_like(rows[0]):
        nxt = 1
        while nxt < len(rows) and _row_header_like(rows[nxt]):
            nxt += 1
        if nxt < len(rows) and _row_has_numeric(rows[nxt]):
            header_rows.extend(rows[:nxt])
            rows = rows[nxt:]
        break
    return header_rows, rows


def normalize_table_grid(
    raw_rows, header_names=None, header_external: bool = False
) -> dict:
    """PyMuPDF 原始网格 → 归一化 `{header_rows, rows, markdown, quality, ...}`。

    - `None` 单元格是合并单元格覆盖标记：先向左/向上补成合并值；
    - 表头判定保守：首行数字占比 ≥ 一半 → 当数据行（`header_rows=[]`，不伪造）；
    - 多行表头：表头行之后连续的「无数字、短标签」行，且后面紧跟数字数据行时才并入表头；
    - 数据区重复出现的表头行会被去掉并记 `repeated_header_row`；
    - 缺表头/缺表头单元格/无数据行/行列不齐都记入 `quality.issues`（trust 降 `suspect`）。
    """
    raw = []
    for row in raw_rows or []:
        if isinstance(row, (list, tuple)):
            raw.append(list(row))
        elif row is None:
            raw.append([])
        else:
            raw.append([row])
    grid, merged_filled = _fill_merged_grid(raw)
    issues: list[str] = []
    if not grid:
        return {
            "header_rows": [],
            "rows": [],
            "n_rows": 0,
            "n_cols": 0,
            "merged_cells_filled": 0,
            "header_source": "none",
            "issues": ["empty_table"],
            "quality": {"trust": "suspect", "issues": ["empty_table"]},
            "markdown": "",
        }
    width = max(len(r) for r in grid)
    if not any(c for row in grid for c in row):
        return {
            "header_rows": [],
            "rows": [],
            "n_rows": 0,
            "n_cols": 0,
            "merged_cells_filled": merged_filled,
            "header_source": "none",
            "issues": ["empty_table"],
            "quality": {"trust": "suspect", "issues": ["empty_table"]},
            "markdown": "",
        }
    if any(len(r) != width for r in raw):
        issues.append("ragged_rows")
    grid = [r + [""] * (width - len(r)) for r in grid]

    names = [_grid_text(n) if n is not None else None for n in (header_names or [])]
    names_filled = None
    if header_names is not None and any((n or "").strip() for n in names):
        filled_names, _ = _fill_merged_grid([names])
        names_filled = filled_names[0] if filled_names else []
        if len(names_filled) != width:
            issues.append("ragged_header_rows")
        if len(names_filled) < width:
            names_filled += [""] * (width - len(names_filled))
        names_filled = names_filled[:width]

    header_rows: list[list[str]] = []
    rows: list[list[str]] = grid
    header_source = "none"
    first = grid[0]
    non_empty = [c for c in first if c]
    numeric = sum(1 for c in non_empty if _is_numeric_cell(c))
    if names_filled is not None and header_external:
        header_rows = [names_filled]
        header_source = "external"
    elif names_filled is not None:
        if non_empty and numeric * 2 < len(non_empty):
            header_rows = [names_filled if any(names_filled) else first]
            header_source = "detected"
            rows = grid[1:]
        else:
            header_source = "rejected_numeric_first_row"
    elif (
        len(grid) >= 2
        and non_empty
        and numeric * 2 < len(non_empty)
        and _row_header_like(first)
    ):
        hr, rr = detect_table_header_rows(grid)
        if hr:
            header_rows = hr
            header_source = "heuristic"
            rows = rr

    # 多行表头扩展（仅当表头已成立且不是外部表头；后续必须存在数字数据行）
    if header_rows and header_source != "external":
        header_rows, rows = extend_table_header_rows(header_rows, rows)

    rows, removed = _strip_repeated_header_rows(header_rows, rows)
    if removed:
        issues.append("repeated_header_row")
    quality = table_quality(
        header_rows, rows, extra_issues=issues, merged_cells_filled=merged_filled
    )
    n_cols = max([len(r) for r in header_rows + rows] or [0])
    return {
        "header_rows": header_rows,
        "rows": rows,
        "n_rows": len(rows),
        "n_cols": n_cols,
        "merged_cells_filled": merged_filled,
        "header_source": header_source,
        "issues": list(quality["issues"]),
        "quality": quality,
        "markdown": table_markdown_from_rows(header_rows, rows),
    }


def _normalize_pymupdf_tables(
    raw_tables, page_no: int, width, height
) -> tuple[list[dict], list[str]]:
    """PyMuPDF find_tables 原始结果 → 与结构化引擎同形状的 TableRef。"""
    tables: list[dict] = []
    warnings: list[str] = []
    for idx, rt in enumerate(raw_tables or []):
        if not isinstance(rt, dict):
            continue
        grid: dict | None = None
        if "raw_rows" in rt or "header_names" in rt:
            grid = normalize_table_grid(
                rt.get("raw_rows"),
                rt.get("header_names"),
                bool(rt.get("header_external")),
            )
            header_rows = grid["header_rows"]
            rows = grid["rows"]
            quality = grid["quality"]
            markdown = grid["markdown"]
        else:
            # 兼容 W1 已归一化形状（header_rows / rows 直接给出）
            header_rows = [
                [_grid_text(c) for c in row] for row in (rt.get("header_rows") or [])
            ]
            rows = [[_grid_text(c) for c in row] for row in (rt.get("rows") or [])]
            if not header_rows and not rows:
                continue
            quality = table_quality(header_rows, rows)
            markdown = rt.get("markdown") or table_markdown_from_rows(
                header_rows, rows
            )
        if not header_rows and not rows:
            continue
        bbox = rt.get("bbox")
        if bbox is not None:
            try:
                bbox = [float(v) for v in bbox]
            except (TypeError, ValueError):
                bbox = None
        for issue in _check_bbox(bbox, width, height):
            warnings.append(f"第 {page_no} 页表格 {idx} 坐标异常：{issue}")
        table_id = rt.get("table_id") or f"p{page_no - 1}_t{idx}"
        n_cols = max([len(r) for r in header_rows + rows] or [0])
        ref = {
            "task_id": None,
            "page": page_no,
            "table_id": table_id,
            "block_id": table_id,
            "bbox": bbox,
            "caption_block_id": None,
            "markdown": markdown,
            "n_rows": len(rows),
            "n_cols": n_cols,
            "rows": rows,
            "header_rows": header_rows,
            "cells": [],
            "raw_text": None,
            "source": "pymupdf",
            "evidence_status": "unverified",
            "quality": quality,
        }
        if grid is not None:
            ref["header_source"] = grid["header_source"]
            ref["merged_cells_filled"] = grid["merged_cells_filled"]
        tables.append(ref)
        if quality["issues"]:
            warnings.append(
                f"第 {page_no} 页表格 {table_id} 可疑："
                + ",".join(quality["issues"])
            )
    return tables, warnings


_LIST_BULLET_RE = re.compile(r"^\s*(?:[-*•·▪◦]\s+)")
_LIST_NUMBER_RE = re.compile(r"^\s*(?:\d{1,2}[.)、]\s+|[（(]\d{1,2}[）)]\s*)")
_FOOTNOTE_START_RE = re.compile(
    r"^\s*(?:\[\d{1,3}\]|\d{1,2}[.)]\s+|[¹²³⁴⁵⁶⁷⁸⁹⁰*†‡§])\s*\S"
)
_FOOTNOTE_SKIP_PREFIXES = ("参考文献", "references", "bibliography")


def _looks_like_list_text(text: str | None) -> bool:
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    if not lines:
        return False
    if len(lines) >= 2 and all(
        _LIST_BULLET_RE.match(line) or _LIST_NUMBER_RE.match(line)
        for line in lines
    ):
        return True
    return len(lines) == 1 and bool(_LIST_BULLET_RE.match(lines[0]))


def _looks_like_footnote_text(
    text: str | None, layout: dict | None, body_unit_h: float | None
) -> bool:
    raw = str(text or "").strip()
    if not raw or len(raw) > 350:
        return False
    if raw.lower().startswith(_FOOTNOTE_SKIP_PREFIXES):
        return False
    if not _FOOTNOTE_START_RE.match(raw):
        return False
    if not isinstance(layout, dict):
        return False
    try:
        y0 = float(layout.get("y0"))
        page_h = float(layout.get("page_h") or 0)
        unit_h = float(layout.get("unit_h") or 0)
    except (TypeError, ValueError):
        return False
    if page_h <= 0 or y0 < 0.80 * page_h:
        return False
    if body_unit_h and unit_h and unit_h > body_unit_h * 0.95:
        return False
    return True


def _reorder_two_column_items(
    items: list[dict], width: float | None, *, is_ocr: bool
) -> list[dict]:
    """双栏页阅读顺序重排：左栏自上而下 → 右栏自上而下；通栏块作为分带边界。

    只在版面信号明确（左右各 ≥2 块且纵向有重叠）时重排，否则原样返回。
    """
    if is_ocr or not width or width <= 0 or len(items) < 4:
        return items
    width = float(width)
    mid = width / 2.0
    tol = max(6.0, 0.03 * width)
    coords: list[tuple[dict, float, float, float, float, int]] = []
    for idx, item in enumerate(items):
        layout = item.get("layout")
        if not isinstance(layout, dict):
            return items
        try:
            x0 = float(layout.get("x0"))
            y0 = float(layout.get("y0"))
            x1 = float(layout.get("x1"))
            y1 = float(layout.get("y1"))
        except (TypeError, ValueError):
            return items
        coords.append((item, x0, y0, x1, y1, idx))
    left = [c for c in coords if c[3] <= mid + tol and not (c[1] < mid - tol and c[3] > mid + tol)]
    right = [c for c in coords if c[1] >= mid - tol and c not in left]
    full = [c for c in coords if c[1] < mid - tol and c[3] > mid + tol]
    if len(left) < 2 or len(right) < 2:
        return items
    left_y0 = min(c[2] for c in left)
    left_y1 = max(c[4] for c in left)
    right_y0 = min(c[2] for c in right)
    right_y1 = max(c[4] for c in right)
    if min(left_y1, right_y1) - max(left_y0, right_y0) <= 0:
        return items
    full_sorted = sorted(full, key=lambda c: (c[2], c[1], c[5]))
    bands: list[list[tuple]] = [[] for _ in range(len(full_sorted) + 1)]
    for c in left + right:
        center_y = (c[2] + c[4]) / 2.0
        band = sum(1 for f in full_sorted if (f[2] + f[4]) / 2.0 <= center_y)
        bands[band].append(c)
    # 确认是双栏后才写 column provenance（左栏 0 / 右栏 1；通栏块 None）
    for item, *_rest in left:
        item["column"] = 0
    for item, *_rest in right:
        item["column"] = 1
    for item, *_rest in full:
        item["column"] = None
    out: list[dict] = []
    for k in range(len(full_sorted) + 1):
        seg = bands[k]
        if seg:
            seg_left = sorted(
                [c for c in seg if c in left], key=lambda c: (c[2], c[1], c[5])
            )
            seg_right = sorted(
                [c for c in seg if c in right], key=lambda c: (c[2], c[1], c[5])
            )
            if seg_left and seg_right:
                out.extend(c[0] for c in seg_left)
                out.extend(c[0] for c in seg_right)
            else:
                out.extend(c[0] for c in sorted(seg, key=lambda c: (c[2], c[1], c[5])))
        if k < len(full_sorted):
            out.append(full_sorted[k][0])
    return out



# ---------------------------------------------------------------------------
# W4.7：公式保真（span 级字体/上下标 → LaTeX）与无框线文字表格重建
# ---------------------------------------------------------------------------

_MATH_FONT_RE = re.compile(
    r"(CMMI|CMSY|CMEX|MSBM|MSAM|MTMI|MTSY|MTEX|STIX|Euclid|Symbol|CambriaMath|"
    r"LatinModernMath|LMMath|XITS|Asana|DejaVuMath)",
    re.IGNORECASE,
)
_GREEK_LATEX = {
    "α": r"\alpha", "β": r"\beta", "γ": r"\gamma", "δ": r"\delta",
    "ε": r"\epsilon", "ϵ": r"\epsilon", "ζ": r"\zeta", "η": r"\eta",
    "θ": r"\theta", "ϑ": r"\vartheta", "ι": r"\iota", "κ": r"\kappa",
    "λ": r"\lambda", "μ": r"\mu", "ν": r"\nu", "ξ": r"\xi",
    "π": r"\pi", "ρ": r"\rho", "σ": r"\sigma", "ς": r"\varsigma",
    "τ": r"\tau", "υ": r"\upsilon", "φ": r"\phi", "ϕ": r"\phi",
    "χ": r"\chi", "ψ": r"\psi", "ω": r"\omega",
    "Γ": r"\Gamma", "Δ": r"\Delta", "Θ": r"\Theta", "Λ": r"\Lambda",
    "Ξ": r"\Xi", "Π": r"\Pi", "Σ": r"\Sigma", "Υ": r"\Upsilon",
    "Φ": r"\Phi", "Ψ": r"\Psi", "Ω": r"\Omega",
}
_MATH_OP_LATEX = {
    "−": "-", "–": "-", "×": r"\times", "·": r"\cdot", "⋅": r"\cdot",
    "≤": r"\le", "≥": r"\ge", "≠": r"\ne", "≡": r"\equiv", "≈": r"\approx",
    "∈": r"\in", "∉": r"\notin", "∋": r"\ni", "⊂": r"\subset", "⊆": r"\subseteq",
    "∑": r"\sum", "∏": r"\prod", "∫": r"\int", "√": r"\sqrt", "∥": r"\|",
    "∞": r"\infty", "→": r"\to", "←": r"\leftarrow", "↔": r"\leftrightarrow",
    "±": r"\pm", "∓": r"\mp", "∼": r"\sim", "∂": r"\partial", "∇": r"\nabla",
    "⟨": r"\langle", "⟩": r"\rangle", "ℏ": r"\hbar", "ℓ": r"\ell",
    "…": r"\ldots", "′": "'", "″": "''", "°": r"^{\circ}",
}
_SUPERSCRIPTS = {
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5",
    "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9", "⁺": "+", "⁻": "-",
    "⁼": "=", "⁽": "(", "⁾": ")", "ⁿ": "n", "ⁱ": "i",
}
_SUBSCRIPTS = {
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4", "₅": "5",
    "₆": "6", "₇": "7", "₈": "8", "₉": "9", "₊": "+", "₋": "-",
    "₌": "=", "₍": "(", "₎": ")", "ₐ": "a", "ₑ": "e", "ₒ": "o",
    "ₓ": "x", "ₕ": "h", "ₖ": "k", "ₗ": "l", "ₘ": "m", "ₙ": "n",
    "ₚ": "p", "ₛ": "s", "ₜ": "t",
}
_MATH_CHARS = set(_GREEK_LATEX) | set(_MATH_OP_LATEX) | set(_SUPERSCRIPTS) | set(_SUBSCRIPTS)


def _math_text(raw: str) -> str:
    """把 span 原文转成 LaTeX 片段：数学字母归一、希腊字母/运算符/上下标字符映射。"""
    import unicodedata

    source = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(raw or ""))
    # 先处理 Unicode 上下标字符（NFKC 会把 ² 变成普通 2），其余再 NFKC 归一
    out: list[str] = []
    buf: list[str] = []

    def _flush() -> None:
        if not buf:
            return
        text = unicodedata.normalize("NFKC", "".join(buf))
        buf.clear()
        for ch in text:
            if ch in _GREEK_LATEX:
                out.append(_GREEK_LATEX[ch])
            elif ch in _MATH_OP_LATEX:
                out.append(_MATH_OP_LATEX[ch])
            else:
                out.append(ch)

    i = 0
    while i < len(source):
        ch = source[i]
        if ch in _SUPERSCRIPTS or ch in _SUBSCRIPTS:
            _flush()
            table = _SUPERSCRIPTS if ch in _SUPERSCRIPTS else _SUBSCRIPTS
            marker = "^" if ch in _SUPERSCRIPTS else "_"
            j = i
            chars = []
            while j < len(source) and source[j] in table:
                chars.append(table[source[j]])
                j += 1
            out.append(marker + "{" + "".join(chars) + "}")
            i = j
            continue
        buf.append(ch)
        i += 1
    _flush()
    return "".join(out)


def _latex_join(left: str, right: str) -> str:
    if not left:
        return right
    if not right:
        return left
    if left.endswith("\\") or (left and left[-1].isalpha() and "\\" in left):
        # 命令名后紧接字母时需要空格（\tau t 而非 \taut）
        tail = left.rsplit("\\", 1)[-1]
        if tail.isalpha() and right[0].isalpha():
            return left + " " + right
    return left + right


def _span_is_math(span: dict) -> bool:
    font = str(span.get("font") or "")
    if _MATH_FONT_RE.search(font):
        return True
    text = str(span.get("text") or "")
    return any(ch in _MATH_CHARS for ch in text)


def _spans_math_ratio(spans: list[dict] | None) -> float:
    if not spans:
        return 0.0
    total = 0
    math_chars = 0
    for span in spans:
        text = str(span.get("text") or "")
        n = len(text.strip())
        if not n:
            continue
        total += n
        if _span_is_math(span):
            math_chars += n
    return (math_chars / total) if total else 0.0


def _spans_to_latex(spans: list[dict] | None) -> str:
    """span 序列 → LaTeX（按字号/基线还原上下标；保留希腊字母与负号）。"""
    spans = [sp for sp in (spans or []) if str(sp.get("text") or "").strip()]
    if not spans:
        return ""
    sizes: list[float] = []
    for sp in spans:
        text = str(sp.get("text") or "").strip()
        size = float(sp.get("size") or 0.0)
        if size > 0:
            sizes.extend([size] * max(1, len(text)))
    base_size = statistics.median(sizes) if sizes else 10.0
    base_y_values = [
        float(sp.get("origin_y"))
        for sp in spans
        if sp.get("origin_y") is not None
        and float(sp.get("size") or 0.0) >= 0.85 * base_size
    ]
    base_y = statistics.median(base_y_values) if base_y_values else None
    parts: list[tuple[str, str]] = []
    for sp in spans:
        text = str(sp.get("text") or "")
        if not text.strip():
            continue
        size = float(sp.get("size") or 0.0)
        flags = int(sp.get("flags") or 0)
        origin_y = sp.get("origin_y")
        position = "inline"
        if size > 0 and size <= 0.85 * base_size:
            if flags & 1:
                position = "sup"
            elif base_y is not None and origin_y is not None:
                if float(origin_y) > base_y + 0.15 * base_size:
                    position = "sub"
                elif float(origin_y) < base_y - 0.15 * base_size:
                    position = "sup"
        elif flags & 1:
            position = "sup"
        parts.append((position, _math_text(text)))
    out = ""
    i = 0
    while i < len(parts):
        pos, text = parts[i]
        if pos == "inline":
            out = _latex_join(out, text)
            i += 1
            continue
        buf = [text]
        j = i + 1
        while j < len(parts) and parts[j][0] == pos:
            buf.append(parts[j][1])
            j += 1
        body = "".join(buf)
        if pos == "sup":
            out = _latex_join(out, "^{" + body + "}")
        else:
            out = _latex_join(out, "_{" + body + "}")
        i = j
    return re.sub(r"\s+", " ", out).strip()


def _detect_formula_item(item: dict) -> str | None:
    """块级公式判定：数学字体占比高、长度短；正文段落（少量行内公式）不转。"""
    spans = item.get("spans")
    if not isinstance(spans, list) or not spans:
        return None
    text = str(item.get("text") or "").strip()
    if not text or len(text) < 4 or len(text) > 400:
        return None
    ratio = _spans_math_ratio(spans)
    math_chars = sum(1 for ch in text if ch in _MATH_CHARS)
    if ratio < 0.70:
        if not (ratio >= 0.55 and "=" in text and len(text) >= 8):
            return None
    if ratio < 0.85 and math_chars < 2 and "=" not in text:
        return None
    latex = _spans_to_latex(spans)
    return latex or None


_GRID_NUM_RE = re.compile(
    r"^[-−–—]?\d+(?:[.,]\d+)?%?$|^[-−–—]$|^\d+(?:\.\d+)?\(\d+(?:\.\d+)?\)$"
)


def _grid_num_cell(value: str) -> bool:
    return bool(_GRID_NUM_RE.fullmatch(str(value or "").strip()))


def _raw_table_usable(rt: dict) -> bool:
    """lines 策略结果是否可用：至少 2 行、非空单元占比 ≥ 0.5 且含 ≥2 个数值单元。"""
    if not isinstance(rt, dict):
        return False
    if "raw_rows" in rt or "header_names" in rt:
        rows = rt.get("raw_rows") or []
    else:
        # 旧归一化形状（header_rows/rows 直接给出）保持原样通过
        return True
    if len(rows) < 2:
        return False
    width = max(len(row or []) for row in rows)
    if width > 16:
        # lines 策略在无框线表上常把整行塞进一列再被合并填充成几十列
        for row in rows:
            vals = [str(c).strip() for c in (row or []) if str(c or "").strip()]
            if len(vals) <= 1:
                return False
    cells = [str(c).strip() for row in rows for c in (row or [])]
    if not cells:
        return False
    non_empty = [c for c in cells if c]
    if len(non_empty) < 2 or len(non_empty) / len(cells) < 0.5:
        return False
    numeric = sum(1 for c in non_empty if _grid_num_cell(c))
    return numeric >= 1


def _reconstruct_text_tables(
    words: list, page_h: float | None, exclude_boxes: list | None = None
) -> list[dict]:
    """无框线文字表重建：按 y 聚行、x 间隙切格、按数字单元定表宽并排除邻栏文字。"""
    rows_in: list[tuple[float, float, float, float, str]] = []
    for w in words or []:
        if not isinstance(w, (list, tuple)) or len(w) < 5:
            continue
        try:
            x0, y0, x1, y1 = (float(v) for v in w[:4])
        except (TypeError, ValueError):
            continue
        text = str(w[4] or "").strip()
        if not text:
            continue
        rows_in.append((x0, y0, x1, y1, text))
    if not rows_in:
        return []
    height = float(page_h or 0) or max(y1 for _, _, _, y1, _ in rows_in)
    rows_in = [w for w in rows_in if w[3] > 0.05 * height and w[1] < 0.95 * height]
    if not rows_in:
        return []
    exclude = [b for b in (exclude_boxes or []) if isinstance(b, (list, tuple)) and len(b) == 4]

    def _in_excluded(w) -> bool:
        cx = (w[0] + w[2]) / 2.0
        cy = (w[1] + w[3]) / 2.0
        return any(b[0] - 2 <= cx <= b[2] + 2 and b[1] - 2 <= cy <= b[3] + 2 for b in exclude)

    rows_in = [w for w in rows_in if not _in_excluded(w)]
    if not rows_in:
        return []
    heights = [w[3] - w[1] for w in rows_in if w[3] > w[1]]
    med_h = statistics.median(heights) if heights else 8.0
    gap_thr = max(4.0, 0.9 * med_h)

    def _cells_of(ws):
        ws = sorted(ws, key=lambda x: x[0])
        cells = [[ws[0]]]
        for prev, nxt in zip(ws, ws[1:]):
            if nxt[0] - prev[2] > gap_thr:
                cells.append([nxt])
            else:
                cells[-1].append(nxt)
        return [
            (c[0][0], c[-1][2], " ".join(x[4] for x in c))
            for c in cells
        ]

    rows: list[dict] = []
    for wd in sorted(rows_in, key=lambda x: ((x[1] + x[3]) / 2.0, x[0])):
        yc = (wd[1] + wd[3]) / 2.0
        if rows and abs(yc - rows[-1]["yc"]) <= max(2.0, 0.45 * med_h):
            rows[-1]["words"].append(wd)
            rows[-1]["yc"] = sum((x[1] + x[3]) / 2.0 for x in rows[-1]["words"]) / len(
                rows[-1]["words"]
            )
        else:
            rows.append({"yc": yc, "words": [wd]})
    for r in rows:
        r["cells"] = _cells_of(r["words"])
        texts = [c[2] for c in r["cells"]]
        num = sum(1 for c in texts if _grid_num_cell(c))
        short = all(len(c) <= 32 for c in texts)
        r["table_like"] = (
            len(texts) >= 3 and num >= 2 and short and num / len(texts) >= 0.5
        )
        r["header_like"] = (
            not r["table_like"]
            and 1 <= len(texts) <= 8
            and short
            and not any(ch in " ".join(texts) for ch in "。；，,;")
            and not any(c.endswith(".") for c in texts)
        )
    groups: list[list[dict]] = []
    cur: list[dict] = []
    for i, r in enumerate(rows):
        if r["table_like"]:
            if cur and r["yc"] - cur[-1]["yc"] <= 2.8 * med_h:
                cur.append(r)
            else:
                if cur:
                    groups.append(cur)
                cur = [r]
            continue
        nxt_tbl = None
        for j in range(i + 1, min(len(rows), i + 4)):
            if rows[j]["table_like"]:
                nxt_tbl = rows[j]
                break
            if not rows[j]["header_like"]:
                break
        if (
            r["header_like"]
            and nxt_tbl is not None
            and nxt_tbl["yc"] - r["yc"] <= 3.0 * med_h
            and all(rows[k]["header_like"] for k in range(i + 1, rows.index(nxt_tbl)))
        ):
            if cur and r["yc"] - cur[-1]["yc"] <= 2.8 * med_h:
                cur.append(r)
            else:
                if cur:
                    groups.append(cur)
                cur = [r]
        else:
            if cur:
                groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)

    tables: list[dict] = []
    for g in groups:
        data_rows = [r for r in g if r["table_like"]]
        if len(data_rows) < 2:
            continue
        num_cells = [
            c for r in data_rows for c in r["cells"] if _grid_num_cell(c[2])
        ]
        if not num_cells:
            continue
        # 只信出现在 ≥2 个数据行、x0 对齐的数字列（排除邻栏正文里的孤立数字）
        cluster_tol = max(12.0, 1.6 * med_h)
        clusters: list[list[tuple]] = []
        for c in sorted(num_cells, key=lambda c: c[0]):
            if clusters and c[0] - clusters[-1][-1][0] <= cluster_tol:
                clusters[-1].append(c)
            else:
                clusters.append([c])
        stable = [c for cl in clusters if len(cl) >= 2 for c in cl]
        if len(stable) < 2:
            continue
        x_min = min(c[0] for c in stable)
        x_max = max(c[1] for c in stable)

        def _in_range(cell) -> bool:
            return cell[1] >= x_min - 260.0 and cell[0] <= x_max + 24.0

        for r in g:
            r["cells"] = [c for c in r["cells"] if _in_range(c)]
        # 表头行后挂：紧邻表格上方、过滤邻栏文字后仍是 1-8 个短标签的行
        start_idx = rows.index(g[0])
        header_rows_pre: list[dict] = []
        cursor = start_idx - 1
        prev_yc = g[0]["yc"]
        while cursor >= 0 and prev_yc - rows[cursor]["yc"] <= 2.2 * med_h:
            cand = rows[cursor]
            cand_cells = [c for c in cand["cells"] if _in_range(c)]
            texts = [c[2] for c in cand_cells]
            if (
                not (1 <= len(texts) <= 16)
                or any(len(c) > 32 for c in texts)
                or any(ch in " ".join(texts) for ch in "。；，,;")
                or any(c.endswith(".") for c in texts)
            ):
                break
            cand["cells"] = cand_cells
            header_rows_pre.insert(0, cand)
            prev_yc = cand["yc"]
            cursor -= 1
            if len(header_rows_pre) >= 4:
                break
        if header_rows_pre:
            g = header_rows_pre + g
        data_rows = [r for r in g if r["table_like"]]
        xs = sorted(c[0] for r in data_rows for c in r["cells"])
        col_tol = max(8.0, 1.2 * med_h)
        centers: list[float] = []
        for x in xs:
            if centers and x - centers[-1] <= col_tol:
                centers[-1] = (centers[-1] + x) / 2.0
            else:
                centers.append(x)
        ncol = len(centers)
        if ncol < 3:
            continue
        raw_rows: list[list[str]] = []
        for r in g:
            row = [""] * ncol
            for x0, x1, txt in r["cells"]:
                idx = min(range(ncol), key=lambda j: abs(centers[j] - x0))
                row[idx] = (row[idx] + " " + txt).strip() if row[idx] else txt
            raw_rows.append(row)
        raw_rows = [row for row in raw_rows if any(c for c in row)]
        if len(raw_rows) < 2:
            continue
        # 稀疏多级表头行（跨列居中）：用最近非空值补齐，便于表头识别/展开
        first_data = next(
            (
                idx
                for idx, row in enumerate(raw_rows)
                if sum(1 for c in row if _grid_num_cell(c)) >= 2
            ),
            len(raw_rows),
        )
        for idx in range(first_data):
            row = raw_rows[idx]
            filled: list[str] = []
            for j, cell in enumerate(row):
                if cell:
                    filled.append(cell)
                    continue
                left = next((row[k] for k in range(j - 1, -1, -1) if row[k]), "")
                right = next((row[k] for k in range(j + 1, len(row)) if row[k]), "")
                filled.append(left or right)
            raw_rows[idx] = filled
        words_g = [
            w for r in g for w in r["words"]
            if x_min - 260.0 <= (w[0] + w[2]) / 2.0 <= x_max + 24.0
        ]
        if not words_g:
            continue
        bbox = [
            round(min(w[0] for w in words_g), 1),
            round(min(w[1] for w in words_g), 1),
            round(max(w[2] for w in words_g), 1),
            round(max(w[3] for w in words_g), 1),
        ]
        tables.append(
            {
                "bbox": bbox,
                "raw_rows": raw_rows,
                "header_names": None,
                "header_external": False,
            }
        )
    return tables


def _sanitize_spans(spans):
    if not isinstance(spans, list):
        return spans
    out = []
    for sp in spans:
        if not isinstance(sp, dict):
            continue
        item = dict(sp)
        item["text"] = sanitize_text(sp.get("text") or "")
        item["font"] = sanitize_text(sp.get("font") or "")
        out.append(item)
    return out


_MARGIN_TOP_RATIO = 0.10
_MARGIN_BOTTOM_RATIO = 0.88
_META_URL_RE = re.compile(
    r"(?:https?://|www\.|doi\.org|\bdoi\s*[:/]|\b10\.\d{4,}/|"
    r"\b[a-z0-9-]+\.(?:org|com|net|edu|gov|io|cn|uk|de|fr|jp)\b)",
    re.IGNORECASE,
)
_META_EMAIL_RE = re.compile(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", re.IGNORECASE)
_META_STRONG_RE = re.compile(
    r"(?:\bissn\b|\bisbn\b|\bvol\.?\s*\d+|\bno\.?\s*\d+|"
    r"\bissue\s*\d+|\bpp?\.?\s*\d+|\bpages?\s*\d+\s*[-–—]\s*\d+|"
    r"第\s*\d+\s*[卷期]|卷\s*\d+|期\s*\d+)",
    re.IGNORECASE,
)
_META_PAGE_TOKEN_RE = re.compile(r"(?<![\d.])\d{1,3}(?![\d.])")
_META_YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")
_META_PURE_PAGE_RE = re.compile(
    r"^(?:page\s+\d+(?:\s*(?:/|of)\s*\d+)?|"
    r"article\s+number,\s*page\s+\d+(?:\s+of\s+\d+)?|"
    r"第\s*\d+\s*页|[-–—]\s*\d+\s*[-–—]|\d{1,4}|[ivxlcdm]{1,7})$",
    re.IGNORECASE,
)
_META_STAMP_RE = re.compile(
    r"^(?:arxiv:\d{4}\.\d{4,5}|preprint\b)|manuscript\s+no\.|"
    r"a&a\s+proofs|publication\s+date|astronomy\s*&\s*astrophysics",
    re.IGNORECASE,
)


def _layout_in_margin(layout) -> bool:
    if not isinstance(layout, dict):
        return False
    try:
        y0 = float(layout.get("y0"))
        y1 = float(layout.get("y1"))
        page_h = float(layout.get("page_h") or 0)
    except (TypeError, ValueError):
        return False
    if page_h <= 0:
        return False
    return y1 <= _MARGIN_TOP_RATIO * page_h or y0 >= _MARGIN_BOTTOM_RATIO * page_h


def _margin_metadata_exempt(text) -> bool:
    """页边块是否含可检索元数据（URL/DOI/卷期/页码+刊名等），需保留不丢。

    - 强元数据：URL/域名/DOI/email/ISSN/ISBN/Vol./No./Issue/pp./页码范围/中文卷期；
    - 弱元数据：含 1-3 位页码 token 且同时有 ≥2 个词/CJK 词（如 `20 AALL SPECTRUM`）；
    - 纯页码（`22` / `Page 1 of 2` / `第 1 页` / `- 1 -`）与装饰性 stamp
      （`arXiv:...` / `preprint` / `manuscript no.`）不豁免，仍按噪声过滤；
    - 仅年份（如 `Journal of Tests 2026`）不当作页码，纯装饰重复页眉仍过滤。
    """
    norm = " ".join(sanitize_text(text or "").split()).lower()
    if not norm or _META_PURE_PAGE_RE.match(norm) or _META_STAMP_RE.search(norm):
        return False
    if (
        _META_URL_RE.search(norm)
        or _META_EMAIL_RE.search(norm)
        or _META_STRONG_RE.search(norm)
    ):
        return True
    page_tokens = [
        tok
        for tok in _META_PAGE_TOKEN_RE.findall(norm)
        if not _META_YEAR_RE.match(tok)
    ]
    if not page_tokens:
        return False
    words = re.findall(r"[a-z]{3,}|[\u4e00-\u9fff]{2,}", norm)
    return len(words) >= 2


def _normalize_pymupdf(
    payload: dict, selected: list[int] | None, extract_tables: bool = False
):
    raw_pages = payload.get("pages") or []
    is_ocr = (payload.get("mode") or "text-layer") == "ocr"
    flat: list[dict] = []
    for rp in raw_pages:
        page_no = int(rp.get("page") or rp.get("page_no") or 1)
        for idx, rb in enumerate(rp.get("blocks") or []):
            flat.append(
                {
                    "_page": page_no,
                    "_idx": idx,
                    "block_id": rb.get("block_id")
                    or f"p{page_no - 1}_b{idx}",
                    "text": sanitize_text(rb.get("text") or ""),
                    "layout": rb.get("layout"),
                    "spans": _sanitize_spans(rb.get("spans")),
                }
            )
    warnings: list[str] = []
    if flat:
        # 页眉/页脚/页码过滤（复用证据覆盖模块的边界区规则；主库/翻译线不改）
        source = [
            {
                "page_index": int(item["_page"]) - 1,
                "text": item["text"],
                "layout": item["layout"] if isinstance(item["layout"], dict) else {},
            }
            for item in flat
        ]
        try:
            kept, _filtered = filter_source_blocks(source)
        except Exception:  # noqa: BLE001 - 过滤失败退回原始块，不丢正文
            kept = source
        kept_ids = {id(entry) for entry in kept}
        retained: list[dict] = []
        exempt_count = 0
        for idx, item in enumerate(flat):
            if id(source[idx]) in kept_ids:
                retained.append(item)
                continue
            # 元数据豁免：页边块含期刊名/页码/URL/卷期等可检索元数据 → 保留并标 other
            if _layout_in_margin(item.get("layout")) and _margin_metadata_exempt(
                item.get("text")
            ):
                item["_margin_metadata"] = True
                retained.append(item)
                exempt_count += 1
        dropped = len(flat) - len(retained)
        flat = retained
        if dropped or exempt_count:
            msg = f"已过滤 {dropped} 个页眉/页脚/页码/无内容块（不进入正文）"
            if exempt_count:
                msg += (
                    f"；保留 {exempt_count} 个含可检索元数据的页边块"
                    "（block_type=other，不并入正文）"
                )
            warnings.append(msg)
    if flat:
        try:
            classify_blocks(flat)
        except Exception:  # noqa: BLE001 - 分级失败按正文处理
            for item in flat:
                item.setdefault("type", "body")
    grouped: dict[int, list[dict]] = {}
    for item in flat:
        grouped.setdefault(item["_page"], []).append(item)
    pages: list[dict] = []
    for rp in raw_pages:
        page_no = int(rp.get("page") or rp.get("page_no") or 1)
        if selected and page_no not in selected:
            continue
        tables: list[dict] = []
        table_boxes: list[list[float]] = []
        if extract_tables:
            raw_tables = [
                rt for rt in (rp.get("tables") or []) if _raw_table_usable(rt)
            ]
            if rp.get("words"):
                raw_tables.extend(
                    _reconstruct_text_tables(
                        rp.get("words"),
                        rp.get("height"),
                        exclude_boxes=[t.get("bbox") for t in raw_tables],
                    )
                )
            tables, table_warnings = _normalize_pymupdf_tables(
                raw_tables, page_no, rp.get("width"), rp.get("height")
            )
            warnings.extend(table_warnings)
            table_boxes = [t["bbox"] for t in tables if t.get("bbox")]
        page_items = list(grouped.get(page_no, []))
        body_units = [
            float((it.get("layout") or {}).get("unit_h"))
            for it in page_items
            if isinstance(it.get("layout"), dict)
            and (it.get("type") or "body") == "body"
            and (it.get("layout") or {}).get("unit_h")
        ]
        body_unit_h = statistics.median(body_units) if body_units else None
        for item in page_items:
            if item.get("_margin_metadata"):
                continue
            block_type = item.get("type") or "body"
            if block_type != "body":
                continue
            text = item.get("text") or ""
            if _looks_like_list_text(text):
                item["type"] = "list_item"
            elif _looks_like_footnote_text(text, item.get("layout"), body_unit_h):
                item["type"] = "footnote"
        page_items = _reorder_two_column_items(
            page_items, rp.get("width"), is_ocr=is_ocr
        )
        if not is_ocr:
            for item in page_items:
                if (item.get("type") or "body") != "body":
                    continue
                latex = _detect_formula_item(item)
                if latex:
                    item["type"] = "formula"
                    item["latex"] = latex
        blocks: list[dict] = []
        formulas: list[dict] = []
        for order, item in enumerate(page_items):
            layout = item.get("layout") or {}
            bbox = (
                [layout.get("x0"), layout.get("y0"), layout.get("x1"), layout.get("y1")]
                if all(k in layout for k in ("x0", "y0", "x1", "y1"))
                else None
            )
            if is_ocr:
                # OCR 那条路的 layout 是图像像素坐标，量纲与 PDF 点不同；
                # 不换算、不冒充页内点坐标（置空，不产生假的越界告警）。
                bbox = None
            if any(_block_inside_table(bbox, tb) for tb in table_boxes):
                # 表内文字由表格结构承载，不再作为正文块重复输出。
                continue
            block_type = item.get("type") or "body"
            if item.get("_margin_metadata"):
                block_type = "other"
            if block_type not in _BLOCK_TYPES:
                block_type = "body"
            for issue in _check_bbox(bbox, rp.get("width"), rp.get("height")):
                warnings.append(f"第 {page_no} 页第 {order} 块坐标异常：{issue}")
            block_id = item.get("block_id") or f"p{page_no - 1}_b{order}"
            if block_type == "formula":
                latex = sanitize_text(item.get("latex") or "").strip()
                if latex:
                    formulas.append(
                        {
                            "block_id": block_id,
                            "latex": latex,
                            "text": sanitize_text(item.get("text") or ""),
                            "bbox": bbox,
                            "quality": _check_formula(latex),
                        }
                    )
                continue
            block_entry = {
                "block_id": block_id,
                "text": sanitize_text(item.get("text") or ""),
                "bbox": bbox,
                "block_type": block_type,
            }
            if item.get("column") is not None:
                block_entry["column"] = item["column"]
            blocks.append(block_entry)
        pages.append(
            {
                "page": page_no,
                "width": rp.get("width"),
                "height": rp.get("height"),
                "blocks": blocks,
                "tables": tables,
                "formulas": formulas,
            }
        )
    return pages, warnings


def _normalize_structured(
    payload: dict,
    engine: str,
    selected: list[int] | None,
    pdf_path: Path | None = None,
):
    raw_by_page = {
        int(p.get("page") or p.get("page_no") or 1): p
        for p in payload.get("pages") or []
    }
    errors = payload.get("errors") or {}
    page_nos = sorted(raw_by_page) or (selected or [])
    pages: list[dict] = []
    warnings: list[str] = []
    need_sizes = [
        p
        for p in page_nos
        if (raw_by_page.get(p) or {}).get("bbox_space") == "normalized"
        and (
            not (raw_by_page.get(p) or {}).get("width")
            or not (raw_by_page.get(p) or {}).get("height")
        )
    ]
    sizes = _page_sizes(pdf_path, need_sizes) if (pdf_path and need_sizes) else {}
    for page_no in page_nos:
        if selected and page_no not in selected:
            continue
        rp = raw_by_page.get(page_no)
        if rp is None:
            err = errors.get(str(page_no))
            if err:
                warnings.append(f"{engine} 第 {page_no} 页解析失败：{err}")
            continue
        width = rp.get("width")
        height = rp.get("height")
        if (not width or not height) and page_no in sizes:
            width, height = sizes[page_no]
        bbox_space = rp.get("bbox_space") or "pt-top-left"
        blocks: list[dict] = []
        tables: list[dict] = []
        formulas: list[dict] = []
        dropped_margin = 0
        for idx, rb in enumerate(rp.get("blocks") or []):
            kind = rb.get("kind") or "text"
            label = rb.get("label")
            bbox = rb.get("bbox")
            if bbox is not None and bbox_space == "normalized":
                if width and height:
                    try:
                        x0, y0, x1, y1 = (float(v) for v in bbox)
                        bbox = [
                            round(x0 * width, 1),
                            round(y0 * height, 1),
                            round(x1 * width, 1),
                            round(y1 * height, 1),
                        ]
                    except (TypeError, ValueError):
                        bbox = None
                else:
                    bbox = None
            for issue in _check_bbox(bbox, width, height):
                warnings.append(
                    f"{engine} 第 {page_no} 页第 {idx} 块坐标异常：{issue}"
                )
            if kind == "table" and isinstance(rb.get("table"), dict):
                raw_table = rb["table"]
                check = _check_table(raw_table.get("rows"))
                caps = [
                    str(c).strip()
                    for c in (rb.get("captions") or [])
                    if str(c).strip()
                ]
                cap_block_id = f"p{page_no - 1}_c{idx}" if caps else None
                for ci, cap in enumerate(caps):
                    blocks.append(
                        {
                            "block_id": (
                                cap_block_id
                                if ci == 0
                                else f"p{page_no - 1}_c{idx}_{ci}"
                            ),
                            "text": cap,
                            "bbox": bbox,
                            "block_type": "caption",
                        }
                    )
                table_ref = {
                    "task_id": None,
                    "page": page_no,
                    "table_id": f"p{page_no - 1}_t{len(tables)}",
                    "block_id": f"p{page_no - 1}_b{idx}",
                    "bbox": bbox,
                    "caption_block_id": cap_block_id,
                    "caption": caps[0] if caps else None,
                    "markdown": raw_table.get("markdown") or rb.get("text") or "",
                    "n_rows": check["n_rows"],
                    "n_cols": check["n_cols"],
                    "rows": raw_table.get("rows") or [],
                    "cells": raw_table.get("cells") or [],
                    "source": engine,
                    "evidence_status": "unverified",
                    "quality": check["quality"],
                }
                tables.append(table_ref)
                if check["quality"]["issues"]:
                    warnings.append(
                        f"第 {page_no} 页表格 {table_ref['table_id']} 可疑："
                        + ",".join(check["quality"]["issues"])
                    )
                continue
            if kind == "formula":
                latex = (
                    (rb.get("formula") or {}).get("latex")
                    if isinstance(rb.get("formula"), dict)
                    else None
                ) or rb.get("text") or ""
                latex = sanitize_text(latex)
                fcheck = _check_formula(latex)
                formulas.append(
                    {
                        "block_id": f"p{page_no - 1}_f{len(formulas)}",
                        "latex": fcheck["latex"],
                        "bbox": bbox,
                        "quality": fcheck["quality"],
                    }
                )
                if fcheck["quality"]["issues"]:
                    warnings.append(
                        f"第 {page_no} 页公式 {len(formulas) - 1} 可疑："
                        + ",".join(fcheck["quality"]["issues"])
                    )
                continue
            if kind == "figure":
                caps = [
                    str(c).strip()
                    for c in (rb.get("captions") or [])
                    if str(c).strip()
                ]
                text = (rb.get("text") or "").strip()
                if not text and not caps:
                    continue
                fig_id = f"p{page_no - 1}_b{idx}"
                fig_text = text
                if caps and (not fig_text or fig_text == " ".join(caps)):
                    fig_text = "[图片]"
                if not fig_text:
                    fig_text = "[图片]"
                blocks.append(
                    {
                        "block_id": fig_id,
                        "text": fig_text,
                        "bbox": bbox,
                        "block_type": "figure",
                    }
                )
                for ci, cap in enumerate(caps):
                    blocks.append(
                        {
                            "block_id": f"p{page_no - 1}_c{idx}_{ci}",
                            "text": cap,
                            "bbox": bbox,
                            "block_type": "caption",
                            "caption_of_block_id": fig_id,
                        }
                    )
                continue
            text = (rb.get("text") or "").strip()
            if not text:
                continue
            mapped_type = _map_block_type(label, kind)
            if mapped_type is None:
                dropped_margin += 1
                continue
            blocks.append(
                {
                    "block_id": f"p{page_no - 1}_b{idx}",
                    "text": sanitize_text(text),
                    "bbox": bbox,
                    "block_type": mapped_type,
                }
            )
        if dropped_margin:
            warnings.append(
                f"{engine} 第 {page_no} 页已忽略 {dropped_margin} 个页眉/页脚/页码块（不进入正文）"
            )
        pages.append(
            {
                "page": page_no,
                "width": width,
                "height": height,
                "blocks": blocks,
                "tables": tables,
                "formulas": formulas,
            }
        )
    return pages, warnings


def _headings_of(pages: list[dict]) -> list[dict]:
    out: list[dict] = []
    for page in pages:
        for block in page.get("blocks") or []:
            if block.get("block_type") in ("title", "heading"):
                out.append(
                    {
                        "block_id": block["block_id"],
                        "level": None,
                        "text": block["text"],
                    }
                )
    return out


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _result(
    *,
    status: str,
    engine: str,
    engine_version: str | None = None,
    pages: list[dict] | None = None,
    warnings: list[str] | None = None,
    elapsed_ms: int = 0,
    source: dict | None = None,
    metrics: dict | None = None,
) -> dict:
    pages = pages or []
    return {
        "status": status,
        "engine": engine,
        "engine_version": engine_version,
        "pages": pages,
        "headings": _headings_of(pages),
        "references": None,
        "warnings": warnings or [],
        "elapsed_ms": elapsed_ms,
        "schema_version": SCHEMA_VERSION,
        "source": source or {},
        "metrics": metrics or {},
    }


def parse_document(
    pdf_path: str,
    *,
    engine: str = "pymupdf",
    pages: list[int] | None = None,
    extract_tables: bool = False,
) -> dict:
    """解析一份 PDF，返回契约 ParseResult（不抛引擎异常）。

    - `engine="pymupdf"`（默认）：文本层主通道（无文字层时沿用现有本地 OCR 兜底）；
    - `engine="docling" | "mineru"`：可选结构化引擎，要求开关开启且已配置独立 venv
      解释器（`DOCWISE_STAGE1_DOCLING_PYTHON` / `DOCWISE_STAGE1_MINERU_PYTHON`）；
    - `pages`：1 起人读页码列表；None 表示全部页；
    - `extract_tables`：仅 PyMuPDF 路径生效（默认 False，保持阶段1行为不变）；
      开启后用 `page.find_tables()` 抽取表格，返回 `pages[].tables`，并把落在
      表格区域内的文字块从 `blocks` 中去掉（避免正文与表格重复）。
    """
    started = time.perf_counter()
    engine_name = (engine or "pymupdf").strip().lower()
    pdf = Path(str(pdf_path))
    selected: list[int] | None = None
    if pages is not None:
        try:
            selected = sorted({int(p) for p in pages if int(p) >= 1})
        except (TypeError, ValueError):
            return _result(
                status="unsupported",
                engine=engine_name,
                warnings=["pages 必须是 1 起页码的整数列表"],
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            )
    if engine_name not in SUPPORTED_ENGINES:
        return _result(
            status="unsupported",
            engine=engine_name,
            warnings=[
                f"不支持的解析引擎：{engine_name}（可选 pymupdf / docling / mineru）"
            ],
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        )
    if not pdf.exists():
        return _result(
            status="error",
            engine=engine_name,
            warnings=[f"源文件不存在：{pdf.name}"],
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        )
    source = {
        "filename": pdf.name,
        "sha256": _sha256(pdf),
        "selected_pages": selected,
    }
    if engine_name != "pymupdf" and not switch_enabled():
        return _result(
            status="unavailable",
            engine=engine_name,
            warnings=[
                "结构化解析开关未开启（DOCWISE_STAGE1_STRUCTURED_PARSER=false）"
            ],
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            source=source,
        )
    python = _python_for(engine_name)
    if not python:
        hint = {
            "pymupdf": "未找到 PyMuPDF 环境（engine/.venv 未安装）",
            "docling": "未配置 Docling 解释器（DOCWISE_STAGE1_DOCLING_PYTHON）",
            "mineru": "未配置 MinerU 解释器（DOCWISE_STAGE1_MINERU_PYTHON）",
        }[engine_name]
        return _result(
            status="unavailable",
            engine=engine_name,
            warnings=[hint],
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            source=source,
        )
    if not Path(python).exists():
        return _result(
            status="unavailable",
            engine=engine_name,
            warnings=[f"{engine_name} 解释器不存在：{Path(python).name}"],
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            source=source,
        )
    try:
        if extract_tables and engine_name == "pymupdf":
            payload = _run_engine(engine_name, pdf, selected, python, True)
        else:
            payload = _run_engine(engine_name, pdf, selected, python)
    except _ParseFailure as exc:
        return _result(
            status=exc.kind,
            engine=engine_name,
            warnings=[exc.message],
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            source=source,
        )

    if engine_name == "pymupdf":
        page_list, warnings = _normalize_pymupdf(
            payload, selected, extract_tables=extract_tables
        )
    else:
        page_list, warnings = _normalize_structured(
            payload, engine_name, selected, pdf
        )
    errors = payload.get("errors") or {}
    for page_no, err in errors.items():
        if page_no != "_doc":
            warnings.append(f"{engine_name} 第 {page_no} 页解析失败：{err}")
    if selected:
        page_list = [p for p in page_list if p["page"] in set(selected)]
    status = "ok"
    if not page_list:
        status = "error"
        warnings.append("没有解析出任何页面")
    elif engine_name != "pymupdf":
        total_chars = sum(
            len(b.get("text") or "")
            for p in page_list
            for b in p.get("blocks") or []
        ) + sum(len(t.get("markdown") or "") for p in page_list for t in p["tables"])
        if total_chars == 0:
            warnings.append(
                f"{engine_name} 未解析出文本（可能无文字层且该引擎未启用 OCR）"
            )
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    return _result(
        status=status,
        engine=engine_name,
        engine_version=payload.get("version"),
        pages=page_list,
        warnings=warnings,
        elapsed_ms=elapsed_ms,
        source={
            **source,
            "mode": payload.get("mode"),
            "engine_elapsed_ms": payload.get("elapsed_ms"),
        },
        metrics={
            "peak_rss_mb": payload.get("peak_rss_mb"),
            "pages_total": len(page_list),
        },
    )
