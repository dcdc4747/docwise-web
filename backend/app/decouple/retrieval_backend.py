"""新检索后端（解耦契约 §9）：`retrieval_chunks` + `retrieval_chunks_fts`。

波次1（W1-B1）范围：**FTS5-only 最小实现**（不调外部 embedding/rerank，
零付费调用），实现 `RetrievalService` 协议：

- `retrieve`：按 `user_id` / 文档状态收口；表号筛选与优先（沿用阶段1口径）；
  返回统一 `RetrievalResult`（`used="chunk_fts"`）；异常不抛栈、诚实空结果；
- `get_chunks`：按 `chunk_key` 取块（`include_parent` 可展开父块）；
- `rebuild_index`：从当前/指定 ParseArtifact 重跑 EvidenceBuilder + Indexer，
  保留 `locked`/用户编辑块；
- `edit_chunk` / `rollback_chunk`：委托 `chunk_edit`。

默认关闭：只有 `DOCWISE_DECOUPLE_ENABLED=true` 且 backend=`chunks`/`dual` 时
facade 才会走到这里；旧 `/ask` 链路在本波次不接线。
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .. import models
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


class ChunksRetrievalService:
    """`RetrievalService` 协议的 chunks 后端（波次1：FTS-only）。"""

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

    def _fetch_chunk_rows(
        self, db: Session, query: RetrievalQuery
    ) -> tuple[list[tuple[int, float | None]], int, list[dict[str, Any]]]:
        """返回 `(ordered (chunk_id, fts_score), candidate_count, stages)`。"""
        started = time.perf_counter()
        conditions, params = self._scope_sql(query)
        params["limit"] = max(1, min(int(query.top_k or DEFAULT_TOP_K), MAX_TOP_K))
        if not chunk_store._fts_exists(db):
            return [], 0, [
                {
                    "name": "fts",
                    "ok": False,
                    "n_in": 0,
                    "n_out": 0,
                    "ms": round((time.perf_counter() - started) * 1000, 2),
                }
            ]

        requested_numbers = [
            normalize_table_id(number)
            for number in (query.table_numbers or [])
            if normalize_table_id(number)
        ]
        if not requested_numbers:
            requested_numbers = sorted(_requested_table_ids(query.query))
        requested_set = set(requested_numbers)
        matching_table_ids: list[int] = []
        if requested_set:
            names = []
            table_params = dict(params)
            for index, number in enumerate(requested_numbers):
                name = f"tn{index}"
                names.append(f":{name}")
                table_params[name] = number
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
            matching_table_ids = [
                int(row[0])
                for row in db.execute(text(table_sql), table_params).fetchall()
            ]
        table_scope_active = bool(matching_table_ids)

        rows: list[tuple[int, float]] = []
        tokens = _query_tokens(query.query)
        short_terms = _short_cjk_terms(query.query)
        n_in = 0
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
            rows = [(int(row[0]), float(row[1])) for row in fetched]
            n_in = len(rows)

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
            fetched = db.execute(text(like_sql), like_params).fetchall()
            rows = [(int(row[0]), float(row[1])) for row in fetched]
            n_in = len(rows)

        chunk_map = {}
        if rows:
            ids = [chunk_id for chunk_id, _ in rows]
            chunk_map = {
                row.chunk_id: row
                for row in db.scalars(
                    select(models.RetrievalChunk).where(
                        models.RetrievalChunk.chunk_id.in_(ids)
                    )
                ).all()
            }
        ordered: list[tuple[int, float | None]] = []
        seen: set[int] = set()
        if table_scope_active:
            for chunk_id in matching_table_ids:
                if chunk_id not in seen and chunk_id in chunk_map:
                    ordered.append((chunk_id, None))
                    seen.add(chunk_id)
            for chunk_id, score in rows:
                row = chunk_map.get(chunk_id)
                if row is None or chunk_id in seen:
                    continue
                if row.table_number is not None and (
                    row.table_number not in requested_set
                ):
                    continue
                ordered.append((chunk_id, score))
                seen.add(chunk_id)
        else:
            for chunk_id, score in rows:
                if chunk_id in seen or chunk_id not in chunk_map:
                    continue
                ordered.append((chunk_id, score))
                seen.add(chunk_id)
        limit = max(1, min(int(query.top_k or DEFAULT_TOP_K), MAX_TOP_K))
        ordered = ordered[:limit]
        stages = [
            {
                "name": "fts",
                "ok": True,
                "n_in": n_in,
                "n_out": len(ordered),
                "ms": round((time.perf_counter() - started) * 1000, 2),
            }
        ]
        return ordered, n_in, stages

    def _build_hit(
        self,
        chunk: models.RetrievalChunk,
        *,
        legacy_task_id: int | None,
        legacy_block_id: str | None,
        include_markdown: bool,
        score: float | None,
        rank: int | None,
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
        scores: dict[str, float] = {}
        ranks: dict[str, int] = {}
        if score is not None:
            scores["fts"] = float(score)
        if rank is not None:
            ranks["fts"] = int(rank)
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
            scores=scores,
            ranks=ranks,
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

    # ---- RetrievalService 协议 ----

    def retrieve(self, query: RetrievalQuery) -> RetrievalResult:
        requested = (query.mode or "auto").strip().lower()
        if requested not in ("auto", "hybrid", "fts"):
            requested = "auto"
        trace_id = uuid.uuid4().hex
        degraded = requested == "hybrid"
        fallback_reason = "hybrid_unavailable" if degraded else None
        try:
            with self._session_factory() as db:
                ordered, _, stages = self._fetch_chunk_rows(db, query)
                chunk_ids = [chunk_id for chunk_id, _ in ordered]
                rows = {
                    row.chunk_id: row
                    for row in db.scalars(
                        select(models.RetrievalChunk).where(
                            models.RetrievalChunk.chunk_id.in_(chunk_ids)
                        )
                    ).all()
                } if chunk_ids else {}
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
                for rank, (chunk_id, score) in enumerate(ordered, start=1):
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
                            score=score,
                            rank=rank if score is not None else None,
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
                                    score=None,
                                    rank=None,
                                    extra_flags=["parent_context"],
                                )
                            )
                            seen.add(parent_key)
                    items = expanded
        except Exception as exc:  # noqa: BLE001 - 检索失败不 500
            logger.warning("chunks 检索异常（诚实返回空结果）", exc_info=False)
            return RetrievalResult(
                requested=requested,
                used="chunk_fts",
                degraded=True,
                fallback_reason="retrieval_error",
                stages=[],
                items=[],
                error=str(exc)[:200],
                trace_id=trace_id,
            )
        return RetrievalResult(
            requested=requested,
            used="chunk_fts",
            degraded=degraded,
            fallback_reason=fallback_reason,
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
    """双读影子：优先返回 legacy 适配器结果，并在 stages 追加 chunks 对比计数。

    W1-B1 最小实现：D 的 `adapters.legacy_adapter` 尚未合并时自动回落 chunks
    后端（`degraded=true, fallback_reason="legacy_adapter_unavailable"`）。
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

    def retrieve(self, query: RetrievalQuery) -> RetrievalResult:
        legacy = self._legacy_service()
        if legacy is None:
            result = self._chunks.retrieve(query)
            result.degraded = True
            result.fallback_reason = (
                result.fallback_reason or "legacy_adapter_unavailable"
            )
            return result
        legacy_result: RetrievalResult | None
        try:
            legacy_result = legacy.retrieve(query)
        except Exception:  # noqa: BLE001
            legacy_result = None
        chunks_result: RetrievalResult | None = None
        try:
            chunks_result = self._chunks.retrieve(query)
        except Exception:  # noqa: BLE001
            chunks_result = None
        if legacy_result is not None:
            legacy_result.stages = list(legacy_result.stages or []) + [
                {
                    "name": "dual_compare",
                    "ok": chunks_result is not None,
                    "n_in": len(legacy_result.items or []),
                    "n_out": len(chunks_result.items or [])
                    if chunks_result is not None
                    else 0,
                    "ms": 0.0,
                }
            ]
            return legacy_result
        if chunks_result is not None:
            chunks_result.degraded = True
            chunks_result.fallback_reason = "legacy_adapter_failed"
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


__all__ = ["ChunksRetrievalService", "DualRetrievalService"]
