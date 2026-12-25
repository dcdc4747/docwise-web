"""W2-B 测试辅助：构造 v2 ParseArtifact / 生成 / 建代（仅测试用）。"""

from __future__ import annotations

import copy

from sqlalchemy.orm import Session

from app import models
from app.decouple import chunk_store, generation
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.parsers import markdown_v2
from app.decouple.parsers.table_extractor import extract_tables
from app.decouple.parsers.table_v2 import upgrade_table_draft_to_v2

USER_ID = 1
OTHER_USER_ID = 2


def block(
    block_id: str,
    text: str,
    block_type: str = "body",
    *,
    level: int | None = None,
    table_key: str | None = None,
    bbox: list[float] | None = None,
) -> dict:
    data: dict = {
        "block_id": block_id,
        "text": text,
        "block_type": block_type,
        "source_channel": "text-layer",
        "table_key": table_key,
        "bbox": bbox,
        "heading_path": [],
    }
    if level is not None:
        data["level"] = level
    return data


def seed_document(db: Session, *, task_id: int = 50, user_id: int = USER_ID):
    task = models.Task(
        id=task_id, user_id=user_id, filename=f"paper_{task_id}.pdf",
        status="completed",
    )
    db.add(task)
    db.flush()
    doc = models.Document(
        legacy_task_id=task_id,
        user_id=user_id,
        filename=f"paper_{task_id}.pdf",
        status="active",
    )
    db.add(doc)
    db.flush()
    return doc


def seed_second_user(db: Session):
    from app.auth import hash_password
    from app.models import User

    user = db.query(User).filter(User.id == OTHER_USER_ID).first()
    if user is None:
        user = User(
            id=OTHER_USER_ID,
            username="other",
            display_name="other",
            password_hash=hash_password("x"),
            role="user",
        )
        db.add(user)
        db.flush()
    return user


def v2_table_draft(
    doc_id: int,
    *,
    suffix: str = "1",
    page: int = 1,
    table_number: str | None = "1",
    header_rows=None,
    rows=None,
    caption: str | None = "Table 1 demo",
    spans=None,
    parent_table_key: str | None = None,
) -> dict:
    draft = {
        "table_key": f"tbl:{doc_id}:{suffix}",
        "page": page,
        "table_number": table_number,
        "header_rows": (
            header_rows if header_rows is not None else [["A", "B"]]
        ),
        "rows": rows if rows is not None else [["1", "2"], ["3", "4"]],
        "caption_text": caption,
        "parent_table_key": parent_table_key,
    }
    if spans:
        draft["cell_spans"] = spans
    upgrade_table_draft_to_v2(draft)
    return draft


def add_v2_artifact(
    db: Session,
    doc: models.Document,
    blocks: list[dict],
    *,
    tables: list[dict] | None = None,
    version: int = 1,
    is_current: bool = True,
    pages: list[dict] | None = None,
    persist_tables: list | None = None,
) -> models.ParseArtifact:
    pages_data = pages or [{"page": 1, "blocks": blocks}]
    row = models.ParseArtifact(
        document_id=doc.document_id,
        version=version,
        is_current=is_current,
        parser="pymupdf",
        parser_version="pymupdf-v2-test",
        mode="text-layer",
        status="ok",
        page_count=len(pages_data),
        pages=pages_data,
        structure={},
    )
    db.add(row)
    db.flush()
    art = chunk_store.artifact_to_contract(row)
    # 先脱离 row.structure 原字典再 attach：避免原地变更导致 SQLAlchemy 判为无变化不落库
    art.structure = copy.deepcopy(art.structure or {})
    markdown_v2.attach_markdown_v2(art)
    if tables:
        art.structure["tables"] = tables
    row.markdown_doc = copy.deepcopy(art.markdown_doc)
    row.structure = copy.deepcopy(art.structure)
    row.parser_supports = list(art.parser_supports)
    tables_contract = extract_tables(
        art, parse_artifact_id=row.parse_artifact_id, table_v2=True
    )
    build = EvidenceBuilder().build(art, tables_contract)
    chunk_store.persist_evidence(
        db,
        document_id=doc.document_id,
        parse_artifact_id=row.parse_artifact_id,
        result=build,
    )
    db.flush()
    return row


def standard_blocks(doc_id: int) -> tuple[list[dict], list[dict]]:
    blocks = [
        block("t1", "Paper Title", "title"),
        block("h1", "1 Introduction", "heading", level=1),
        block("b1", "Alpha paragraph one is here. " * 6, "body"),
        block("b2", "Beta paragraph two describes chiral time. " * 5, "body"),
        block("c1", "print('hi')\nx = 1", "code"),
        block(
            "tb1",
            "| Method | Value |\n| --- | --- |\n| alpha | beta |\n"
            "| gamma | delta |",
            "table",
            table_key=f"tbl:{doc_id}:1",
        ),
    ]
    tables = [
        v2_table_draft(
            doc_id,
            suffix="1",
            header_rows=[["Method", "Value"]],
            rows=[["alpha", "beta"], ["gamma", "delta"]],
        )
    ]
    return blocks, tables


def build_gen(db: Session, doc_id: int, *, user_id: int = USER_ID,
              parse_artifact_id: int | None = None):
    return generation.build_generation(
        db,
        user_id=user_id,
        document_id=doc_id,
        parse_artifact_id=parse_artifact_id,
    )
