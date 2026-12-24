"""Parser 边界协议（解耦契约 §10，`decoupling-v1.0`）。

Parser 只负责：源文档/PDF/图片 → **不可变 ParseArtifact**（可含结构化 Markdown、
标题/面包屑、表题/表体/表头、公式）；**不得**写 Evidence/RetrievalChunk/Table，
不得依赖翻译结果，不得改 `engine/**` 翻译线。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..contracts import Document, ParseArtifact, ParseOptions


class ParserError(RuntimeError):
    """解析失败/不可用（由调用方映射为 ParseArtifact.status=unavailable/error）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@runtime_checkable
class Parser(Protocol):
    """解析器协议；C 组实现 PyMuPDF / OCR / Docling / MinerU / Vision 适配器。"""

    name: str
    version: str

    def parse(
        self,
        document: Document,
        source_path: str,
        options: ParseOptions | None = None,
    ) -> ParseArtifact:
        """解析文档；失败返回 status=unavailable/error 的 ParseArtifact。"""
        ...


__all__ = ["Parser", "ParserError"]
