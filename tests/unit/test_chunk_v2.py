"""Unit tests for v2 hierarchical chunking, table preservation, and parent_only fallback."""
from __future__ import annotations

from regagent.ingest.chunk import (
    build_hierarchical_chunks_v2,
    canonical_body_hash,
    is_repeal_or_saving_text,
    is_table_body,
)
from regagent.schemas import Chunk


def _mk_chunk(
    cid: str,
    src: str,
    body: str,
    *,
    act_id: str = "REG_RBI_169md",
    sec: str = "Section 28",
    ctx: str = "Small Account",
) -> Chunk:
    return Chunk(
        chunk_id=cid,
        source_chunk_id=src,
        act_id=act_id,
        family="direction_2025",
        series="directions_2025",
        entity_type=["commercial_banks"],
        title="Commercial Banks KYC Directions, 2025",
        section_path=sec,
        ctx_line=ctx,
        body=body,
        edition_date="2025-11-28",
        updated_as_on="2025-12-29",
        coverage_cutoff=None,
        status_source="RBI",
        source_url="https://rbi.org.in",
        min_role="analyst",
    )


def test_hierarchical_merges_short_prose_preserves_order_and_links_parent() -> None:
    chunks = [
        _mk_chunk("c3", "REG_RBI_169md_s028_3", "(3) Balance <= Rs 50,000."),
        _mk_chunk("c1", "REG_RBI_169md_s028_1", "(1) Credits <= Rs 1,00,000 in FY."),
        _mk_chunk("c2", "REG_RBI_169md_s028_2", "(2) Withdrawals <= Rs 10,000 in month."),
        _mk_chunk("c4", "REG_RBI_169md_s028_4", "A" * 450),
    ]
    out, rep = build_hierarchical_chunks_v2(chunks, mode="hierarchical", min_child_chars=350, max_child_chars=3000)
    parents = [r for r in out if r.node_type == "parent"]
    children = [r for r in out if r.node_type != "parent"]
    assert len(parents) == 1
    assert len(children) == 2
    assert rep["short_under_400_before"] == 3
    assert rep["short_under_400_after"] == 1  # 3 micro-clauses merged into 1 cohesive clause group
    assert children[0].body.index("(1) Credits") < children[0].body.index("(2) Withdrawals") < children[0].body.index("(3) Balance")
    assert all(c.parent_chunk_id == parents[0].chunk_id for c in children)
    assert children[1].chunk_id == "c4"  # >= min_child_chars keeps exact v1 chunk_id!
    assert parents[0].body.endswith("A" * 450)


def test_tables_are_never_merged_with_prose() -> None:
    tbl = "| Col A | Col B |\n| --- | --- |\n| 1 | Val |"
    assert is_table_body(tbl) is True
    chunks = [
        _mk_chunk("p1", "ACT_s005_1", "Short lead-in text."),
        _mk_chunk("t1", "ACT_s005_2", tbl),
        _mk_chunk("p2", "ACT_s005_3", "Short trailing note."),
    ]
    out, rep = build_hierarchical_chunks_v2(chunks, mode="hierarchical", min_child_chars=350)
    children = [r for r in out if r.node_type != "parent"]
    assert [c.node_type for c in children] == ["child", "table", "child"]
    assert rep["table_nodes"] == 1
    assert children[1].body == tbl


def test_parent_only_mode_preserves_all_v1_child_ids_and_tags_repeal() -> None:
    chunks = [
        _mk_chunk("r1", "REG_RBI_169md_s080_1", "80. With the issue of these Directions, earlier instructions stand repealed.", sec="Section 80", ctx="Repeal and saving"),
        _mk_chunk("r2", "REG_RBI_169md_s080_2", "(2) Anything done under repealed instructions stays valid.", sec="Section 80", ctx="Repeal and saving"),
    ]
    out, rep = build_hierarchical_chunks_v2(chunks, mode="parent_only")
    children = [r for r in out if r.node_type != "parent"]
    assert {c.chunk_id for c in children} == {"r1", "r2"}
    assert rep["parent_nodes"] == 1
    assert rep["repeal_or_saving_children"] == 1
    assert is_repeal_or_saving_text("Section 80", "Repeal and saving", "stand repealed") is True
    assert (
        is_repeal_or_saving_text(
            "Section 6",
            "Chapter XI: Repeal and Other Provisions | Section 6: Regarding exemption",
            "6. Regarding exemption for UAPA asset freezing.",
        )
        is False
    )
    assert canonical_body_hash("Hello   World") == canonical_body_hash("hello world")
