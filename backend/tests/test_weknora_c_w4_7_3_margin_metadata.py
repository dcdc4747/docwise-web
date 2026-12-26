"""C-W4.7-3：页眉/页脚元数据豁免（保留可检索元数据，纯噪声仍过滤）。"""

# ruff: noqa: E501 - 测试内联 payload / 长断言字符串

from __future__ import annotations

from pathlib import Path

from app.decouple.chunker import ChunkerV2, IndexOptions
from app.decouple.contracts import Document, ParseOptions
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.parsers import extract_tables
from app.decouple.parsers.stage1_adapter import build_artifact_from_stage1
from app.services import structured_parser as sp


def _pdf(tmp_path: Path) -> Path:
    path = tmp_path / "sample.pdf"
    path.write_bytes(b"%PDF-1.4 fake")
    return path


def _layout(x0, y0, x1, y1, *, unit_h=10.0, page_h=842.0):
    return {
        "unit_h": unit_h,
        "bold": 0.0,
        "x0": x0,
        "y0": y0,
        "x1": x1,
        "y1": y1,
        "page_h": page_h,
    }


def _payload(pages):
    return {
        "engine": "pymupdf",
        "version": "1.25.2",
        "mode": "text-layer",
        "pages": pages,
        "errors": {},
        "elapsed_ms": 10,
        "peak_rss_mb": 40.0,
    }


def _page(pno, blocks):
    return {"page": pno, "width": 595.0, "height": 842.0, "blocks": blocks}


def _parse(tmp_path, monkeypatch, pages):
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON", str(tmp_path))
    monkeypatch.setattr(sp, "_run_engine", lambda *a: _payload(pages))
    return sp.parse_document(str(_pdf(tmp_path)))


def test_footer_with_page_journal_url_is_retained_as_other(tmp_path, monkeypatch) -> None:
    pages = []
    for pno, num in ((1, "20"), (2, "21")):
        pages.append(
            _page(
                pno,
                [
                    {
                        "block_id": f"p{pno - 1}_b0",
                        "text": f"正文第 {pno} 页内容。",
                        "layout": _layout(40, 200, 500, 230),
                    },
                    {
                        "block_id": f"p{pno - 1}_b1",
                        "text": f"{num}AALLSPECTRUMIWWW.AALLNET.ORG",
                        "layout": _layout(40, 800, 300, 815),
                    },
                ],
            )
        )
    result = _parse(tmp_path, monkeypatch, pages)
    p1 = result["pages"][0]["blocks"]
    assert any(b["text"] == "20AALLSPECTRUMIWWW.AALLNET.ORG" for b in p1)
    footer = next(b for b in p1 if b["text"].startswith("20AALL"))
    assert footer["block_type"] == "other"
    assert any("保留" in w and "元数据" in w for w in result["warnings"])


def test_pure_page_number_and_decorative_repeated_header_still_filtered(
    tmp_path, monkeypatch
) -> None:
    pages = []
    for pno in (1, 2):
        pages.append(
            _page(
                pno,
                [
                    {
                        "block_id": f"p{pno - 1}_b0",
                        "text": "Journal of Tests 2026",
                        "layout": _layout(40, 40, 300, 52),
                    },
                    {
                        "block_id": f"p{pno - 1}_b1",
                        "text": f"正文第 {pno} 页内容。",
                        "layout": _layout(40, 200, 500, 230),
                    },
                    {
                        "block_id": f"p{pno - 1}_b2",
                        "text": str(pno),
                        "layout": _layout(290, 800, 310, 815),
                    },
                ],
            )
        )
    result = _parse(tmp_path, monkeypatch, pages)
    assert [b["text"] for b in result["pages"][0]["blocks"]] == ["正文第 1 页内容。"]
    assert [b["text"] for b in result["pages"][1]["blocks"]] == ["正文第 2 页内容。"]
    assert any("已过滤" in w for w in result["warnings"])


def test_volume_issue_url_and_page_journal_footers_retained(tmp_path, monkeypatch) -> None:
    pages = [
        _page(
            1,
            [
                {"block_id": "p0_b0", "text": "正文 A。", "layout": _layout(40, 200, 500, 230)},
                {"block_id": "p0_b1", "text": "Vol. 12, No. 3, pp. 45-60", "layout": _layout(40, 800, 300, 815)},
                {"block_id": "p0_b2", "text": "https://journal.example.org/article/42", "layout": _layout(40, 40, 300, 52)},
                {"block_id": "p0_b3", "text": "第 3 卷 第 2 期", "layout": _layout(300, 800, 500, 815)},
                {"block_id": "p0_b4", "text": "Page 1 of 2", "layout": _layout(290, 790, 400, 800)},
            ],
        ),
        _page(
            2,
            [
                {"block_id": "p1_b0", "text": "正文 B。", "layout": _layout(40, 200, 500, 230)},
                {"block_id": "p1_b1", "text": "Vol. 12, No. 3, pp. 45-60", "layout": _layout(40, 800, 300, 815)},
                {"block_id": "p1_b2", "text": "https://journal.example.org/article/42", "layout": _layout(40, 40, 300, 52)},
                {"block_id": "p1_b3", "text": "第 3 卷 第 2 期", "layout": _layout(300, 800, 500, 815)},
                {"block_id": "p1_b4", "text": "Page 2 of 2", "layout": _layout(290, 790, 400, 800)},
            ],
        ),
    ]
    result = _parse(tmp_path, monkeypatch, pages)
    texts = [b["text"] for b in result["pages"][0]["blocks"]]
    assert "Vol. 12, No. 3, pp. 45-60" in texts
    assert "https://journal.example.org/article/42" in texts
    assert "第 3 卷 第 2 期" in texts
    assert "Page 1 of 2" not in texts  # 纯页码短语仍过滤
    others = [b for b in result["pages"][0]["blocks"] if b["block_type"] == "other"]
    assert len(others) == 3


def test_arxiv_and_manuscript_stamps_still_filtered(tmp_path, monkeypatch) -> None:
    pages = []
    for pno in (1, 2):
        pages.append(
            _page(
                pno,
                [
                    {
                        "block_id": f"p{pno - 1}_b0",
                        "text": "A&A proofs: manuscript no. 12345",
                        "layout": _layout(40, 40, 300, 52),
                    },
                    {
                        "block_id": f"p{pno - 1}_b1",
                        "text": "arXiv:2610.28599v1  [astro-ph.GA]  20 Oct 2026",
                        "layout": _layout(40, 60, 400, 72),
                    },
                    {
                        "block_id": f"p{pno - 1}_b2",
                        "text": f"正文第 {pno} 页内容。",
                        "layout": _layout(40, 200, 500, 230),
                    },
                ],
            )
        )
    result = _parse(tmp_path, monkeypatch, pages)
    assert [b["text"] for b in result["pages"][0]["blocks"]] == ["正文第 1 页内容。"]


def test_metadata_footer_text_reaches_evidence_and_chunks() -> None:
    result = {
        "status": "ok",
        "engine": "pymupdf",
        "mode": "text-layer",
        "pages": [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "blocks": [
                    {
                        "block_id": "p0_b0",
                        "block_type": "body",
                        "text": "正文段落：期刊文章起始页码见页脚。",
                        "bbox": [40.0, 200.0, 500.0, 230.0],
                    },
                    {
                        "block_id": "p0_b1",
                        "block_type": "other",
                        "text": "20AALLSPECTRUMIWWW.AALLNET.ORG",
                        "bbox": [40.0, 800.0, 300.0, 815.0],
                    },
                ],
                "tables": [],
                "formulas": [],
            }
        ],
        "warnings": [],
        "source": {"sha256": "a" * 64, "mode": "text-layer"},
    }
    artifact = build_artifact_from_stage1(
        Document(document_id=9, user_id=1, filename="d9.pdf"),
        result,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        engine="pymupdf",
        options=ParseOptions(markdown=True, extra={"markdown_v2": True}),
    )
    artifact.parse_artifact_id = 109
    tables = extract_tables(artifact)
    evidence = EvidenceBuilder().build(artifact, tables).evidence
    assert any("20AALLSPECTRUMIWWW.AALLNET.ORG" in (e.text or "") for e in evidence)
    built = ChunkerV2.build(
        document_id=9,
        artifact=artifact,
        evidence=evidence,
        tables=tables,
        options=IndexOptions(),
        generation="g2",
    )
    assert any("20AALLSPECTRUMIWWW.AALLNET.ORG" in (c.text or "") for c in built.chunks)
