"""Parser 边界实现（C 组 · W1-C1，契约 `decoupling-v1.1` §10）。

对外入口：
- `parse_document(document, source_path, options=None) -> ParseArtifact`：
  按 `options.engine` 选解析器（默认 `pymupdf`）；
- `get_parser(name)`：取单个解析器实例（`pymupdf` / `ocr` / `docling` /
  `mineru` / `vision`）；未知名字抛 `ParserError`；
- `extract_tables(artifact)`：把 `structure["tables"]` 转成契约 `Table` 列表
  （纯对象，不写库）。

各解析器都只产出 `ParseArtifact`：**不写 Evidence/RetrievalChunk/Table 表**、
不依赖翻译结果、不改 `engine/**` 与翻译线 OCR。
"""

from __future__ import annotations

from ..contracts import Document, ParseArtifact, ParseOptions
from .base import Parser, ParserError
from .docling_parser import DoclingParser
from .docx_parser import DocxParser
from .evidence_draft import (
    EvidenceDraft,
    VisionDraftResult,
    artifact_text_layer,
    drafts_from_artifact,
    read_vision_drafts,
    vision_drafts_from_result,
)
from .markdown_builder import (
    assign_heading_paths,
    heading_level,
    render_document_markdown,
    render_page_markdown,
)
from .markdown_v2 import (
    attach_markdown_v2,
    build_markdown_v2,
    build_outline,
    scan_protected_regions,
)
from .mineru_parser import MinerUParser
from .ocr_parser import OcrParser
from .pymupdf_parser import PyMuPDFParser
from .stage1_adapter import (
    build_artifact_from_stage1,
    failure_artifact,
    iso_now,
)
from .table_extractor import (
    bind_table_captions,
    expand_merged_cell_spans,
    extract_tables,
    finalize_table_rows,
    index_tables_by_key,
    is_continued_caption,
    link_continued_tables,
    normalize_table_id,
    parse_table_caption,
    parse_table_caption_info,
    resolve_header_rows,
    split_header_rows,
    table_key_for,
)
from .table_v2 import (
    assemble_grid,
    build_table_v2,
    build_table_v2_from_cells,
    escape_gfm_cell,
    render_gfm_table,
    render_html_table,
    upgrade_table_draft_to_v2,
)
from .vision_parser import VisionParser

PARSER_CLASSES: dict[str, type] = {
    "pymupdf": PyMuPDFParser,
    "docx": DocxParser,
    "ocr": OcrParser,
    "docling": DoclingParser,
    "mineru": MinerUParser,
    "vision": VisionParser,
}


def available_parsers() -> list[str]:
    """支持的解析器名字列表（顺序固定）。"""
    return list(PARSER_CLASSES)


def get_parser(name: str) -> Parser:
    """按名字取解析器实例；未知名字抛 `ParserError`。"""
    key = (name or "").strip().lower()
    cls = PARSER_CLASSES.get(key)
    if cls is None:
        raise ParserError(
            "unsupported_parser",
            f"不支持的解析器：{name}（可选：{' / '.join(PARSER_CLASSES)}）",
        )
    return cls()


def parse_document(
    document: Document,
    source_path: str,
    options: ParseOptions | None = None,
) -> ParseArtifact:
    """按 `options.engine` 选解析器并解析；默认 `pymupdf`。"""
    opts = options or ParseOptions()
    return get_parser(opts.engine).parse(document, source_path, opts)


__all__ = [
    "PARSER_CLASSES",
    "DoclingParser",
    "DocxParser",
    "EvidenceDraft",
    "MinerUParser",
    "OcrParser",
    "ParseArtifact",
    "ParseOptions",
    "Parser",
    "ParserError",
    "PyMuPDFParser",
    "VisionDraftResult",
    "VisionParser",
    "artifact_text_layer",
    "assign_heading_paths",
    "attach_markdown_v2",
    "build_markdown_v2",
    "build_outline",
    "available_parsers",
    "assemble_grid",
    "bind_table_captions",
    "build_artifact_from_stage1",
    "build_table_v2",
    "build_table_v2_from_cells",
    "drafts_from_artifact",
    "escape_gfm_cell",
    "expand_merged_cell_spans",
    "extract_tables",
    "failure_artifact",
    "finalize_table_rows",
    "get_parser",
    "heading_level",
    "index_tables_by_key",
    "is_continued_caption",
    "iso_now",
    "link_continued_tables",
    "normalize_table_id",
    "parse_document",
    "parse_table_caption",
    "parse_table_caption_info",
    "read_vision_drafts",
    "render_document_markdown",
    "render_gfm_table",
    "render_html_table",
    "render_page_markdown",
    "resolve_header_rows",
    "scan_protected_regions",
    "split_header_rows",
    "table_key_for",
    "upgrade_table_draft_to_v2",
    "vision_drafts_from_result",
]
