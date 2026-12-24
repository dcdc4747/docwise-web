"""新检索后端（解耦契约 §9）：`retrieval_chunks` + `retrieval_chunks_fts`。

波次2（W2-B1）范围：**FTS5 + Dense + RRF + Rerank 混合检索**，实现
`RetrievalService` 协议：

- `retrieve`：按 `user_id` / 文档状态收口；`mode ∈ {auto, hybrid, fts}`：
  - `fts`：仅 FTS5（不调外部模型），`used="chunk_fts"`、`degraded=false`；
  - `auto`/`hybrid`：开关 `settings.docwise_stage1_hybrid_retrieval` 关闭时
    如实走 `chunk_fts`（`degraded=false`，不调外部模型）；开启时
    FTS5 + Dense（`embeddings.embed_texts`，bge-m3）+ RRF（k=60）+
    Rerank（`embeddings.rerank`，bge-reranker-v2-m3），
    `used ∈ {chunk_hybrid_rerank, chunk_hybrid_rrf, chunk_fts}`；
  - 降级矩阵与阶段1 一致：embedding 失败 → `chunk_fts`（`degraded=true`,
    `fallback_reason=<embedding 错误码>`）；rerank 失败 → `chunk_hybrid_rrf`
    （`degraded=true`, `fallback_reason=<rerank 错误码>`）；无命中诚实空结果；
    内部异常不抛栈、不 500；
  - 表号筛选与优先（沿用阶段1口径）：同表号块优先并过滤其他表号，非表块保留；
- `get_chunks`：按 `chunk_key` 取块（`include_parent` 可展开父块）；
- `rebuild_index`：从当前/指定 ParseArtifact 重跑 EvidenceBuilder + Indexer，
  保留 `locked`/用户编辑块；
- `edit_chunk` / `rollback_chunk`：委托 `chunk_edit`。

`DualRetrievalService` 保留 legacy 结果语义，并在 stages 追加 `dual_compare`
（legacy/chunks 的 used/degraded/hit 数/重叠 key 数等可比较信息）。

默认关闭：只有 `DOCWISE_DECOUPLE_ENABLED=true` 且 backend=`chunks`/`dual` 时
facade 才会走到这里；旧 `/ask` 链路在本波次不接线。
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .. import models
from ..config import settings
from ..services import embeddings
from ..services.evidence_coverage import normalize_table_id
from . import chunk_edit, chunk_store
from .chunk_edit import ChunkNotFoundError
from .contracts import (
    IndexOptions,
    IndexReport,
    RetrievalChunk,
    RetrievalHit,
    RetrievalQuery,
    RetrievalResult,
)
from .evidence_builder import EvidenceBuilder
from .indexer import Indexer

logger = logging.getLogger(__name__)

MAX_TOP_K = 20
DEFAULT_TOP_K = 8
DEFAULT_RRF_K = 60
RERANK_DOC_MAX_CHARS = 1200

_CJK_STOPWORDS = set("的了吗呢么吧啊呀这那我你他她它在是有和与或就不都也很")
_TABLE_QUERY_RE = re.compile(
    r"(?:\btable\b|\btab\.?\b|表)\s*([A-Za-z]?\.?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


def _query_tokens(question: str) -> list[str]:
    """问题 → trigram 兼容检索词（ASCII 词 ≥3 原样；CJK 去虚词后 3 字滑窗）。"""
    tokens: list[str] = []
    seen: set[str] = set()
    for word in re.findall(r"[A-Za-z0-9]{3,}", question or ""):
        low = word.lower()
        if low not in seen:
            seen.add(low)
            tokens.append(low)
    for run in re.findall(r"[\u4e00-\u9fff]{3,}", question or ""):
        cleaned = "".join(ch for ch in run if ch not in _CJK_STOPWORDS)
        for index in range(0, max(len(cleaned) - 2, 0)):
            piece = cleaned[index:index + 3]
            if piece and piece not in seen:
                seen.add(piece)
                tokens.append(piece)
    return tokens[:16]


def _short_cjk_terms(question: str) -> list[str]:
    terms: list[str] = []
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", question or ""):
        cleaned = "".join(ch for ch in run if ch not in _CJK_STOPWORDS)
        if 2 <= len(cleaned) <= 3:
            terms.append(cleaned)
    return terms[:6]


def _requested_table_ids(question: str) -> set[str]:
    out: set[str] = set()
    for match in _TABLE_QUERY_RE.finditer(question or ""):
        number = normalize_table_id(match.group(1))
        if number:
            out.add(number)
    return out


def _dedup_flags(flags: list[str]) -> list[str]:
    out: list[str] = []
    for flag in flags:
        if flag not in out:
            out.append(flag)
    return out


def _dedup_ids(ids: Sequence[int]) -> list[int]:
    seen: set[int] = set()
    out: list[int] = []
    for chunk_id in ids:
        if chunk_id not in seen:
            seen.add(chunk_id)
            out.append(chunk_id)
    return out


def _top_n() -> int:
    try:
        value = int(settings.docwise_stage1_hybrid_top_n or DEFAULT_TOP_K)
    except (TypeError, ValueError):
        value = DEFAULT_TOP_K
    return max(1, min(value, MAX_TOP_K))


def _rrf_k() -> int:
    try:
        value = int(settings.docwise_stage1_hybrid_rrf_k or DEFAULT_RRF_K)
    except (TypeError, ValueError):
        value = DEFAULT_RRF_K
    return max(1, value)


def _hybrid_enabled() -> bool:
    return bool(getattr(settings, "docwise_stage1_hybrid_retrieval", False))


def rrf_fuse(
    rank_lists: Sequence[Sequence[int]], k: int = DEFAULT_RRF_K
) -> dict[int, float]:
    """RRF 融合：`score(d) = Σ 1 / (k + rank_i(d))`（rank 从 1 起，k 默认 60）。"""
    scores: dict[int, float] = {}
    for ranked in rank_lists:
        for pos, chunk_id in enumerate(ranked, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + pos)
    return scores


def _stage(name: str, *, ok: bool, n_in: int, n_out: int, started: float) -> dict:
    return {
        "name": name,
        "ok": ok,
        "n_in": int(n_in),
        "n_out": int(n_out),
        "ms": round((time.perf_counter() - started) * 1000.0, 2),
    }


def _embed_text(chunk: Any) -> str:
    """Dense 嵌入文本：标题面包屑（如有）+ chunk.text（表块已含表头补齐）。"""
    body = (chunk.text or "").strip()
    if not body:
        return ""
    path = " > ".join(
        str(item).strip()
        for item in (getattr(chunk, "heading_path", None) or [])
        if str(item).strip()
    )
    return f"{path}\n{body}" if path else body


def _rerank_text(chunk: Any) -> str:
    """重排文本：表体前置 `[Table E.5 表体]` / 表头，统一截断 ≤1200 字符。"""
    body = (chunk.text or "").strip()
    chunk_type = getattr(chunk, "chunk_type", "") or ""
    table_number = getattr(chunk, "table_number", None)
    if chunk_type in ("table", "table_row") and table_number:
        parts = [f"[Table {table_number} 表体]"]
        header = (getattr(chunk, "header_context", None) or "").strip()
        if header and header not in body:
            parts.append(f"表头: {header}")
        if body:
            parts.append(body)
        return "\n".join(parts)[:RERANK_DOC_MAX_CHARS]
    return body[:RERANK_DOC_MAX_CHARS]


def _safe_error(exc: BaseException) -> str:
    message = str(exc)
    return f"{type(exc).__name__}: {message}"[:200] if message else type(exc).__name__


class ChunksRetrievalService:
    """`RetrievalService` 协议的 chunks 后端（FTS5 + Dense + RRF + Rerank）。"""

    def __init__(self, session_factory: Any = None) -> None:
        if session_factory is None:
            from ..db import SessionLocal

            session_factory = SessionLocal
        self._session_factory = session_factory

    # ---- 内部工具 ----

    def _scope_sql(
        self, query: RetrievalQuery
    ) -> tuple[list[str], dict[str, Any]]:
        conditions = [
            "rc.status = 'active'",
            "d.user_id = :user_id",
            "d.status = 'active'",
            "d.archived_at IS NULL",
            "d.deleted_at IS NULL",
            "pa.is_current = 1",
        ]
        params: dict[str, Any] = {"user_id": int(query.user_id)}
        if query.document_ids:
            names = []
            for index, doc_id in enumerate(query.document_ids):
                name = f"doc{index}"
                names.append(f":{name}")
                params[name] = int(doc_id)
            conditions.append(f"rc.document_id IN ({', '.join(names)})")
        filters = query.filters or {}
        channels = filters.get("source_channel") or []
        if channels:
            names = []
            for index, value in enumerate(channels):
                name = f"ch{index}"
                names.append(f":{name}")
                params[name] = str(value)
            conditions.append(f"rc.source_channel IN ({', '.join(names)})")
        statuses = filters.get("evidence_status") or []
        if statuses:
            names = []
            for index, value in enumerate(statuses):
                name = f"st{index}"
                names.append(f":{name}")
                params[name] = str(value)
            conditions.append(f"rc.evidence_status IN ({', '.join(names)})")
        if query.chunk_levels:
            names = []
            for index, value in enumerate(query.chunk_levels):
                name = f"lv{index}"
                names.append(f":{name}")
                params[name] = str(value)
            conditions.append(f"rc.chunk_level IN ({', '.join(names)})")
        return conditions, params

    def _load_scoped_chunks(
        self, db: Session, query: RetrievalQuery
    ) -> list[models.RetrievalChunk]:
        """作用域内全部 active 块（当前 ParseArtifact/文档 active/用户/filters）。"""
        conditions: list[Any] = [
            models.RetrievalChunk.status == "active",
            models.Document.user_id == int(query.user_id),
            models.Document.status == "active",
            models.Document.archived_at.is_(None),
            models.Document.deleted_at.is_(None),
            models.ParseArtifact.is_current.is_(True),
        ]
        if query.document_ids:
            conditions.append(
                models.RetrievalChunk.document_id.in_(
                    [int(doc_id) for doc_id in query.document_ids]
                )
            )
        filters = query.filters or {}
        channels = filters.get("source_channel") or []
        if channels:
            conditions.append(
                models.RetrievalChunk.source_channel.in_(
                    [str(value) for value in channels]
                )
            )
        statuses = filters.get("evidence_status") or []
        if statuses:
            conditions.append(
                models.RetrievalChunk.evidence_status.in_(
                    [str(value) for value in statuses]
                )
            )
        if query.chunk_levels:
            conditions.append(
                models.RetrievalChunk.chunk_level.in_(
                    [str(value) for value in query.chunk_levels]
                )
            )
        stmt = (
            select(models.RetrievalChunk)
            .join(
                models.Document,
                models.Document.document_id
                == models.RetrievalChunk.document_id,
            )
            .join(
                models.ParseArtifact,
                models.ParseArtifact.parse_artifact_id
                == models.RetrievalChunk.parse_artifact_id,
            )
            .where(*conditions)
            .order_by(
                models.RetrievalChunk.document_id.asc(),
                models.RetrievalChunk.chunk_key.asc(),
            )
        )
        return list(db.scalars(stmt).all())

    def _load_chunk_map(
        self, db: Session, chunk_ids: Sequence[int]
    ) -> dict[int, models.RetrievalChunk]:
        ids = [int(chunk_id) for chunk_id in chunk_ids]
        if not ids:
            return {}
        return {
            row.chunk_id: row
            for row in db.scalars(
                select(models.RetrievalChunk).where(
                    models.RetrievalChunk.chunk_id.in_(ids)
                )
            ).all()
        }

    def _matching_table_ids(
        self,
        db: Session,
        query: RetrievalQuery,
        requested_numbers: list[str],
    ) -> list[int]:
        if not requested_numbers:
            return []
        conditions, params = self._scope_sql(query)
        names = []
        for index, number in enumerate(requested_numbers):
            name = f"tn{index}"
            names.append(f":{name}")
            params[name] = number
        table_sql = (
            "SELECT rc.chunk_id FROM retrieval_chunks rc "
            "JOIN documents d ON d.document_id = rc.document_id "
            "JOIN parse_artifacts pa "
            "ON pa.parse_artifact_id = rc.parse_artifact_id "
            f"WHERE {' AND '.join(conditions)} "
            f"AND rc.table_number IN ({', '.join(names)}) "
            "ORDER BY CASE rc.chunk_type "
            "WHEN 'table' THEN 0 WHEN 'table_row' THEN 1 "
            "WHEN 'caption' THEN 2 ELSE 3 END, "
            "rc.ordinal ASC, rc.chunk_key ASC"
        )
        return [
            int(row[0]) for row in db.execute(text(table_sql), params).fetchall()
        ]

    def _fts_search(
        self, db: Session, query: RetrievalQuery, limit: int
    ) -> tuple[list[tuple[int, float]], bool]:
        """FTS5 召回（trigram + 短 CJK LIKE 兜底）；返回 `(rows, ok)`。"""
        if not chunk_store._fts_exists(db):
            return [], False
        conditions, params = self._scope_sql(query)
        params["limit"] = max(1, int(limit))
        rows: list[tuple[int, float]] = []
        tokens = _query_tokens(query.query)
        short_terms = _short_cjk_terms(query.query)
        ok = True
        if tokens:
            fts_params = dict(params)
            fts_params["match"] = " OR ".join(f'"{token}"' for token in tokens)
            fts_sql = (
                "SELECT rc.chunk_id, bm25(retrieval_chunks_fts) AS score "
                "FROM retrieval_chunks_fts "
                "JOIN retrieval_chunks rc "
                "ON rc.chunk_id = retrieval_chunks_fts.rowid "
                "JOIN documents d ON d.document_id = rc.document_id "
                "JOIN parse_artifacts pa "
                "ON pa.parse_artifact_id = rc.parse_artifact_id "
                "WHERE retrieval_chunks_fts MATCH :match "
                f"AND {' AND '.join(conditions)} "
                "ORDER BY bm25(retrieval_chunks_fts) ASC, rc.document_id ASC, "
                "rc.chunk_key ASC "
                "LIMIT :limit"
            )
            try:
                fetched = db.execute(text(fts_sql), fts_params).fetchall()
            except Exception:  # noqa: BLE001 - 检索异常收敛为空结果
                logger.warning("retrieval_chunks_fts 查询异常", exc_info=False)
                fetched = []
                ok = False
            rows = [(int(row[0]), float(row[1])) for row in fetched]

        if not rows and short_terms:
            like_params = dict(params)
            clauses = []
            for index, term in enumerate(short_terms):
                name = f"like{index}"
                clauses.append(f"rc.text LIKE :{name}")
                like_params[name] = f"%{term}%"
            like_sql = (
                "SELECT rc.chunk_id, 0.0 AS score FROM retrieval_chunks rc "
                "JOIN documents d ON d.document_id = rc.document_id "
                "JOIN parse_artifacts pa "
                "ON pa.parse_artifact_id = rc.parse_artifact_id "
                f"WHERE ({' OR '.join(clauses)}) "
                f"AND {' AND '.join(conditions)} "
                "ORDER BY rc.document_id ASC, rc.chunk_key ASC LIMIT :limit"
            )
            try:
                fetched = db.execute(text(like_sql), like_params).fetchall()
            except Exception:  # noqa: BLE001
                logger.warning("retrieval_chunks LIKE 兜底异常", exc_info=False)
                fetched = []
            rows = [(int(row[0]), float(row[1])) for row in fetched]
        return rows, ok

    def _build_hit(
        self,
        chunk: models.RetrievalChunk,
        *,
        legacy_task_id: int | None,
        legacy_block_id: str | None,
        include_markdown: bool,
        scores: dict[str, float] | None = None,
        ranks: dict[str, int] | None = None,
        extra_flags: list[str] | None = None,
    ) -> RetrievalHit:
        flags: list[str] = []
        if chunk.chunk_type == "table":
            flags.append("table_body")
        if chunk.chunk_type == "table_row":
            flags.append("table_row")
        if chunk.chunk_type == "caption" and chunk.table_number:
            flags.append("table_caption")
        if chunk.table_protected:
            flags.append("table_protected")
        if chunk.revision > 1:
            flags.append("edited")
        flags.extend(extra_flags or [])
        return RetrievalHit(
            chunk_key=chunk.chunk_key,
            document_id=chunk.document_id,
            text=chunk.text or "",
            chunk_id=chunk.chunk_id,
            legacy_task_id=legacy_task_id,
            evidence_key=chunk.evidence_key,
            legacy_block_id=legacy_block_id,
            table_key=chunk.table_key,
            table_number=chunk.table_number,
            page=chunk.page,
            markdown=chunk.markdown if include_markdown else None,
            heading_path=list(chunk.heading_path or []),
            chunk_type=chunk.chunk_type,
            chunk_level=chunk.chunk_level,
            parent_chunk_key=chunk.parent_chunk_key,
            source_locator=dict(chunk.source_locator or {}),
            source_channel=chunk.source_channel,
            evidence_status=chunk.evidence_status,
            revision=chunk.revision,
            scores=dict(scores or {}),
            ranks=dict(ranks or {}),
            flags=_dedup_flags(flags),
        )

    def _fetch_parents(
        self, db: Session, *, user_id: int, chunk_keys: set[str]
    ) -> dict[str, models.RetrievalChunk]:
        if not chunk_keys:
            return {}
        rows = db.scalars(
            select(models.RetrievalChunk)
            .join(
                models.Document,
                models.Document.document_id == models.RetrievalChunk.document_id,
            )
            .join(
                models.ParseArtifact,
                models.ParseArtifact.parse_artifact_id
                == models.RetrievalChunk.parse_artifact_id,
            )
            .where(
                models.RetrievalChunk.chunk_key.in_(chunk_keys),
                models.Document.user_id == user_id,
                models.Document.status == "active",
                models.Document.archived_at.is_(None),
                models.Document.deleted_at.is_(None),
                models.ParseArtifact.is_current.is_(True),
            )
            .order_by(models.RetrievalChunk.chunk_id.desc())
        ).all()
        out: dict[str, models.RetrievalChunk] = {}
        for row in rows:
            out.setdefault(row.chunk_key, row)
        return out

    def _materialize_items(
        self,
        db: Session,
        query: RetrievalQuery,
        ordered_ids: Sequence[int],
        chunk_map: dict[int, models.RetrievalChunk],
        scores_map: dict[int, dict[str, float]],
        ranks_map: dict[int, dict[str, int]],
    ) -> list[RetrievalHit]:
        rows = {
            chunk_id: chunk_map[chunk_id]
            for chunk_id in ordered_ids
            if chunk_id in chunk_map
        }
        doc_ids = {row.document_id for row in rows.values()}
        docs = {
            doc.document_id: doc
            for doc in db.scalars(
                select(models.Document).where(
                    models.Document.document_id.in_(doc_ids)
                )
            ).all()
        } if doc_ids else {}
        evidence_keys = {
            row.evidence_key for row in rows.values() if row.evidence_key
        }
        legacy_map: dict[tuple[int, str], str | None] = {}
        legacy_any: dict[str, str | None] = {}
        if evidence_keys and doc_ids:
            evidence_rows = db.scalars(
                select(models.EvidenceItem)
                .where(
                    models.EvidenceItem.document_id.in_(doc_ids),
                    models.EvidenceItem.evidence_key.in_(evidence_keys),
                )
                .order_by(models.EvidenceItem.version.asc())
            ).all()
            for ev in evidence_rows:
                legacy_map[(ev.parse_artifact_id, ev.evidence_key)] = (
                    ev.legacy_block_id
                )
                legacy_any[ev.evidence_key] = ev.legacy_block_id

        items: list[RetrievalHit] = []
        for chunk_id in ordered_ids:
            row = rows.get(chunk_id)
            if row is None:
                continue
            doc = docs.get(row.document_id)
            legacy_block = None
            if row.evidence_key:
                legacy_block = legacy_map.get(
                    (row.parse_artifact_id, row.evidence_key),
                    legacy_any.get(row.evidence_key),
                )
            items.append(
                self._build_hit(
                    row,
                    legacy_task_id=doc.legacy_task_id if doc else None,
                    legacy_block_id=legacy_block,
                    include_markdown=bool(query.include_markdown),
                    scores=scores_map.get(chunk_id),
                    ranks=ranks_map.get(chunk_id),
                )
            )
        if query.include_parent and items:
            parent_keys = {
                item.parent_chunk_key
                for item in items
                if item.parent_chunk_key
            }
            parents = self._fetch_parents(
                db, user_id=query.user_id, chunk_keys=parent_keys
            )
            expanded: list[RetrievalHit] = []
            seen: set[str] = set()
            for item in items:
                if item.chunk_key not in seen:
                    expanded.append(item)
                    seen.add(item.chunk_key)
                parent_key = item.parent_chunk_key
                if (
                    parent_key
                    and parent_key not in seen
                    and parent_key in parents
                ):
                    parent = parents[parent_key]
                    parent_doc = docs.get(parent.document_id)
                    parent_block = None
                    if parent.evidence_key:
                        parent_block = legacy_map.get(
                            (parent.parse_artifact_id, parent.evidence_key),
                            legacy_any.get(parent.evidence_key),
                        )
                    expanded.append(
                        self._build_hit(
                            parent,
                            legacy_task_id=(
                                parent_doc.legacy_task_id
                                if parent_doc
                                else None
                            ),
                            legacy_block_id=parent_block,
                            include_markdown=bool(query.include_markdown),
                            scores=None,
                            ranks=None,
                            extra_flags=["parent_context"],
                        )
                    )
                    seen.add(parent_key)
            items = expanded
        return items

    # ---- RetrievalService 协议 ----

    def retrieve(self, query: RetrievalQuery) -> RetrievalResult:
        requested = (query.mode or "auto").strip().lower()
        if requested not in ("auto", "hybrid", "fts"):
            requested = "auto"
        trace_id = uuid.uuid4().hex
        query_text = (query.query or "").strip()
        if not query_text:
            started = time.perf_counter()
            return RetrievalResult(
                requested=requested,
                used="chunk_fts",
                degraded=False,
                fallback_reason=None,
                stages=[
                    _stage("fts", ok=True, n_in=0, n_out=0, started=started)
                ],
                items=[],
                error=None,
                trace_id=trace_id,
            )
        try:
            with self._session_factory() as db:
                return self._retrieve_in_session(db, query, requested, trace_id)
        except Exception as exc:  # noqa: BLE001 - 检索失败不 500
            logger.warning("chunks 检索异常（诚实返回空结果）", exc_info=False)
            return RetrievalResult(
                requested=requested,
                used="chunk_fts",
                degraded=True,
                fallback_reason="retrieval_error",
                stages=[],
                items=[],
                error=_safe_error(exc),
                trace_id=trace_id,
            )

    def _retrieve_in_session(
        self,
        db: Session,
        query: RetrievalQuery,
        requested: str,
        trace_id: str,
    ) -> RetrievalResult:
        query_text = (query.query or "").strip()
        top_k = max(1, min(int(query.top_k or DEFAULT_TOP_K), MAX_TOP_K))
        hybrid_active = requested != "fts" and _hybrid_enabled()
        top_n = _top_n()
        fts_limit = top_k if not hybrid_active else top_n

        requested_numbers = [
            normalize_table_id(number)
            for number in (query.table_numbers or [])
            if normalize_table_id(number)
        ]
        if not requested_numbers:
            requested_numbers = sorted(_requested_table_ids(query_text))
        requested_set = set(requested_numbers)
        matching_table_ids = self._matching_table_ids(
            db, query, requested_numbers
        )
        table_scope_active = bool(matching_table_ids)

        scoped_chunks: list[models.RetrievalChunk] | None = None
        chunk_map: dict[int, models.RetrievalChunk] = {}
        if hybrid_active:
            scoped_chunks = self._load_scoped_chunks(db, query)
            chunk_map = {row.chunk_id: row for row in scoped_chunks}
            if table_scope_active:
                matching_table_ids = [
                    cid for cid in matching_table_ids if cid in chunk_map
                ]
                table_scope_active = bool(matching_table_ids)

        def allowed(chunk: models.RetrievalChunk) -> bool:
            if not table_scope_active:
                return True
            return (
                chunk.table_number is None
                or chunk.table_number in requested_set
            )

        # ---- 1. FTS5 阶段 ----
        t0 = time.perf_counter()
        fts_rows, fts_ok = self._fts_search(db, query, fts_limit)
        if scoped_chunks is None:
            ids_needed = [cid for cid, _ in fts_rows]
            if table_scope_active:
                ids_needed.extend(matching_table_ids)
            chunk_map = self._load_chunk_map(db, ids_needed)
        fts_scores: dict[int, float] = {}
        fts_ranks: dict[int, int] = {}
        for rank, (chunk_id, score) in enumerate(fts_rows, start=1):
            if chunk_id in chunk_map and chunk_id not in fts_scores:
                fts_scores[chunk_id] = float(score)
                fts_ranks[chunk_id] = rank
        fts_order = [
            chunk_id for chunk_id, _ in fts_rows if chunk_id in chunk_map
        ]
        fts_order = _dedup_ids(fts_order)
        if table_scope_active:
            fts_order = [
                cid for cid in fts_order if allowed(chunk_map[cid])
            ]
            fts_order = _dedup_ids(matching_table_ids + fts_order)
        stages: list[dict] = [
            _stage(
                "fts",
                ok=fts_ok,
                n_in=0,
                n_out=len(fts_order),
                started=t0,
            )
        ]

        scores_map: dict[int, dict[str, float]] = {}
        ranks_map: dict[int, dict[str, int]] = {}
        for chunk_id in fts_order:
            if chunk_id in fts_scores:
                scores_map.setdefault(chunk_id, {})["fts"] = fts_scores[
                    chunk_id
                ]
                ranks_map.setdefault(chunk_id, {})["fts"] = fts_ranks[
                    chunk_id
                ]

        if not hybrid_active:
            ordered_ids = fts_order[:top_k]
            items = self._materialize_items(
                db,
                query,
                ordered_ids,
                chunk_map,
                scores_map,
                ranks_map,
            )
            return RetrievalResult(
                requested=requested,
                used="chunk_fts",
                degraded=False,
                fallback_reason=None,
                stages=stages,
                items=items,
                error=None,
                trace_id=trace_id,
            )

        # ---- 2. Dense 阶段（bge-m3 余弦；失败 → FTS-only 降级） ----
        t0 = time.perf_counter()
        dense_order: list[int] = []
        dense_ok = True
        dense_reason: str | None = None
        candidates: list[tuple[models.RetrievalChunk, str]] = []
        try:
            for chunk in (scoped_chunks or []):
                embed_text = _embed_text(chunk)
                if embed_text:
                    candidates.append((chunk, embed_text))
            if candidates:
                inputs = [query_text] + [text for _, text in candidates]
                vectors = embeddings.embed_texts(inputs)
                if len(vectors) != len(inputs):
                    raise embeddings.ProviderCallError(
                        "embedding_unavailable", "嵌入返回数量不符"
                    )
                q_vec = embeddings.l2_normalize(vectors[0])
                scored: list[tuple[models.RetrievalChunk, float]] = []
                for (chunk, _), raw_vec in zip(candidates, vectors[1:]):
                    vec = embeddings.l2_normalize(raw_vec)
                    if len(vec) != len(q_vec):
                        raise embeddings.ProviderCallError(
                            "embedding_unavailable", "嵌入向量维度不一致"
                        )
                    score = sum(x * y for x, y in zip(q_vec, vec))
                    scored.append((chunk, float(score)))
                scored.sort(
                    key=lambda item: (
                        -item[1],
                        item[0].document_id,
                        item[0].chunk_key,
                    )
                )
                if table_scope_active:
                    scored = [
                        item for item in scored if allowed(item[0])
                    ]
                top = scored[:top_n]
                dense_order = [chunk.chunk_id for chunk, _ in top]
                for rank, (chunk, score) in enumerate(top, start=1):
                    scores_map.setdefault(chunk.chunk_id, {})["dense"] = float(
                        score
                    )
                    ranks_map.setdefault(chunk.chunk_id, {})["dense"] = rank
        except embeddings.ProviderCallError as exc:
            dense_ok = False
            dense_reason = exc.code
        except Exception:  # noqa: BLE001 - 内部异常收敛为不可用
            logger.warning("Dense 阶段异常（降级 FTS-only）", exc_info=False)
            dense_ok = False
            dense_reason = "embedding_unavailable"
        stages.append(
            _stage(
                "dense",
                ok=dense_ok,
                n_in=len(candidates),
                n_out=len(dense_order),
                started=t0,
            )
        )

        if not dense_ok:
            reason = dense_reason or "embedding_unavailable"
            items = self._materialize_items(
                db,
                query,
                fts_order[:top_k],
                chunk_map,
                scores_map,
                ranks_map,
            )
            return RetrievalResult(
                requested=requested,
                used="chunk_fts",
                degraded=True,
                fallback_reason=reason,
                stages=stages,
                items=items,
                error=reason,
                trace_id=trace_id,
            )

        # ---- 3. RRF 阶段（k=60；融合 FTS top_n 与 Dense top_n） ----
        t0 = time.perf_counter()
        fusion = rrf_fuse([fts_order, dense_order], k=_rrf_k())
        union_ids = _dedup_ids(fts_order + dense_order)
        if table_scope_active:
            union_ids = _dedup_ids(
                matching_table_ids
                + [cid for cid in union_ids if allowed(chunk_map[cid])]
            )
        rrf_order = sorted(
            union_ids,
            key=lambda cid: (
                -fusion.get(cid, 0.0),
                chunk_map[cid].document_id,
                chunk_map[cid].chunk_key,
            ),
        )
        if table_scope_active:
            rrf_order = _dedup_ids(
                matching_table_ids
                + [cid for cid in rrf_order if cid not in matching_table_ids]
            )
        for rank, chunk_id in enumerate(rrf_order, start=1):
            scores_map.setdefault(chunk_id, {})["rrf"] = float(
                fusion.get(chunk_id, 0.0)
            )
            ranks_map.setdefault(chunk_id, {})["rrf"] = rank
        stages.append(
            _stage(
                "rrf",
                ok=True,
                n_in=len(union_ids),
                n_out=min(top_k, len(rrf_order)),
                started=t0,
            )
        )

        # ---- 4. Rerank 阶段（union 去重 ≤2*top_n；失败 → RRF 顺序） ----
        t0 = time.perf_counter()
        rerank_ok = True
        rerank_reason: str | None = None
        final_ids: list[int] = []
        if union_ids:
            docs = [
                _rerank_text(chunk_map[chunk_id]) for chunk_id in union_ids
            ]
            try:
                scores = embeddings.rerank(query_text, docs)
                if len(scores) != len(docs):
                    raise embeddings.ProviderCallError(
                        "rerank_unavailable", "重排返回数量不符"
                    )
            except embeddings.ProviderCallError as exc:
                rerank_ok = False
                rerank_reason = exc.code
            except Exception:  # noqa: BLE001 - 内部异常收敛为不可用
                logger.warning(
                    "Rerank 阶段异常（回退 RRF 顺序）", exc_info=False
                )
                rerank_ok = False
                rerank_reason = "rerank_unavailable"
            else:
                score_map = {
                    chunk_id: float(score)
                    for chunk_id, score in zip(union_ids, scores)
                }
                rerank_order = sorted(
                    union_ids,
                    key=lambda cid: (
                        -score_map[cid],
                        chunk_map[cid].document_id,
                        chunk_map[cid].chunk_key,
                    ),
                )
                for rank, chunk_id in enumerate(rerank_order, start=1):
                    scores_map.setdefault(chunk_id, {})["rerank"] = (
                        score_map[chunk_id]
                    )
                    ranks_map.setdefault(chunk_id, {})["rerank"] = rank
                if table_scope_active:
                    final_ids = _dedup_ids(
                        matching_table_ids
                        + [
                            cid
                            for cid in rerank_order
                            if cid not in matching_table_ids
                        ]
                    )[:top_k]
                else:
                    final_ids = rerank_order[:top_k]

        if union_ids and not rerank_ok:
            reason = rerank_reason or "rerank_unavailable"
            stages.append(
                _stage(
                    "rerank",
                    ok=False,
                    n_in=len(union_ids),
                    n_out=0,
                    started=t0,
                )
            )
            items = self._materialize_items(
                db,
                query,
                rrf_order[:top_k],
                chunk_map,
                scores_map,
                ranks_map,
            )
            return RetrievalResult(
                requested=requested,
                used="chunk_hybrid_rrf",
                degraded=True,
                fallback_reason=reason,
                stages=stages,
                items=items,
                error=reason,
                trace_id=trace_id,
            )

        stages.append(
            _stage(
                "rerank",
                ok=True,
                n_in=len(union_ids),
                n_out=len(final_ids),
                started=t0,
            )
        )
        items = self._materialize_items(
            db,
            query,
            final_ids,
            chunk_map,
            scores_map,
            ranks_map,
        )
        return RetrievalResult(
            requested=requested,
            used="chunk_hybrid_rerank",
            degraded=False,
            fallback_reason=None,
            stages=stages,
            items=items,
            error=None,
            trace_id=trace_id,
        )

    def get_chunks(
        self,
        *,
        user_id: int,
        chunk_keys: list[str],
        include_parent: bool = False,
    ) -> list[RetrievalChunk]:
        if not chunk_keys:
            return []
        with self._session_factory() as db:
            rows = db.scalars(
                select(models.RetrievalChunk)
                .join(
                    models.Document,
                    models.Document.document_id
                    == models.RetrievalChunk.document_id,
                )
                .join(
                    models.ParseArtifact,
                    models.ParseArtifact.parse_artifact_id
                    == models.RetrievalChunk.parse_artifact_id,
                )
                .where(
                    models.RetrievalChunk.chunk_key.in_(chunk_keys),
                    models.Document.user_id == user_id,
                    models.Document.status == "active",
                    models.Document.archived_at.is_(None),
                    models.Document.deleted_at.is_(None),
                    models.ParseArtifact.is_current.is_(True),
                )
                .order_by(
                    models.ParseArtifact.is_current.desc(),
                    models.RetrievalChunk.chunk_id.desc(),
                )
            ).all()
            by_key: dict[str, models.RetrievalChunk] = {}
            for row in rows:
                by_key.setdefault(row.chunk_key, row)
            out: list[RetrievalChunk] = []
            seen: set[str] = set()
            for key in chunk_keys:
                row = by_key.get(key)
                if row is None or key in seen:
                    continue
                out.append(chunk_store.chunk_to_contract(row))
                seen.add(key)
            if include_parent:
                parent_keys = {
                    chunk.parent_chunk_key
                    for chunk in out
                    if chunk.parent_chunk_key and chunk.parent_chunk_key not in seen
                }
                if parent_keys:
                    parents = self._fetch_parents(
                        db, user_id=user_id, chunk_keys=parent_keys
                    )
                    for parent in parents.values():
                        if parent.chunk_key in seen:
                            continue
                        out.append(chunk_store.chunk_to_contract(parent))
                        seen.add(parent.chunk_key)
            return out

    def rebuild_index(
        self,
        *,
        user_id: int,
        document_id: int,
        parse_artifact_id: int | None = None,
        preserve_edits: bool = True,
    ) -> IndexReport:
        with self._session_factory() as db:
            doc = db.scalar(
                select(models.Document).where(
                    models.Document.document_id == document_id,
                    models.Document.user_id == user_id,
                    models.Document.status == "active",
                    models.Document.archived_at.is_(None),
                    models.Document.deleted_at.is_(None),
                )
            )
            if doc is None:
                raise ChunkNotFoundError(f"文档不存在：{document_id}")
            if parse_artifact_id is not None:
                artifact = db.scalar(
                    select(models.ParseArtifact).where(
                        models.ParseArtifact.parse_artifact_id
                        == parse_artifact_id,
                        models.ParseArtifact.document_id == document_id,
                    )
                )
            else:
                artifact = db.scalar(
                    select(models.ParseArtifact)
                    .where(
                        models.ParseArtifact.document_id == document_id,
                        models.ParseArtifact.is_current.is_(True),
                    )
                    .order_by(models.ParseArtifact.version.desc())
                )
            if artifact is None:
                return IndexReport(errors=["parse_artifact_missing"])
            table_rows = db.scalars(
                select(models.ParsedTable).where(
                    models.ParsedTable.parse_artifact_id
                    == artifact.parse_artifact_id
                )
            ).all()
            tables = [
                chunk_store.table_to_contract(row) for row in table_rows
            ]
            artifact_contract = chunk_store.artifact_to_contract(artifact)
            doc_contract = chunk_store.document_to_contract(doc)
            build = EvidenceBuilder().build(artifact_contract, tables)
            chunk_store.persist_evidence(
                db,
                document_id=document_id,
                parse_artifact_id=artifact.parse_artifact_id,
                result=build,
            )
            report = Indexer(db=db).index(
                doc_contract,
                artifact_contract,
                build.evidence,
                build.tables,
                IndexOptions(preserve_edits=preserve_edits),
            )
            db.commit()
            return report

    def edit_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        text: str,
        note: str | None = None,
    ) -> RetrievalChunk:
        with self._session_factory() as db:
            chunk = chunk_edit.edit_chunk(
                db,
                user_id=user_id,
                chunk_key=chunk_key,
                text=text,
                note=note,
            )
            db.commit()
            return chunk

    def rollback_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        revision: int,
    ) -> RetrievalChunk:
        with self._session_factory() as db:
            chunk = chunk_edit.rollback_chunk(
                db,
                user_id=user_id,
                chunk_key=chunk_key,
                revision=revision,
            )
            db.commit()
            return chunk


class DualRetrievalService:
    """双读影子：优先返回 legacy 适配器结果，并在 stages 追加 chunks 对比。

    - 返回 legacy 结果，不改其 used/degraded/items 语义；
    - stages 追加 `dual_compare`（legacy/chunks 的 used、degraded、hit 数、
      重叠 key 数等可比较信息）；
    - legacy 适配器不可用/异常时回落 chunks 后端并如实标降级。
    """

    def __init__(self, legacy: Any = None, chunks: Any = None) -> None:
        self._legacy = legacy
        self._chunks = chunks or ChunksRetrievalService()

    def _legacy_service(self) -> Any:
        if self._legacy is not None:
            return self._legacy
        try:
            from .adapters.legacy_adapter import LegacyRetrievalService
        except Exception:  # noqa: BLE001 - D 未合并时回落 chunks
            return None
        try:
            self._legacy = LegacyRetrievalService()
        except Exception:  # noqa: BLE001
            return None
        return self._legacy

    @staticmethod
    def _compare_stage(
        *,
        ok: bool,
        legacy_result: RetrievalResult | None,
        chunks_result: RetrievalResult | None,
        ms: float,
    ) -> dict[str, Any]:
        legacy_items = (
            list(legacy_result.items or []) if legacy_result is not None else []
        )
        chunks_items = (
            list(chunks_result.items or []) if chunks_result is not None else []
        )
        legacy_keys = {hit.chunk_key for hit in legacy_items if hit.chunk_key}
        chunk_keys = {hit.chunk_key for hit in chunks_items if hit.chunk_key}
        overlap = legacy_keys & chunk_keys
        legacy_blocks = {
            hit.legacy_block_id for hit in legacy_items if hit.legacy_block_id
        }
        chunk_blocks = {
            hit.legacy_block_id for hit in chunks_items if hit.legacy_block_id
        }
        overlap_blocks = legacy_blocks & chunk_blocks
        return {
            "name": "dual_compare",
            "ok": ok,
            "n_in": len(legacy_items),
            "n_out": len(chunks_items),
            "ms": round(float(ms), 2),
            "legacy_used": (
                legacy_result.used if legacy_result is not None else None
            ),
            "legacy_degraded": (
                bool(legacy_result.degraded)
                if legacy_result is not None
                else None
            ),
            "legacy_fallback_reason": (
                legacy_result.fallback_reason
                if legacy_result is not None
                else None
            ),
            "legacy_hits": len(legacy_items),
            "chunks_used": (
                chunks_result.used if chunks_result is not None else None
            ),
            "chunks_degraded": (
                bool(chunks_result.degraded)
                if chunks_result is not None
                else None
            ),
            "chunks_fallback_reason": (
                chunks_result.fallback_reason
                if chunks_result is not None
                else None
            ),
            "chunks_error": (
                chunks_result.error
                if chunks_result is not None
                else "chunks_unavailable"
            ),
            "chunks_hits": len(chunks_items),
            "overlap_key_count": len(overlap),
            "overlap_legacy_block_count": len(overlap_blocks),
            "overlap_keys": sorted(overlap)[:20],
        }

    def retrieve(self, query: RetrievalQuery) -> RetrievalResult:
        legacy = self._legacy_service()
        if legacy is None:
            result = self._chunks.retrieve(query)
            result.degraded = True
            result.fallback_reason = (
                result.fallback_reason or "legacy_adapter_unavailable"
            )
            result.stages = list(result.stages or []) + [
                self._compare_stage(
                    ok=False,
                    legacy_result=None,
                    chunks_result=result,
                    ms=0.0,
                )
            ]
            return result
        legacy_result: RetrievalResult | None
        try:
            legacy_result = legacy.retrieve(query)
        except Exception:  # noqa: BLE001
            legacy_result = None
        t0 = time.perf_counter()
        chunks_result: RetrievalResult | None = None
        try:
            chunks_result = self._chunks.retrieve(query)
        except Exception:  # noqa: BLE001
            chunks_result = None
        compare_ms = (time.perf_counter() - t0) * 1000.0
        if legacy_result is not None:
            legacy_result.stages = list(legacy_result.stages or []) + [
                self._compare_stage(
                    ok=chunks_result is not None,
                    legacy_result=legacy_result,
                    chunks_result=chunks_result,
                    ms=compare_ms,
                )
            ]
            return legacy_result
        if chunks_result is not None:
            chunks_result.degraded = True
            chunks_result.fallback_reason = (
                chunks_result.fallback_reason or "legacy_adapter_failed"
            )
            chunks_result.stages = list(chunks_result.stages or []) + [
                self._compare_stage(
                    ok=False,
                    legacy_result=None,
                    chunks_result=chunks_result,
                    ms=compare_ms,
                )
            ]
            return chunks_result
        return RetrievalResult(
            requested=query.mode,
            used="chunk_fts",
            degraded=True,
            fallback_reason="retrieval_error",
            items=[],
            error="dual_backends_failed",
            trace_id=uuid.uuid4().hex,
        )

    def get_chunks(
        self,
        *,
        user_id: int,
        chunk_keys: list[str],
        include_parent: bool = False,
    ) -> list[RetrievalChunk]:
        return self._chunks.get_chunks(
            user_id=user_id,
            chunk_keys=chunk_keys,
            include_parent=include_parent,
        )

    def rebuild_index(
        self,
        *,
        user_id: int,
        document_id: int,
        parse_artifact_id: int | None = None,
        preserve_edits: bool = True,
    ) -> IndexReport:
        return self._chunks.rebuild_index(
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
        return self._chunks.edit_chunk(
            user_id=user_id, chunk_key=chunk_key, text=text, note=note
        )

    def rollback_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        revision: int,
    ) -> RetrievalChunk:
        return self._chunks.rollback_chunk(
            user_id=user_id, chunk_key=chunk_key, revision=revision
        )


__all__ = [
    "ChunksRetrievalService",
    "DualRetrievalService",
    "RERANK_DOC_MAX_CHARS",
    "rrf_fuse",
]
