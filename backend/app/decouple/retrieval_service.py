"""统一 RetrievalService facade（解耦契约 §9，`decoupling-v1.1`）。

问答 / Agent / MCP / 素材等**唯一检索入口**；调用方不得再直读 `task_blocks`。
迁移期默认 `legacy`（旧链路不变）；`DOCWISE_DECOUPLE_ENABLED=false` 时恒走 legacy。
"""

from __future__ import annotations

import inspect
from typing import Any, Protocol, runtime_checkable

from ..config import settings
from .contracts import (
    CONTRACT_VERSION,
    ChunkAdminUnavailableError,
    ChunkGeneration,
    ChunkListPage,
    IndexReport,
    RetrievalChunk,
    RetrievalChunkRevision,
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


@runtime_checkable
class ChunkAdminService(Protocol):
    """v2 可选管理能力协议（B 的 ChunksRetrievalService / Dual 实现）。

    facade 以可选方法转发；旧后端未实现时抛 `ChunkAdminUnavailableError`
    （D 路由映射 409 `not_migrated`）。不加入 `RetrievalService` 主协议，
    避免破坏 legacy 适配器/既有测试的 isinstance 检查。
    """

    def list_chunks(
        self, *, user_id: int, document_id: int, generation: str | None = None,
        chunk_type: str | None = None, status: str | None = None,
        page: int | None = None, limit: int = 50, cursor: str | None = None,
    ) -> ChunkListPage: ...

    def get_chunk(
        self, *, user_id: int, chunk_key: str, generation: str | None = None,
    ) -> RetrievalChunk: ...

    def list_chunk_revisions(
        self, *, user_id: int, chunk_key: str, limit: int = 200,
    ) -> list[RetrievalChunkRevision]: ...

    def set_chunk_locked(
        self, *, user_id: int, chunk_key: str, locked: bool,
        generation: str | None = None,
    ) -> RetrievalChunk: ...

    def archive_chunk(
        self, *, user_id: int, chunk_key: str, generation: str | None = None,
    ) -> RetrievalChunk: ...

    def restore_chunk(
        self, *, user_id: int, chunk_key: str, generation: str | None = None,
    ) -> RetrievalChunk: ...

    def list_generations(
        self, *, user_id: int, document_id: int,
    ) -> list[ChunkGeneration]: ...

    def build_generation(
        self, *, user_id: int, document_id: int,
        parse_artifact_id: int | None = None,
        chunker_version: str | None = None,
    ) -> IndexReport: ...

    def rollback_generation(
        self, *, user_id: int, document_id: int, generation: str,
    ) -> ChunkGeneration: ...


def _call_with_optional_kwargs(fn: Any, required: dict[str, Any],
                               optional: dict[str, Any]) -> Any:
    """仅向支持的后端方法转发新增可选参数（旧 fake/适配器签名保持兼容）。"""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        params = {}
    accepts_var_kw = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
    kwargs = dict(required)
    for key, value in optional.items():
        if accepts_var_kw or key in params:
            kwargs[key] = value
    return fn(**kwargs)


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
        expected_revision: int | None = None,
        reindex: bool = True,
        generation: str | None = None,
    ) -> RetrievalChunk:
        return _call_with_optional_kwargs(
            self.backend.edit_chunk,
            {"user_id": user_id, "chunk_key": chunk_key, "text": text,
             "note": note},
            {"expected_revision": expected_revision, "reindex": reindex,
             "generation": generation},
        )

    def rollback_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        revision: int,
        expected_revision: int | None = None,
        reindex: bool = True,
        generation: str | None = None,
    ) -> RetrievalChunk:
        return _call_with_optional_kwargs(
            self.backend.rollback_chunk,
            {"user_id": user_id, "chunk_key": chunk_key,
             "revision": revision},
            {"expected_revision": expected_revision, "reindex": reindex,
             "generation": generation},
        )

    # ---- v2 可选管理能力（P6 冻结签名；旧后端缺失时抛
    # ChunkAdminUnavailableError） ----

    def _require_method(self, name: str) -> Any:
        fn = getattr(self.backend, name, None)
        if fn is None or not callable(fn):
            raise ChunkAdminUnavailableError(
                f"当前检索后端不支持 {name}（需 chunks 后端且已迁移 v2）"
            )
        return fn

    def list_chunks(
        self,
        *,
        user_id: int,
        document_id: int,
        generation: str | None = None,
        chunk_type: str | None = None,
        status: str | None = None,
        page: int | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> ChunkListPage:
        fn = self._require_method("list_chunks")
        return fn(
            user_id=user_id, document_id=document_id, generation=generation,
            chunk_type=chunk_type, status=status, page=page, limit=limit,
            cursor=cursor,
        )

    def get_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        generation: str | None = None,
    ) -> RetrievalChunk:
        fn = self._require_method("get_chunk")
        return fn(user_id=user_id, chunk_key=chunk_key, generation=generation)

    def list_chunk_revisions(
        self,
        *,
        user_id: int,
        chunk_key: str,
        limit: int = 200,
    ) -> list[RetrievalChunkRevision]:
        fn = self._require_method("list_chunk_revisions")
        return fn(user_id=user_id, chunk_key=chunk_key, limit=limit)

    def set_chunk_locked(
        self,
        *,
        user_id: int,
        chunk_key: str,
        locked: bool,
        generation: str | None = None,
    ) -> RetrievalChunk:
        fn = self._require_method("set_chunk_locked")
        return fn(
            user_id=user_id, chunk_key=chunk_key, locked=locked,
            generation=generation,
        )

    def archive_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        generation: str | None = None,
    ) -> RetrievalChunk:
        fn = self._require_method("archive_chunk")
        return fn(user_id=user_id, chunk_key=chunk_key, generation=generation)

    def restore_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        generation: str | None = None,
    ) -> RetrievalChunk:
        fn = self._require_method("restore_chunk")
        return fn(user_id=user_id, chunk_key=chunk_key, generation=generation)

    def list_generations(
        self,
        *,
        user_id: int,
        document_id: int,
    ) -> list[ChunkGeneration]:
        fn = self._require_method("list_generations")
        return fn(user_id=user_id, document_id=document_id)

    def build_generation(
        self,
        *,
        user_id: int,
        document_id: int,
        parse_artifact_id: int | None = None,
        chunker_version: str | None = None,
    ) -> IndexReport:
        fn = self._require_method("build_generation")
        return fn(
            user_id=user_id, document_id=document_id,
            parse_artifact_id=parse_artifact_id,
            chunker_version=chunker_version,
        )

    def rollback_generation(
        self,
        *,
        user_id: int,
        document_id: int,
        generation: str,
    ) -> ChunkGeneration:
        fn = self._require_method("rollback_generation")
        return fn(
            user_id=user_id, document_id=document_id, generation=generation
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
        # weknora-agent-v2 追加键（契约 §7 / §15.4；旧键形状不变）
        "generation": result.generation,
        "chunker_version": result.chunker_version,
        "embedding_cache": dict(result.embedding_cache or {}),
        "context_expanded": int(result.context_expanded or 0),
    }


__all__ = [
    "ChunkAdminService",
    "RetrievalService",
    "RetrievalServiceFacade",
    "VALID_BACKENDS",
    "configured_backend",
    "get_retrieval_service",
    "result_to_legacy_ask",
]
