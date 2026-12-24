"""统一 RetrievalService facade（解耦契约 §9，`decoupling-v1.1`）。

问答 / Agent / MCP / 素材等**唯一检索入口**；调用方不得再直读 `task_blocks`。
迁移期默认 `legacy`（旧链路不变）；`DOCWISE_DECOUPLE_ENABLED=false` 时恒走 legacy。
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from ..config import settings
from .contracts import (
    CONTRACT_VERSION,
    IndexReport,
    RetrievalChunk,
    RetrievalHit,
    RetrievalQuery,
    RetrievalResult,
)

VALID_BACKENDS = ("legacy", "dual", "chunks")


@runtime_checkable
class RetrievalService(Protocol):
    """统一检索服务协议（实现方：B 的 chunks 后端 / D 的 legacy 适配器）。"""

    def retrieve(self, query: RetrievalQuery) -> RetrievalResult: ...

    def get_chunks(
        self,
        *,
        user_id: int,
        chunk_keys: list[str],
        include_parent: bool = False,
    ) -> list[RetrievalChunk]: ...

    def rebuild_index(
        self,
        *,
        user_id: int,
        document_id: int,
        parse_artifact_id: int | None = None,
        preserve_edits: bool = True,
    ) -> IndexReport: ...

    def edit_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        text: str,
        note: str | None = None,
    ) -> RetrievalChunk: ...

    def rollback_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        revision: int,
    ) -> RetrievalChunk: ...


class RetrievalServiceFacade:
    """薄 facade：委托给具体后端，统一补齐 `contract_version`。

    迁移期通过 `settings.docwise_decouple_enabled` / `..._retrieval_backend` 选择：
    - `legacy`：旧 `task_blocks` 适配器（D 提供 `adapters.legacy_adapter`）
    - `chunks`：新 `retrieval_chunks` 后端（B 提供 `retrieval_backend`）
    - `dual`：同时跑两后端，返回 legacy 结果并记录对比（B/D 实现）
    """

    def __init__(self, backend: RetrievalService, *, name: str = "legacy") -> None:
        self.backend = backend
        self.name = name

    def retrieve(self, query: RetrievalQuery) -> RetrievalResult:
        result = self.backend.retrieve(query)
        if not getattr(result, "contract_version", None):
            result.contract_version = CONTRACT_VERSION
        return result

    def get_chunks(
        self,
        *,
        user_id: int,
        chunk_keys: list[str],
        include_parent: bool = False,
    ) -> list[RetrievalChunk]:
        return self.backend.get_chunks(
            user_id=user_id, chunk_keys=chunk_keys, include_parent=include_parent
        )

    def rebuild_index(
        self,
        *,
        user_id: int,
        document_id: int,
        parse_artifact_id: int | None = None,
        preserve_edits: bool = True,
    ) -> IndexReport:
        return self.backend.rebuild_index(
            user_id=user_id,
            document_id=document_id,
            parse_artifact_id=parse_artifact_id,
            preserve_edits=preserve_edits,
        )

    def edit_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        text: str,
        note: str | None = None,
    ) -> RetrievalChunk:
        return self.backend.edit_chunk(
            user_id=user_id, chunk_key=chunk_key, text=text, note=note
        )

    def rollback_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        revision: int,
    ) -> RetrievalChunk:
        return self.backend.rollback_chunk(
            user_id=user_id, chunk_key=chunk_key, revision=revision
        )


def configured_backend() -> str:
    """读取开关：未启用或非法值一律回落 `legacy`（旧链路不变）。"""
    if not bool(getattr(settings, "docwise_decouple_enabled", False)):
        return "legacy"
    value = str(
        getattr(settings, "docwise_decouple_retrieval_backend", "legacy") or ""
    ).strip().lower()
    return value if value in VALID_BACKENDS else "legacy"


def get_retrieval_service() -> RetrievalServiceFacade:
    """按开关构造 facade（实现模块由 D/B 在后续波次提供）。"""
    backend_name = configured_backend()
    if backend_name == "legacy":
        from .adapters.legacy_adapter import LegacyRetrievalService  # D 实现

        return RetrievalServiceFacade(LegacyRetrievalService(), name="legacy")
    if backend_name == "chunks":
        from .retrieval_backend import ChunksRetrievalService  # B 实现

        return RetrievalServiceFacade(ChunksRetrievalService(), name="chunks")
    from .retrieval_backend import DualRetrievalService  # B/D 实现

    return RetrievalServiceFacade(DualRetrievalService(), name="dual")


def result_to_legacy_ask(result: RetrievalResult) -> dict[str, Any]:
    """把 RetrievalResult 转成旧 `/ask` 响应兼容形状（只追加字段，不改旧字段）。"""
    hits: list[RetrievalHit] = list(result.items or [])
    return {
        "mode": "hybrid" if result.used.startswith("chunk_hybrid") else "fts",
        "retrieval": {
            "requested": result.requested,
            "used": result.used,
            "degraded": result.degraded,
            "fallback_reason": result.fallback_reason,
            "stages": list(result.stages or []),
            "error": result.error,
        },
        "source_block_ids": [
            hit.legacy_block_id or hit.chunk_key for hit in hits if hit.legacy_block_id
        ],
    }


__all__ = [
    "RetrievalService",
    "RetrievalServiceFacade",
    "VALID_BACKENDS",
    "configured_backend",
    "get_retrieval_service",
    "result_to_legacy_ask",
]
