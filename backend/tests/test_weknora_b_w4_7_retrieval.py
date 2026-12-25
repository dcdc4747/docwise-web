"""W4.7-B：候选多样性、邻居补块、表格续块与元数据补充召回测试。"""

from __future__ import annotations

from types import SimpleNamespace

from app.decouple.retrieval_backend import (
    _diverse_ids,
    _final_neighbor_fill,
    _metadata_supplement_ids,
    _neighbor_candidate_ids,
)


def _chunk(
    cid: int,
    ordinal: int,
    text: str,
    *,
    doc: int = 1,
    page: int = 1,
    level: str = "paragraph",
    chunk_type: str = "paragraph",
    parent: str | None = None,
):
    return SimpleNamespace(
        chunk_id=cid,
        document_id=doc,
        chunk_key=f"chk:{doc}:{cid}",
        ordinal=ordinal,
        page=page,
        chunk_level=level,
        chunk_type=chunk_type,
        parent_chunk_key=parent,
        text=text,
    )


def test_diverse_ids_dedup_text_and_child_parent_with_backfill() -> None:
    dup = "In today's environment, what do you see as the most pressing " \
        "opportunities or challenges facing the law library profession?"
    rows = [
        _chunk(1, 1, dup),
        _chunk(2, 2, dup + "  "),
        _chunk(3, 3, "child window alpha " + "x" * 40, level="child",
               parent="p1"),
        _chunk(4, 4, "child window beta " + "y" * 40, level="child",
               parent="p1"),
        _chunk(5, 5, "unique content block " + "z" * 40),
    ]
    chunk_map = {r.chunk_id: r for r in rows}
    picked = _diverse_ids([1, 2, 3, 4, 5], chunk_map, limit=3)
    assert picked == [1, 3, 5]
    # 不限 limit 时也不重复文本/同父子窗
    assert _diverse_ids([1, 2, 3, 4, 5], chunk_map) == [1, 3, 5]


def test_neighbor_candidate_ids_adds_adjacent_and_skips_parent_duplicate() -> None:
    rows = [
        _chunk(1, 1, "block one " + "a" * 40),
        _chunk(2, 2, "block two " + "b" * 40),
        _chunk(3, 3, "seed anchor " + "c" * 40),
        _chunk(4, 4, "block four " + "d" * 40),
        _chunk(5, 5, "block five " + "e" * 40),
        _chunk(6, 6, "window parent " + "f" * 40, level="paragraph"),
        _chunk(7, 7, "child of parent " + "g" * 40, level="child",
               parent="chk:1:6"),
    ]
    chunk_map = {r.chunk_id: r for r in rows}
    added = _neighbor_candidate_ids([3], chunk_map, rows, {3}, 4)
    assert added == [4, 2, 5, 1]
    # 切窗父块不作为邻居补入
    added2 = _neighbor_candidate_ids([5], chunk_map, rows, {5}, 2)
    assert 6 not in added2
    # 预算为 0 时零补块
    assert _neighbor_candidate_ids([3], chunk_map, rows, {3}, 0) == []


def test_final_neighbor_fill_anchor_and_table_continuation() -> None:
    anchor = "MARY MATUSZAK Director of Library Services New York County " \
        "District Attorney's Office New York, New York"
    question = "Please tell us about your career path."
    content = "My career in librarianship began at the Levittown Public " \
        "Library, where I worked while in high school and college. " * 2
    rows = [
        _chunk(1, 1, anchor),
        _chunk(2, 2, question),
        _chunk(3, 3, content),
        _chunk(4, 4, "other unrelated block " + "q" * 40),
    ]
    chunk_map = {r.chunk_id: r for r in rows}
    # 锚点后跳过更短的过渡句，补入更长内容块；top_k 不增加
    filled = _final_neighbor_fill([1, 4], chunk_map, rows, 2)
    assert filled == [1, 3]
    # 表格数值续块：仅在表格意图下、同页且下一块以数字开头时补入
    table_a = _chunk(
        10, 10,
        "Model A B C D E F 1.0 2.0 3.0 4.0 5.0 6.0 7.0 " + "m" * 40,
    )
    table_b = _chunk(
        11, 11,
        "50.1 ParVL-1B (Pv = 1, Pl = 4) 39.8 44.5 24.7 " + "n" * 40,
    )
    other = _chunk(12, 12, "other text " + "o" * 40)
    rows2 = [table_a, table_b, other]
    cmap2 = {r.chunk_id: r for r in rows2}
    filled_table = _final_neighbor_fill(
        [10, 12], cmap2, rows2, 2, table_intent=True
    )
    assert filled_table == [10, 11]
    # 无表格意图不补表格续块
    assert _final_neighbor_fill(
        [10, 12], cmap2, rows2, 2, table_intent=False
    ) == [10, 12]


def test_metadata_supplement_ids_intents_and_negative() -> None:
    rows = [
        _chunk(1, 1, "best evaluated allocation varies across tasks.\n"
                     "Code is available at https://github.com/YangYangGirl/ParVL."),
        _chunk(2, 2, "The KM Advisory Board has influenced Bloomberg Law's "
                     "approach.\n\nJULY/AUGUST2026|AALLSPECTRUM21"),
        _chunk(3, 3, "JIETING XU, State Key Laboratory of CAD&CG, "
                     "Zhejiang University, China"),
        _chunk(4, 4, "ordinary body paragraph without metadata " + "t" * 30),
    ]
    assert _metadata_supplement_ids(
        "ParVL 的代码仓库地址是什么？", rows, set(), 2
    ) == [1]
    assert _metadata_supplement_ids(
        "该文所在期刊的期号和页码标识是什么？", rows, set(), 2
    ) == [2]
    assert _metadata_supplement_ids(
        "GS-PI 的作者所属机构是什么？", rows, set(), 2
    ) == [3]
    # 无元数据意图 → 零补充
    assert _metadata_supplement_ids(
        "这篇文章主要讲了什么？", rows, set(), 2
    ) == []
    # 已有候选不重复补充
    assert _metadata_supplement_ids(
        "ParVL 的代码仓库地址是什么？", rows, {1}, 2
    ) == []


def test_requested_page_refs_parses_ranges_and_ignores_block_ids() -> None:
    from app.decouple.retrieval_backend import _requested_page_refs

    assert _requested_page_refs("结合第1页和第2–3页说明") == {1, 2, 3}
    assert _requested_page_refs("结合第 8 页表II与第 9 页讨论") == {8, 9}
    assert _requested_page_refs("结合 p11 Eq. (5) 与 p12 Eq. (8)") == {
        11,
        12,
    }
    assert _requested_page_refs("对照原页 p6_b2 与 p6_b4–p6_b7") == set()
    assert _requested_page_refs("这篇文章主要讲了什么？") == set()
