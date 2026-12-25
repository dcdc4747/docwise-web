"""W4.6-B：caption chunk 透传 table_key / table_number / caption_of_node_id。"""

from __future__ import annotations

from test_weknora_b_helpers import block

from app.decouple import chunker
from app.decouple.contracts import IndexOptions, ParseArtifact, ParsePage
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.parsers import markdown_v2
from app.decouple.parsers.table_extractor import extract_tables


def _build(pages):
    art = ParseArtifact(
        document_id=7,
        parse_artifact_id=9,
        parser="pymupdf",
        parser_version="v2",
        pages=[
            ParsePage(page=number, blocks=blocks)
            for number, blocks in pages
        ],
        structure={},
    )
    markdown_v2.attach_markdown_v2(art)
    tbls = extract_tables(art, parse_artifact_id=9, table_v2=True)
    evs = EvidenceBuilder().build(art, tbls).evidence
    opts = IndexOptions(
        preserve_edits=True,
        chunker_version="weknora-chunker-2.0.0",
        protect_spans=True,
    )
    res = chunker.ChunkerV2.build(7, art, evs, tbls, opts, generation="g2")
    return art, res


def test_caption_chunk_carries_table_key_and_caption_of_node_id() -> None:
    figure = block("fig1", "figure content", "figure")
    caption = block(
        "cap1",
        "Table 1. Demo table caption with enough words to avoid merge. "
        "This caption describes the table columns and metrics.",
        "caption",
        table_key="tbl:7:1",
    )
    caption["caption_of_block_id"] = "fig1"
    art, res = _build([(1, [figure, caption])])
    nodes = (art.structure or {}).get("nodes") or []
    fig_node = next(n for n in nodes if n.get("block_id") == "fig1")
    cap_node = next(n for n in nodes if n.get("block_id") == "cap1")
    assert cap_node.get("caption_of_node_id") == fig_node.get("node_id")
    cap_chunk = next(c for c in res.chunks if c.chunk_type == "caption")
    assert cap_chunk.table_key == "tbl:7:1"
    assert cap_chunk.table_number == "1"
    assert cap_chunk.source_locator["table_key"] == "tbl:7:1"
    assert (
        cap_chunk.source_locator.get("caption_of_node_id")
        == fig_node.get("node_id")
    )


def test_caption_chunk_without_relation_keeps_unknown_not_guessed() -> None:
    caption = block(
        "cap1",
        "A caption without any structural relation should not be bound. "
        "It keeps null metadata and no caption_of_node_id.",
        "caption",
    )
    _art, res = _build([(1, [caption])])
    cap_chunk = next(c for c in res.chunks if c.chunk_type == "caption")
    assert cap_chunk.table_key is None
    assert cap_chunk.table_number is None
    assert "caption_of_node_id" not in cap_chunk.source_locator
