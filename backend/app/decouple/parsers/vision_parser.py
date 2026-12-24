"""视觉解析适配器（W1-C1 占位：如实返回 unavailable，不调用模型、不编造）。

阶段1 的视觉补读（`app/services/vision_read.py`，`glm-4v-flash`）是**单区域核对**
（输入 task_id + page + bbox + 问题 → 返回该区域的核对结果），不产出整篇
`ParseArtifact`；本波次不把它伪装成整篇视觉解析，也不发起任何网络/付费调用。
后续若要做整篇视觉解析（逐页渲染 + 结构化），另行设计与验收。
"""

from __future__ import annotations

from ..contracts import Document, ParseArtifact, ParseOptions, ParseStatus
from .stage1_adapter import failure_artifact

PARSER_NAME = "vision"
PARSER_VERSION = "vision-parser-1.0.0"

_UNAVAILABLE_WARNING = (
    "视觉解析适配器未接入：阶段1 视觉补读仅支持单区域核对，"
    "不产出整篇 ParseArtifact；本次未调用视觉模型"
)


class VisionParser:
    """视觉解析占位适配器（实现 `Parser` 协议，固定 unavailable）。"""

    name = PARSER_NAME
    version = PARSER_VERSION

    def parse(
        self,
        document: Document,
        source_path: str,
        options: ParseOptions | None = None,
    ) -> ParseArtifact:
        return failure_artifact(
            document,
            parser=self.name,
            parser_version=self.version,
            mode="structured",
            status=ParseStatus.UNAVAILABLE.value,
            warnings=[_UNAVAILABLE_WARNING],
        )


__all__ = ["PARSER_NAME", "PARSER_VERSION", "VisionParser"]
