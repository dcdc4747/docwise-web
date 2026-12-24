"""W3-D1：剩余 5 个 packs（cite/figures/materials/outline/translate）经适配器测试。"""

from __future__ import annotations

from helpers import TEST_ADMIN_ID, TEST_USER_ID

from app.agent.contracts import ToolContext
from app.agent.packs import (
    cite as cite_pack,
)
from app.agent.packs import (
    figures as figures_pack,
)
from app.agent.packs import (
    library as library_pack,
)
from app.agent.packs import (
    materials as materials_pack,
)
from app.agent.packs import (
    outline as outline_pack,
)
from app.agent.packs import (
    translate as translate_pack,
)
from app.agent.packs._budget import reset_all
from app.config import settings
from app.db import SessionLocal, engine, ensure_fts
from app.decouple.adapters import agent_adapter
from app.decouple.translation import TranslationBoundary
from app.engine import BlockState
from app.models import (
    Document,
    EvidenceItem,
    ParseArtifact,
    RetrievalChunk,
    Task,
    TaskBlock,
)
from scripts import migrate_decouple_v1 as mig


def _ctx(user_id: int = TEST_USER_ID, scope: dict | None = None) -> ToolContext:
    return ToolContext(
        db=None, user_id=user_id, scene_id="read_ask", scope=scope or {}
    )


def _seed_legacy_task() -> int:
    ensure_fts()
    with SessionLocal() as session:
        task = Task(
            user_id=TEST_USER_ID,
            filename="legacy.pdf",
            status="completed",
            progress=1.0,
            tier="fast",
            source_lang="en",
            target_lang="zh",
        )
        session.add(task)
        session.flush()
        rows = [
            ("p0_b1", "1 Introduction", "1 引言"),
            (
                "p1_b1",
                "This paragraph discusses the measured values 1.771 and 0.374.",
                "这段讨论实测值 1.771 与 0.374。",
            ),
            (
                "p1_b2",
                "FIG. 1. Chiral measures of the rotational wavepacket.",
                "图 1. 旋转波包的手性测度。",
            ),
        ]
        for block_id, text, translated in rows:
            session.add(
                TaskBlock(
                    task_id=task.id,
                    block_id=block_id,
                    text=text,
                    translated=translated,
                    status=BlockState.SUCCESS,
                )
            )
        session.commit()
        return task.id


def test_packs_default_legacy_output_equivalent() -> None:
    reset_all()
    task_id = _seed_legacy_task()
    ctx = _ctx()

    sections = outline_pack.list_sections(ctx, {"task_id": task_id})
    assert [row["block_id"] for row in sections.data] == ["p0_b1"]
    assert sections.data[0]["text"] == "1 引言"

    section = outline_pack.read_section(ctx, {"task_id": task_id, "index": 0})
    assert [row["block_id"] for row in section.data["blocks"]] == [
        "p0_b1",
        "p1_b1",
        "p1_b2",
    ]
    assert section.data["blocks"][1]["text"].startswith("这段讨论实测值")

    figures = figures_pack.list_figures(ctx, {"task_id": task_id})
    assert [row["block_id"] for row in figures.data] == ["p1_b2"]
    assert figures.data[0]["page_hint"] == 2

    figure = figures_pack.read_figure(
        ctx, {"task_id": task_id, "block_id": "p1_b2"}
    )
    assert figure.data["caption"]["text"].startswith("图 1.")
    assert figure.data["before"]["block_id"] == "p1_b1"

    created = materials_pack.create_material(
        ctx,
        {"task_id": task_id, "block_id": "p1_b1", "confirm": True},
    )
    assert created.data["text_quote"].startswith("This paragraph")
    assert created.data["translated_quote"].startswith("这段讨论实测值")
    assert created.data["page"] == 2
    assert created.data["source_name"] == "legacy.pdf"

    progress = translate_pack.get_progress(ctx, {"task_id": task_id})
    assert progress.data["blocks"] == 3
    assert progress.data["translated_blocks"] == 3

    suggestions = cite_pack.suggest_citation(
        ctx, {"query": "measured values 1.771", "limit": 3}
    )
    assert suggestions.data
    assert suggestions.data[0]["task_id"] == task_id
    assert suggestions.data[0]["block_id"] == "p1_b1"

    # 非本人仍当作找不到
    other = _ctx(user_id=TEST_ADMIN_ID)
    assert outline_pack.list_sections(other, {"task_id": task_id}).data == []
    assert figures_pack.list_figures(other, {"task_id": task_id}).data == []
    assert translate_pack.get_progress(other, {"task_id": task_id}).data == (
        "找不到这篇文献"
    )


def _seed_chunks_document() -> dict:
    with SessionLocal() as session:
        task = Task(
            user_id=TEST_USER_ID,
            filename="chunks.pdf",
            status="completed",
            progress=0.5,
            tier="fast",
            source_lang="en",
            target_lang="zh",
        )
        session.add(task)
        session.flush()
        doc = Document(
            user_id=TEST_USER_ID,
            legacy_task_id=task.id,
            filename="chunks.pdf",
            status="active",
        )
        session.add(doc)
        session.flush()
        artifact = ParseArtifact(
            document_id=doc.document_id,
            version=1,
            is_current=True,
            parser="pymupdf",
            parser_version="pymupdf-parser-1.0.0",
            mode="structured",
            status="ok",
            page_count=2,
            pages=[],
            structure=None,
            warnings=[],
        )
        session.add(artifact)
        session.flush()
        rows = [
            ("p0_b1", "1 Introduction", "heading"),
            (
                "p1_b1",
                "This paragraph discusses the measured values 1.771 and 0.374.",
                "paragraph",
            ),
            (
                "p1_b2",
                "FIG. 1. Chiral measures of the rotational wavepacket.",
                "caption",
            ),
        ]
        for ordinal, (block_id, text, chunk_type) in enumerate(rows, start=1):
            chunk_key = (
                f"chk:{doc.document_id}:{chunk_type}:1:{ordinal}:abcd000{ordinal}"
            )
            session.add(
                RetrievalChunk(
                    document_id=doc.document_id,
                    parse_artifact_id=artifact.parse_artifact_id,
                    chunk_key=chunk_key,
                    chunk_type=chunk_type,
                    chunk_level="table" if chunk_type == "table" else "paragraph",
                    evidence_key=f"ev:{doc.document_id}:{block_id}",
                    evidence_keys=[f"ev:{doc.document_id}:{block_id}"],
                    ordinal=ordinal,
                    page=1,
                    text=text,
                    heading_path=["1 Introduction"] if ordinal > 1 else [],
                    table_protected=False,
                    source_locator={
                        "document_id": doc.document_id,
                        "block_id": block_id,
                        "page": 1,
                    },
                    source_channel="text-layer",
                    evidence_status="unverified",
                    revision=1,
                    content_hash="x",
                    status="active",
                )
            )
            session.add(
                EvidenceItem(
                    document_id=doc.document_id,
                    parse_artifact_id=artifact.parse_artifact_id,
                    evidence_key=f"ev:{doc.document_id}:{block_id}",
                    legacy_block_id=block_id,
                    page=1,
                    block_id=block_id,
                    source_channel="text-layer",
                    evidence_status="unverified",
                    text=text,
                    heading_path=[],
                    source_locator={
                        "document_id": doc.document_id,
                        "block_id": block_id,
                    },
                    ordinal=ordinal,
                    status="active",
                )
            )
        session.commit()
        return {
            "task_id": task.id,
            "document_id": doc.document_id,
            "artifact_id": artifact.parse_artifact_id,
        }


def test_packs_use_chunks_backend_and_translation_view(monkeypatch) -> None:
    reset_all()
    seeded = _seed_chunks_document()
    # 通过 TranslationBoundary 写入只读译文视图（不写证据表）
    boundary = TranslationBoundary()
    job = boundary.create_job(
        document_id=seeded["document_id"], tier="fast", engine="open-source"
    )
    boundary.complete_job(
        job.translation_job_id,
        translated_markdown=None,
        bindings=[
            {
                "evidence_key": f"ev:{seeded['document_id']}:p1_b1",
                "translated_text": "这段讨论实测值 1.771 与 0.374。",
                "status": "ok",
            }
        ],
    )
    with engine.begin() as conn:
        mig.ensure_decouple_fts(conn)
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "chunks")
    ctx = _ctx()

    sections = outline_pack.list_sections(ctx, {"task_id": seeded["task_id"]})
    assert [row["block_id"] for row in sections.data] == ["p0_b1"]

    section = outline_pack.read_section(
        ctx, {"task_id": seeded["task_id"], "index": 0}
    )
    blocks = section.data["blocks"]
    assert [row["block_id"] for row in blocks] == ["p0_b1", "p1_b1", "p1_b2"]
    assert blocks[1]["text"] == "这段讨论实测值 1.771 与 0.374。"

    figures = figures_pack.list_figures(ctx, {"task_id": seeded["task_id"]})
    assert [row["block_id"] for row in figures.data] == ["p1_b2"]

    created = materials_pack.create_material(
        ctx,
        {"task_id": seeded["task_id"], "block_id": "p1_b1", "confirm": True},
    )
    assert created.data["text_quote"].startswith("This paragraph")
    assert created.data["translated_quote"].startswith("这段讨论实测值")
    assert created.data["source_name"] == "chunks.pdf"

    progress = translate_pack.get_progress(ctx, {"task_id": seeded["task_id"]})
    assert progress.data["blocks"] == 3
    assert progress.data["translated_blocks"] == 1

    suggestions = cite_pack.suggest_citation(
        ctx, {"query": "1.771", "limit": 3}
    )
    assert suggestions.data
    assert suggestions.data[0]["task_id"] == seeded["task_id"]
    assert suggestions.data[0]["file"] == "chunks.pdf"
    assert suggestions.data[0]["block_id"] == "p1_b1"

    # library pack：篇内（旧 task_id→document_id 映射）与跨库两种 scope 都能命中
    specs = {spec.name: spec for spec in library_pack.PACK.tools}
    scoped = specs["search_library"].handler(
        ctx, {"query": "1.771", "task_id": seeded["task_id"], "limit": 3}
    )
    assert scoped.data and scoped.data[0]["block_id"] == "p1_b1"
    cross = specs["search_library"].handler(ctx, {"query": "1.771", "limit": 3})
    assert cross.data and cross.data[0]["block_id"] == "p1_b1"

    read = specs["read_blocks"].handler(
        ctx, {"task_id": seeded["task_id"], "block_ids": ["p1_b1"]}
    )
    assert read.data and read.data[0]["block_id"] == "p1_b1"
    assert read.data[0]["text"].startswith("This paragraph")

    # 非本人仍不可读
    other = _ctx(user_id=TEST_ADMIN_ID)
    assert outline_pack.list_sections(other, {"task_id": seeded["task_id"]}).data == []
    assert figures_pack.list_figures(other, {"task_id": seeded["task_id"]}).data == []


def test_agent_adapter_document_blocks_without_task_row(monkeypatch) -> None:
    """chunks 文档没有旧 task 行时也能按 Document.legacy_task_id 读取（归属仍校验）。"""
    with SessionLocal() as session:
        doc = Document(
            user_id=TEST_USER_ID,
            legacy_task_id=900,
            filename="doc-only.pdf",
            status="active",
        )
        session.add(doc)
        session.flush()
        artifact = ParseArtifact(
            document_id=doc.document_id,
            version=1,
            is_current=True,
            parser="pymupdf",
            parser_version="pymupdf-parser-1.0.0",
            mode="structured",
            status="ok",
            page_count=1,
            pages=[],
            structure=None,
            warnings=[],
        )
        session.add(artifact)
        session.flush()
        session.add(
            RetrievalChunk(
                document_id=doc.document_id,
                parse_artifact_id=artifact.parse_artifact_id,
                chunk_key=f"chk:{doc.document_id}:paragraph:1:1:abcd1234",
                chunk_type="paragraph",
                chunk_level="paragraph",
                evidence_key=f"ev:{doc.document_id}:p0_b1",
                evidence_keys=[f"ev:{doc.document_id}:p0_b1"],
                ordinal=1,
                page=1,
                text="only chunk",
                heading_path=[],
                table_protected=False,
                source_locator={"document_id": doc.document_id, "block_id": "p0_b1"},
                source_channel="text-layer",
                evidence_status="unverified",
                revision=1,
                content_hash="x",
                status="active",
            )
        )
        session.commit()
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "chunks")
    blocks = agent_adapter.document_blocks(user_id=TEST_USER_ID, task_id=900)
    assert blocks is not None
    assert [block.block_id for block in blocks] == ["p0_b1"]
    assert agent_adapter.document_blocks(user_id=TEST_ADMIN_ID, task_id=900) is None
    assert agent_adapter.task_meta(user_id=TEST_USER_ID, task_id=900) is None
