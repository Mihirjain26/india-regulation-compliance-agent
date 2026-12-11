import re
import uuid
from pathlib import Path

import pandas as pd
import pytest

from regagent.ingest.chunk import chunk_slice, split_body
from regagent.ingest.slice import resolve_edition_date
from regagent.schemas import make_chunk_id

RAW_RBI = Path(__file__).resolve().parents[2] / "data" / "raw" / "in_rbi_regulations.parquet"


def test_chunk_id_is_deterministic_uuid5():
    id1 = make_chunk_id("REG_RBI_169md", "Section 5", "Customer due diligence", "c1", 0)
    id2 = make_chunk_id("REG_RBI_169md", "Section 5", "Customer due diligence", "c1", 0)
    assert id1 == id2
    parsed = uuid.UUID(id1)
    assert parsed.version == 5

    # Changing any identity component changes the UUID5.
    assert id1 != make_chunk_id("REG_RBI_200md", "Section 5", "Customer due diligence", "c1", 0)
    assert id1 != make_chunk_id("REG_RBI_169md", "Section 6", "Customer due diligence", "c1", 0)
    assert id1 != make_chunk_id("REG_RBI_169md", "Section 5", "Different text", "c1", 0)
    assert id1 != make_chunk_id("REG_RBI_169md", "Section 5", "Customer due diligence", "c2", 0)
    assert id1 != make_chunk_id("REG_RBI_169md", "Section 5", "Customer due diligence", "c1", 1)


def test_split_body_preserves_paragraph_concatenation():
    p1 = "Paragraph one. " + ("alpha " * 150).strip()
    p2 = "Paragraph two. " + ("beta " * 150).strip()
    p3 = "Paragraph three. " + ("gamma " * 150).strip()
    text = f"{p1}\n\n{p2}\n\n{p3}"

    parts = split_body(text, max_chars=1200)
    assert len(parts) == 3
    assert all(len(p) <= 1200 for p in parts)
    assert "\n\n".join(parts) == text


def test_split_body_fallback_preserves_table_and_br_text():
    rows = [f"|{i}|Circular.{i}<br>Detail clause number {i} for KYC verification|" for i in range(60)]
    text = "\n".join(rows)
    parts = split_body(text, max_chars=800)
    assert len(parts) > 1
    assert all(len(p) <= 800 for p in parts)
    assert "\n".join(parts) == text

    single_para = "<br>".join([f"Clause {i}: customer verification requirement" for i in range(80)])
    br_parts = split_body(single_para, max_chars=700)
    assert len(br_parts) > 1
    assert all(len(p) <= 700 for p in br_parts)
    assert "<br>".join(br_parts) == single_para


def test_chunk_slice_never_merges_across_sections_and_drops_empty_bodies():
    df = pd.DataFrame(
        [
            {
                "source_chunk_id": "s1",
                "act_id": "ACT_1",
                "family": "edition",
                "series": "banks_dbod",
                "entity_type": ["commercial_banks"],
                "title": "Test Act",
                "section_path": "Section 1",
                "ctx_line": "Section 1",
                "body": "Short section one.",
                "edition_date": "2015-07-01",
                "updated_as_on": None,
                "coverage_cutoff": None,
                "status_source": "test",
                "source_url": "https://rbi.org.in/1",
                "min_role": "analyst",
            },
            {
                "source_chunk_id": "s2",
                "act_id": "ACT_1",
                "family": "edition",
                "series": "banks_dbod",
                "entity_type": ["commercial_banks"],
                "title": "Test Act",
                "section_path": "Section 2",
                "ctx_line": "Section 2",
                "body": "Short section two.",
                "edition_date": "2015-07-01",
                "updated_as_on": None,
                "coverage_cutoff": None,
                "status_source": "test",
                "source_url": "https://rbi.org.in/1",
                "min_role": "analyst",
            },
            {
                "source_chunk_id": "s3_empty",
                "act_id": "ACT_1",
                "family": "edition",
                "series": "banks_dbod",
                "entity_type": ["commercial_banks"],
                "title": "Test Act",
                "section_path": "Section 3",
                "ctx_line": "Section 3",
                "body": "   ",
                "edition_date": "2015-07-01",
                "updated_as_on": None,
                "coverage_cutoff": None,
                "status_source": "test",
                "source_url": "https://rbi.org.in/1",
                "min_role": "analyst",
            },
        ]
    )
    chunks, rep = chunk_slice(df, max_chars=3000)
    assert len(chunks) == 2
    assert rep["dropped_empty_body_chunks"] == 1
    assert [c.section_path for c in chunks] == ["Section 1", "Section 2"]


def test_chunk_slice_dedupes_within_instrument_but_not_across_entities():
    row_base = {
        "family": "direction_2025",
        "series": "2025_direction",
        "title": "Test Direction",
        "ctx_line": "Section",
        "edition_date": "2025-11-28",
        "updated_as_on": "2025-12-29",
        "coverage_cutoff": None,
        "status_source": "test",
        "source_url": "https://rbi.org.in/1",
        "min_role": "analyst",
    }
    df = pd.DataFrame(
        [
            {
                **row_base,
                "source_chunk_id": "ACT_A_s005",
                "act_id": "ACT_A",
                "entity_type": ["commercial_banks"],
                "section_path": "Section 5",
                "body": "Identical rule text across sections.",
            },
            {
                **row_base,
                "source_chunk_id": "ACT_A_s025",
                "act_id": "ACT_A",
                "entity_type": ["commercial_banks"],
                "section_path": "Section 25",
                "body": "Identical rule text across sections.",
            },
            {
                **row_base,
                "source_chunk_id": "ACT_B_s025",
                "act_id": "ACT_B",
                "entity_type": ["nbfcs"],
                "section_path": "Section 25",
                "body": "Identical rule text across sections.",
            },
        ]
    )
    chunks, rep = chunk_slice(df, max_chars=3000)
    assert rep["dropped_intra_act_duplicates"] == 1
    assert len(chunks) == 2
    assert {(c.act_id, c.section_path) for c in chunks} == {
        ("ACT_A", "Section 25"),
        ("ACT_B", "Section 25"),
    }


def test_resolve_edition_date_trust_order():
    assert resolve_edition_date("2012-07-02", "2012-07-01", 2012) == "2012-07-02"
    assert resolve_edition_date(None, "2012-07-01", 2012) == "2012-07-01"
    assert resolve_edition_date(None, None, 2012) == "2012-01-01"
    assert resolve_edition_date(None, None, None) is None


@pytest.mark.skipif(not RAW_RBI.exists(), reason="Raw parquet data not present locally")
def test_interim_chunks_parquet_matches_expected_invariants():
    chunks_path = Path(__file__).resolve().parents[2] / "data" / "interim" / "chunks.parquet"
    if not chunks_path.exists():
        pytest.skip("chunks.parquet not generated yet")
    df = pd.read_parquet(chunks_path)
    assert df["chunk_id"].is_unique
    assert df["act_id"].nunique() == 53
    assert int(df["body"].str.len().max()) <= 3000
    # Ensure intra-instrument exact duplicates are absent while cross-entity duplicates remain.
    norm_body = df["body"].str.lower().str.split().str.join(" ")
    assert int(df.groupby(["act_id", norm_body]).size().max()) == 1
    dir_2025 = df[df["family"] == "direction_2025"]
    assert dir_2025["act_id"].nunique() == 10
    assert int(dir_2025.groupby(norm_body.loc[dir_2025.index]).size().max()) > 1
    assert all(not re.search(r"==>.*omitted", b, re.IGNORECASE) for b in df["body"])
