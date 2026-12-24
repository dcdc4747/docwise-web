"""A 集成补充测试：agent_adapter task_id→document_id 映射（chunks 后端）。"""

from __future__ import annotations

from helpers import TEST_USER_ID

from app.db import SessionLocal
from app.decouple.adapters import agent_adapter
from app.decouple.contracts import RetrievalResult
from app.models import Document, Task


class _CaptureService:
    def __init__(self) -> None:
        self.queries: list = []

    def retrieve(self, query):
        self.queries.append(query)
        return RetrievalResult(requested=query.mode, used="chunk_fts", items=[])


def _make_task_with_document(task_id: int = 50) -> int:
    with SessionLocal() as session:
        task = Task(
            id=task_id,
            user_id=TEST_USER_ID,
            filename="mapped.pdf",
            status="completed",
        )
        session.add(task)
        session.flush()
        doc = Document(
            legacy_task_id=task_id,
            user_id=TEST_USER_ID,
            filename="mapped.pdf",
            source_lang="en",
            target_lang="zh",
        )
        session.add(doc)
        session.commit()
        return doc.document_id


def test_search_library_maps_legacy_task_id_to_document_id() -> None:
    document_id = _make_task_with_document(50)
    assert document_id != 50  # 新表自增 id，与旧 task id 不同
    service = _CaptureService()
    with SessionLocal() as session:
        rows = agent_adapter.search_library(
            user_id=TEST_USER_ID,
            query="实验方法",
            task_id=50,
            db=session,
            service=service,
        )
    assert rows == []
    assert service.queries
    assert service.queries[0].document_ids == [document_id]


def test_search_library_unmigrated_task_falls_back_same_id() -> None:
    service = _CaptureService()
    with SessionLocal() as session:
        agent_adapter.search_library(
            user_id=TEST_USER_ID,
            query="实验方法",
            task_id=999,
            db=session,
            service=service,
        )
    assert service.queries[0].document_ids == [999]
