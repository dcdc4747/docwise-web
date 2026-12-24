"""W2-B2：Indexer 重建保护 / locked / 软归档 / index_state / FTS 同步测试。"""

from __future__ import annotations

import copy

from sqlalchemy import select, text

from app import models
from app.db import SessionLocal
from app.decouple import chunk_store
from app.decouple.chunk_edit import edit_chunk, rollback_chunk, set_chunk_locked
from app.decouple.contracts import (
    IndexOptions,
    RetrievalQuery,
)
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.indexer import Indexer
from app.decouple.retrieval_backend import ChunksRetrievalService

USER_ID = 1
OTHER_USER_ID = 2
TABLE_HEADER = [["Size", "Ionization", "3.3/6.2"]]
TABLE_ROWS = [["small", "low", "1.771"], ["medium", "high", "0.374"]]
TABLE_MARKDOWN = (
    "| Size | Ionization | 3.3/6.2 |\n|---|---|---|\n| small | low | 1.771 |"
)


def _block(
    block_id: str,
    text: str,
    block_type: str = "body",
    bbox: list[float] | None = None,
) -> dict:
    return {
        "block_id": block_id,
        "text": text,
        "bbox": bbox,
        "block_type": block_type,
        "source_channel": "text-layer",
        "table_key": None,
        "heading_path": [],
    }


def _pages() -> list[dict]:
    return [
        {
            "page": 1,
            "width": 595.0,
            "height": 842.0,
            "blocks": [
                _block("p0_b1", "Molecular Chiral Dynamics", "title"),
                _block(
                    "p0_b2",
                    "1 Introduction",
                    "heading",
                    bbox=[72.0, 100.0, 300.0, 115.0],
                ),
                _block(
                    "p0_b3",
                    "Chiral molecules rotate in a chiral time structure.",
                    "body",
                    bbox=[72.0, 120.0, 520.0, 160.0],
                ),
                _block("p0_b4", "1.2 Method", "heading"),
                _block(
                    "p0_b5",
                    "We measure the flux ratios with a table.",
                    "body",
                ),
                _block(
                    "p0_b6",
                    "Table E.5: Neutral PAH flux ratios.",
                    "caption",
                    bbox=[72.0, 300.0, 500.0, 315.0],
                ),
                _block(
                    "p0_b7",
                    "Size Ionization 3.3/6.2 small low 1.771 0.374",
                    "table",
                    bbox=[72.0, 320.0, 500.0, 400.0],
                ),
            ],
        }
    ]


def _mutate_pages(
    *,
    texts: dict[str, str] | None = None,
    remove: set[str] | None = None,
) -> list[dict]:
    pages = copy.deepcopy(_pages())
    texts = texts or {}
    remove = remove or set()
    blocks = []
    for block in pages[0]["blocks"]:
        block_id = block["block_id"]
        if block_id in remove:
            continue
        if block_id in texts:
            block["text"] = texts[block_id]
        blocks.append(block)
    pages[0]["blocks"] = blocks
    return pages


def _seed(db):
    task = models.Task(
        id=50, user_id=USER_ID, filename="paper.pdf", status="completed"
    )
    db.add(task)
    db.flush()
    doc = models.Document(
        legacy_task_id=50,
        user_id=USER_ID,
        filename="paper.pdf",
        source_path="D:/fake/paper.pdf",
        status="active",
    )
    db.add(doc)
    db.flush()
    artifact = models.ParseArtifact(
        document_id=doc.document_id,
        version=1,
        is_current=True,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        status="ok",
        page_count=1,
        pages=_pages(),
    )
    db.add(artifact)
    db.flush()
    db.add(
        models.ParsedTable(
            document_id=doc.document_id,
            parse_artifact_id=artifact.parse_artifact_id,
            table_key=f"tbl:{doc.document_id}:E.5",
            table_number="E.5",
            table_label="Table E.5",
            caption="Table E.5: Neutral PAH flux ratios.",
            caption_block_id="p0_b6",
            page=1,
            header_rows=[list(row) for row in TABLE_HEADER],
            rows=[list(row) for row in TABLE_ROWS],
            raw_text="Size Ionization 3.3/6.2 small low 1.771 0.374",
            markdown=TABLE_MARKDOWN,
            n_rows=len(TABLE_ROWS),
            n_cols=3,
            source_channel="text-layer",
            evidence_status="unverified",
        )
    )
    db.commit()
    document_id = doc.document_id
    artifact_id = artifact.parse_artifact_id
    _rebuild_same_artifact(
        db, document_id, artifact_id, pages=_pages(), options=IndexOptions()
    )
    return document_id, artifact_id


def _rebuild_same_artifact(
    db,
    document_id: int,
    artifact_id: int,
    *,
    pages: list[dict],
    options: IndexOptions | None = None,
):
    artifact_row = db.scalar(
        select(models.ParseArtifact).where(
            models.ParseArtifact.parse_artifact_id == artifact_id
        )
    )
    artifact_row.pages = pages
    db.flush()
    artifact = chunk_store.artifact_to_contract(artifact_row)
    table_rows = db.scalars(
        select(models.ParsedTable).where(
            models.ParsedTable.parse_artifact_id == artifact_id
        )
    ).all()
    tables = [chunk_store.table_to_contract(row) for row in table_rows]
    build = EvidenceBuilder().build(artifact, tables)
    chunk_store.persist_evidence(
        db,
        document_id=document_id,
        parse_artifact_id=artifact_id,
        result=build,
    )
    doc = db.scalar(
        select(models.Document).where(
            models.Document.document_id == document_id
        )
    )
    report = Indexer(db=db).index(
        chunk_store.document_to_contract(doc),
        artifact,
        build.evidence,
        build.tables,
        options or IndexOptions(),
    )
    db.commit()
    return report


def _add_artifact_v2(db, document_id: int, *, pages: list[dict]) -> int:
    old_rows = db.scalars(
        select(models.ParseArtifact).where(
            models.ParseArtifact.document_id == document_id
        )
    ).all()
    old_id = old_rows[0].parse_artifact_id
    for row in old_rows:
        row.is_current = False
    v2 = models.ParseArtifact(
        document_id=document_id,
        version=2,
        is_current=True,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        status="ok",
        page_count=1,
        pages=pages,
    )
    db.add(v2)
    db.flush()
    for table in db.scalars(
        select(models.ParsedTable).where(
            models.ParsedTable.parse_artifact_id == old_id
        )
    ).all():
        db.add(
            models.ParsedTable(
                document_id=document_id,
                parse_artifact_id=v2.parse_artifact_id,
                table_key=table.table_key,
                table_number=table.table_number,
                table_label=table.table_label,
                caption=table.caption,
                caption_block_id=table.caption_block_id,
                caption_evidence_key=table.caption_evidence_key,
                page=table.page,
                header_rows=[list(row) for row in (table.header_rows or [])],
                rows=[list(row) for row in (table.rows or [])],
                raw_text=table.raw_text,
                markdown=table.markdown,
                n_rows=table.n_rows,
                n_cols=table.n_cols,
                source_channel=table.source_channel,
                evidence_status=table.evidence_status,
                quality=table.quality,
                parent_table_key=table.parent_table_key,
            )
        )
    db.commit()
    return v2.parse_artifact_id


def _paragraph(db, ordinal: int, *, artifact_id: int | None = None):
    stmt = select(models.RetrievalChunk).where(
        models.RetrievalChunk.chunk_type == "paragraph",
        models.RetrievalChunk.ordinal == ordinal,
    )
    if artifact_id is not None:
        stmt = stmt.where(
            models.RetrievalChunk.parse_artifact_id == artifact_id
        )
    return db.scalar(stmt)


def _chunk(db, key: str, *, artifact_id: int | None = None):
    stmt = select(models.RetrievalChunk).where(
        models.RetrievalChunk.chunk_key == key
    )
    if artifact_id is not None:
        stmt = stmt.where(
            models.RetrievalChunk.parse_artifact_id == artifact_id
        )
    return db.scalar(stmt)


def _revisions(db, key: str) -> list[models.RetrievalChunkRevision]:
    return list(
        db.scalars(
            select(models.RetrievalChunkRevision)
            .where(models.RetrievalChunkRevision.chunk_key == key)
            .order_by(models.RetrievalChunkRevision.revision)
        ).all()
    )


def _fts_keys(db, token: str) -> set[str]:
    rows = db.execute(
        text(
            "SELECT chunk_key FROM retrieval_chunks_fts "
            f"WHERE retrieval_chunks_fts MATCH '\"{token}\"'"
        )
    ).fetchall()
    return {row[0] for row in rows}


def test_same_artifact_rebuild_preserves_locked_and_edited() -> None:
    with SessionLocal() as db:
        document_id, artifact_id = _seed(db)
        p3 = _paragraph(db, 3)
        p5 = _paragraph(db, 5)
        assert p3 is not None and p5 is not None
        key3, key5 = p3.chunk_key, p5.chunk_key

        edit_chunk(db, user_id=USER_ID, chunk_key=key3, text="锁定编辑段落")
        set_chunk_locked(db, user_id=USER_ID, chunk_key=key3, locked=True)
        edit_chunk(db, user_id=USER_ID, chunk_key=key5, text="普通编辑段落")
        db.commit()

        report = _rebuild_same_artifact(
            db,
            document_id,
            artifact_id,
            pages=_mutate_pages(
                texts={
                    "p0_b3": "Upstream changed three.",
                    "p0_b5": "Upstream changed five.",
                }
            ),
            options=IndexOptions(preserve_edits=True),
        )
        assert report.skipped_locked == 2
        assert f"locked_conflict:{key3}" in report.errors
        assert f"locked_conflict:{key5}" in report.errors

        row3 = _chunk(db, key3, artifact_id=artifact_id)
        row5 = _chunk(db, key5, artifact_id=artifact_id)
        assert row3 is not None and row5 is not None
        assert row3.text == "锁定编辑段落"
        assert row3.locked is True
        assert row3.index_state == "stale"
        assert row3.revision == 2
        assert row5.text == "普通编辑段落"
        assert row5.locked is False
        assert row5.index_state == "stale"
        assert row5.revision == 2
        # 被保护块不追加 rebuild revision
        assert [r.revision for r in _revisions(db, key3)] == [1, 2]
        assert [r.revision for r in _revisions(db, key5)] == [1, 2]


def test_rebuild_preserve_edits_false_keeps_locked_and_overwrites_edited() -> None:
    with SessionLocal() as db:
        document_id, artifact_id = _seed(db)
        p3 = _paragraph(db, 3)
        p5 = _paragraph(db, 5)
        assert p3 is not None and p5 is not None
        key3, key5 = p3.chunk_key, p5.chunk_key

        edit_chunk(db, user_id=USER_ID, chunk_key=key3, text="锁定仍保护")
        set_chunk_locked(db, user_id=USER_ID, chunk_key=key3, locked=True)
        edit_chunk(db, user_id=USER_ID, chunk_key=key5, text="可被覆盖编辑")
        db.commit()

        report = _rebuild_same_artifact(
            db,
            document_id,
            artifact_id,
            pages=_mutate_pages(
                texts={
                    "p0_b3": "Upstream three v2.",
                    "p0_b5": "Upstream five v2.",
                }
            ),
            options=IndexOptions(preserve_edits=False),
        )
        assert f"locked_conflict:{key3}" in report.errors
        assert f"locked_conflict:{key5}" not in report.errors

        row3 = _chunk(db, key3, artifact_id=artifact_id)
        row5 = _chunk(db, key5, artifact_id=artifact_id)
        assert row3 is not None and row5 is not None
        # locked 是硬约束：preserve_edits=false 仍保护
        assert row3.text == "锁定仍保护"
        assert row3.locked is True
        assert row3.index_state == "stale"
        # 非 locked 编辑块按设计被上游覆盖
        assert row5.text == "Upstream five v2."
        assert row5.locked is False
        assert row5.index_state == "fresh"
        assert row5.revision == 3
        revisions = _revisions(db, key5)
        assert [r.revision for r in revisions] == [1, 2, 3]
        assert [r.action for r in revisions] == ["create", "edit", "rebuild"]
        assert revisions[2].before_json["text"] == "可被覆盖编辑"
        assert revisions[2].after_json["text"] == "Upstream five v2."

        # 覆盖后不再被视为用户编辑：preserve_edits=true 的未变重建不保护
        again = _rebuild_same_artifact(
            db,
            document_id,
            artifact_id,
            pages=_mutate_pages(
                texts={
                    "p0_b3": "Upstream three v2.",
                    "p0_b5": "Upstream five v2.",
                }
            ),
            options=IndexOptions(preserve_edits=True),
        )
        assert again.skipped_unchanged >= 1
        assert f"locked_conflict:{key5}" not in again.errors
        row5_again = _chunk(db, key5, artifact_id=artifact_id)
        assert row5_again is not None
        assert row5_again.text == "Upstream five v2."
        assert row5_again.index_state == "fresh"


def test_cross_artifact_rebuild_preserves_locked_and_edited_revisions_unique() -> None:
    with SessionLocal() as db:
        document_id, artifact_id = _seed(db)
        p3 = _paragraph(db, 3)
        p5 = _paragraph(db, 5)
        assert p3 is not None and p5 is not None
        key3, key5 = p3.chunk_key, p5.chunk_key
        edit_chunk(db, user_id=USER_ID, chunk_key=key3, text="锁定跨版本文本")
        set_chunk_locked(db, user_id=USER_ID, chunk_key=key3, locked=True)
        edit_chunk(db, user_id=USER_ID, chunk_key=key5, text="编辑跨版本文本")
        db.commit()

        v2_id = _add_artifact_v2(
            db,
            document_id,
            pages=_mutate_pages(
                texts={
                    "p0_b3": "Upstream v2 three.",
                    "p0_b5": "Upstream v2 five.",
                }
            ),
        )
        service = ChunksRetrievalService()
        report = service.rebuild_index(
            user_id=USER_ID,
            document_id=document_id,
            parse_artifact_id=v2_id,
            preserve_edits=True,
        )
        assert report.created > 0
        assert f"locked_conflict:{key3}" in report.errors
        assert f"locked_conflict:{key5}" in report.errors

        row3 = _chunk(db, key3, artifact_id=v2_id)
        row5 = _chunk(db, key5, artifact_id=v2_id)
        assert row3 is not None and row5 is not None
        assert row3.text == "锁定跨版本文本"
        assert row3.locked is True
        assert row3.index_state == "stale"
        assert row5.text == "编辑跨版本文本"
        assert row5.locked is False
        assert row5.index_state == "stale"

        # 跨 ParseArtifact 同 chunk_key 全局 revision 递增、不撞唯一键
        rev3 = _revisions(db, key3)
        rev5 = _revisions(db, key5)
        assert [r.revision for r in rev3] == [1, 2, 3]
        assert [r.action for r in rev3] == ["create", "edit", "rebuild"]
        assert [r.revision for r in rev5] == [1, 2, 3]
        assert [r.action for r in rev5] == ["create", "edit", "rebuild"]
        assert rev3[2].before_json["text"] == "锁定跨版本文本"
        assert rev3[2].after_json["text"] == "锁定跨版本文本"

        # 未编辑的普通块也跨版本递增到 2，且内容为上游新文本 fresh
        heading = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.parse_artifact_id == v2_id,
                models.RetrievalChunk.chunk_type == "section",
                models.RetrievalChunk.ordinal == 2,
            )
        )
        assert heading is not None
        assert heading.revision == 2
        assert heading.index_state == "fresh"
        assert [r.revision for r in _revisions(db, heading.chunk_key)] == [1, 2]

        # 旧 artifact 行保留不删
        old3 = _chunk(db, key3, artifact_id=artifact_id)
        assert old3 is not None
        assert old3.text == "锁定跨版本文本"

        result = service.retrieve(
            RetrievalQuery(user_id=USER_ID, query="锁定跨版本文本")
        )
        assert any("锁定跨版本文本" in item.text for item in result.items)


def test_cross_artifact_preserve_edits_false_locked_only() -> None:
    with SessionLocal() as db:
        document_id, artifact_id = _seed(db)
        p3 = _paragraph(db, 3)
        p5 = _paragraph(db, 5)
        assert p3 is not None and p5 is not None
        key3, key5 = p3.chunk_key, p5.chunk_key
        edit_chunk(db, user_id=USER_ID, chunk_key=key3, text="锁定跨版本仍保护")
        set_chunk_locked(db, user_id=USER_ID, chunk_key=key3, locked=True)
        edit_chunk(db, user_id=USER_ID, chunk_key=key5, text="跨版本编辑可覆盖")
        db.commit()

        v2_id = _add_artifact_v2(
            db,
            document_id,
            pages=_mutate_pages(
                texts={
                    "p0_b3": "Upstream v2 three.",
                    "p0_b5": "Upstream v2 five.",
                }
            ),
        )
        report = ChunksRetrievalService().rebuild_index(
            user_id=USER_ID,
            document_id=document_id,
            parse_artifact_id=v2_id,
            preserve_edits=False,
        )
        assert f"locked_conflict:{key3}" in report.errors
        assert f"locked_conflict:{key5}" not in report.errors

        row3 = _chunk(db, key3, artifact_id=v2_id)
        row5 = _chunk(db, key5, artifact_id=v2_id)
        assert row3 is not None and row5 is not None
        assert row3.text == "锁定跨版本仍保护"
        assert row3.locked is True
        assert row3.index_state == "stale"
        assert row5.text == "Upstream v2 five."
        assert row5.locked is False
        assert row5.index_state == "fresh"
        assert row5.revision == 3
        assert [r.revision for r in _revisions(db, key5)] == [1, 2, 3]
        assert [r.action for r in _revisions(db, key5)] == [
            "create",
            "edit",
            "rebuild",
        ]


def test_cross_artifact_archives_removed_blocks_but_keeps_locked_and_edited() -> None:
    with SessionLocal() as db:
        document_id, artifact_id = _seed(db)
        p3 = _paragraph(db, 3)
        p5 = _paragraph(db, 5)
        assert p3 is not None and p5 is not None
        key3, key5 = p3.chunk_key, p5.chunk_key
        edit_chunk(db, user_id=USER_ID, chunk_key=key3, text="锁定旧块")
        set_chunk_locked(db, user_id=USER_ID, chunk_key=key3, locked=True)
        edit_chunk(db, user_id=USER_ID, chunk_key=key5, text="编辑旧块")
        db.commit()

        old_caption = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.parse_artifact_id == artifact_id,
                models.RetrievalChunk.chunk_type == "caption",
            )
        )
        assert old_caption is not None
        caption_key = old_caption.chunk_key

        v2_id = _add_artifact_v2(
            db,
            document_id,
            pages=_mutate_pages(remove={"p0_b3", "p0_b5"}),
        )
        ChunksRetrievalService().rebuild_index(
            user_id=USER_ID,
            document_id=document_id,
            parse_artifact_id=v2_id,
            preserve_edits=True,
        )

        old3 = _chunk(db, key3, artifact_id=artifact_id)
        old5 = _chunk(db, key5, artifact_id=artifact_id)
        assert old3 is not None and old5 is not None
        # locked / 用户编辑旧块不被归档
        assert old3.status == "active"
        assert old5.status == "active"
        # 未锁定/未编辑且不在新构建中的旧块软归档（不硬删）
        old_caption_row = _chunk(db, caption_key, artifact_id=artifact_id)
        assert old_caption_row is not None
        assert old_caption_row.status == "archived"
        assert old_caption_row.index_state == "stale"


def test_same_artifact_rebuild_archives_removed_blocks() -> None:
    with SessionLocal() as db:
        document_id, artifact_id = _seed(db)
        p3 = _paragraph(db, 3)
        p5 = _paragraph(db, 5)
        assert p3 is not None and p5 is not None
        key3, key5 = p3.chunk_key, p5.chunk_key
        edit_chunk(db, user_id=USER_ID, chunk_key=key3, text="锁定保留")
        set_chunk_locked(db, user_id=USER_ID, chunk_key=key3, locked=True)
        db.commit()

        _rebuild_same_artifact(
            db,
            document_id,
            artifact_id,
            pages=_mutate_pages(remove={"p0_b3", "p0_b5"}),
            options=IndexOptions(preserve_edits=True),
        )
        old3 = _chunk(db, key3, artifact_id=artifact_id)
        old5 = _chunk(db, key5, artifact_id=artifact_id)
        assert old3 is not None and old5 is not None
        assert old3.status == "active"
        assert old5.status == "archived"
        assert old5.index_state == "stale"


def test_index_state_transitions_and_fts_sync_on_rebuild_and_delete() -> None:
    with SessionLocal() as db:
        document_id, artifact_id = _seed(db)
        p3 = _paragraph(db, 3)
        assert p3 is not None
        key = p3.chunk_key
        assert p3.index_state == "fresh"

        # 触发器存在
        names = {
            row[0]
            for row in db.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger'"
                )
            ).fetchall()
        }
        assert set(chunk_store.FTS_TRIGGERS).issubset(names)

        # 编辑 → stale，FTS 新文本命中
        edit_chunk(db, user_id=USER_ID, chunk_key=key, text="Edited alpha content.")
        db.commit()
        row = _chunk(db, key, artifact_id=artifact_id)
        assert row is not None and row.index_state == "stale"
        assert key in _fts_keys(db, "alpha")
        assert key not in _fts_keys(db, "Chiral")

        # 重建（上游变化，preserve_edits=false 覆盖非锁定编辑块）→ fresh，FTS 同步
        report = _rebuild_same_artifact(
            db,
            document_id,
            artifact_id,
            pages=_mutate_pages(texts={"p0_b3": "Upstream beta content."}),
            options=IndexOptions(preserve_edits=False),
        )
        assert report.updated >= 1
        row = _chunk(db, key, artifact_id=artifact_id)
        assert row is not None
        assert row.text == "Upstream beta content."
        assert row.index_state == "fresh"
        assert row.revision == 3
        assert key in _fts_keys(db, "beta")
        assert key not in _fts_keys(db, "alpha")

        # 手动标 stale 后未变重建 → fresh
        heading = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.parse_artifact_id == artifact_id,
                models.RetrievalChunk.chunk_type == "section",
                models.RetrievalChunk.ordinal == 2,
            )
        )
        assert heading is not None
        heading.index_state = "stale"
        db.commit()
        unchanged = _rebuild_same_artifact(
            db,
            document_id,
            artifact_id,
            pages=_mutate_pages(texts={"p0_b3": "Upstream beta content."}),
            options=IndexOptions(preserve_edits=False),
        )
        assert unchanged.skipped_unchanged >= 1
        heading_row = _chunk(db, heading.chunk_key, artifact_id=artifact_id)
        assert heading_row is not None
        assert heading_row.index_state == "fresh"

        # 回滚到编辑快照 r2 → stale，FTS 恢复 alpha
        restored = rollback_chunk(
            db, user_id=USER_ID, chunk_key=key, revision=2
        )
        db.commit()
        assert restored.text == "Edited alpha content."
        assert restored.index_state == "stale"
        assert restored.revision == 4
        assert key in _fts_keys(db, "alpha")
        assert key not in _fts_keys(db, "beta")

        # rebuild_fts 与触发器一致
        chunk_store.rebuild_fts(db)
        db.commit()
        assert key in _fts_keys(db, "alpha")
        assert key not in _fts_keys(db, "beta")

        # DELETE 触发器同步：删除后 FTS 不再命中
        chunk_id = restored.chunk_id
        db.execute(
            text("DELETE FROM retrieval_chunks WHERE chunk_id = :cid"),
            {"cid": chunk_id},
        )
        db.commit()
        assert key not in _fts_keys(db, "alpha")
