"""PyMuPDF 文字层解析器（W1-C1 主通道）。

`parse(document, source_path, options) -> ParseArtifact`：
- 复用阶段1 `structured_parser.parse_document(engine="pymupdf")`（零新依赖）；
- 开启表格提取（`options.tables`，默认 True）时用 `page.find_tables()` 抽表，
  表题/表号/表头/表体/表格 Markdown 进入 ParseArtifact（`structure["tables"]`
  与 `pages[].blocks`/`pages[].tables`）；
- 文档无文字层时沿用阶段1 本地 OCR 兜底，产物 `mode="ocr"` 并附诚实提示；
- 失败返回 `status ∈ {unavailable, error}` + 中文 warnings，不写任何表。
"""

from __future__ import annotations

from pathlib import Path

from ...services import structured_parser as sp
from ..contracts import Document, ParseArtifact, ParseOptions, ParseStatus
from .stage1_adapter import build_artifact_from_stage1, failure_artifact

PARSER_NAME = "pymupdf"
PARSER_VERSION = "pymupdf-parser-1.0.0"


def _missing_source(document: Document, parser: str, version: str, mode: str,
                    source_path: str) -> ParseArtifact:
    raw = str(source_path or "")
    name = Path(raw).name or raw or "（空路径）"
    return failure_artifact(
        document,
        parser=parser,
        parser_version=version,
        mode=mode,
        status=ParseStatus.ERROR.value,
        warnings=[f"源文件不存在：{name}"],
    )


class PyMuPDFParser:
    """PyMuPDF 文字层解析器（实现 `decouple.parsers.base.Parser` 协议）。"""

    name = PARSER_NAME
    version = PARSER_VERSION

    def parse(
        self,
        document: Document,
        source_path: str,
        options: ParseOptions | None = None,
    ) -> ParseArtifact:
        opts = options or ParseOptions()
        path = Path(str(source_path))
        if not path.exists() or not path.is_file():
            return _missing_source(document, self.name, self.version, "text-layer",
                                   str(source_path))
        try:
            result = sp.parse_document(
                str(path),
                engine="pymupdf",
                pages=opts.pages,
                extract_tables=bool(opts.tables),
            )
        except Exception as exc:  # noqa: BLE001 - 解析失败如实返回 error
            return failure_artifact(
                document,
                parser=self.name,
                parser_version=self.version,
                mode="text-layer",
                status=ParseStatus.ERROR.value,
                warnings=[f"解析器异常：{type(exc).__name__}: {exc}"],
            )
        return build_artifact_from_stage1(
            document,
            result,
            parser=self.name,
            parser_version=self.version,
            engine="pymupdf",
            options=opts,
        )


__all__ = ["PARSER_NAME", "PARSER_VERSION", "PyMuPDFParser"]
