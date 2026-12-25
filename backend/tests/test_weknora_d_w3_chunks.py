"""W3-D1：`/api/chunks` 8 端点测试（契约 §9 / §15.6 / §15.7 / §15.8）。

- 自建 FastAPI app 只挂 `routers.chunks.router`（不改 main.py / api.json）；
- 临时库由 conftest 提供；真实走 `get_retrieval_service()` facade + chunks 后端；
- 嵌入调用全部打桩（无网络、无模型调用）。
"""

from __future__ import annotations

import hashlib
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from helpers import TEST_USER_ID, TEST_USERNAME
from sqlalchemy import text

from app import models
from app.config import settings
from app.db import SessionLocal
from app.deps import get_current_user
from app.models import User
from app.routers import chunks as chunks_router
from app.services import embeddings

OTHER_USER_ID = 2


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(chunks_router.router)
    fake_user = User(
        id=TEST_USER_ID,
        username=TEST_USERNAME,
        display_name="测试用户",
        password_hash="x",
        role="user",
        is_active=True,
    )
    app.dependency_overrides[get_current_user] = lambda: fake_user
    return TestClient(app)


def _enable(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "chunks")


def _seed(
    monkeypatch,
    *,
    user_id: int = TEST_USER_ID,
    enable: bool = True,
    status: str = "active",
    archived: bool = False,
) -> dict:
    if enable:
        _enable(monkeypatch)
    with SessionLocal() as db:
        doc = models.Document(
            user_id=user_id,
            filename="w3-chunks.pdf",
            mime="application/pdf",
            source_lang="en",
            target_lang="zh",
            status=status,
            archived_at=None,
        )
        if archived:
            from app.timeutil import utc_now

            doc.archived_at = utc_now()
        db.add(doc)
        db.flush()
        art = models.ParseArtifact(
            document_id=doc.document_id,
            version=1,
            is_current=True,
            parser="pymupdf",
            parser_version="pymupdf-parser-1.0.0",
            mode="text-layer",
            status="ok",
            page_count=2,
            pages=[],
        )
        db.add(art)
        db.flush()
        doc.active_generation = "g2"
        db.add(
            models.ChunkGeneration(
                document_id=doc.document_id,
                parse_artifact_id=art.parse_artifact_id,
                generation="g2",
                chunker_version="weknora-chunker-2.0.0",
                status="active",
                created_by="system",
            )
        )
        base = f"chk2:{doc.document_id}:g2"
        c1 = models.RetrievalChunk(
            document_id=doc.document_id,
            parse_artifact_id=art.parse_artifact_id,
            schema_version="retrieval_chunk.v2",
            chunk_key=f"{base}:paragraph:1:1:aaaa1111",
            chunk_type="paragraph",
            chunk_level="paragraph",
            ordinal=1,
            page=1,
            text="hello paper text",
            markdown="hello paper text",
            content_hash=_sha("hello paper text"),
            status="active",
            editable=True,
            locked=False,
            revision=1,
            index_state="fresh",
            generation="g2",
            chunker_version="weknora-chunker-2.0.0",
            logical_key=f"lk:{doc.document_id}:paragraph:n:1:p1:1",
            node_ids=["n:1:p1:1"],
        )
        c2 = models.RetrievalChunk(
            document_id=doc.document_id,
            parse_artifact_id=art.parse_artifact_id,
            schema_version="retrieval_chunk.v2",
            chunk_key=f"{base}:table:1:2:bbbb2222",
            chunk_type="table",
            chunk_level="table",
            ordinal=2,
            page=1,
            text="A B 1 2",
            markdown="| A | B |\n| --- | --- |\n| 1 | 2 |",
            content_hash=_sha("A B 1 2"),
            status="active",
            editable=False,
            table_protected=True,
            table_key=f"tbl:{doc.document_id}:1",
            revision=1,
            index_state="fresh",
            generation="g2",
            chunker_version="weknora-chunker-2.0.0",
            logical_key=f"lk:{doc.document_id}:table:tbl:{doc.document_id}:1",
        )
        c3 = models.RetrievalChunk(
            document_id=doc.document_id,
            parse_artifact_id=art.parse_artifact_id,
            schema_version="retrieval_chunk.v2",
            chunk_key=f"{base}:paragraph:2:3:cccc3333",
            chunk_type="paragraph",
            chunk_level="paragraph",
            ordinal=3,
            page=2,
            text="second page paragraph",
            markdown="second page paragraph",
            content_hash=_sha("second page paragraph"),
            status="active",
            editable=True,
            locked=False,
            revision=1,
            index_state="fresh",
            generation="g2",
            chunker_version="weknora-chunker-2.0.0",
            logical_key=f"lk:{doc.document_id}:paragraph:n:2:p2:1",
        )
        db.add_all([c1, c2, c3])
        db.flush()
        db.add_all(
            [
                models.RetrievalChunkRevision(
                    chunk_key=c1.chunk_key,
                    revision=1,
                    action="create",
                    after_json={"text": c1.text, "chunk_key": c1.chunk_key},
                    actor="system",
                    generation="g2",
                ),
                models.RetrievalChunkRevision(
                    chunk_key=c2.chunk_key,
                    revision=1,
                    action="create",
                    after_json={"text": c2.text, "chunk_key": c2.chunk_key},
                    actor="system",
                    generation="g2",
                ),
                models.RetrievalChunkRevision(
                    chunk_key=c3.chunk_key,
                    revision=1,
                    action="create",
                    after_json={"text": c3.text, "chunk_key": c3.chunk_key},
                    actor="system",
                    generation="g2",
                ),
            ]
        )
        db.commit()
        return {
            "document_id": doc.document_id,
            "artifact_id": art.parse_artifact_id,
            "c1": c1.chunk_key,
            "c2": c2.chunk_key,
            "c3": c3.chunk_key,
            "c1_id": c1.chunk_id,
        }


def _embed_ok(texts, **kwargs):
    return [[0.1, 0.2] for _ in texts]


def _embed_fail(texts, **kwargs):
    raise RuntimeError("embed provider down")


def _assert_error(resp, status: int, code: str) -> dict:
    assert resp.status_code == status, resp.text
    data = resp.json()
    assert set(data.keys()) >= {"detail", "error_code"}
    assert data["error_code"] == code
    assert isinstance(data["detail"], str) and data["detail"]
    assert "Traceback" not in data["detail"]
    assert any("\u4e00" <= ch <= "\u9fff" for ch in data["detail"])
    return data


# ---------------------------------------------------------------------------
# 认证 / 开关 / 迁移 / 404 顺序
# ---------------------------------------------------------------------------


def test_unauthorized_returns_401() -> None:
    app = FastAPI()
    app.include_router(chunks_router.router)
    client = TestClient(app)
    resp = client.get("/api/chunks", params={"document_id": 1})
    assert resp.status_code == 401
    assert "detail" in resp.json()


def test_switch_off_returns_feature_disabled_before_validation(
    monkeypatch, client
) -> None:
    data = _seed(monkeypatch, enable=False)
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", False)

    resp = client.get(
        "/api/chunks", params={"document_id": data["document_id"], "limit": 999}
    )
    _assert_error(resp, 409, "feature_disabled")

    resp = client.patch(
        f"/api/chunks/{data['c1']}", json={"text": ""}
    )
    _assert_error(resp, 409, "feature_disabled")

    resp = client.get(f"/api/chunks/{data['c2']}")
    _assert_error(resp, 409, "feature_disabled")


def test_not_found_precedes_switch(monkeypatch, client) -> None:
    other = _seed(monkeypatch, user_id=OTHER_USER_ID, enable=True)
    own = _seed(monkeypatch, user_id=TEST_USER_ID, enable=True)
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", False)

    resp = client.get(
        "/api/chunks", params={"document_id": other["document_id"]}
    )
    _assert_error(resp, 404, "document_not_found")

    resp = client.get(f"/api/chunks/{other['c1']}")
    _assert_error(resp, 404, "chunk_not_found")

    resp = client.get(f"/api/chunks/{own['document_id']}")
    # 路径错把数字当 chunk_key：不存在 → 404（不暴露存在性）
    _assert_error(resp, 404, "chunk_not_found")


def test_legacy_backend_maps_admin_unavailable_to_not_migrated(
    monkeypatch, client
) -> None:
    data = _seed(monkeypatch, enable=False)
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)
    # decouple 开关保持默认 false → facade 返回 legacy 后端 → 无管理方法
    monkeypatch.setattr(settings, "docwise_decouple_enabled", False)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "legacy")
    resp = client.get("/api/chunks", params={"document_id": data["document_id"]})
    _assert_error(resp, 409, "not_migrated")


def test_missing_v2_table_returns_not_migrated(monkeypatch, client) -> None:
    data = _seed(monkeypatch)
    with SessionLocal() as db:
        db.execute(text("DROP TABLE chunk_generations"))
        db.commit()
    resp = client.get("/api/chunks", params={"document_id": data["document_id"]})
    _assert_error(resp, 409, "not_migrated")
    resp = client.get(
        "/api/chunks",
        params={"document_id": data["document_id"], "limit": 999},
    )
    _assert_error(resp, 409, "not_migrated")


def test_missing_v2_column_on_documents_returns_not_migrated_not_500(
    monkeypatch, client
) -> None:
    data = _seed(monkeypatch)
    with SessionLocal() as db:
        db.execute(text("ALTER TABLE documents DROP COLUMN active_generation"))
        db.commit()
    resp = client.get("/api/chunks", params={"document_id": data["document_id"]})
    _assert_error(resp, 409, "not_migrated")


# ---------------------------------------------------------------------------
# GET /api/chunks 列表 + 分页
# ---------------------------------------------------------------------------


def test_list_chunks_default_generation_and_pagination(
    monkeypatch, client
) -> None:
    data = _seed(monkeypatch)
    resp = client.get("/api/chunks", params={"document_id": data["document_id"]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["generation"] == "g2"
    assert body["next_cursor"] is None
    assert [item["ordinal"] for item in body["items"]] == [1, 2, 3]
    assert body["items"][0]["chunk_key"] == data["c1"]
    assert body["items"][0]["editable"] is True
    assert body["items"][1]["editable"] is False
    assert body["items"][1]["table_protected"] is True

    page1 = client.get(
        "/api/chunks",
        params={"document_id": data["document_id"], "limit": 2},
    ).json()
    assert [item["ordinal"] for item in page1["items"]] == [1, 2]
    assert page1["next_cursor"]
    page2 = client.get(
        "/api/chunks",
        params={
            "document_id": data["document_id"],
            "limit": 2,
            "cursor": page1["next_cursor"],
        },
    ).json()
    assert [item["ordinal"] for item in page2["items"]] == [3]
    assert page2["next_cursor"] is None

    only_table = client.get(
        "/api/chunks",
        params={"document_id": data["document_id"], "chunk_type": "table"},
    ).json()
    assert [item["chunk_key"] for item in only_table["items"]] == [data["c2"]]

    page_two = client.get(
        "/api/chunks", params={"document_id": data["document_id"], "page": 2}
    ).json()
    assert [item["ordinal"] for item in page_two["items"]] == [3]

    single = client.get(
        "/api/chunks",
        params={"document_id": data["document_id"], "limit": 1},
    ).json()
    assert [(i["ordinal"], i["chunk_key"]) for i in single["items"]] == [
        (1, data["c1"])
    ]


def test_list_chunks_validation_errors(monkeypatch, client) -> None:
    data = _seed(monkeypatch)
    _assert_error(client.get("/api/chunks"), 422, "invalid_request")
    _assert_error(
        client.get("/api/chunks", params={"document_id": "abc"}),
        422,
        "invalid_request",
    )
    for bad in ("0", "201", "abc"):
        _assert_error(
            client.get(
                "/api/chunks",
                params={"document_id": data["document_id"], "limit": bad},
            ),
            422,
            "invalid_request",
        )
    _assert_error(
        client.get(
            "/api/chunks",
            params={"document_id": data["document_id"], "page": 0},
        ),
        422,
        "invalid_request",
    )
    _assert_error(
        client.get(
            "/api/chunks",
            params={"document_id": data["document_id"], "cursor": "@@@not-b64"},
        ),
        422,
        "invalid_request",
    )


def test_list_chunks_hides_other_users_document(monkeypatch, client) -> None:
    other = _seed(monkeypatch, user_id=OTHER_USER_ID)
    _assert_error(
        client.get("/api/chunks", params={"document_id": other["document_id"]}),
        404,
        "document_not_found",
    )
    _assert_error(
        client.get("/api/chunks", params={"document_id": 99999}),
        404,
        "document_not_found",
    )


def test_list_chunks_hides_archived_document(monkeypatch, client) -> None:
    archived = _seed(monkeypatch, enable=True, archived=True)
    _assert_error(
        client.get(
            "/api/chunks", params={"document_id": archived["document_id"]}
        ),
        404,
        "document_not_found",
    )


def test_list_chunks_empty_when_generation_missing(
    monkeypatch, client
) -> None:
    data = _seed(monkeypatch)
    # 未指定 generation 且 active_generation 已清空，也无 g1 块 → 空列表
    with SessionLocal() as db:
        doc = db.get(models.Document, data["document_id"])
        doc.active_generation = None
        db.query(models.RetrievalChunk).filter_by(
            document_id=data["document_id"]
        ).delete()
        db.commit()
    resp = client.get("/api/chunks", params={"document_id": data["document_id"]})
    assert resp.status_code == 200
    assert resp.json() == {
        "items": [],
        "next_cursor": None,
        "generation": None,
    }


# ---------------------------------------------------------------------------
# GET /api/chunks/{key} 详情 + 修订历史
# ---------------------------------------------------------------------------


def test_get_chunk_detail_and_ownership(monkeypatch, client) -> None:
    data = _seed(monkeypatch)
    resp = client.get(f"/api/chunks/{data['c1']}")
    assert resp.status_code == 200
    body = resp.json()
    for field in (
        "chunk_key",
        "text",
        "revision",
        "index_state",
        "locked",
        "editable",
        "generation",
        "chunker_version",
        "logical_key",
    ):
        assert field in body, field
    assert body["chunk_key"] == data["c1"]
    assert body["revision"] == 1
    assert body["index_state"] == "fresh"
    assert body["editable"] is True
    assert body["generation"] == "g2"

    resp = client.get(f"/api/chunks/{data['c2']}")
    assert resp.status_code == 200
    assert resp.json()["editable"] is False

    _assert_error(
        client.get("/api/chunks/chk2:999:g2:paragraph:1:1:ffffffff"),
        404,
        "chunk_not_found",
    )
    other = _seed(monkeypatch, user_id=OTHER_USER_ID)
    _assert_error(
        client.get(f"/api/chunks/{other['c1']}"), 404, "chunk_not_found"
    )
    # 显式 generation 不存在 → 404
    _assert_error(
        client.get(f"/api/chunks/{data['c1']}", params={"generation": "g9"}),
        404,
        "chunk_not_found",
    )
    _assert_error(
        client.get(
            "/api/chunks",
            params={"document_id": data["document_id"], "generation": "g9"},
        ),
        404,
        "generation_not_found",
    )


def test_get_chunk_revisions_order_and_limit(monkeypatch, client) -> None:
    data = _seed(monkeypatch)
    monkeypatch.setattr(embeddings, "embed_texts", _embed_ok)
    # 先编辑一次，产生 r2，验证倒序
    resp = client.patch(
        f"/api/chunks/{data['c1']}",
        json={"text": "hello paper text v2", "reindex": False},
    )
    assert resp.status_code == 200
    resp = client.get(f"/api/chunks/{data['c1']}/revisions")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert [item["revision"] for item in items] == [2, 1]
    assert items[0]["action"] == "edit"
    assert items[0]["generation"] == "g2"
    assert items[1]["action"] == "create"

    limited = client.get(
        f"/api/chunks/{data['c1']}/revisions", params={"limit": 1}
    )
    assert limited.status_code == 200
    assert [item["revision"] for item in limited.json()["items"]] == [2]

    _assert_error(
        client.get(
            f"/api/chunks/{data['c1']}/revisions", params={"limit": 0}
        ),
        422,
        "invalid_request",
    )
    _assert_error(
        client.get(
            f"/api/chunks/{data['c1']}/revisions", params={"limit": 201}
        ),
        422,
        "invalid_request",
    )
    _assert_error(
        client.get("/api/chunks/chk2:1:g2:paragraph:1:1:missing/revisions"),
        404,
        "chunk_not_found",
    )


# ---------------------------------------------------------------------------
# PATCH /api/chunks/{key}
# ---------------------------------------------------------------------------


def test_patch_chunk_reindex_ready_updates_text_revision_fts(
    monkeypatch, client
) -> None:
    data = _seed(monkeypatch)
    monkeypatch.setattr(embeddings, "embed_texts", _embed_ok)

    resp = client.patch(
        f"/api/chunks/{data['c1']}",
        json={
            "text": "zebra unique text",
            "note": "人工修订",
            "expected_revision": 1,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["reindex"] == {
        "synced": True,
        "index_state": "fresh",
        "embedding_status": "ready",
    }
    chunk = body["chunk"]
    assert chunk["text"] == "zebra unique text"
    assert chunk["revision"] == 2
    assert chunk["index_state"] == "fresh"
    assert chunk["chunker_version"] == "weknora-chunker-2.0.0"

    # 修订追加 + FTS 同事务生效
    revisions = client.get(f"/api/chunks/{data['c1']}/revisions").json()[
        "items"
    ]
    assert revisions[0]["revision"] == 2
    assert revisions[0]["action"] == "edit"
    assert revisions[0]["actor"] == "user"
    assert revisions[0]["note"] == "人工修订"
    with SessionLocal() as db:
        hit = db.execute(
            text(
                "SELECT chunk_key FROM retrieval_chunks_fts "
                "WHERE retrieval_chunks_fts MATCH 'zebra'"
            )
        ).fetchall()
    assert [row[0] for row in hit] == [data["c1"]]

    # 再编辑一次：expected_revision 用最新 2 成功 → revision 3
    resp = client.patch(
        f"/api/chunks/{data['c1']}",
        json={
            "text": "zebra unique text 2",
            "expected_revision": 2,
            "reindex": False,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["chunk"]["revision"] == 3
    assert resp.json()["reindex"]["embedding_status"] == "skipped"


def test_patch_chunk_reindex_deferred_when_embedding_fails(
    monkeypatch, client
) -> None:
    data = _seed(monkeypatch)
    monkeypatch.setattr(embeddings, "embed_texts", _embed_fail)
    resp = client.patch(
        f"/api/chunks/{data['c1']}", json={"text": "deferred text"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["chunk"]["text"] == "deferred text"
    assert body["chunk"]["index_state"] == "stale"
    assert body["reindex"] == {
        "synced": True,
        "index_state": "stale",
        "embedding_status": "deferred",
    }


def test_patch_chunk_reindex_false_skips_embedding(monkeypatch, client) -> None:
    data = _seed(monkeypatch)

    def _must_not_call(*args, **kwargs):
        raise AssertionError("reindex=false 不应调用嵌入")

    monkeypatch.setattr(embeddings, "embed_texts", _must_not_call)
    resp = client.patch(
        f"/api/chunks/{data['c1']}",
        json={"text": "skipped text", "reindex": False},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["reindex"] == {
        "synced": True,
        "index_state": "stale",
        "embedding_status": "skipped",
    }
    assert body["chunk"]["index_state"] == "stale"
    assert body["chunk"]["text"] == "skipped text"


def test_patch_chunk_errors_conflict_not_editable_invalid(
    monkeypatch, client
) -> None:
    data = _seed(monkeypatch)
    monkeypatch.setattr(embeddings, "embed_texts", _embed_ok)

    # expected_revision 冲突
    resp = client.patch(
        f"/api/chunks/{data['c1']}",
        json={"text": "x y z", "expected_revision": 99},
    )
    _assert_error(resp, 409, "revision_conflict")

    # 空文本 / 空白 / 非字符串 / 缺 text → 422 invalid_text
    for payload in (
        {"text": ""},
        {"text": "   "},
        {"text": 123},
        {},
    ):
        resp = client.patch(f"/api/chunks/{data['c1']}", json=payload)
        _assert_error(resp, 422, "invalid_text")

    # expected_revision 非法 / reindex 非布尔 / note 非字符串 / 非对象 body
    for payload in (
        {"text": "ok", "expected_revision": 0},
        {"text": "ok", "expected_revision": "1"},
        {"text": "ok", "expected_revision": True},
        {"text": "ok", "reindex": "yes"},
        {"text": "ok", "note": 5},
    ):
        resp = client.patch(f"/api/chunks/{data['c1']}", json=payload)
        _assert_error(resp, 422, "invalid_request")
    resp = client.patch(
        f"/api/chunks/{data['c1']}",
        content=json.dumps([1, 2]),
        headers={"content-type": "application/json"},
    )
    _assert_error(resp, 422, "invalid_request")
    resp = client.patch(
        f"/api/chunks/{data['c1']}",
        content=b"{not-json",
        headers={"content-type": "application/json"},
    )
    _assert_error(resp, 422, "invalid_request")

    # 表格父块 → 409 chunk_not_editable
    resp = client.patch(
        f"/api/chunks/{data['c2']}", json={"text": "try edit table"}
    )
    _assert_error(resp, 409, "chunk_not_editable")

    # 归档块 → 409 chunk_not_editable
    assert client.post(f"/api/chunks/{data['c3']}/archive").status_code == 200
    resp = client.patch(
        f"/api/chunks/{data['c3']}", json={"text": "edit archived"}
    )
    _assert_error(resp, 409, "chunk_not_editable")

    # 不存在 / 非本人 → 404 chunk_not_found
    resp = client.patch(
        "/api/chunks/chk2:1:g2:paragraph:1:1:missing", json={"text": "x"}
    )
    _assert_error(resp, 404, "chunk_not_found")


def test_patch_note_is_truncated_to_500(monkeypatch, client) -> None:
    data = _seed(monkeypatch)
    monkeypatch.setattr(embeddings, "embed_texts", _embed_ok)
    resp = client.patch(
        f"/api/chunks/{data['c1']}",
        json={"text": "note text", "note": "n" * 600, "reindex": False},
    )
    assert resp.status_code == 200
    revs = client.get(f"/api/chunks/{data['c1']}/revisions").json()["items"]
    assert len(revs[0]["note"]) == 500


def test_patch_response_chunk_matches_detail(monkeypatch, client) -> None:
    data = _seed(monkeypatch)
    monkeypatch.setattr(embeddings, "embed_texts", _embed_ok)
    patched = client.patch(
        f"/api/chunks/{data['c1']}", json={"text": "same shape text"}
    ).json()["chunk"]
    detail = client.get(f"/api/chunks/{data['c1']}").json()
    assert patched == detail


# ---------------------------------------------------------------------------
# rollback / lock / archive / restore
# ---------------------------------------------------------------------------


def test_rollback_success_and_errors(monkeypatch, client) -> None:
    data = _seed(monkeypatch)
    monkeypatch.setattr(embeddings, "embed_texts", _embed_ok)
    patched = client.patch(
        f"/api/chunks/{data['c1']}", json={"text": "changed once"}
    )
    assert patched.status_code == 200
    assert patched.json()["chunk"]["revision"] == 2

    resp = client.post(
        f"/api/chunks/{data['c1']}/rollback",
        json={"revision": 1, "expected_revision": 2},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["chunk"]["text"] == "hello paper text"
    assert body["chunk"]["revision"] == 3
    assert body["reindex"] == {
        "synced": True,
        "index_state": "fresh",
        "embedding_status": "ready",
    }
    revs = client.get(f"/api/chunks/{data['c1']}/revisions").json()["items"]
    assert [r["revision"] for r in revs] == [3, 2, 1]
    assert revs[0]["action"] == "rollback"

    # 回滚到当前/未来修订（存在但 >= 当前）→ 409 invalid_rollback
    _assert_error(
        client.post(
            f"/api/chunks/{data['c1']}/rollback", json={"revision": 3}
        ),
        409,
        "invalid_rollback",
    )
    # 不存在的修订 → 404 revision_not_found
    _assert_error(
        client.post(
            f"/api/chunks/{data['c1']}/rollback", json={"revision": 99}
        ),
        404,
        "revision_not_found",
    )
    # expected_revision 冲突
    _assert_error(
        client.post(
            f"/api/chunks/{data['c1']}/rollback",
            json={"revision": 1, "expected_revision": 1},
        ),
        409,
        "revision_conflict",
    )
    # 非法参数
    for payload in (
        {},
        {"revision": 0},
        {"revision": "1"},
        {"revision": True},
        {"revision": 1, "expected_revision": 0},
    ):
        _assert_error(
            client.post(f"/api/chunks/{data['c1']}/rollback", json=payload),
            422,
            "invalid_request",
        )
    # 表格块 → 409 chunk_not_editable
    _assert_error(
        client.post(
            f"/api/chunks/{data['c2']}/rollback", json={"revision": 1}
        ),
        409,
        "chunk_not_editable",
    )
    # 不存在 → 404
    _assert_error(
        client.post(
            "/api/chunks/chk2:1:g2:paragraph:1:1:missing/rollback",
            json={"revision": 1},
        ),
        404,
        "chunk_not_found",
    )


def test_lock_and_unlock(monkeypatch, client) -> None:
    data = _seed(monkeypatch)
    resp = client.post(f"/api/chunks/{data['c1']}/lock", json={"locked": True})
    assert resp.status_code == 200
    assert resp.json()["locked"] is True
    resp = client.post(f"/api/chunks/{data['c1']}/lock", json={"locked": False})
    assert resp.status_code == 200
    assert resp.json()["locked"] is False

    # 表格父块允许 lock（锁定只影响 carry 保护）
    resp = client.post(f"/api/chunks/{data['c2']}/lock", json={"locked": True})
    assert resp.status_code == 200
    assert resp.json()["locked"] is True

    for payload in ({}, {"locked": "yes"}, {"locked": 1}):
        _assert_error(
            client.post(f"/api/chunks/{data['c1']}/lock", json=payload),
            422,
            "invalid_request",
        )
    _assert_error(
        client.post(
            "/api/chunks/chk2:1:g2:paragraph:1:1:missing/lock",
            json={"locked": True},
        ),
        404,
        "chunk_not_found",
    )


def test_archive_restore_and_table_protection(monkeypatch, client) -> None:
    data = _seed(monkeypatch)
    resp = client.post(f"/api/chunks/{data['c1']}/archive")
    assert resp.status_code == 200
    assert resp.json()["status"] == "archived"
    assert resp.json()["index_state"] == "stale"

    resp = client.post(f"/api/chunks/{data['c1']}/restore")
    assert resp.status_code == 200
    assert resp.json()["status"] == "active"

    # 表格父块不可归档
    _assert_error(
        client.post(f"/api/chunks/{data['c2']}/archive"),
        409,
        "chunk_not_editable",
    )
    _assert_error(
        client.post("/api/chunks/chk2:1:g2:paragraph:1:1:missing/archive"),
        404,
        "chunk_not_found",
    )
    _assert_error(
        client.post("/api/chunks/chk2:1:g2:paragraph:1:1:missing/restore"),
        404,
        "chunk_not_found",
    )


def test_restore_archived_block_can_be_edited_again(monkeypatch, client) -> None:
    data = _seed(monkeypatch)
    monkeypatch.setattr(embeddings, "embed_texts", _embed_ok)
    assert client.post(f"/api/chunks/{data['c1']}/archive").status_code == 200
    _assert_error(
        client.patch(f"/api/chunks/{data['c1']}", json={"text": "blocked"}),
        409,
        "chunk_not_editable",
    )
    assert client.post(f"/api/chunks/{data['c1']}/restore").status_code == 200
    resp = client.patch(
        f"/api/chunks/{data['c1']}", json={"text": "after restore"}
    )
    assert resp.status_code == 200
    assert resp.json()["chunk"]["text"] == "after restore"


def test_archive_then_list_status_filter(monkeypatch, client) -> None:
    data = _seed(monkeypatch)
    assert client.post(f"/api/chunks/{data['c1']}/archive").status_code == 200
    archived = client.get(
        "/api/chunks",
        params={"document_id": data["document_id"], "status": "archived"},
    ).json()
    assert [item["chunk_key"] for item in archived["items"]] == [data["c1"]]
    active = client.get(
        "/api/chunks",
        params={"document_id": data["document_id"], "status": "active"},
    ).json()
    assert {item["chunk_key"] for item in active["items"]} == {
        data["c2"],
        data["c3"],
    }
