"""W1-D1：Translation 边界测试（只写 translation 表与产物文件；不级联证据）。"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import models
from app.db import SessionLocal
from app.decouple import contracts
from app.decouple.translation import TranslationBoundary, TranslationBoundaryError
from app.engine import BlockState, TaskState, TranslationResult
from app.engine.base import BlockStatus

PROTECTED_TABLES = (
    "documents",
    "parse_artifacts",
    "tables",
    "evidence_items",
    "retrieval_chunks",
    "retrieval_chunk_revisions",
    "tasks",
    "task_blocks",
)


def _counts() -> dict[str, int]:
    with SessionLocal() as session:
        return {
            name: int(
                session.scalar(
                    select(func.count()).select_from(
                        getattr(models, _MODEL_BY_TABLE[name])
                    )
                )
            )
            for name in PROTECTED_TABLES
        }


_MODEL_BY_TABLE = {
    "documents": "Document",
    "parse_artifacts": "ParseArtifact",
    "tables": "ParsedTable",
    "evidence_items": "EvidenceItem",
    "retrieval_chunks": "RetrievalChunk",
    "retrieval_chunk_revisions": "RetrievalChunkRevision",
    "tasks": "Task",
    "task_blocks": "TaskBlock",
}


def _seed_document_and_evidence() -> dict[str, int]:
    """造一条带解析产物/表/证据/检索块的文档，作为"不得被翻译触碰"的资产。"""
    with SessionLocal() as session:
        doc = models.Document(
            user_id=1,
            filename="paper.pdf",
            source_path="D:/fake/paper.pdf",
            source_lang="en",
            target_lang="zh",
            status="active",
        )
        session.add(doc)
        session.flush()
        artifact = models.ParseArtifact(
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
        table = models.ParsedTable(
            document_id=doc.document_id,
            parse_artifact_id=artifact.parse_artifact_id,
            table_key=f"tbl:{doc.document_id}:E.5",
            table_number="E.5",
            table_label="Table E.5",
            caption="Table E.5: flux ratios",
            page=1,
            header_rows=[["a", "b"]],
            rows=[],
            raw_text="1.771 0.374",
            source_channel="text-layer",
            evidence_status="unverified",
            quality={"trust": "legacy_unstructured", "issues": []},
        )
        session.add(table)
        session.flush()
        evidence = models.EvidenceItem(
            document_id=doc.document_id,
            parse_artifact_id=artifact.parse_artifact_id,
            evidence_key=f"ev:{doc.document_id}:p0_b1",
            legacy_block_id="p0_b1",
            page=1,
            block_id="p0_b1",
            source_channel="text-layer",
            evidence_status="unverified",
            text="正文原文",
            table_key=f"tbl:{doc.document_id}:E.5",
            table_number="E.5",
            heading_path=[],
            source_locator={"document_id": doc.document_id, "block_id": "p0_b1"},
            ordinal=1,
            status="active",
        )
        session.add(evidence)
        session.flush()
        chunk = models.RetrievalChunk(
            document_id=doc.document_id,
            parse_artifact_id=artifact.parse_artifact_id,
            chunk_key=f"chk:{doc.document_id}:paragraph:1:1:abcd1234",
            chunk_type="paragraph",
            chunk_level="paragraph",
            evidence_key=evidence.evidence_key,
            evidence_keys=[evidence.evidence_key],
            ordinal=1,
            page=1,
            text="正文原文",
            heading_path=[],
            table_protected=False,
            source_locator={"document_id": doc.document_id, "block_id": "p0_b1"},
            source_channel="text-layer",
            evidence_status="unverified",
            revision=1,
            content_hash="x",
            status="active",
        )
        session.add(chunk)
        session.commit()
        return {
            "document_id": doc.document_id,
            "parse_artifact_id": artifact.parse_artifact_id,
            "table_uid": table.table_uid,
            "evidence_id": evidence.evidence_id,
            "chunk_id": chunk.chunk_id,
        }


def test_translation_boundary_writes_only_translation_tables_and_files(
    tmp_path: Path,
) -> None:
    seeded = _seed_document_and_evidence()
    before = _counts()
    boundary = TranslationBoundary(artifact_root=tmp_path / "translations")

    job = boundary.create_job(
        document_id=seeded["document_id"],
        tier="fast",
        source_lang="en",
        target_lang="zh",
        engine="open-source",
    )
    assert job.translation_job_id is not None
    assert job.status == "pending"
    assert job.schema_version == "translation.v1"
    job_id = job.translation_job_id

    running = boundary.mark_running(job_id)
    assert running.status == "in_progress" and running.started_at

    mono = boundary.write_artifact_file(job_id, "mono.pdf", b"%PDF-mono")
    dual = boundary.write_artifact_file(job_id, "dual.pdf", b"%PDF-dual")
    assert Path(mono).is_file() and Path(dual).is_file()
    assert Path(mono).is_relative_to(tmp_path / "translations")

    artifact = boundary.complete_job(
        job_id,
        translated_path=mono,
        dual_path=dual,
        translated_markdown="# 译文",
        source_sha256="a" * 64,
        parse_artifact_id=seeded["parse_artifact_id"],
        bindings=[
            {
                "evidence_key": f"ev:{seeded['document_id']}:p0_b1",
                "translated_text": "正文译文",
                "status": "ok",
            }
        ],
    )
    assert artifact.translation_artifact_id is not None
    assert artifact.translated_path == mono
    assert artifact.dual_path == dual
    assert artifact.translated_markdown == "# 译文"

    done = boundary.get_job(job_id)
    assert done is not None and done.status == "completed" and done.progress == 100.0
    assert done.finished_at

    bindings = boundary.list_bindings(artifact.translation_artifact_id)
    assert len(bindings) == 1
    assert bindings[0].translated_text == "正文译文"
    assert (
        boundary.translated_text_for(
            f"ev:{seeded['document_id']}:p0_b1",
            document_id=seeded["document_id"],
        )
        == "正文译文"
    )

    # upsert 同一 evidence_key 不新增行
    updated = boundary.bind_translation(
        translation_artifact_id=artifact.translation_artifact_id,
        evidence_key=f"ev:{seeded['document_id']}:p0_b1",
        translated_text="正文译文（修订）",
        status="ok",
    )
    assert updated.translated_text == "正文译文（修订）"
    assert len(boundary.list_bindings(artifact.translation_artifact_id)) == 1

    # 证据/文档/解析产物/表/检索块一张都没动
    assert _counts() == before
    with SessionLocal() as session:
        assert session.get(models.Document, seeded["document_id"]) is not None
        assert (
            session.get(models.ParseArtifact, seeded["parse_artifact_id"])
            is not None
        )
        assert session.get(models.ParsedTable, seeded["table_uid"]) is not None
        assert session.get(models.EvidenceItem, seeded["evidence_id"]) is not None
        assert session.get(models.RetrievalChunk, seeded["chunk_id"]) is not None
        assert session.get(models.TranslationJob, job_id).status == "completed"
        assert len(session.scalars(select(models.TranslationArtifact)).all()) == 1
        assert len(session.scalars(select(models.TranslationBinding)).all()) == 1


def test_failed_translation_does_not_cascade_evidence() -> None:
    seeded = _seed_document_and_evidence()
    before = _counts()
    boundary = TranslationBoundary(artifact_root="ignored-for-fail-test")

    job = boundary.create_job(document_id=seeded["document_id"])
    boundary.mark_running(job.translation_job_id)
    failed = boundary.fail_job(job.translation_job_id, "engine_boom")
    assert failed.status == "failed"
    assert failed.error == "engine_boom"
    assert failed.finished_at

    assert boundary.list_artifacts(job.translation_job_id) == []
    assert _counts() == before
    with SessionLocal() as session:
        evidence = session.get(models.EvidenceItem, seeded["evidence_id"])
        assert evidence is not None and evidence.status == "active"
        assert evidence.text == "正文原文"
        chunk = session.get(models.RetrievalChunk, seeded["chunk_id"])
        assert chunk is not None and chunk.status == "active"


def test_delete_job_only_removes_translation_rows_and_owned_files(
    tmp_path: Path,
) -> None:
    seeded = _seed_document_and_evidence()
    before = _counts()
    boundary = TranslationBoundary(artifact_root=tmp_path / "translations")

    job = boundary.create_job(document_id=seeded["document_id"])
    job_id = job.translation_job_id
    assert job_id is not None
    mono = boundary.write_artifact_file(job_id, "mono.pdf", b"%PDF-mono")
    artifact = boundary.complete_job(
        job_id,
        translated_path=mono,
        bindings=[
            {
                "evidence_key": f"ev:{seeded['document_id']}:p0_b1",
                "translated_text": "译文",
            }
        ],
    )
    assert artifact.translation_artifact_id is not None
    assert Path(mono).is_file()

    # 目录外的文件即使被记录为产物路径，也不得删除
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"keep-me")
    outside_job = boundary.create_job(document_id=seeded["document_id"])
    boundary.complete_job(
        outside_job.translation_job_id, translated_path=str(outside)
    )

    result = boundary.delete_job(job_id, delete_files=True)
    assert result["jobs_deleted"] == 1
    assert result["artifacts_deleted"] == 1
    assert result["bindings_deleted"] == 1
    assert result["files_deleted"] == 1
    assert not Path(mono).exists()
    assert not (tmp_path / "translations" / f"job_{job_id}").exists()

    outside_result = boundary.delete_job(
        outside_job.translation_job_id, delete_files=True
    )
    assert outside_result["files_deleted"] == 0
    assert outside.exists()  # 越界文件拒绝删除

    # 证据/文档/解析产物/表/检索块仍零改动
    assert _counts() == before
    with SessionLocal() as session:
        assert session.get(models.Document, seeded["document_id"]) is not None
        assert session.get(models.EvidenceItem, seeded["evidence_id"]) is not None
        assert session.get(models.RetrievalChunk, seeded["chunk_id"]) is not None
        assert session.get(models.ParsedTable, seeded["table_uid"]) is not None
        assert (
            session.get(models.ParseArtifact, seeded["parse_artifact_id"])
            is not None
        )
        assert session.scalars(select(models.TranslationJob)).all() == []
        assert session.scalars(select(models.TranslationArtifact)).all() == []
        assert session.scalars(select(models.TranslationBinding)).all() == []


def test_delete_artifact_keeps_job_and_evidence(tmp_path: Path) -> None:
    seeded = _seed_document_and_evidence()
    before = _counts()
    boundary = TranslationBoundary(artifact_root=tmp_path / "translations")
    job = boundary.create_job(document_id=seeded["document_id"])
    assert job.translation_job_id is not None
    mono = boundary.write_artifact_file(job.translation_job_id, "mono.pdf", b"x")
    artifact = boundary.complete_job(
        job.translation_job_id,
        translated_path=mono,
        bindings=[
            {
                "evidence_key": f"ev:{seeded['document_id']}:p0_b1",
                "translated_text": "t",
            }
        ],
    )
    assert artifact.translation_artifact_id is not None

    removed = boundary.delete_artifact(artifact.translation_artifact_id)
    assert removed == {
        "artifacts_deleted": 1,
        "bindings_deleted": 1,
        "files_deleted": 1,
    }
    assert not Path(mono).exists()
    assert boundary.get_job(job.translation_job_id) is not None
    assert _counts() == before


def test_record_engine_result_maps_statuses_without_touching_blocks(
    tmp_path: Path,
) -> None:
    seeded = _seed_document_and_evidence()
    before = _counts()
    boundary = TranslationBoundary(artifact_root=tmp_path / "translations")
    job = boundary.create_job(document_id=seeded["document_id"])
    assert job.translation_job_id is not None
    job_id = job.translation_job_id
    mono = tmp_path / "translations" / f"job_{job_id}" / "mono.pdf"
    dual = tmp_path / "translations" / f"job_{job_id}" / "dual.pdf"
    mono.parent.mkdir(parents=True, exist_ok=True)
    mono.write_bytes(b"mono")
    dual.write_bytes(b"dual")

    result = TranslationResult(
        task_id=str(job_id),
        translated_path=mono,
        dual_path=dual,
        blocks=[
            BlockStatus(
                block_id="p0_b1",
                text="原文",
                status=BlockState.SUCCESS,
                translated="译文",
            )
        ],
        status=TaskState.COMPLETED,
        progress=100.0,
        mode="text-layer",
    )
    artifact = boundary.record_engine_result(job_id, result)
    assert artifact is not None
    assert artifact.translated_path == str(mono)
    assert artifact.dual_path == str(dual)
    done = boundary.get_job(job_id)
    assert done is not None and done.status == "completed"
    # 引擎回报的 blocks 不落 task_blocks/evidence
    assert _counts() == before

    # 失败结果只改 job 状态
    job2 = boundary.create_job(document_id=seeded["document_id"])
    assert job2.translation_job_id is not None
    failed_result = TranslationResult(
        task_id=str(job2.translation_job_id),
        translated_path=None,
        status=TaskState.FAILED,
        error="engine_exit_1",
    )
    assert boundary.record_engine_result(job2.translation_job_id, failed_result) is None
    failed_job = boundary.get_job(job2.translation_job_id)
    assert failed_job is not None
    assert failed_job.status == "failed" and failed_job.error == "engine_exit_1"
    assert _counts() == before


def test_build_request_and_errors(tmp_path: Path) -> None:
    seeded = _seed_document_and_evidence()
    boundary = TranslationBoundary(artifact_root=tmp_path / "translations")
    request = boundary.build_request(
        seeded["document_id"], tier="medium", output_dir=tmp_path / "out"
    )
    assert request.source_path == Path("D:/fake/paper.pdf")
    assert request.source_lang == "en" and request.target_lang == "zh"
    assert request.tier.value == "medium"
    assert request.output_dir == tmp_path / "out"

    with pytest.raises(TranslationBoundaryError) as exc:
        boundary.build_request(999999)
    assert exc.value.code == "document_not_found"

    with pytest.raises(TranslationBoundaryError) as exc2:
        boundary.create_job(document_id=999999)
    assert exc2.value.code == "document_not_found"

    with SessionLocal() as session:
        session.add(
            models.Document(
                user_id=1,
                filename="no-source.pdf",
                source_path=None,
                status="active",
            )
        )
        session.commit()
        no_source_id = session.scalar(
            select(models.Document.document_id).where(
                models.Document.filename == "no-source.pdf"
            )
        )
    with pytest.raises(TranslationBoundaryError) as exc3:
        boundary.build_request(no_source_id)
    assert exc3.value.code == "source_missing"

    job = boundary.create_job(document_id=seeded["document_id"])
    assert job.translation_job_id is not None
    with pytest.raises(TranslationBoundaryError) as exc4:
        boundary.write_artifact_file(
            job.translation_job_id, "../evil.pdf", b"x"
        )
    assert exc4.value.code == "invalid_filename"
    with pytest.raises(TranslationBoundaryError) as exc5:
        boundary.fail_job(999999)
    assert exc5.value.code == "job_not_found"


def test_create_job_with_legacy_task_id_is_idempotent() -> None:
    with SessionLocal() as session:
        doc = models.Document(user_id=1, filename="p.pdf", status="active")
        task = models.Task(user_id=1, filename="p.pdf", status="completed")
        session.add_all([doc, task])
        session.flush()
        doc_id, task_id = doc.document_id, task.id
        session.commit()
    boundary = TranslationBoundary()
    first = boundary.create_job(document_id=doc_id, legacy_task_id=task_id)
    second = boundary.create_job(document_id=doc_id, legacy_task_id=task_id)
    assert first.translation_job_id == second.translation_job_id
    assert first.legacy_task_id == task_id
    assert isinstance(first, contracts.TranslationJob)


def test_completed_artifact_contract_fields() -> None:
    with SessionLocal() as session:
        doc = models.Document(user_id=1, filename="p.pdf", status="active")
        session.add(doc)
        session.flush()
        doc_id = doc.document_id
        session.commit()
    boundary = TranslationBoundary()
    job = boundary.create_job(document_id=doc_id)
    assert job.translation_job_id is not None
    artifact = boundary.complete_job(job.translation_job_id)
    assert isinstance(artifact, contracts.TranslationArtifact)
    assert artifact.translation_job_id == job.translation_job_id
    assert artifact.document_id == doc_id
    binding = boundary.bind_translation(
        translation_artifact_id=artifact.translation_artifact_id,
        evidence_key="ev:1:p0_b1",
        translated_text="t",
    )
    assert isinstance(binding, contracts.TranslationBinding)
    assert binding.status == "ok"
