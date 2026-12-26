"""阶段1解析结果（`stage1.parse.v1`）→ 契约 `ParseArtifact`（`parse_artifact.v1`）。

W1-C1 的最小适配层：
- 复用 `app/services/structured_parser.py`（PyMuPDF 文字层 / OCR 兜底 / Docling /
  MinerU），**不新增解析依赖、不改翻译线 OCR、不依赖翻译结果**；
- 只构造 `ParseArtifact` 对象（含 pages/markdown/structure/headings/tables/
  formulas/warnings），**不写任何数据库表**（Evidence/RetrievalChunk/Table 均不碰）；
- 失败如实返回 `status ∈ {unavailable, error}` + 中文 warnings，不编造页面/表格。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ...services import structured_parser as sp
from ..contracts import (
    SCHEMA_VERSIONS,
    Document,
    ParseArtifact,
    ParseOptions,
    ParsePage,
    ParseStatus,
    SourceChannel,
)
from . import markdown_builder, markdown_v2, table_extractor, table_v2

_STAGE1_STATUS_MAP = {
    "ok": ParseStatus.OK.value,
    "unavailable": ParseStatus.UNAVAILABLE.value,
    "unsupported": ParseStatus.UNAVAILABLE.value,
    "error": ParseStatus.ERROR.value,
}
_ALLOWED_BLOCK_TYPES = (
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


def iso_now() -> str:
    """UTC ISO 时间戳（秒精度）。"""
    return datetime.now(UTC).isoformat(timespec="seconds")


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        text = (item or "").strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _bbox_ys(bbox: Any) -> tuple[float, float] | None:
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        return float(bbox[1]), float(bbox[3])
    except (TypeError, ValueError):
        return None


def failure_artifact(
    document: Document,
    *,
    parser: str,
    parser_version: str,
    mode: str,
    status: str,
    warnings: list[str],
    source_sha256: str | None = None,
) -> ParseArtifact:
    """解析失败/不可用时的诚实产物（无页面、无 Markdown、无结构）。"""
    status_value = status if status in (
        ParseStatus.UNAVAILABLE.value,
        ParseStatus.ERROR.value,
    ) else ParseStatus.ERROR.value
    return ParseArtifact(
        document_id=document.document_id,
        parser=parser,
        parser_version=parser_version,
        schema_version=SCHEMA_VERSIONS["parse_artifact"],
        mode=mode,
        status=status_value,
        page_count=0,
        source_sha256=source_sha256 or document.source_sha256,
        markdown=None,
        pages=[],
        structure=None,
        warnings=_dedupe(warnings) or ["解析失败：未获得可用解析结果"],
        created_at=iso_now(),
    )


def _channel_for(mode: str, engine: str) -> str:
    if mode == "ocr":
        return SourceChannel.OCR.value
    if mode == "structured":
        if engine == "docling":
            return SourceChannel.DOCLING.value
        if engine == "mineru":
            return SourceChannel.MINERU.value
        return SourceChannel.TEXT_LAYER.value
    return SourceChannel.TEXT_LAYER.value


def _merge_by_y(
    blocks: list[dict[str, Any]], extras: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """把表格/公式块按 y 坐标插回正文块的阅读顺序（无 bbox 的放末尾）。"""
    if not extras:
        return list(blocks)
    ordered = sorted(
        enumerate(extras),
        key=lambda pair: (
            (_bbox_ys(pair[1].get("bbox")) or (float("inf"), float("inf")))[0],
            pair[0],
        ),
    )
    merged = list(blocks)
    for _, extra in ordered:
        ys = _bbox_ys(extra.get("bbox"))
        if ys is None:
            merged.append(extra)
            continue
        pos = len(merged)
        for idx, block in enumerate(merged):
            bys = _bbox_ys(block.get("bbox"))
            if bys is not None and bys[0] > ys[0]:
                pos = idx
                break
        merged.insert(pos, extra)
    return merged


def _build_table_drafts(
    *,
    document_id: int,
    page_no: int,
    raw_tables: list[dict[str, Any]],
    caption_blocks: list[dict[str, Any]],
    channel: str,
    v2: bool = False,
) -> list[dict[str, Any]]:
    bindings = table_extractor.bind_table_captions(caption_blocks, raw_tables)
    drafts: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_tables):
        if not isinstance(raw, dict):
            continue
        header_rows, rows, quality = table_extractor.finalize_table_rows(raw)
        if not header_rows and not rows:
            continue
        binding = dict(bindings[idx] or {})
        if not binding and raw.get("caption"):
            parsed_caption = table_extractor.parse_table_caption_info(
                str(raw.get("caption"))
            )
            if parsed_caption:
                binding = {
                    "table_number": parsed_caption["table_id"],
                    "table_label": parsed_caption["label"],
                    "caption": parsed_caption["caption"],
                    "caption_block_id": raw.get("caption_block_id"),
                }
        table_number = binding.get("table_number")
        table_key = table_extractor.table_key_for(
            document_id, page_no, idx + 1, table_number
        )
        n_cols = max([len(r) for r in header_rows + rows] or [0])
        table_id = (
            raw.get("table_id") or raw.get("block_id") or f"p{page_no - 1}_t{idx}"
        )
        bbox = raw.get("bbox")
        if bbox is not None:
            try:
                bbox = [float(v) for v in bbox]
            except (TypeError, ValueError):
                bbox = None
        drafts.append(
            {
                "table_id": table_id,
                "table_key": table_key,
                "page": page_no,
                "table_number": table_number,
                "table_label": binding.get("table_label"),
                "caption": binding.get("caption"),
                "caption_block_id": binding.get("caption_block_id"),
                "bbox": bbox,
                "header_rows": header_rows,
                "rows": rows,
                "raw_text": raw.get("raw_text"),
                "markdown": sp.table_markdown_from_rows(header_rows, rows),
                "n_rows": len(rows),
                "n_cols": n_cols,
                "source_channel": channel,
                "evidence_status": "unverified",
                "quality": quality,
                "parent_table_key": None,
            }
        )
    if v2:
        for draft in drafts:
            table_v2.upgrade_table_draft_to_v2(draft)
    return drafts


def build_artifact_from_stage1(
    document: Document,
    result: dict[str, Any],
    *,
    parser: str,
    parser_version: str,
    engine: str,
    options: ParseOptions | None = None,
    extra_warnings: list[str] | None = None,
    source_sha256: str | None = None,
    failure_mode: str | None = None,
) -> ParseArtifact:
    """把 `structured_parser.parse_document` 的返回字典转成 ParseArtifact。"""
    opts = options or ParseOptions()
    raw_status = str(result.get("status") or "error")
    status = _STAGE1_STATUS_MAP.get(raw_status, ParseStatus.ERROR.value)
    warnings = list(result.get("warnings") or []) + list(extra_warnings or [])
    source = result.get("source") or {}
    sha = source.get("sha256") or source_sha256 or document.source_sha256
    is_ocr = source.get("mode") == "ocr"
    if is_ocr:
        mode = "ocr"
    elif engine in ("docling", "mineru"):
        mode = "structured"
    else:
        mode = "text-layer"
    if status != ParseStatus.OK.value:
        if raw_status == "unsupported":
            warnings.append("解析器不支持该输入或参数，已按不可用处理")
        return failure_artifact(
            document,
            parser=parser,
            parser_version=parser_version,
            mode=failure_mode or mode,
            status=status,
            warnings=warnings,
            source_sha256=sha,
        )

    channel = _channel_for(mode, engine)
    if mode == "ocr":
        warnings.append(
            "该文档无文字层，已使用本地 OCR 兜底：文字由 OCR 识别，可能有个别错字"
        )

    extra_opts = opts.extra if isinstance(opts.extra, dict) else {}
    table_v2_enabled = bool(extra_opts.get("table_v2"))
    page_entries: list[dict[str, Any]] = []
    all_tables: list[dict[str, Any]] = []
    page_heights: dict[int, float] = {}
    for raw_page in result.get("pages") or []:
        page_no = int(raw_page.get("page") or 1)
        try:
            height = float(raw_page.get("height")) if raw_page.get("height") else None
        except (TypeError, ValueError):
            height = None
        if height:
            page_heights[page_no] = height
        blocks: list[dict[str, Any]] = []
        for rb in raw_page.get("blocks") or []:
            block_type = rb.get("block_type") or "body"
            if block_type not in _ALLOWED_BLOCK_TYPES:
                block_type = "body"
            block_text = sp.sanitize_text(rb.get("text") or "")
            if (
                block_type == "body"
                and table_extractor.looks_like_table_caption(block_text, from_body=True)
            ):
                block_type = "caption"
            block_entry = {
                "block_id": rb.get("block_id") or "",
                "text": block_text,
                "bbox": rb.get("bbox"),
                "block_type": block_type,
                "source_channel": channel,
                "table_key": rb.get("table_key"),
                "heading_path": [],
            }
            for extra_key in (
                "level",
                "markdown",
                "latex",
                "column",
                "caption_of_block_id",
            ):
                if rb.get(extra_key) is not None:
                    val = rb.get(extra_key)
                    if extra_key in ("markdown", "latex") and isinstance(val, str):
                        val = sp.sanitize_text(val)
                    block_entry[extra_key] = val
            blocks.append(block_entry)
        clean_tables: list[dict[str, Any]] = []
        for rt in raw_page.get("tables") or []:
            if not isinstance(rt, dict):
                continue
            rt2 = dict(rt)
            for key in ("caption", "markdown", "raw_text"):
                if isinstance(rt2.get(key), str):
                    rt2[key] = sp.sanitize_text(rt2[key])
            for key in ("rows", "header_rows", "raw_rows"):
                if isinstance(rt2.get(key), list):
                    rt2[key] = [
                        [
                            None if c is None else sp.sanitize_text(c)
                            for c in row
                        ]
                        if isinstance(row, (list, tuple))
                        else sp.sanitize_text(row)
                        for row in rt2[key]
                    ]
            clean_tables.append(rt2)
        table_drafts = _build_table_drafts(
            document_id=document.document_id,
            page_no=page_no,
            raw_tables=clean_tables,
            caption_blocks=blocks,
            channel=channel,
            v2=table_v2_enabled,
        )
        # 表题块回填 table_key（供结构节点/下游把题注关联到表）
        caption_keys = {
            str(d.get("caption_block_id")): d.get("table_key")
            for d in table_drafts
            if d.get("caption_block_id") and d.get("table_key")
        }
        for block in blocks:
            if block["block_type"] == "caption" and not block.get("table_key"):
                mapped = caption_keys.get(str(block["block_id"]))
                if mapped:
                    block["table_key"] = mapped
        all_tables.extend(table_drafts)
        page_entries.append(
            {
                "page": page_no,
                "width": raw_page.get("width"),
                "height": raw_page.get("height"),
                "blocks": blocks,
                "table_drafts": table_drafts,
                "formulas_raw": list(raw_page.get("formulas") or []),
            }
        )

    # 跨页续表识别：先定稿 table_key / parent_table_key，再生成表格块与 pages[].tables
    warnings.extend(
        table_extractor.link_continued_tables(
            all_tables, page_heights, document_id=document.document_id
        )
    )

    pages: list[dict[str, Any]] = []
    for entry in page_entries:
        page_no = int(entry["page"])
        blocks = list(entry["blocks"])
        extras: list[dict[str, Any]] = []
        for draft in entry["table_drafts"]:
            extras.append(
                {
                    "block_id": draft["table_id"],
                    "text": draft["markdown"] or draft["caption"] or "",
                    "bbox": draft["bbox"],
                    "block_type": "table",
                    "source_channel": channel,
                    "table_key": draft["table_key"],
                    "heading_path": [],
                    "table_number": draft["table_number"],
                    "table_label": draft["table_label"],
                    "caption": draft["caption"],
                    "caption_block_id": draft["caption_block_id"],
                    "markdown": draft["markdown"],
                    "header_rows": draft["header_rows"],
                    "rows": draft["rows"],
                    "n_rows": draft["n_rows"],
                    "n_cols": draft["n_cols"],
                    "quality": draft["quality"],
                    "parent_table_key": draft["parent_table_key"],
                }
            )
        formulas: list[dict[str, Any]] = []
        for fidx, rf in enumerate(entry["formulas_raw"]):
            if not isinstance(rf, dict):
                continue
            fid = rf.get("block_id") or f"p{page_no - 1}_f{fidx}"
            latex = sp.sanitize_text(rf.get("latex") or "") or None
            raw_text = sp.sanitize_text(rf.get("text") or latex or "")
            formulas.append(
                {
                    "block_id": fid,
                    "latex": latex,
                    "bbox": rf.get("bbox"),
                    "quality": rf.get("quality"),
                }
            )
            extras.append(
                {
                    "block_id": fid,
                    "text": raw_text,
                    "bbox": rf.get("bbox"),
                    "block_type": "formula",
                    "source_channel": channel,
                    "table_key": None,
                    "heading_path": [],
                    "latex": latex,
                    "quality": rf.get("quality"),
                }
            )
        merged = _merge_by_y(blocks, extras)
        pages.append(
            {
                "page": page_no,
                "width": entry["width"],
                "height": entry["height"],
                "markdown": None,
                "blocks": merged,
                "tables": [d["table_key"] for d in entry["table_drafts"]],
                "formulas": formulas,
                "headings": [],
            }
        )

    headings = markdown_builder.assign_heading_paths(pages)
    parse_pages: list[ParsePage] = []
    for page in pages:
        if opts.markdown:
            page["markdown"] = markdown_builder.render_page_markdown(page)
        page_headings = [
            {
                "block_id": b["block_id"],
                "level": b.get("level"),
                "text": " ".join(str(b.get("text") or "").split()),
            }
            for b in page["blocks"]
            if b.get("block_type") in ("title", "heading") and b.get("text")
        ]
        page["headings"] = page_headings
        parse_pages.append(ParsePage(**page))

    if any("解析失败" in w for w in warnings):
        status = ParseStatus.PARTIAL.value
    document_markdown = (
        markdown_builder.render_document_markdown(pages) if opts.markdown else None
    )
    references = result.get("references")
    structure = {
        "headings": headings,
        "references": references if isinstance(references, dict) else None,
        "tables": all_tables,
    }
    artifact = ParseArtifact(
        document_id=document.document_id,
        parser=parser,
        parser_version=parser_version,
        schema_version=SCHEMA_VERSIONS["parse_artifact"],
        mode=mode,
        status=status,
        page_count=len(parse_pages),
        source_sha256=sha,
        markdown=document_markdown,
        pages=parse_pages,
        structure=structure,
        warnings=_dedupe(warnings),
        created_at=iso_now(),
    )
    # v2 显式开关：默认关闭，保持 v1 行为不变（契约 §1 / §2 / §10）
    extra = opts.extra if isinstance(opts.extra, dict) else {}
    if table_v2_enabled:
        markdown_v2.set_parser_supports(artifact, ["table_v2"])
    if extra.get("markdown_v2") and opts.markdown:
        markdown_v2.attach_markdown_v2(artifact)
    return artifact


class Stage1EngineParser:
    """复用阶段1 结构化引擎（Docling / MinerU）的适配器基类。"""

    name: str = "pymupdf"
    version: str = "pymupdf-parser-1.0.0"
    engine: str = "pymupdf"
    mode_default: str = "text-layer"

    def parse(
        self,
        document: Document,
        source_path: str,
        options: ParseOptions | None = None,
    ) -> ParseArtifact:
        opts = options or ParseOptions()
        try:
            result = sp.parse_document(
                str(source_path),
                engine=self.engine,
                pages=opts.pages,
            )
        except Exception as exc:  # noqa: BLE001 - 解析失败如实返回 error
            return failure_artifact(
                document,
                parser=self.name,
                parser_version=self.version,
                mode=self.mode_default,
                status=ParseStatus.ERROR.value,
                warnings=[f"解析器异常：{type(exc).__name__}: {exc}"],
            )
        return build_artifact_from_stage1(
            document,
            result,
            parser=self.name,
            parser_version=self.version,
            engine=self.engine,
            options=opts,
        )
