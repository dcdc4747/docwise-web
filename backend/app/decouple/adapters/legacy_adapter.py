"""legacy 检索适配器（D，W1-D1）：旧 ``task_blocks`` → ``RetrievalService`` 协议。

定位：迁移期 ``DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`` 时由 facade
（``decouple.retrieval_service.get_retrieval_service``）委托给本类；**只读**旧表
（``tasks`` / ``task_blocks`` / ``task_blocks_fts``），不改变旧 ``/ask`` 行为，
也不写任何新表。

映射口径与 ``scripts/migrate_decouple_v1.py`` 保持一致（同一份旧数据迁移前后
``chunk_key`` / ``evidence_key`` / ``table_key`` 对得上）：

- ``evidence_key`` = ``ev:{document_id}:{block_id}``
- ``chunk_key`` = ``chk:{document_id}:{chunk_type}:{page|na}:{ordinal}:{hash8}``
- ``chunk_type``：有 ``layout.table_id`` 的表体 → ``table``（``table_protected``）；
  文字形如表题的块 → ``caption``；其余 → ``paragraph``
- ``legacy_block_id`` = 旧 ``block_id``；``legacy_task_id`` = 旧 ``tasks.id``
- ``document_id``：已迁移时取 ``documents.legacy_task_id → document_id``；
  未迁移（无 ``documents`` 行）时退回旧 ``task_id``（如实兼容，不编造映射）

范围与权限：按 ``user_id`` 收口；排除回收站（``deleted_at`` 非空）与归档
（``archived_at`` 非空）的文献。检索失败不抛栈，按降级矩阵返回 ``degraded=True``
的结果（不伪造命中）。
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from sqlite3 import OperationalError
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ...config import settings
from ...db import SessionLocal
from ...engine import is_native_pair
from ...models import (
    Document as DocumentRow,
)
from ...models import (
    ParseArtifact as ParseArtifactRow,
)
from ...models import (
    Task,
    TaskBlock,
)
from ...services.evidence_coverage import normalize_table_id, parse_table_caption
from ...services.search import (
    fts_hits_for_task,
    task_query_tokens,
    task_short_cjk_terms,
)
from ..contracts import (
    ChunkLevel,
    ChunkType,
    EvidenceStatus,
    IndexReport,
    RetrievalChunk,
    RetrievalHit,
    RetrievalQuery,
    RetrievalResult,
    SourceLocator,
)

logger = logging.getLogger(__name__)

DEFAULT_TOP_K = 8
MAX_TOP_K = 20
_CLOCK = time.perf_counter
_PAGE_RE = re.compile(r"^p(\d+)_b\d+$")
_CHUNK_DOC_RE = re.compile(r"^chk:(\d+):")
_TABLE_QUERY_RE = re.compile(
    r"(?:\btable\b|\btab\.?\b|表)\s*([A-Za-z]?\.?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


def _page_of(block_id: str, layout: dict | None) -> int | None:
    """``p{0 起页序}_b{n}`` → 人读页码（1 起）；否则看 layout.page；都不行 None。"""
    match = _PAGE_RE.match(block_id or "")
    if match:
        return int(match.group(1)) + 1
    if isinstance(layout, dict):
        page = layout.get("page")
        if isinstance(page, int) and page >= 1:
            return page
    return None


def _bbox_of(layout: dict | None) -> list[float] | None:
    if not isinstance(layout, dict):
        return None
    if isinstance(layout.get("bbox"), list) and len(layout["bbox"]) == 4:
        return [float(x) for x in layout["bbox"]]
    coords = [layout.get(k) for k in ("x0", "y0", "x1", "y1")]
    if all(isinstance(v, (int, float)) for v in coords):
        return [float(v) for v in coords]
    return None


def _source_channel(task: Task, layout: dict | None) -> str:
    if isinstance(layout, dict):
        raw = layout.get("source")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    if (task.text_source or "").strip().lower() == "ocr":
        return "ocr"
    if is_native_pair(task.source_lang, task.target_lang):
        return "text-layer"
    return "engine"


def _evidence_status(channel: str) -> str:
    return EvidenceStatus.OCR_UNVERIFIED.value if channel == "ocr" else (
        EvidenceStatus.UNVERIFIED.value
    )


def _short_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]


def _chunk_key(
    document_id: int, chunk_type: str, page: int | None, ordinal: int, block_id: str
) -> str:
    page_part = str(page) if page is not None else "na"
    return (
        f"chk:{document_id}:{chunk_type}:{page_part}:{ordinal}:"
        f"{_short_hash(f'{document_id}|{block_id}')}"
    )


def requested_table_ids(query: str | None) -> set[str]:
    """从问题文本抽取表号（Table E.5 / Tab. 2 / 表 1）→ ``{"E.5"}``。"""
    out: set[str] = set()
    for match in _TABLE_QUERY_RE.finditer(query or ""):
        table_id = normalize_table_id(match.group(1))
        if table_id:
            out.add(table_id)
    return out


def _normalize_requested(mode: str | None) -> str:
    value = (mode or "auto").strip().lower()
    return value if value in {"auto", "hybrid", "fts"} else "auto"


def _stage(name: str, *, ok: bool, n_in: int, n_out: int, started: float) -> dict:
    return {
        "name": name,
        "ok": ok,
        "n_in": int(n_in),
        "n_out": int(n_out),
        "ms": round((_CLOCK() - started) * 1000.0, 2),
    }


@dataclass
class _BlockView:
    """一个旧 task_block 的只读视图（含与迁移脚本同口径的稳定键）。"""

    document_id: int
    legacy_task_id: int
    ordinal: int
    block_id: str
    raw_text: str
    translated: str
    layout: dict | None
    page: int | None
    bbox: list[float] | None
    table_number: str | None
    table_key: str | None
    header_context: str | None
    is_table_body: bool
    is_table_caption: bool
    chunk_type: str
    chunk_level: str
    source_channel: str
    evidence_status: str
    evidence_key: str
    chunk_key: str
    text: str
    flags: list[str] = field(default_factory=list)


class LegacyRetrievalService:
    """实现 ``RetrievalService`` 协议：从旧 ``task_blocks`` 映射统一结果。"""

    name = "legacy"

    def __init__(
        self,
        session_factory: Callable[[], Session] | None = None,
        *,
        artifact_root: str | Path | None = None,
    ) -> None:
        self._session_factory = session_factory or SessionLocal
        # 保留参数位以便后续波次接管产物路径；legacy 适配器本身不写任何文件。
        self._artifact_root = artifact_root

    # ---- RetrievalService: retrieve ----
    def retrieve(self, query: RetrievalQuery) -> RetrievalResult:
        started = _CLOCK()
        requested = _normalize_requested(query.mode)
        top_k = max(1, min(int(query.top_k or DEFAULT_TOP_K), MAX_TOP_K))
        trace_id = uuid.uuid4().hex
        query_text = (query.query or "").strip()
        if not query_text:
            return RetrievalResult(
                requested=requested,
                used="legacy_fts",
                degraded=False,
                stages=[_stage("fts", ok=True, n_in=0, n_out=0, started=started)],
                items=[],
                trace_id=trace_id,
            )
        try:
            with self._session_factory() as db:
                if query.document_ids:
                    items, stages, used, degraded, reason, error = (
                        self._retrieve_scoped(
                            db,
                            user_id=query.user_id,
                            document_ids=list(query.document_ids),
                            query_text=query_text,
                            requested=requested,
                            top_k=top_k,
                        )
                    )
                else:
                    items, stages, used, degraded, reason, error = (
                        self._retrieve_library(
                            db,
                            user_id=query.user_id,
                            query_text=query_text,
                            requested=requested,
                            top_k=top_k,
                        )
                    )
                items = self._apply_filters(items, query.filters or {})
                explicit_tables = {
                    normalize_table_id(str(number))
                    for number in (query.table_numbers or [])
                }
                explicit_tables.discard("")
                items = self._apply_table_scope(items, explicit_tables)
        except Exception as exc:  # noqa: BLE001 - 检索异常不得让调用方 500
            logger.warning(
                "legacy 适配器检索异常（如实降级）：%s", type(exc).__name__
            )
            return RetrievalResult(
                requested=requested,
                used="legacy_fts",
                degraded=True,
                fallback_reason="legacy_adapter_error",
                stages=[],
                items=[],
                error=type(exc).__name__,
                trace_id=trace_id,
            )
        return RetrievalResult(
            requested=requested,
            used=used,
            degraded=degraded,
            fallback_reason=reason,
            stages=stages,
            items=items[:top_k],
            error=error,
            trace_id=trace_id,
        )

    # ---- RetrievalService: get_chunks ----
    def get_chunks(
        self,
        *,
        user_id: int,
        chunk_keys: list[str],
        include_parent: bool = False,
    ) -> list[RetrievalChunk]:
        """按 ``chunk_key`` 取只读块视图（legacy 无父子块，忽略 include_parent）。"""
        del include_parent  # legacy task_blocks 没有父子块结构
        keys = [str(key) for key in (chunk_keys or [])]
        if not keys:
            return []
        wanted = set(keys)
        doc_ids: set[int] = set()
        for key in keys:
            match = _CHUNK_DOC_RE.match(key)
            if match:
                doc_ids.add(int(match.group(1)))
        found: dict[str, RetrievalChunk] = {}
        with self._session_factory() as db:
            for doc_id in sorted(doc_ids):
                task = self._resolve_task(db, user_id=user_id, document_id=doc_id)
                if task is None:
                    continue
                views = self._load_views(db, task, document_id=doc_id)
                if not views:
                    continue
                real_document_id = views[0].document_id
                artifact_id = self._current_artifact_id(db, real_document_id)
                for view in views:
                    if view.chunk_key in wanted:
                        found[view.chunk_key] = self._chunk_from_view(
                            view, artifact_id=artifact_id or 0
                        )
        return [found[key] for key in keys if key in found]

    def list_chunks(
        self, *, user_id: int, document_id: int
    ) -> list[RetrievalChunk]:
        """列出某文档的全部只读块视图（按旧块顺序；供 Agent read_blocks 适配）。"""
        with self._session_factory() as db:
            task = self._resolve_task(db, user_id=user_id, document_id=document_id)
            if task is None:
                return []
            views = self._load_views(db, task, document_id=document_id)
            if not views:
                return []
            artifact_id = self._current_artifact_id(db, views[0].document_id) or 0
            return [
                self._chunk_from_view(view, artifact_id=artifact_id)
                for view in views
            ]

    # ---- RetrievalService: 新索引写操作（legacy 只读，如实不支持） ----
    def rebuild_index(
        self,
        *,
        user_id: int,
        document_id: int,
        parse_artifact_id: int | None = None,
        preserve_edits: bool = True,
    ) -> IndexReport:
        del user_id, document_id, parse_artifact_id, preserve_edits
        return IndexReport(
            errors=[
                "legacy 适配器不维护新检索索引：rebuild_index 未实现"
                "（legacy 后端只读旧 task_blocks）"
            ]
        )

    def edit_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        text: str,
        note: str | None = None,
    ) -> RetrievalChunk:
        del user_id, chunk_key, text, note
        raise NotImplementedError(
            "legacy 适配器不支持编辑检索块（编辑需切到 chunks 后端）"
        )

    def rollback_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        revision: int,
    ) -> RetrievalChunk:
        del user_id, chunk_key, revision
        raise NotImplementedError(
            "legacy 适配器不支持检索块回滚（需切到 chunks 后端）"
        )

    # ---- 检索：按文档（旧 task）范围 ----
    def _retrieve_scoped(
        self,
        db: Session,
        *,
        user_id: int,
        document_ids: list[int],
        query_text: str,
        requested: str,
        top_k: int,
    ) -> tuple[list[RetrievalHit], list[dict], str, bool, str | None, str | None]:
        all_hits: list[RetrievalHit] = []
        stages: list[dict] = []
        used_values: list[str] = []
        degraded = False
        reason: str | None = None
        error: str | None = None
        for document_id in document_ids:
            task = self._resolve_task(
                db, user_id=user_id, document_id=document_id
            )
            if task is None:
                continue
            if requested != "fts" and settings.docwise_stage1_hybrid_retrieval:
                hybrid = self._task_hybrid(
                    db,
                    task=task,
                    user_id=user_id,
                    query_text=query_text,
                    requested=requested,
                    top_k=top_k,
                )
                if hybrid is not None:
                    hits, task_stages, used, task_degraded, task_reason, task_error = (
                        hybrid
                    )
                    all_hits.extend(hits)
                    stages.extend(task_stages)
                    used_values.append(used)
                    degraded = degraded or task_degraded
                    reason = reason or task_reason
                    error = error or task_error
                    continue
                # 混合检索不可用 → 本任务降级 FTS（如实标记 degraded）
                hits, task_stages, used = self._task_fts(
                    db,
                    task=task,
                    user_id=user_id,
                    query_text=query_text,
                    top_k=top_k,
                )
                all_hits.extend(hits)
                stages.extend(task_stages)
                used_values.append(used)
                degraded = True
                reason = reason or "legacy_hybrid_unavailable"
                error = error or "legacy_hybrid_unavailable"
                continue
            hits, task_stages, used = self._task_fts(
                db,
                task=task,
                user_id=user_id,
                query_text=query_text,
                top_k=top_k,
            )
            all_hits.extend(hits)
            stages.extend(task_stages)
            used_values.append(used)

        used = self._merge_used(used_values)
        all_hits.sort(key=_merge_sort_key)
        return all_hits, stages, used, degraded, reason, error

    def _task_hybrid(
        self,
        db: Session,
        *,
        task: Task,
        user_id: int,
        query_text: str,
        requested: str,
        top_k: int,
    ) -> tuple[
        list[RetrievalHit], list[dict], str, bool, str | None, str | None
    ] | None:
        """委托旧混合检索（B2 ``services.retrieval``）；异常返回 None 由调用方降级。"""
        try:
            from ...services import retrieval as legacy_retrieval
        except Exception:  # noqa: BLE001 - 旧模块不可用则走 FTS 降级
            return None
        try:
            result = legacy_retrieval.retrieve(
                db,
                user_id=user_id,
                task_id=task.id,
                query=query_text,
                limit=top_k,
                requested=requested,
            )
        except Exception:  # noqa: BLE001 - 旧混合检索异常 → 降级 FTS
            logger.warning("旧混合检索不可用，legacy 适配器降级 FTS", exc_info=False)
            return None
        views = {view.block_id: view for view in self._load_views(db, task)}
        hits: list[RetrievalHit] = []
        for candidate in result.items:
            view = views.get(candidate.block_id)
            if view is None:
                continue
            flags = ["legacy"]
            for flag in candidate.flags or []:
                if flag not in flags:
                    flags.append(flag)
            if view.is_table_body and "table_protected" not in flags:
                flags.append("table_protected")
            hits.append(
                self._hit_from_view(
                    view,
                    task=task,
                    scores=dict(candidate.scores or {}),
                    ranks=dict(candidate.ranks or {}),
                    flags=flags,
                )
            )
        used = {
            "hybrid_rerank": "legacy_hybrid_rerank",
            "hybrid_rrf": "legacy_hybrid_rrf",
            "fts": "legacy_fts",
        }.get(result.used, "legacy_fts")
        stages = [dict(stage) for stage in (result.stages or [])]
        return (
            hits,
            stages,
            used,
            bool(result.degraded),
            result.fallback_reason,
            result.error,
        )

    def _task_fts(
        self,
        db: Session,
        *,
        task: Task,
        user_id: int,
        query_text: str,
        top_k: int,
    ) -> tuple[list[RetrievalHit], list[dict], str]:
        """任务内 FTS5 召回（口径与旧 ``fts_hits_for_task`` 一致），含表号筛选。"""
        started = _CLOCK()
        views = self._load_views(db, task)
        view_by_id = {view.block_id: view for view in views}
        try:
            raw_hits = fts_hits_for_task(
                db,
                user_id=user_id,
                task_id=task.id,
                query=query_text,
                limit=top_k,
            )
            ok = True
        except Exception:  # noqa: BLE001 - FTS 异常按无命中处理，不阻断
            logger.warning("legacy 适配器 FTS 异常（按无命中处理）", exc_info=False)
            raw_hits = []
            ok = False

        requested_tables = requested_table_ids(query_text)
        matching_ids = [
            view.block_id
            for view in views
            if requested_tables and view.table_number in requested_tables
        ]
        table_scope_active = bool(requested_tables and matching_ids)

        def allowed(view: _BlockView) -> bool:
            if not table_scope_active:
                return True
            return (
                view.table_number is None
                or view.table_number in requested_tables
            )

        hits: list[RetrievalHit] = []
        seen: set[str] = set()
        if table_scope_active:
            for block_id in matching_ids:
                view = view_by_id.get(block_id)
                if view is None or block_id in seen:
                    continue
                seen.add(block_id)
                hits.append(
                    self._hit_from_view(
                        view, task=task, flags=_base_flags(view)
                    )
                )
        for rank, raw in enumerate(raw_hits, start=1):
            block_id = raw["block_id"]
            if block_id in seen:
                continue
            view = view_by_id.get(block_id)
            if view is None or not allowed(view):
                continue
            seen.add(block_id)
            hits.append(
                self._hit_from_view(
                    view,
                    task=task,
                    scores={"fts": float(raw.get("score", 0.0))},
                    ranks={"fts": rank},
                    flags=_base_flags(view),
                )
            )
        stages = [_stage("fts", ok=ok, n_in=0, n_out=len(raw_hits), started=started)]
        return hits[:top_k], stages, "legacy_fts"

    # ---- 检索：全库范围（无 document_ids） ----
    def _retrieve_library(
        self,
        db: Session,
        *,
        user_id: int,
        query_text: str,
        requested: str,
        top_k: int,
    ) -> tuple[list[RetrievalHit], list[dict], str, bool, str | None, str | None]:
        """全库 FTS（等价旧 ``search_blocks`` 的范围）：旧混合检索按篇才有，
        全库范围只做 FTS；``requested=hybrid`` 时如实标 degraded。"""
        started = _CLOCK()
        rows: list[Any] = []
        tokens = task_query_tokens(query_text)
        if tokens:
            params = {
                "user_id": user_id,
                "q": " OR ".join(f'"{token}"' for token in tokens),
                "limit": top_k,
            }
            try:
                rows = db.execute(text(_LIBRARY_FTS_SQL), params).all()
            except OperationalError:
                rows = []
        if not rows:
            terms = task_short_cjk_terms(query_text)
            if terms:
                params = {"user_id": user_id, "limit": top_k}
                clauses: list[str] = []
                for idx, term in enumerate(terms):
                    key = f"p{idx}"
                    params[key] = f"%{term}%"
                    clauses.append(
                        f"(tb.translated LIKE :{key} OR tb.text LIKE :{key})"
                    )
                sql = _LIBRARY_LIKE_SQL.format(
                    clauses=" OR ".join(clauses)
                )
                rows = db.execute(text(sql), params).all()

        stages = [_stage("fts", ok=True, n_in=0, n_out=len(rows), started=started)]
        grouped: dict[int, list[tuple[int, Any]]] = {}
        for rank, row in enumerate(rows, start=1):
            grouped.setdefault(int(row[0]), []).append((rank, row))
        hits: list[RetrievalHit] = []
        for task_id in sorted(grouped):
            task = self._load_active_task(db, user_id=user_id, task_id=task_id)
            if task is None:
                continue
            views = {view.block_id: view for view in self._load_views(db, task)}
            for rank, row in grouped[task_id]:
                _tid, block_id, _raw, _translated = row[0], row[1], row[2], row[3]
                score = float(row[4]) if len(row) > 4 and row[4] is not None else 0.0
                view = views.get(block_id)
                if view is None:
                    continue
                hits.append(
                    self._hit_from_view(
                        view,
                        task=task,
                        scores={"fts": score},
                        ranks={"fts": rank},
                        flags=_base_flags(view),
                    )
                )
        requested_tables = requested_table_ids(query_text)
        hits = self._apply_table_scope(hits, requested_tables)
        degraded = requested == "hybrid"
        reason = "legacy_library_scope_fts_only" if degraded else None
        return (
            hits,
            stages,
            "legacy_fts",
            degraded,
            reason,
            reason,
        )

    # ---- 视图构建（与迁移脚本同口径） ----
    def _load_views(
        self, db: Session, task: Task, *, document_id: int | None = None
    ) -> list[_BlockView]:
        doc_id = (
            document_id
            if document_id is not None
            else self._document_id_for_task(db, task.id)
        )
        rows = db.scalars(
            select(TaskBlock)
            .where(TaskBlock.task_id == task.id)
            .order_by(TaskBlock.id)
        ).all()
        views: list[_BlockView] = []
        for ordinal, block in enumerate(rows, start=1):
            views.append(self._view_of(doc_id, task, ordinal, block))
        return views

    def _view_of(
        self, document_id: int, task: Task, ordinal: int, block: TaskBlock
    ) -> _BlockView:
        layout = block.layout if isinstance(block.layout, dict) else {}
        page = _page_of(block.block_id, layout)
        bbox = _bbox_of(layout)
        channel = _source_channel(task, layout)
        status = _evidence_status(channel)
        raw_text = block.text or ""
        translated = block.translated or ""
        parsed_caption = parse_table_caption(raw_text)
        table_number: str | None = None
        if layout.get("table_id"):
            table_number = normalize_table_id(str(layout["table_id"]))
        if table_number:
            table_key = f"tbl:{document_id}:{table_number}"
            header_context = (
                str(layout.get("table_header") or "").strip() or None
            )
        else:
            table_key = None
            header_context = None
            if parsed_caption:
                # 表题块也带表号（契约 §6：表号引用校验）；table_key 仍为空，
                # 与迁移脚本口径一致（表题不是表体）。
                table_number = parsed_caption[0]
        if table_key:
            chunk_type = ChunkType.TABLE.value
            chunk_level = ChunkLevel.TABLE.value
            chunk_text = (
                f"{header_context}\n{raw_text}" if header_context else raw_text
            ).strip()
        elif parsed_caption:
            chunk_type = ChunkType.CAPTION.value
            chunk_level = ChunkLevel.PARAGRAPH.value
            chunk_text = raw_text
        else:
            chunk_type = ChunkType.PARAGRAPH.value
            chunk_level = ChunkLevel.PARAGRAPH.value
            chunk_text = raw_text
        chunk_key = _chunk_key(
            document_id, chunk_type, page, ordinal, block.block_id
        )
        view = _BlockView(
            document_id=document_id,
            legacy_task_id=task.id,
            ordinal=ordinal,
            block_id=block.block_id,
            raw_text=raw_text,
            translated=translated,
            layout=layout,
            page=page,
            bbox=bbox,
            table_number=table_number,
            table_key=table_key,
            header_context=header_context,
            is_table_body=bool(table_key),
            is_table_caption=bool(parsed_caption) and not table_key,
            chunk_type=chunk_type,
            chunk_level=chunk_level,
            source_channel=channel,
            evidence_status=status,
            evidence_key=f"ev:{document_id}:{block.block_id}",
            chunk_key=chunk_key,
            text=chunk_text,
        )
        view.flags = _base_flags(view)
        return view

    def _hit_from_view(
        self,
        view: _BlockView,
        *,
        task: Task,
        scores: dict[str, float] | None = None,
        ranks: dict[str, int] | None = None,
        flags: list[str] | None = None,
    ) -> RetrievalHit:
        return RetrievalHit(
            chunk_key=view.chunk_key,
            document_id=view.document_id,
            text=view.text,
            legacy_task_id=task.id,
            evidence_key=view.evidence_key,
            legacy_block_id=view.block_id,
            table_key=view.table_key,
            table_number=view.table_number,
            page=view.page,
            markdown=None,
            heading_path=[],
            chunk_type=view.chunk_type,
            chunk_level=view.chunk_level,
            parent_chunk_key=None,
            source_locator=self._locator_of(view),
            source_channel=view.source_channel,
            evidence_status=view.evidence_status,
            revision=1,
            scores=dict(scores or {}),
            ranks=dict(ranks or {}),
            flags=list(flags if flags is not None else view.flags),
        )

    def _chunk_from_view(
        self, view: _BlockView, *, artifact_id: int
    ) -> RetrievalChunk:
        content_hash = hashlib.sha256(view.text.encode("utf-8")).hexdigest()
        return RetrievalChunk(
            document_id=view.document_id,
            parse_artifact_id=artifact_id,
            chunk_key=view.chunk_key,
            text=view.text,
            chunk_type=view.chunk_type,
            chunk_level=view.chunk_level,
            parent_chunk_key=None,
            child_chunk_keys=[],
            evidence_key=view.evidence_key,
            evidence_keys=[view.evidence_key],
            table_key=view.table_key,
            table_number=view.table_number,
            ordinal=view.ordinal,
            page=view.page,
            markdown=None,
            heading_path=[],
            header_context=view.header_context if view.table_key else None,
            table_protected=bool(view.table_key),
            source_locator=self._locator_of(view),
            source_channel=view.source_channel,
            evidence_status=view.evidence_status,
            editable=True,
            locked=False,
            revision=1,
            content_hash=content_hash,
            index_state="fresh",
            status="active",
        )

    def _locator_of(self, view: _BlockView) -> SourceLocator:
        return SourceLocator(
            document_id=view.document_id,
            parse_artifact_id=None,
            page=view.page,
            bbox=view.bbox,
            block_id=view.block_id,
            table_key=view.table_key,
            table_number=view.table_number,
            char_start=None,
            char_end=None,
            markdown_anchor=None,
        )

    # ---- 归属/范围解析 ----
    def _document_id_for_task(self, db: Session, task_id: int) -> int:
        doc_id = db.scalar(
            select(DocumentRow.document_id).where(
                DocumentRow.legacy_task_id == task_id
            )
        )
        return int(doc_id) if doc_id is not None else int(task_id)

    def _load_active_task(
        self, db: Session, *, user_id: int, task_id: int
    ) -> Task | None:
        conditions = [
            Task.id == task_id,
            Task.user_id == user_id,
            Task.deleted_at.is_(None),
            Task.archived_at.is_(None),
        ]
        return db.scalar(select(Task).where(*conditions))

    def _resolve_task(
        self, db: Session, *, user_id: int, document_id: int
    ) -> Task | None:
        """document_id → 旧 task（已迁移走 legacy_task_id；未迁移按同号兼容）。"""
        doc = db.get(DocumentRow, document_id)
        if doc is not None:
            if doc.user_id != user_id or doc.status != "active":
                return None
            if doc.archived_at is not None or doc.deleted_at is not None:
                return None
            if doc.legacy_task_id is None:
                return None
            task_id = doc.legacy_task_id
        else:
            task_id = document_id
        return self._load_active_task(db, user_id=user_id, task_id=task_id)

    def _current_artifact_id(self, db: Session, document_id: int) -> int | None:
        artifact_id = db.scalar(
            select(ParseArtifactRow.parse_artifact_id)
            .where(
                ParseArtifactRow.document_id == document_id,
                ParseArtifactRow.is_current.is_(True),
            )
            .order_by(ParseArtifactRow.version.desc())
            .limit(1)
        )
        return int(artifact_id) if artifact_id is not None else None

    # ---- 过滤与合并 ----
    @staticmethod
    def _apply_filters(
        items: list[RetrievalHit], filters: dict[str, Any]
    ) -> list[RetrievalHit]:
        channels = filters.get("source_channel")
        statuses = filters.get("evidence_status")
        out = items
        if isinstance(channels, (list, tuple, set)) and channels:
            wanted = {str(value) for value in channels}
            out = [hit for hit in out if hit.source_channel in wanted]
        if isinstance(statuses, (list, tuple, set)) and statuses:
            wanted = {str(value) for value in statuses}
            out = [hit for hit in out if hit.evidence_status in wanted]
        return out

    @staticmethod
    def _apply_table_scope(
        items: list[RetrievalHit], requested_tables: set[str]
    ) -> list[RetrievalHit]:
        if not requested_tables:
            return items
        matching = [hit for hit in items if hit.table_number in requested_tables]
        if not matching:
            return items
        return [
            hit
            for hit in items
            if hit.table_number is None or hit.table_number in requested_tables
        ]

    @staticmethod
    def _merge_used(used_values: list[str]) -> str:
        unique = set(used_values)
        if not unique:
            return "legacy_fts"
        if unique <= {"legacy_hybrid_rerank"}:
            return "legacy_hybrid_rerank"
        if unique <= {"legacy_hybrid_rerank", "legacy_hybrid_rrf"}:
            return "legacy_hybrid_rrf"
        return "legacy_fts"


def _base_flags(view: _BlockView) -> list[str]:
    flags = ["legacy"]
    if view.is_table_body:
        flags.append("table_body")
        flags.append("table_protected")
    if view.is_table_caption:
        flags.append("table_caption")
    return flags


def _merge_sort_key(hit: RetrievalHit) -> tuple:
    rank = (
        hit.ranks.get("rerank")
        or hit.ranks.get("rrf")
        or hit.ranks.get("fts")
        or 10**6
    )
    return (rank, hit.legacy_task_id or 0, hit.legacy_block_id or "")


_LIBRARY_FTS_SQL = (
    "SELECT tb.task_id, tb.block_id, tb.text, tb.translated, "
    "bm25(task_blocks_fts) AS score "
    "FROM task_blocks_fts f "
    "JOIN task_blocks tb ON tb.id = f.rowid "
    "JOIN tasks t ON t.id = tb.task_id "
    "WHERE t.user_id = :user_id "
    "AND t.deleted_at IS NULL AND t.archived_at IS NULL "
    "AND task_blocks_fts MATCH :q "
    "ORDER BY bm25(task_blocks_fts) ASC, tb.task_id ASC, tb.block_id ASC "
    "LIMIT :limit"
)

_LIBRARY_LIKE_SQL = (
    "SELECT tb.task_id, tb.block_id, tb.text, tb.translated "
    "FROM task_blocks tb "
    "JOIN tasks t ON t.id = tb.task_id "
    "WHERE t.user_id = :user_id "
    "AND t.deleted_at IS NULL AND t.archived_at IS NULL "
    "AND ({clauses}) "
    "ORDER BY tb.task_id ASC, tb.block_id ASC "
    "LIMIT :limit"
)

__all__ = ["LegacyRetrievalService", "requested_table_ids"]
