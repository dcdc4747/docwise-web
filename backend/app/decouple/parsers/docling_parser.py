"""Docling 结构化解析适配器（W1-C1；复用阶段1 可选引擎服务）。

要求阶段1 开关 `DOCWISE_STAGE1_STRUCTURED_PARSER=true` 且配置了 Docling 解释器
（`DOCWISE_STAGE1_DOCLING_PYTHON`）；不满足时如实返回 `status="unavailable"` +
中文 warnings，不静默退回、不编造表格/公式。
"""

from __future__ import annotations

from .stage1_adapter import Stage1EngineParser

PARSER_NAME = "docling"
PARSER_VERSION = "docling-parser-1.0.0"


class DoclingParser(Stage1EngineParser):
    name = PARSER_NAME
    version = PARSER_VERSION
    engine = "docling"
    mode_default = "structured"


__all__ = ["PARSER_NAME", "PARSER_VERSION", "DoclingParser"]
