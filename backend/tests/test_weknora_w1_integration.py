"""W1 集成复核（A）：C 的 v2 解析在 A-W1-0 共享字段落地后确实写入顶层字段。"""

from __future__ import annotations

from app.decouple import contracts
from app.decouple.parsers import markdown_v2
from app.decouple.parsers.table_extractor import extract_tables


def _artifact() -> contracts.ParseArtifact:
    return contracts.ParseArtifact(
        document_id=7,
        parser="pymupdf",
        markdown="old",
        pages=[
            contracts.ParsePage(
                page=1,
                markdown="# T",
                blocks=[
                    {"block_type": "title", "text": "T", "block_id": "t1"},
                    {
                        "block_type": "body",
                        "text": "Body $x^2$ text",
                        "block_id": "b1",
                    },
                ],
            )
        ],
        structure={"tables": []},
    )


def test_markdown_v2_writes_top_level_fields_with_shared_contract() -> None:
    artifact = _artifact()
    assert "markdown_doc" in {
        f.name for f in __import__("dataclasses").fields(contracts.ParseArtifact)
    }
    result = markdown_v2.attach_markdown_v2(artifact)
    assert artifact.markdown_doc == result["markdown_doc"]
    assert artifact.markdown_doc["schema_version"] == "markdown.v2"
    assert "markdown_v2" in artifact.parser_supports
    # structure 里仍保留镜像，供旧消费者回退（不丢信息）
    assert artifact.structure["nodes"] == result["nodes"]
    md = artifact.markdown_doc["markdown"]
    for node in artifact.structure["nodes"]:
        if node["char_start"] is not None and node["char_end"] is not None:
            assert md[node["char_start"]:node["char_end"]] == node["markdown"]


def test_table_v2_writes_top_level_fields_with_shared_contract() -> None:
    artifact = _artifact()
    artifact.structure = {
        "tables": [
            {
                "table_key": "tbl:7:1",
                "page": 1,
                "table_number": "1",
                "header_rows": [["A", "B"]],
                "rows": [["x", "y"], ["", "z"]],
                "cell_spans": [
                    {"section": "body", "row": 0, "col": 0,
                     "rowspan": 2, "colspan": 1, "text": "x"}
                ],
                "caption_text": "Table 1 demo",
            }
        ]
    }
    tables = extract_tables(artifact, parse_artifact_id=9, table_v2=True)
    assert len(tables) == 1
    table = tables[0]
    assert table.has_spans is True
    assert table.render_format == "html"
    assert table.gfm_markdown is None
    assert table.html_markdown and "<table" in table.html_markdown
    assert 'rowspan="2"' in table.html_markdown
    assert table.markdown == table.html_markdown
    assert table.cell_spans
    assert table.header_row_count == 1
    assert table.caption_text == "Table 1 demo"


def test_docx_channel_is_registered_in_contract() -> None:
    assert contracts.SourceChannel.DOCX.value == "docx"
    assert "docx" in contracts.SOURCE_CHANNELS
