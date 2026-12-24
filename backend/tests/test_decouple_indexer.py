"""W1-B1：Indexer 父子块 / 面包屑 / 表格保护 / 幂等 / locked 保留测试。"""

from __future__ import annotations

import hashlib

from sqlalchemy import select, text

from app import models
from app.db import SessionLocal
from app.decouple import chunk_store
from app.decouple.chunk_edit import edit_chunk, set_chunk_locked
from app.decouple.contracts import (
    IndexOptions,
    ParseArtifact,
    ParsePage,
    RetrievalQuery,
    Table,
)
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.indexer import Indexer, build_chunks
from app.decouple.retrieval_backend import ChunksRetrievalService

USER_ID = 1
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


def _artifact(document_id: int = 50, artifact_id: int = 501) -> ParseArtifact:
    return ParseArtifact(
        document_id=document_id,
        parse_artifact_id=artifact_id,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        status="ok",
        page_count=1,
        pages=[ParsePage(**page) for page in _pages()],
    )


def _table(document_id: int = 50, artifact_id: int = 501) -> Table:
    return Table(
        document_id=document_id,
        parse_artifact_id=artifact_id,
        table_key=f"tbl:{document_id}:E.5",
        page=1,
        table_number="E.5",
        table_label="Table E.5",
        caption="Table E.5: Neutral PAH flux ratios.",
        caption_block_id="p0_b6",
        header_rows=[list(row) for row in TABLE_HEADER],
        rows=[list(row) for row in TABLE_ROWS],
        raw_text="Size Ionization 3.3/6.2 small low 1.771 0.374",
        markdown=TABLE_MARKDOWN,
        n_rows=len(TABLE_ROWS),
        n_cols=3,
        source_channel="text-layer",
    )


def _seed(db) -> tuple[int, int]:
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
    db.commit()
    return doc.document_id, artifact.parse_artifact_id


def _index_case(db, *, options: IndexOptions | None = None):
    document_id, artifact_id = _seed(db)
    artifact = _artifact(document_id=document_id, artifact_id=artifact_id)
    table = _table(document_id=document_id, artifact_id=artifact_id)
    build = EvidenceBuilder().build(artifact, [table])
    chunk_store.persist_evidence(
        db,
        document_id=document_id,
        parse_artifact_id=artifact_id,
        result=build,
    )
    document = chunk_store.document_to_contract(
        db.scalar(
            select(models.Document).where(
                models.Document.document_id == document_id
            )
        )
    )
    report = Indexer(db=db).index(
        document, artifact, build.evidence, build.tables, options
    )
    db.commit()
    return document_id, artifact_id, report


def test_build_chunks_parent_child_breadcrumbs_and_table_protection() -> None:
    artifact = _artifact()
    table = _table()
    build = EvidenceBuilder().build(artifact, [table])
    options = IndexOptions()
    chunks, warnings = build_chunks(
        {"document_id": 50}, artifact, build.evidence, build.tables, options
    )
    assert warnings == []
    by_type: dict[str, list] = {}
    for chunk in chunks:
        by_type.setdefault(chunk.chunk_type, []).append(chunk)
    assert len(by_type["section"]) == 3
    assert len(by_type["paragraph"]) == 2
    assert len(by_type["caption"]) == 1
    assert len(by_type["table"]) == 1
    assert len(by_type["table_row"]) == 2

    title, intro, method = by_type["section"]
    assert title.chunk_level == "document"
    assert title.heading_path == []
    assert title.parent_chunk_key is None
    assert intro.chunk_level == "section"
    assert intro.heading_path == ["1 Introduction"]
    assert intro.parent_chunk_key == title.chunk_key
    assert method.heading_path == ["1 Introduction", "1.2 Method"]
    assert method.parent_chunk_key == intro.chunk_key

    body1, body2 = by_type["paragraph"]
    assert body1.parent_chunk_key == intro.chunk_key
    assert body1.heading_path == ["1 Introduction"]
    assert body2.parent_chunk_key == method.chunk_key
    assert body2.heading_path == ["1 Introduction", "1.2 Method"]
    assert body1.content_hash == hashlib.sha256(body1.text.encode()).hexdigest()
    assert body1.chunk_key.startswith("chk:50:paragraph:1:")
    assert body1.editable is True and body1.table_protected is False

    assert intro.chunk_key in title.child_chunk_keys
    assert body1.chunk_key in intro.child_chunk_keys
    assert method.chunk_key in intro.child_chunk_keys
    assert body2.chunk_key in method.child_chunk_keys

    caption = by_type["caption"][0]
    assert caption.table_key == "tbl:50:E.5"
    assert caption.table_number == "E.5"
    assert caption.chunk_level == "paragraph"

    table_chunk = by_type["table"][0]
    assert table_chunk.table_protected is True
    assert table_chunk.editable is False
    assert table_chunk.header_context == "Size | Ionization | 3.3/6.2"
    assert table_chunk.text.startswith(table_chunk.header_context)
    assert "1.771" in table_chunk.text
    assert table_chunk.table_key == "tbl:50:E.5"
    assert table_chunk.table_number == "E.5"
    assert table_chunk.markdown == TABLE_MARKDOWN
    assert table_chunk.evidence_key == "ev:50:p0_b7"
    assert table_chunk.evidence_keys == ["ev:50:p0_b7"]
    assert table_chunk.heading_path == ["1 Introduction", "1.2 Method"]
    assert table_chunk.parent_chunk_key == method.chunk_key
    assert table_chunk.chunk_key in method.child_chunk_keys
    assert table_chunk.content_hash == hashlib.sha256(
        table_chunk.text.encode()
    ).hexdigest()
    assert len(table_chunk.child_chunk_keys) == 2

    rows = by_type["table_row"]
    for index, row in enumerate(rows):
        assert row.parent_chunk_key == table_chunk.chunk_key
        assert row.chunk_key == table_chunk.child_chunk_keys[index]
        assert row.chunk_level == "row"
        assert row.header_context == "Size | Ionization | 3.3/6.2"
        assert row.text.startswith(row.header_context)
        assert row.editable is False
        assert row.table_protected is True
        assert row.table_key == "tbl:50:E.5"
    assert "small | low | 1.771" in rows[0].text
    assert "medium | high | 0.374" in rows[1].text

    # 关闭表格保护：不拆行、table_protected=false
    unprotected, _ = build_chunks(
        {"document_id": 50},
        artifact,
        build.evidence,
        build.tables,
        IndexOptions(table_protection=False),
    )
    assert not any(c.chunk_type == "table_row" for c in unprotected)
    table_unprotected = [c for c in unprotected if c.chunk_type == "table"][0]
    assert table_unprotected.table_protected is False


def test_index_persist_idempotent_and_fts_searchable() -> None:
    with SessionLocal() as db:
        document_id, artifact_id, report = _index_case(db)
        assert report.created == 9
        assert report.updated == 0
        assert report.skipped_unchanged == 0
        assert report.errors == []
        chunks = db.scalars(select(models.RetrievalChunk)).all()
        revisions = db.scalars(select(models.RetrievalChunkRevision)).all()
        assert len(chunks) == 9
        assert len(revisions) == 9
        assert all(rev.action == "create" and rev.revision == 1 for rev in revisions)

        hit = db.execute(
            text(
                "SELECT chunk_key FROM retrieval_chunks_fts "
                'WHERE retrieval_chunks_fts MATCH \'"1.771"\''
            )
        ).fetchall()
        assert hit

        # 二次索引：全部跳过、不产生重复块/修订
        artifact = _artifact(document_id=document_id, artifact_id=artifact_id)
        table = chunk_store.table_to_contract(
            db.scalar(
                select(models.ParsedTable).where(
                    models.ParsedTable.parse_artifact_id == artifact_id
                )
            )
        )
        build = EvidenceBuilder().build(artifact, [table])
        document = chunk_store.document_to_contract(
            db.scalar(
                select(models.Document).where(
                    models.Document.document_id == document_id
                )
            )
        )
        again = Indexer(db=db).index(
            document, artifact, build.evidence, build.tables, IndexOptions()
        )
        db.commit()
        assert again.created == 0
        assert again.skipped_unchanged == 9
        assert len(db.scalars(select(models.RetrievalChunk)).all()) == 9
        assert len(db.scalars(select(models.RetrievalChunkRevision)).all()) == 9


def test_rebuild_preserves_locked_and_edited_chunks() -> None:
    with SessionLocal() as db:
        document_id, artifact_id, report = _index_case(db)
        paragraph = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.chunk_type == "paragraph",
                models.RetrievalChunk.ordinal == 3,
            )
        )
        assert paragraph is not None
        original_text = paragraph.text
        paragraph_key = paragraph.chunk_key

        edited = edit_chunk(
            db,
            user_id=USER_ID,
            chunk_key=paragraph_key,
            text="用户改过的段落文本",
            note="manual fix",
        )
        db.commit()
        assert edited.revision == 2
        set_chunk_locked(
            db, user_id=USER_ID, chunk_key=paragraph_key, locked=True
        )
        db.commit()

        # 另一个块只编辑不锁定（preserve_edits 也保护）
        other = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.chunk_type == "paragraph",
                models.RetrievalChunk.ordinal != 3,
            )
        )
        assert other is not None
        other_key = other.chunk_key
        edit_chunk(
            db, user_id=USER_ID, chunk_key=other_key, text="用户改过的另一段"
        )
        db.commit()

        service = ChunksRetrievalService()
        rebuild_report = service.rebuild_index(
            user_id=USER_ID, document_id=document_id, preserve_edits=True
        )
        assert rebuild_report.skipped_locked == 2
        assert any(
            err == f"locked_conflict:{paragraph_key}"
            for err in rebuild_report.errors
        )

        with SessionLocal() as check:
            locked_row = check.scalar(
                select(models.RetrievalChunk).where(
                    models.RetrievalChunk.chunk_key == paragraph_key
                )
            )
            assert locked_row is not None
            assert locked_row.text == "用户改过的段落文本"
            assert locked_row.text != original_text
            assert locked_row.locked is True
            assert locked_row.revision == 2
            assert locked_row.index_state == "stale"
            other_row = check.scalar(
                select(models.RetrievalChunk).where(
                    models.RetrievalChunk.chunk_key == other_key
                )
            )
            assert other_row is not None
            assert other_row.text == "用户改过的另一段"
            assert other_row.revision == 2
            assert other_row.index_state == "stale"
            locked_revisions = check.scalars(
                select(models.RetrievalChunkRevision).where(
                    models.RetrievalChunkRevision.chunk_key == paragraph_key
                )
            ).all()
            assert [r.revision for r in locked_revisions] == [1, 2]


def test_rebuild_new_artifact_preserves_locked_text() -> None:
    with SessionLocal() as db:
        document_id, artifact_id, _ = _index_case(db)
        paragraph = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.chunk_type == "paragraph",
                models.RetrievalChunk.ordinal == 3,
            )
        )
        assert paragraph is not None
        key = paragraph.chunk_key
        edit_chunk(db, user_id=USER_ID, chunk_key=key, text="锁定文本")
        set_chunk_locked(db, user_id=USER_ID, chunk_key=key, locked=True)
        db.commit()

        old_artifact = db.scalar(
            select(models.ParseArtifact).where(
                models.ParseArtifact.parse_artifact_id == artifact_id
            )
        )
        old_artifact.is_current = False
        pages_v2 = _pages()
        for block in pages_v2[0]["blocks"]:
            if block["block_id"] == "p0_b3":
                block["text"] = "Upstream changed paragraph."
        artifact_v2 = models.ParseArtifact(
            document_id=document_id,
            version=2,
            is_current=True,
            parser="pymupdf",
            parser_version="pymupdf-parser-1.0.0",
            mode="text-layer",
            status="ok",
            page_count=1,
            pages=pages_v2,
        )
        db.add(artifact_v2)
        db.flush()
        db.add(
            models.ParsedTable(
                document_id=document_id,
                parse_artifact_id=artifact_v2.parse_artifact_id,
                table_key=f"tbl:{document_id}:E.5",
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

        service = ChunksRetrievalService()
        report = service.rebuild_index(
            user_id=USER_ID,
            document_id=document_id,
            parse_artifact_id=artifact_v2.parse_artifact_id,
            preserve_edits=True,
        )
        assert report.created > 0
        assert any(err == f"locked_conflict:{key}" for err in report.errors)

        with SessionLocal() as check:
            new_row = check.scalar(
                select(models.RetrievalChunk).where(
                    models.RetrievalChunk.parse_artifact_id
                    == artifact_v2.parse_artifact_id,
                    models.RetrievalChunk.chunk_key == key,
                )
            )
            assert new_row is not None
            assert new_row.text == "锁定文本"
            assert new_row.locked is True
            assert new_row.index_state == "stale"
            result = service.retrieve(
                RetrievalQuery(user_id=USER_ID, query="锁定文本")
            )
            assert any("锁定文本" in item.text for item in result.items)
