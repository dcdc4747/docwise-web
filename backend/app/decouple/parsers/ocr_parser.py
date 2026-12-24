"""OCR 解析适配器（W1-C1，仅问答/拆文档线；**不动翻译线 OCR**）。

复用阶段1 `structured_parser` 的本地 OCR 兜底（`extract_blocks._ocr_fallback`，
引擎环境自带本地 ONNX 模型、离线零成本），不调用任何外部服务、不依赖翻译：

- 文档有文字层 → 返回 `status="unavailable"` + 中文 warning（不重复 OCR、不冒充）；
- 文档无文字层 → 返回 `parser="ocr"`、`mode="ocr"`、`source_channel="ocr"` 的
  ParseArtifact，并在 `warnings` 里写明「文字由 OCR 识别，可能有个别错字」。
"""

from __future__ import annotations

from pathlib import Path

from ...services import structured_parser as sp
from ..contracts import Document, ParseArtifact, ParseOptions, ParseStatus
from .pymupdf_parser import _missing_source
from .stage1_adapter import build_artifact_from_stage1, failure_artifact

PARSER_NAME = "ocr"
PARSER_VERSION = "ocr-parser-1.0.0"


class OcrParser:
    """本地 OCR 解析适配器（实现 `Parser` 协议）。"""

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
            return _missing_source(document, self.name, self.version, "ocr",
                                   str(source_path))
        try:
            result = sp.parse_document(
                str(path),
                engine="pymupdf",
                pages=opts.pages,
                extract_tables=False,
            )
        except Exception as exc:  # noqa: BLE001 - 解析失败如实返回 error
            return failure_artifact(
                document,
                parser=self.name,
                parser_version=self.version,
                mode="ocr",
                status=ParseStatus.ERROR.value,
                warnings=[f"OCR 解析异常：{type(exc).__name__}: {exc}"],
            )
        source = result.get("source") or {}
        if result.get("status") == "ok" and source.get("mode") != "ocr":
            return failure_artifact(
                document,
                parser=self.name,
                parser_version=self.version,
                mode="ocr",
                status=ParseStatus.UNAVAILABLE.value,
                warnings=[
                    "该文档存在可提取文字层，无需 OCR；请使用 pymupdf 解析器"
                ],
                source_sha256=source.get("sha256"),
            )
        return build_artifact_from_stage1(
            document,
            result,
            parser=self.name,
            parser_version=self.version,
            engine="pymupdf",
            options=opts,
            failure_mode="ocr",
        )


__all__ = ["PARSER_NAME", "PARSER_VERSION", "OcrParser"]
