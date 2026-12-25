"""Generation 生命周期与编辑/锁定搬运（契约 §3 / §15.5）。

- `build_generation`：单事务登记 building → 构建 chunks/revisions → 原子激活
  （旧 active → superseded、新 active、更新 `documents.active_generation`）；
  失败整体回滚，旧代不变，另记 `failed` 审计行（不删任何旧行）。
- `rollback_generation`：只翻转代状态与文档指针，不删行、不改块 status/revision。
- `list_generations`：返回契约 `ChunkGeneration`。
- carry：v2→v2 按 `logical_key` 精确匹配；g1→v2 只读来源按 evidence_key/table_key
  匹配（不回填/不改 g1）；复制全部修订历史到新 chunk_key 后追加 `carry` 修订；
  未匹配的编辑/锁定块写为 `source_orphaned=true` 搬运孤块。
"""

from __future__ import annotations

import copy
import hashlib
import logging
import re
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .. import models
from ..config import settings
from ..timeutil import iso_utc, utc_now
from . import chunk_store, chunker
from .chunk_edit import ChunkNotFoundError
from .contracts import (
    CHUNKER_VERSION_V1,
    CHUNKER_VERSION_V2,
    SCHEMA_VERSIONS,
    ChunkGeneration,
    ChunkGenerationNotFoundError,
    ChunkInvalidRequestError,
    FeatureDisabledError,
    IndexOptions,
    IndexReport,
    RetrievalChunk,
)

logger = logging.getLogger(__name__)

_GEN_RE = re.compile(r"^g(\d+)$")
_V2_PREFIX = "chk2:"


class GenerationBuildError(RuntimeError):
    """建代失败（事务已回滚、旧代不受影响）。"""


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _iso(value: Any) -> str | None:
    return iso_utc(value) if value is not None else None


def _generation_contract(row: models.ChunkGeneration) -> ChunkGeneration:
    return ChunkGeneration(
        document_id=row.document_id,
        parse_artifact_id=row.parse_artifact_id,
        generation=row.generation,
        chunker_version=row.chunker_version,
        generation_id=row.generation_id,
        schema_version=row.schema_version
        or SCHEMA_VERSIONS["chunk_generation"],
        status=row.status,
        parent_generation=row.parent_generation,
        stats=dict(row.stats or {}),
        warnings=list(row.warnings or []),
        created_by=row.created_by or "system",
        created_at=_iso(row.created_at),
        activated_at=_iso(row.activated_at),
        superseded_at=_iso(row.superseded_at),
    )


def _owned_document(
    db: Session, document_id: int, user_id: int | None
) -> models.Document:
    stmt = select(models.Document).where(
        models.Document.document_id == int(document_id),
        models.Document.status == "active",
        models.Document.archived_at.is_(None),
        models.Document.deleted_at.is_(None),
    )
    if user_id is not None:
        stmt = stmt.where(models.Document.user_id == int(user_id))
    doc = db.scalar(stmt)
    if doc is None:
        raise ChunkNotFoundError(f"文档不存在：{document_id}")
    return doc


def allocate_generation_name(db: Session, document_id: int) -> str:
    names: set[str] = set()
    try:
        rows = db.execute(
            text(
                "SELECT generation FROM chunk_generations "
                "WHERE document_id = :doc "
                "UNION SELECT DISTINCT generation FROM retrieval_chunks "
                "WHERE document_id = :doc"
            ),
            {"doc": int(document_id)},
        ).fetchall()
    except Exception:  # noqa: BLE001 - 表/列缺失时按无记录处理
        return "g1"
    for row in rows:
        if row[0]:
            names.add(str(row[0]))
    numbers = [
        int(match.group(1))
        for name in names
        if (match := _GEN_RE.match(name))
    ]
    return f"g{max(numbers, default=0) + 1}"


def _current_artifact(
    db: Session, document_id: int, parse_artifact_id: int | None
) -> models.ParseArtifact:
    if parse_artifact_id is not None:
        artifact = db.scalar(
            select(models.ParseArtifact).where(
                models.ParseArtifact.parse_artifact_id
                == int(parse_artifact_id),
                models.ParseArtifact.document_id == int(document_id),
            )
        )
    else:
        artifact = db.scalar(
            select(models.ParseArtifact)
            .where(
                models.ParseArtifact.document_id == int(document_id),
                models.ParseArtifact.is_current.is_(True),
            )
            .order_by(models.ParseArtifact.version.desc())
        )
    if artifact is None:
        raise ChunkNotFoundError(
            f"解析产物不存在：{parse_artifact_id or 'current'}"
        )
    return artifact


def _user_action_keys(db: Session, chunk_keys: list[str]) -> set[str]:
    if not chunk_keys:
        return set()
    out: set[str] = set()
    for start in range(0, len(chunk_keys), 400):
        batch = chunk_keys[start : start + 400]
        rows = db.scalars(
            select(models.RetrievalChunkRevision.chunk_key)
            .where(
                models.RetrievalChunkRevision.chunk_key.in_(batch),
                models.RetrievalChunkRevision.actor == "user",
                models.RetrievalChunkRevision.action.in_(("edit", "rollback")),
            )
            .distinct()
        ).all()
        out.update(str(key) for key in rows)
    return out


def _source_rows(
    db: Session, document_id: int, source_generation: str, *, source_is_v1: bool
) -> tuple[list[models.RetrievalChunk], set[str]]:
    conditions: list[Any] = [
        models.RetrievalChunk.document_id == int(document_id),
        models.RetrievalChunk.generation == source_generation,
        models.RetrievalChunk.status == "active",
    ]
    if source_is_v1:
        conditions.append(
            models.RetrievalChunk.chunk_key.not_like(f"{_V2_PREFIX}%")
        )
        conditions.append(models.RetrievalChunk.chunk_type != "table_row")
    else:
        conditions.append(
            models.RetrievalChunk.chunk_key.like(f"{_V2_PREFIX}%")
        )
    rows = list(
        db.scalars(
            select(models.RetrievalChunk)
            .where(*conditions)
            .order_by(
                models.RetrievalChunk.ordinal.asc(),
                models.RetrievalChunk.chunk_id.asc(),
            )
        ).all()
    )
    if not rows:
        return [], set()
    edited = _user_action_keys(db, [row.chunk_key for row in rows])
    protected: list[models.RetrievalChunk] = []
    for row in rows:
        if source_is_v1:
            if row.locked or row.chunk_key in edited:
                protected.append(row)
        elif (
            row.locked
            or row.carried_from_generation
            or row.source_orphaned
            or row.chunk_key in edited
        ):
            protected.append(row)
    return protected, edited


def _baseline_snapshot_text(
    db: Session, row: models.RetrievalChunk, *, edited: bool
) -> str:
    """基线文本：编辑块取最后编辑前 `before_json.text`；否则取锁定/本行文本。"""
    if not edited:
        return row.text or ""
    revisions = db.scalars(
        select(models.RetrievalChunkRevision)
        .where(models.RetrievalChunkRevision.chunk_key == row.chunk_key)
        .order_by(
            models.RetrievalChunkRevision.revision.desc(),
            models.RetrievalChunkRevision.revision_id.desc(),
        )
    ).all()
    for rev in revisions:
        if rev.action != "edit":
            continue
        snap = rev.before_json or {}
        if isinstance(snap, dict) and snap.get("text") is not None:
            return str(snap.get("text") or "")
        break
    for rev in revisions:
        if rev.action != "rollback":
            continue
        snap = rev.before_json or {}
        if isinstance(snap, dict) and snap.get("text") is not None:
            return str(snap.get("text") or "")
        break
    return row.text or ""


def _candidate_g1_logical_key(
    row: models.RetrievalChunk, doc_id: int
) -> str | None:
    if row.chunk_type == "table":
        return chunker.table_logical_key(doc_id, row.table_key)
    if row.chunk_type == "table_row":
        return None
    if not row.evidence_key:
        return None
    return f"lk:{doc_id}:{row.chunk_type}:{row.evidence_key}"


def _rewrite_snapshot(
    snapshot: Any, *, new_chunk_key: str, new_generation: str
) -> dict[str, Any] | None:
    if not isinstance(snapshot, dict):
        return None
    out = copy.deepcopy(snapshot)
    out["chunk_key"] = new_chunk_key
    out["generation"] = new_generation
    return out


def _copy_revision_history(
    db: Session,
    *,
    old_chunk_key: str,
    new_chunk_key: str,
    new_generation: str,
    now: Any,
) -> int:
    """复制旧修订历史到新 chunk_key；返回旧最大修订号。"""
    rows = list(
        db.scalars(
            select(models.RetrievalChunkRevision)
            .where(models.RetrievalChunkRevision.chunk_key == old_chunk_key)
            .order_by(models.RetrievalChunkRevision.revision.asc())
        ).all()
    )
    max_rev = 0
    for rev in rows:
        max_rev = max(max_rev, int(rev.revision or 0))
        db.add(
            models.RetrievalChunkRevision(
                chunk_key=new_chunk_key,
                revision=int(rev.revision),
                action=rev.action,
                before_json=_rewrite_snapshot(
                    rev.before_json,
                    new_chunk_key=new_chunk_key,
                    new_generation=new_generation,
                ),
                after_json=_rewrite_snapshot(
                    rev.after_json,
                    new_chunk_key=new_chunk_key,
                    new_generation=new_generation,
                )
                or {},
                actor=rev.actor,
                actor_user_id=rev.actor_user_id,
                note=rev.note,
                created_at=rev.created_at or now,
                generation=new_generation,
            )
        )
    return max_rev


def _next_carry_revision(max_source_rev: int) -> int:
    return max_source_rev + 1 if max_source_rev > 0 else 1


def _old_parent_new_key(
    db: Session,
    *,
    document_id: int,
    source_generation: str,
    source_is_v1: bool,
    old_parent_key: str | None,
    mapped_old_to_new: dict[str, str],
    by_lk: dict[str, RetrievalChunk],
    by_ev: dict[tuple[str, str], RetrievalChunk],
) -> str | None:
    if not old_parent_key:
        return None
    if old_parent_key in mapped_old_to_new:
        return mapped_old_to_new[old_parent_key]
    parent = db.scalar(
        select(models.RetrievalChunk).where(
            models.RetrievalChunk.document_id == int(document_id),
            models.RetrievalChunk.generation == source_generation,
            models.RetrievalChunk.chunk_key == old_parent_key,
        )
    )
    if parent is None:
        return None
    target = None
    if source_is_v1:
        lk = _candidate_g1_logical_key(parent, document_id)
        if lk:
            target = by_lk.get(lk)
        if target is None and parent.evidence_key:
            target = by_ev.get((parent.chunk_type, parent.evidence_key))
    elif parent.logical_key and not chunker.is_fallback_logical_key(
        parent.logical_key
    ):
        target = by_lk.get(parent.logical_key)
    if target is not None:
        mapped_old_to_new[old_parent_key] = target.chunk_key
        return target.chunk_key
    return None


def _stats_for(
    chunks: list[RetrievalChunk],
    *,
    carried_edits: int,
    carried_locked: int,
    carried_orphaned: int,
    archived_old: int,
    warnings: list[str],
) -> dict[str, int]:
    return {
        "chunk_count": len(chunks),
        "section_count": sum(1 for c in chunks if c.chunk_type == "section"),
        "paragraph_count": sum(
            1 for c in chunks if c.chunk_type == "paragraph"
        ),
        "table_count": sum(1 for c in chunks if c.chunk_type == "table"),
        "table_row_count": sum(
            1 for c in chunks if c.chunk_type == "table_row"
        ),
        "carried_edits": int(carried_edits),
        "carried_locked": int(carried_locked),
        "carried_orphaned": int(carried_orphaned),
        "archived_old": int(archived_old),
        "warnings_count": len(warnings),
    }


def _insert_chunk_row(
    db: Session, chunk: RetrievalChunk, *, now: Any
) -> None:
    db.add(
        models.RetrievalChunk(
            document_id=chunk.document_id,
            parse_artifact_id=chunk.parse_artifact_id,
            schema_version=chunk.schema_version,
            chunk_key=chunk.chunk_key,
            chunk_type=chunk.chunk_type,
            chunk_level=chunk.chunk_level,
            parent_chunk_key=chunk.parent_chunk_key,
            child_chunk_keys=list(chunk.child_chunk_keys or []),
            evidence_key=chunk.evidence_key,
            evidence_keys=list(chunk.evidence_keys or []),
            table_key=chunk.table_key,
            table_number=chunk.table_number,
            ordinal=chunk.ordinal,
            page=chunk.page,
            text=chunk.text,
            markdown=chunk.markdown,
            heading_path=list(chunk.heading_path or []),
            header_context=chunk.header_context,
            table_protected=bool(chunk.table_protected),
            source_locator=dict(chunk.source_locator or {}),
            source_channel=chunk.source_channel,
            evidence_status=chunk.evidence_status,
            editable=bool(chunk.editable),
            locked=bool(chunk.locked),
            revision=int(chunk.revision or 1),
            content_hash=chunk.content_hash or _sha256(chunk.text or ""),
            index_state=chunk.index_state or "fresh",
            status=chunk.status or "active",
            generation=chunk.generation,
            chunker_version=chunk.chunker_version,
            logical_key=chunk.logical_key,
            node_ids=list(chunk.node_ids or []),
            protected_kinds=list(chunk.protected_kinds or []),
            table_row_start=chunk.table_row_start,
            table_row_end=chunk.table_row_end,
            carried_from_generation=chunk.carried_from_generation,
            upstream_changed=bool(chunk.upstream_changed),
            source_orphaned=bool(chunk.source_orphaned),
            created_at=now,
            updated_at=now,
        )
    )


def _apply_carry_fields(
    target: RetrievalChunk, old: models.RetrievalChunk
) -> None:
    target.text = old.text or ""
    target.markdown = old.markdown
    target.heading_path = list(old.heading_path or [])
    target.header_context = old.header_context
    target.locked = bool(old.locked)
    target.content_hash = _sha256(target.text)
    target.carried_from_generation = old.generation
    target.source_orphaned = False


def _check_enabled() -> None:
    if not bool(getattr(settings, "docwise_weknora_v2_enabled", False)):
        raise FeatureDisabledError(
            "WeKnora v2 未启用（docwise_weknora_v2_enabled=false）"
        )


def _build_carry_plan(
    db: Session,
    *,
    document_id: int,
    parent_generation: str | None,
    source_is_v1: bool,
    chunks: list[RetrievalChunk],
    gen_name: str,
    artifact_id: int,
    chunker_version: str,
    now: Any,
    warnings: list[str],
) -> dict[str, Any]:
    """计算并应用 carry：返回统计、孤儿块与承载元信息。"""
    result: dict[str, Any] = {
        "carried_edits": 0,
        "carried_locked": 0,
        "carried_orphaned": 0,
        "carried_meta": {},  # new_key -> before_copy | None
    }
    if not parent_generation:
        return result
    source_rows, edited_keys = _source_rows(
        db, document_id, parent_generation, source_is_v1=source_is_v1
    )
    if not source_rows:
        return result
    by_lk: dict[str, RetrievalChunk] = {}
    by_ev: dict[tuple[str, str], RetrievalChunk] = {}
    for chunk in chunks:
        if chunk.logical_key and not chunker.is_fallback_logical_key(
            chunk.logical_key
        ):
            by_lk.setdefault(chunk.logical_key, chunk)
        if chunk.evidence_key and chunk.chunk_type not in (
            "table",
            "table_row",
        ):
            by_ev.setdefault((chunk.chunk_type, chunk.evidence_key), chunk)
    claimed: set[str] = set()
    mapped_old_to_new: dict[str, str] = {}
    orphan_sources: list[models.RetrievalChunk] = []
    carried_meta: dict[str, Any] = result["carried_meta"]

    for old in source_rows:
        edited = old.chunk_key in edited_keys
        target: RetrievalChunk | None = None
        if source_is_v1:
            lk = _candidate_g1_logical_key(old, document_id)
            if lk:
                target = by_lk.get(lk)
            if (
                target is None
                and old.evidence_key
                and old.chunk_type not in ("table", "table_row")
            ):
                target = by_ev.get((old.chunk_type, old.evidence_key))
        elif old.logical_key and not chunker.is_fallback_logical_key(
            old.logical_key
        ):
            target = by_lk.get(old.logical_key)
        if target is not None and target.chunk_key in claimed:
            warnings.append(
                f"carry_duplicate_target:{old.chunk_key}->{target.chunk_key}"
            )
            target = None
        if target is not None:
            claimed.add(target.chunk_key)
            baseline_text = _baseline_snapshot_text(db, old, edited=edited)
            changed = _sha256(target.text or "") != _sha256(baseline_text)
            before_copy = copy.deepcopy(target)
            _apply_carry_fields(target, old)
            target.upstream_changed = bool(changed)
            target.index_state = "stale" if changed else "fresh"
            if edited:
                result["carried_edits"] += 1
            elif old.locked:
                result["carried_locked"] += 1
            old_max = _copy_revision_history(
                db,
                old_chunk_key=old.chunk_key,
                new_chunk_key=target.chunk_key,
                new_generation=gen_name,
                now=now,
            )
            target.revision = _next_carry_revision(old_max)
            carried_meta[target.chunk_key] = before_copy
            mapped_old_to_new[old.chunk_key] = target.chunk_key
        else:
            orphan_sources.append(old)

    built_max_ordinal = max((int(c.ordinal or 0) for c in chunks), default=0)
    used_lks = {str(c.logical_key) for c in chunks if c.logical_key}
    orphan_specs: list[tuple[RetrievalChunk, models.RetrievalChunk, bool]] = []
    for offset, old in enumerate(orphan_sources, start=1):
        ordinal = built_max_ordinal + offset
        if source_is_v1:
            orphan_lk = _candidate_g1_logical_key(old, document_id)
        else:
            orphan_lk = (
                old.logical_key
                if old.logical_key
                and not chunker.is_fallback_logical_key(old.logical_key)
                else None
            )
        if orphan_lk and orphan_lk in used_lks:
            orphan_lk = None
        if not orphan_lk:
            orphan_lk = chunker.fallback_logical_key(
                document_id, old.chunk_type, ordinal
            )
        used_lks.add(orphan_lk)
        ck = chunker.chunk_key_v2(
            document_id=document_id,
            generation=gen_name,
            chunk_type=old.chunk_type,
            page=old.page,
            ordinal=ordinal,
            identity=orphan_lk,
        )
        orphan = RetrievalChunk(
            document_id=document_id,
            parse_artifact_id=artifact_id,
            chunk_key=ck,
            text=old.text or "",
            schema_version=SCHEMA_VERSIONS["retrieval_chunk_v2"],
            chunk_type=old.chunk_type,
            chunk_level=old.chunk_level,
            parent_chunk_key=None,
            child_chunk_keys=[],
            evidence_key=old.evidence_key,
            evidence_keys=list(old.evidence_keys or []),
            table_key=old.table_key,
            table_number=old.table_number,
            ordinal=ordinal,
            page=old.page,
            markdown=old.markdown,
            heading_path=list(old.heading_path or []),
            header_context=old.header_context,
            table_protected=bool(old.table_protected),
            source_locator=dict(old.source_locator or {}),
            source_channel=old.source_channel,
            evidence_status=old.evidence_status,
            editable=bool(old.editable),
            locked=bool(old.locked),
            revision=1,
            content_hash=_sha256(old.text or ""),
            index_state="stale",
            status="active",
            created_at=now,
            updated_at=now,
            generation=gen_name,
            chunker_version=chunker_version,
            logical_key=orphan_lk,
            node_ids=list(old.node_ids or []),
            protected_kinds=list(old.protected_kinds or []),
            table_row_start=old.table_row_start,
            table_row_end=old.table_row_end,
            carried_from_generation=parent_generation,
            upstream_changed=bool(old.upstream_changed),
            source_orphaned=True,
        )
        mapped_old_to_new[old.chunk_key] = ck
        carried_meta[ck] = None
        edited = old.chunk_key in edited_keys
        if edited:
            result["carried_edits"] += 1
        elif old.locked:
            result["carried_locked"] += 1
        orphan_specs.append((orphan, old, edited))
        chunks.append(orphan)

    for orphan, old, _edited in orphan_specs:
        orphan.parent_chunk_key = _old_parent_new_key(
            db,
            document_id=document_id,
            source_generation=parent_generation,
            source_is_v1=source_is_v1,
            old_parent_key=old.parent_chunk_key,
            mapped_old_to_new=mapped_old_to_new,
            by_lk=by_lk,
            by_ev=by_ev,
        )
        old_max = _copy_revision_history(
            db,
            old_chunk_key=old.chunk_key,
            new_chunk_key=orphan.chunk_key,
            new_generation=gen_name,
            now=now,
        )
        orphan.revision = _next_carry_revision(old_max)

    result["carried_orphaned"] = len(orphan_specs)
    # 孤儿父块补 children
    child_map: dict[str, list[str]] = {}
    for chunk in chunks:
        if chunk.parent_chunk_key:
            child_map.setdefault(chunk.parent_chunk_key, []).append(
                chunk.chunk_key
            )
    for chunk in chunks:
        extra = child_map.get(chunk.chunk_key)
        if extra:
            existing = list(chunk.child_chunk_keys or [])
            for key in extra:
                if key not in existing:
                    existing.append(key)
            chunk.child_chunk_keys = existing
    return result


def build_generation(
    db: Session,
    *,
    user_id: int | None,
    document_id: int,
    parse_artifact_id: int | None = None,
    chunker_version: str | None = None,
    options: IndexOptions | None = None,
    created_by: str | None = None,
) -> IndexReport:
    """构建并原子激活新 generation（单事务；失败回滚并记 failed 审计行）。"""
    _check_enabled()
    resolved_version = (
        str(chunker_version)
        if chunker_version
        else str(
            getattr(
                settings,
                "docwise_weknora_chunker_version",
                CHUNKER_VERSION_V2,
            )
            or CHUNKER_VERSION_V2
        )
    )
    opts = options or IndexOptions(
        preserve_edits=True,
        rebuild_fts=True,
        table_protection=True,
        header_completion=True,
        parent_child=True,
        heading_breadcrumbs=True,
        chunker_version=resolved_version,
        protect_spans=True,
    )
    doc = _owned_document(db, document_id, user_id)
    artifact_row = _current_artifact(db, document_id, parse_artifact_id)
    artifact_contract = chunk_store.artifact_to_contract(artifact_row)
    tables_rows = db.scalars(
        select(models.ParsedTable).where(
            models.ParsedTable.parse_artifact_id
            == artifact_row.parse_artifact_id
        )
    ).all()
    tables = [chunk_store.table_to_contract(row) for row in tables_rows]
    evidence_rows = db.scalars(
        select(models.EvidenceItem)
        .where(
            models.EvidenceItem.document_id == int(document_id),
            models.EvidenceItem.parse_artifact_id
            == artifact_row.parse_artifact_id,
            models.EvidenceItem.status == "active",
        )
        .order_by(
            models.EvidenceItem.ordinal.asc(),
            models.EvidenceItem.evidence_id.asc(),
        )
    ).all()
    evidence = [chunk_store.evidence_to_contract(row) for row in evidence_rows]

    parent_generation = doc.active_generation
    source_is_v1 = False
    if parent_generation is None and chunk_store.has_v1_chunks(db, document_id):
        parent_generation = "g1"
        source_is_v1 = True

    gen_name = allocate_generation_name(db, document_id)
    now = utc_now()
    creator = created_by or (
        f"user:{user_id}" if user_id is not None else "system"
    )
    gen_row = models.ChunkGeneration(
        document_id=int(document_id),
        parse_artifact_id=artifact_row.parse_artifact_id,
        schema_version=SCHEMA_VERSIONS["chunk_generation"],
        generation=gen_name,
        chunker_version=resolved_version,
        status="building",
        parent_generation=parent_generation,
        stats={},
        warnings=[],
        created_by=creator[:32],
        created_at=now,
    )
    try:
        chunk_store.ensure_retrieval_fts(db)
        db.add(gen_row)
        db.flush()

        build = chunker.ChunkerV2.build(
            int(document_id),
            artifact_contract,
            evidence,
            tables,
            opts,
            gen_name,
            chunker_version=resolved_version,
        )
        chunks = list(build.chunks)
        warnings = list(build.warnings)

        plan = _build_carry_plan(
            db,
            document_id=int(document_id),
            parent_generation=parent_generation,
            source_is_v1=source_is_v1,
            chunks=chunks,
            gen_name=gen_name,
            artifact_id=artifact_row.parse_artifact_id,
            chunker_version=resolved_version,
            now=now,
            warnings=warnings,
        )

        for chunk in chunks:
            _insert_chunk_row(db, chunk, now=now)
        db.flush()

        carried_meta: dict[str, Any] = plan["carried_meta"]
        for chunk in chunks:
            if chunk.chunk_key in carried_meta:
                before_copy = carried_meta[chunk.chunk_key]
                before_json = (
                    chunk_store.snapshot_chunk(before_copy)
                    if before_copy is not None
                    else None
                )
                db.add(
                    models.RetrievalChunkRevision(
                        chunk_key=chunk.chunk_key,
                        revision=int(chunk.revision),
                        action="carry",
                        before_json=before_json,
                        after_json=chunk_store.snapshot_chunk(chunk),
                        actor="system",
                        actor_user_id=None,
                        note=f"carried from {parent_generation}"[:500],
                        created_at=now,
                        generation=gen_name,
                    )
                )
            else:
                db.add(
                    models.RetrievalChunkRevision(
                        chunk_key=chunk.chunk_key,
                        revision=int(chunk.revision or 1),
                        action="create",
                        before_json=None,
                        after_json=chunk_store.snapshot_chunk(chunk),
                        actor="system",
                        actor_user_id=None,
                        note="indexer",
                        created_at=now,
                        generation=gen_name,
                    )
                )
        db.flush()

        stats = _stats_for(
            chunks,
            carried_edits=int(plan["carried_edits"]),
            carried_locked=int(plan["carried_locked"]),
            carried_orphaned=int(plan["carried_orphaned"]),
            archived_old=0,
            warnings=warnings,
        )

        old_actives = db.scalars(
            select(models.ChunkGeneration).where(
                models.ChunkGeneration.document_id == int(document_id),
                models.ChunkGeneration.status == "active",
                models.ChunkGeneration.generation_id != gen_row.generation_id,
            )
        ).all()
        for row in old_actives:
            row.status = "superseded"
            row.superseded_at = now
        db.flush()
        gen_row.status = "active"
        gen_row.activated_at = now
        gen_row.stats = stats
        gen_row.warnings = list(warnings)
        doc.active_generation = gen_name
        doc.updated_at = now
        db.flush()
        db.commit()
        return IndexReport(
            created=len(chunks),
            chunks=chunks,
            generation=gen_name,
            carried_edits=int(plan["carried_edits"]),
            carried_orphaned=int(plan["carried_orphaned"]),
            errors=list(warnings),
        )
    except Exception as exc:  # noqa: BLE001 - 事务回滚 + 审计行，不掩盖失败
        db.rollback()
        logger.warning("build_generation 失败，已回滚（旧代不变）", exc_info=False)
        try:
            audit = models.ChunkGeneration(
                document_id=int(document_id),
                parse_artifact_id=artifact_row.parse_artifact_id,
                schema_version=SCHEMA_VERSIONS["chunk_generation"],
                generation=gen_name,
                chunker_version=resolved_version,
                status="failed",
                parent_generation=parent_generation,
                stats=_stats_for(
                    [],
                    carried_edits=0,
                    carried_locked=0,
                    carried_orphaned=0,
                    archived_old=0,
                    warnings=[f"build_failed:{type(exc).__name__}"],
                ),
                warnings=[f"build_failed:{type(exc).__name__}"],
                created_by=creator[:32],
                created_at=now,
            )
            db.add(audit)
            db.commit()
        except Exception:  # noqa: BLE001 - 审计行失败不掩盖原始错误
            db.rollback()
        raise GenerationBuildError(
            f"构建 generation 失败：{type(exc).__name__}"
        ) from exc


def rollback_generation(
    db: Session,
    *,
    document_id: int,
    target_generation: str,
    user_id: int | None = None,
) -> ChunkGeneration:
    """回滚对外服务的代指针：只翻状态/指针，不删行、不改块修订。"""
    chunk_store.require_v2_schema(db)
    doc = _owned_document(db, document_id, user_id)
    target = str(target_generation or "").strip()
    if not target:
        raise ChunkGenerationNotFoundError("generation 不能为空")
    now = utc_now()
    row = db.scalar(
        select(models.ChunkGeneration).where(
            models.ChunkGeneration.document_id == int(document_id),
            models.ChunkGeneration.generation == target,
        )
    )
    if row is None:
        if target == "g1" and chunk_store.has_v1_chunks(db, document_id):
            legacy = db.scalar(
                select(models.RetrievalChunk)
                .where(
                    models.RetrievalChunk.document_id == int(document_id),
                    models.RetrievalChunk.generation == "g1",
                    models.RetrievalChunk.chunk_key.not_like(f"{_V2_PREFIX}%"),
                )
                .order_by(models.RetrievalChunk.chunk_id.asc())
            )
            active_rows = db.scalars(
                select(models.ChunkGeneration).where(
                    models.ChunkGeneration.document_id == int(document_id),
                    models.ChunkGeneration.status == "active",
                )
            ).all()
            for active in active_rows:
                active.status = "superseded"
                active.superseded_at = now
            doc.active_generation = None
            doc.updated_at = now
            db.flush()
            db.commit()
            return ChunkGeneration(
                document_id=int(document_id),
                parse_artifact_id=(
                    legacy.parse_artifact_id if legacy is not None else 0
                ),
                generation="g1",
                chunker_version=CHUNKER_VERSION_V1,
                status="active",
                stats={},
                warnings=[],
                created_by="system",
                activated_at=_iso(now),
            )
        raise ChunkGenerationNotFoundError(
            f"generation 不存在或不属于当前文档：{target}"
        )
    if row.status == "failed":
        raise ChunkInvalidRequestError(
            f"generation {target} 为失败代，不能激活"
        )
    active_rows = db.scalars(
        select(models.ChunkGeneration).where(
            models.ChunkGeneration.document_id == int(document_id),
            models.ChunkGeneration.status == "active",
            models.ChunkGeneration.generation_id != row.generation_id,
        )
    ).all()
    for active in active_rows:
        active.status = "superseded"
        active.superseded_at = now
    db.flush()
    row.status = "active"
    row.activated_at = now
    doc.active_generation = row.generation
    doc.updated_at = now
    db.flush()
    db.commit()
    return _generation_contract(row)


def list_generations(
    db: Session, *, user_id: int | None, document_id: int
) -> list[ChunkGeneration]:
    _owned_document(db, document_id, user_id)
    chunk_store.require_v2_schema(db)
    rows = db.scalars(
        select(models.ChunkGeneration)
        .where(models.ChunkGeneration.document_id == int(document_id))
        .order_by(
            models.ChunkGeneration.generation_id.asc(),
            models.ChunkGeneration.generation.asc(),
        )
    ).all()
    return [_generation_contract(row) for row in rows]


__all__ = [
    "GenerationBuildError",
    "allocate_generation_name",
    "build_generation",
    "list_generations",
    "rollback_generation",
]
