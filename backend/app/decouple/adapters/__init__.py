"""解耦适配层（D）：legacy / API / Agent 兼容适配器。

- ``legacy_adapter``：旧 ``task_blocks`` → ``RetrievalService`` 协议（只读兼容层）；
- API/Agent 适配留后续波次（W2-D1）。
"""

from .legacy_adapter import LegacyRetrievalService

__all__ = ["LegacyRetrievalService"]
