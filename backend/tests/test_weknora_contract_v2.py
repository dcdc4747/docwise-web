"""W1-A0：weknora-agent-v2 共享契约 / 模型 / 配置增量测试（只追加、旧默认不变）。"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.config import settings
from app.db import Base
from app.decouple import contracts


def _fresh_engine(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'v2.db').as_posix()}")
    Base.metadata.create_all(bind=engine)
    return engine


def test_contract_version_and_schema_versions_additive() -> None:
    assert contracts.CONTRACT_VERSION == "weknora-v2.0"
    assert contracts.WEKNORA_CONTRACT_VERSION == "weknora-v2.0"
    # v1 键与默认值保持不变
    v1 = contracts.SCHEMA_VERSIONS
    assert v1["parse_artifact"] == "parse_artifact.v1"
    assert v1["table"] == "table.v1"
    assert v1["retrieval_chunk"] == "retrieval_chunk.v1"
    assert v1["retrieval_result"] == "retrieval_result.v1"
    assert v1["evidence"] == "evidence.v1"
    assert v1["translation"] == "translation.v1"
    # v2 追加键
    assert v1["markdown_doc"] == "markdown.v2"
    assert v1["parse_artifact_v2"] == "parse_artifact.v2"
    assert v1["table_v2"] == "table.v2"
    assert v1["retrieval_chunk_v2"] == "retrieval_chunk.v2"
    assert v1["retrieval_result_v2"] == "retrieval_result.v2"
    assert v1["chunk_generation"] == "chunk_generation.v2"
    assert v1["embedding_cache"] == "embedding_cache.v2"
    assert v1["vision_ingest_job"] == "vision_ingest_job.v2"
    # 常量
    assert contracts.EMBEDDING_INPUT_VERSION == "embed-input-v2"
    assert contracts.CHUNKER_VERSION_V1 == "chunk-indexer-1.0.0"
    assert contracts.CHUNKER_VERSION_V2 == "weknora-chunker-2.0.0"
    assert contracts.DEFAULT_GENERATION_V1 == "g1"


def test_v2_enums_and_registries() -> None:
    assert "table" in contracts.PROTECTED_REGION_KINDS
    assert "formula" in contracts.PROTECTED_REGION_KINDS
    assert contracts.TABLE_RENDER_FORMATS == ("gfm", "html")
    assert "superseded" in contracts.CHUNK_GENERATION_STATUSES
    assert "partial" in contracts.VISION_JOB_STATUSES
    assert "budget_exceeded" in contracts.VISION_ERROR_CODES
    assert "worker_abandoned" in contracts.VISION_ERROR_CODES
    assert "carry" in contracts.CHUNK_REVISION_ACTIONS
    assert "reference" in contracts.STRUCTURE_NODE_TYPES


def test_v2_new_dataclasses_serialize() -> None:
    node = contracts.StructureNode(
        node_id="n:50:p1:1", node_type="heading", level=2,
        text="1 Introduction", markdown="## 1 Introduction",
        page=1, bbox=[1.0, 2.0, 3.0, 4.0], anchor="n:50:p1:1",
        heading_path=["1 Introduction"], char_start=10, char_end=20,
    )
    nd = node.to_dict()
    assert nd["node_type"] == "heading"
    assert nd["schema_version"] == "parse_artifact.v2"

    region = contracts.ProtectedRegion(
        kind="formula", region_id="pr:n:50:p1:1:0", node_id="n:50:p1:1",
        start=10, end=20, text="$$x$$", page=1,
    )
    md = contracts.MarkdownDoc(markdown="abc", node_count=1,
                               protected_regions=[region])
    mdd = md.to_dict()
    assert mdd["schema_version"] == "markdown.v2"
    assert mdd["protected_regions"][0]["kind"] == "formula"

    span = contracts.TableCellSpan(section="body", row=0, col=1,
                                   rowspan=2, colspan=1, text="x")
    assert span.to_dict()["rowspan"] == 2

    gen = contracts.ChunkGeneration(
        document_id=50, parse_artifact_id=501, generation="g2",
        chunker_version=contracts.CHUNKER_VERSION_V2,
    )
    gd = gen.to_dict()
    assert gd["status"] == "building"
    assert gd["schema_version"] == "chunk_generation.v2"

    job = contracts.VisionIngestJob(
        document_id=50, user_id=1,
        regions=[contracts.VisionRegion(page=2, bbox=[0, 0, 10, 10])],
    )
    jd = job.to_dict()
    assert jd["status"] == "queued"
    assert jd["model"] == "glm-4v-flash"
    assert jd["regions"][0]["page"] == 2
    assert jd["schema_version"] == "vision_ingest_job.v2"


def test_embedding_cache_key_helpers() -> None:
    mv = contracts.embedding_model_version("BAAI/bge-m3")
    assert mv == "BAAI/bge-m3@embed-input-v2"
    mv2 = contracts.embedding_model_version("BAAI/bge-m3", "embed-input-v3")
    sha = "a" * 64
    k1 = contracts.embedding_cache_key("BAAI/bge-m3", mv, sha)
    k2 = contracts.embedding_cache_key("BAAI/bge-m3", mv, sha)
    k3 = contracts.embedding_cache_key("BAAI/bge-m3", mv2, sha)
    assert k1 == k2 and len(k1) == 64
    assert k1 != k3


def test_existing_contract_objects_keep_v1_defaults_and_add_v2_fields() -> None:
    artifact = contracts.ParseArtifact(document_id=50, parser="pymupdf")
    ad = artifact.to_dict()
    assert ad["schema_version"] == "parse_artifact.v1"
    assert ad["markdown_doc"] is None
    assert ad["parser_supports"] == []

    table = contracts.Table(document_id=50, parse_artifact_id=501,
                            table_key="tbl:50:1", page=1)
    td = table.to_dict()
    assert td["schema_version"] == "table.v1"
    assert td["has_spans"] is False
    assert td["render_format"] == "gfm"
    assert td["gfm_markdown"] is None and td["html_markdown"] is None
    assert td["cell_spans"] == []
    assert td["header_row_count"] == 0

    chunk = contracts.RetrievalChunk(document_id=50, parse_artifact_id=501,
                                     chunk_key="chk:1", text="t")
    cd = chunk.to_dict()
    assert cd["schema_version"] == "retrieval_chunk.v1"
    assert cd["generation"] == "g1"
    assert cd["chunker_version"] == "chunk-indexer-1.0.0"
    assert cd["logical_key"] is None
    assert cd["node_ids"] == []
    assert cd["protected_kinds"] == []
    assert cd["table_row_start"] is None and cd["table_row_end"] is None
    assert cd["carried_from_generation"] is None
    assert cd["upstream_changed"] is False
    assert cd["source_orphaned"] is False

    rev = contracts.RetrievalChunkRevision(
        chunk_key="chk:1", revision=1, action="create", after_json={},
    )
    assert rev.to_dict()["generation"] is None

    q = contracts.RetrievalQuery(user_id=1, query="q")
    qd = q.to_dict()
    assert qd["max_parent_chars"] == 4000
    assert qd["generation"] is None
    assert qd["allow_legacy_fallback"] is True

    hit = contracts.RetrievalHit(chunk_key="chk:1", document_id=50, text="t")
    hd = hit.to_dict()
    assert hd["generation"] is None
    assert hd["parent_text"] is None
    assert hd["parent_truncated"] is False

    result = contracts.RetrievalResult(requested="auto", used="chunk_fts")
    rd = result.to_dict()
    assert rd["contract_version"] == "weknora-v2.0"
    assert rd["schema_version"] == "retrieval_result.v2"
    assert rd["embedding_cache"] == {}
    assert rd["context_expanded"] == 0
    assert rd["generation"] is None

    opts = contracts.IndexOptions()
    assert opts.chunker_version == "chunk-indexer-1.0.0"
    assert opts.table_row_group_max_rows == 8
    assert opts.table_row_group_max_chars == 600
    assert opts.protect_spans is False
    assert opts.embedding_input_version == "embed-input-v2"
    assert opts.chunk_size_max == 900
    assert opts.chunk_size_min == 120
    assert opts.overlap_chars == 80
    assert opts.breadcrumb_separator == " > "

    report = contracts.IndexReport()
    rpd = report.to_dict()
    assert rpd["generation"] is None
    assert rpd["carried_edits"] == 0 and rpd["carried_orphaned"] == 0


def test_models_new_tables_and_columns(tmp_path) -> None:
    engine = _fresh_engine(tmp_path)
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    for name in ("chunk_generations", "embedding_cache", "vision_ingest_jobs"):
        assert name in tables, name

    def cols(table: str) -> set[str]:
        return {c["name"] for c in insp.get_columns(table)}

    assert "active_generation" in cols("documents")
    assert {"markdown_doc", "parser_supports"} <= cols("parse_artifacts")
    assert {
        "has_spans", "render_format", "gfm_markdown", "html_markdown",
        "cell_spans", "header_row_count", "caption_text",
    } <= cols("tables")
    assert {
        "generation", "chunker_version", "logical_key", "node_ids",
        "protected_kinds", "table_row_start", "table_row_end",
        "carried_from_generation", "upstream_changed", "source_orphaned",
    } <= cols("retrieval_chunks")
    assert {
        "cache_key", "model", "model_version", "text_sha256", "dim",
        "vector", "created_at", "last_used_at", "hit_count",
    } <= cols("embedding_cache")
    assert {
        "job_id", "document_id", "user_id", "parse_artifact_id",
        "idempotency_key", "status", "regions", "provider", "model",
        "attempts", "max_attempts", "error_code", "error_message",
        "result", "lease_until", "created_at", "started_at", "finished_at",
    } <= cols("vision_ingest_jobs")
    assert {
        "generation_id", "document_id", "parse_artifact_id", "generation",
        "chunker_version", "status", "parent_generation", "stats",
        "warnings", "created_by", "created_at", "activated_at",
        "superseded_at",
    } <= cols("chunk_generations")


def test_models_generation_constraints_and_defaults(tmp_path) -> None:
    engine = _fresh_engine(tmp_path)
    with Session(engine) as db:
        doc = models.Document(user_id=1, filename="a.pdf")
        art = models.ParseArtifact(document_id=1, parser="pymupdf")
        db.add_all([doc, art])
        db.flush()
        assert doc.active_generation is None
        assert art.markdown_doc is None and art.parser_supports == []

        g1 = models.ChunkGeneration(
            document_id=doc.document_id,
            parse_artifact_id=art.parse_artifact_id,
            generation="g2",
            chunker_version="weknora-chunker-2.0.0",
            status="building",
        )
        g2 = models.ChunkGeneration(
            document_id=doc.document_id,
            parse_artifact_id=art.parse_artifact_id,
            generation="g3",
            chunker_version="weknora-chunker-2.0.0",
            status="building",
        )
        db.add_all([g1, g2])
        db.commit()  # 多个非 active 允许
        g1.status = "active"
        db.commit()
        g2.status = "active"
        with pytest.raises(IntegrityError):
            db.commit()  # 同一文档至多一个 active（部分唯一索引）
        db.rollback()

        chunk = models.RetrievalChunk(
            document_id=doc.document_id,
            parse_artifact_id=art.parse_artifact_id,
            chunk_key="chk2:1:g2:paragraph:1:1:abcd1234",
            text="hello",
        )
        db.add(chunk)
        db.flush()
        assert chunk.generation == "g1"
        assert chunk.chunker_version == "chunk-indexer-1.0.0"
        assert chunk.node_ids == [] and chunk.protected_kinds == []
        assert chunk.upstream_changed is False and chunk.source_orphaned is False
        tbl = models.ParsedTable(
            document_id=doc.document_id,
            parse_artifact_id=art.parse_artifact_id,
            table_key="tbl:1:1", page=1,
        )
        db.add(tbl)
        db.flush()
        assert tbl.has_spans is False and tbl.render_format == "gfm"
        assert tbl.cell_spans == [] and tbl.header_row_count == 0
        db.commit()


def test_models_embedding_and_vision_uniqueness(tmp_path) -> None:
    engine = _fresh_engine(tmp_path)
    sha = "a" * 64
    key = contracts.embedding_cache_key(
        "BAAI/bge-m3", "BAAI/bge-m3@embed-input-v2", sha
    )
    with Session(engine) as db:
        db.add(models.EmbeddingCache(
            cache_key=key, model="BAAI/bge-m3",
            model_version="BAAI/bge-m3@embed-input-v2",
            text_sha256=sha, dim=2, vector=b"\x00\x00\x80\x3f\x00\x00\x00\x40",
        ))
        db.commit()
        db.add(models.EmbeddingCache(
            cache_key="b" * 64, model="BAAI/bge-m3",
            model_version="BAAI/bge-m3@embed-input-v2",
            text_sha256=sha, dim=2, vector=b"\x00" * 8,
        ))
        with pytest.raises(IntegrityError):
            db.commit()  # (model, model_version, text_sha256) 唯一
        db.rollback()

        # 同内容不同模型版本可共存
        db.add(models.EmbeddingCache(
            cache_key="c" * 64, model="BAAI/bge-m3",
            model_version="BAAI/bge-m3@embed-input-v3",
            text_sha256=sha, dim=2, vector=b"\x00" * 8,
        ))
        db.commit()

        j1 = models.VisionIngestJob(
            document_id=1, user_id=1, idempotency_key="k1",
            regions=[{"page": 1, "bbox": None, "kind": "auto"}],
        )
        j2 = models.VisionIngestJob(document_id=1, user_id=1)
        j3 = models.VisionIngestJob(document_id=1, user_id=1)
        db.add_all([j1, j2, j3])
        db.commit()  # 多个 NULL idempotency_key 允许
        assert j1.status == "queued" and j1.attempts == 0
        assert j1.max_attempts == 3 and j1.model == "glm-4v-flash"
        assert j2.status == "queued"
        dup = models.VisionIngestJob(
            document_id=1, user_id=1, idempotency_key="k1",
        )
        db.add(dup)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_v2_switch_defaults_closed() -> None:
    assert settings.docwise_decouple_enabled is False
    assert settings.docwise_decouple_retrieval_backend == "legacy"
    assert settings.docwise_weknora_v2_enabled is False
    assert settings.docwise_weknora_vision_worker_enabled is False
    assert settings.docwise_weknora_chunker_version == "weknora-chunker-2.0.0"
    assert settings.docwise_embedding_input_version == "embed-input-v2"


def test_existing_v1_enum_values_unchanged() -> None:
    assert contracts.SOURCE_CHANNELS == (
        "text-layer", "ocr", "engine", "text-layer-backfill",
        "vision", "docling", "mineru", "legacy-task-blocks", "docx",
    )
    assert "table" in contracts.CHUNK_TYPES and "child" in contracts.CHUNK_TYPES
    assert "sentence" in contracts.CHUNK_LEVELS


def test_revision_generation_column_and_chunk_key_index(tmp_path) -> None:
    engine = _fresh_engine(tmp_path)
    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("retrieval_chunk_revisions")}
    assert "generation" in cols
    idx_names = {
        idx["name"] for idx in insp.get_indexes("retrieval_chunks")
    }
    assert "ix_retrieval_chunks_chunk_key" in idx_names
    with Session(engine) as db:
        doc = models.Document(user_id=1, filename="a.pdf")
        db.add(doc)
        db.flush()
        art = models.ParseArtifact(
            document_id=doc.document_id, parser="pymupdf"
        )
        db.add(art)
        db.flush()
        chunk = models.RetrievalChunk(
            document_id=doc.document_id,
            parse_artifact_id=art.parse_artifact_id,
            chunk_key="chk2:1:g2:paragraph:1:1:abcd",
            text="t",
        )
        db.add(chunk)
        db.flush()
        rev = models.RetrievalChunkRevision(
            chunk_key=chunk.chunk_key, revision=1, action="create",
            after_json={"text": "t"},
        )
        db.add(rev)
        db.commit()
        assert rev.generation is None
        rev.generation = "g2"
        db.commit()
        assert rev.generation == "g2"


def test_v2_contract_errors_and_chunk_list_page() -> None:
    from app.decouple.contracts import (
        ChunkAdminUnavailableError,
        ChunkGenerationNotFoundError,
        ChunkInvalidRequestError,
        ChunkListPage,
        ChunkMigrationRequiredError,
        ChunkRevisionConflictError,
        DecoupleContractError,
        FeatureDisabledError,
    )
    for cls in (
        ChunkAdminUnavailableError, ChunkMigrationRequiredError,
        FeatureDisabledError, ChunkInvalidRequestError,
        ChunkRevisionConflictError, ChunkGenerationNotFoundError,
    ):
        assert issubclass(cls, DecoupleContractError)
    page = ChunkListPage(generation="g2")
    assert page.to_dict() == {
        "items": [], "next_cursor": None, "generation": "g2",
    }


def test_facade_optional_admin_methods_delegate_or_raise() -> None:
    from app.decouple.contracts import ChunkAdminUnavailableError
    from app.decouple.retrieval_service import RetrievalServiceFacade

    class OldBackend:
        def retrieve(self, query):
            raise AssertionError

        def get_chunks(self, **kwargs):
            return []

        def rebuild_index(self, **kwargs):
            raise AssertionError

        def edit_chunk(self, *, user_id, chunk_key, text, note=None):
            from app.decouple.contracts import RetrievalChunk
            return RetrievalChunk(
                document_id=1, parse_artifact_id=1, chunk_key=chunk_key,
                text=text,
            )

        def rollback_chunk(self, *, user_id, chunk_key, revision):
            raise AssertionError

    old = RetrievalServiceFacade(OldBackend(), name="legacy")
    chunk = old.edit_chunk(
        user_id=1, chunk_key="k", text="t", expected_revision=1,
        reindex=True, generation="g2",
    )
    assert chunk.text == "t"  # 旧签名后端忽略新增可选参数、不报错
    for call in (
        lambda: old.list_chunks(user_id=1, document_id=1),
        lambda: old.get_chunk(user_id=1, chunk_key="k"),
        lambda: old.list_chunk_revisions(user_id=1, chunk_key="k"),
        lambda: old.set_chunk_locked(user_id=1, chunk_key="k", locked=True),
        lambda: old.archive_chunk(user_id=1, chunk_key="k"),
        lambda: old.restore_chunk(user_id=1, chunk_key="k"),
        lambda: old.list_generations(user_id=1, document_id=1),
        lambda: old.build_generation(user_id=1, document_id=1),
        lambda: old.rollback_generation(
            user_id=1, document_id=1, generation="g2"
        ),
    ):
        try:
            call()
        except ChunkAdminUnavailableError:
            pass
        else:  # pragma: no cover
            raise AssertionError("expected ChunkAdminUnavailableError")

    seen: dict[str, object] = {}

    class NewBackend(OldBackend):
        def edit_chunk(
            self, *, user_id, chunk_key, text, note=None,
            expected_revision=None, reindex=True, generation=None,
        ):
            seen["edit"] = (expected_revision, reindex, generation)
            return super().edit_chunk(
                user_id=user_id, chunk_key=chunk_key, text=text, note=note
            )

        def list_chunks(self, **kwargs):
            from app.decouple.contracts import ChunkListPage
            seen["list"] = kwargs
            return ChunkListPage(generation="g2")

    new = RetrievalServiceFacade(NewBackend(), name="chunks")
    new.edit_chunk(
        user_id=1, chunk_key="k", text="t", expected_revision=3,
        reindex=False, generation="g2",
    )
    assert seen["edit"] == (3, False, "g2")
    assert new.list_chunks(user_id=1, document_id=1, limit=10).generation == "g2"


def test_result_to_legacy_ask_adds_v2_keys() -> None:
    from app.decouple.contracts import RetrievalHit, RetrievalResult
    from app.decouple.retrieval_service import result_to_legacy_ask

    result = RetrievalResult(
        requested="auto",
        used="chunk_hybrid_rerank",
        generation="g2",
        chunker_version="weknora-chunker-2.0.0",
        embedding_cache={
            "persisted": True,
            "query_embed_calls": 1,
            "candidate_total": 3,
            "cache_hits": 3,
            "cache_misses": 0,
            "embedded_texts": 0,
        },
        context_expanded=2,
        items=[
            RetrievalHit(
                chunk_key="chk2:1:g2:paragraph:1:1:aaaa",
                document_id=1,
                text="x",
                legacy_block_id="p1_b1",
            )
        ],
    )
    legacy = result_to_legacy_ask(result)
    # 旧键不变
    assert legacy["mode"] == "hybrid"
    assert legacy["retrieval"]["used"] == "chunk_hybrid_rerank"
    assert legacy["source_block_ids"] == ["p1_b1"]
    # v2 追加键
    assert legacy["generation"] == "g2"
    assert legacy["chunker_version"] == "weknora-chunker-2.0.0"
    assert legacy["embedding_cache"]["query_embed_calls"] == 1
    assert legacy["context_expanded"] == 2
    # 默认/legacy 形状：追加键存在且为空值，旧键不受影响
    plain = result_to_legacy_ask(
        RetrievalResult(requested="auto", used="legacy_fts")
    )
    assert plain["generation"] is None
    assert plain["chunker_version"] is None
    assert plain["embedding_cache"] == {}
    assert plain["context_expanded"] == 0
