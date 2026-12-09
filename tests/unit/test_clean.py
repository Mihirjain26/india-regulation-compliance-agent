import pandas as pd

from regagent.ingest.clean import (
    clean_body,
    clean_ctx_line,
    clean_regulator,
    drop_duplicate_instruments,
    split_header_body,
)

ACT = "Act: RBI (Banks – KYC) Directions, 2025 (Updated as on December 05, 2025) (Act RBI/DOR/2025-26/316 of 2025) | India | Regulatory | In Force"


def test_normal_two_line_header():
    act, ctx, body = split_header_body(f"{ACT}\nChapter III: X** | Section 30(7): An AIFI shall\n\n(7) Whenever reminders")
    assert act == ACT and ctx.startswith("Chapter III") and body == "(7) Whenever reminders"


def test_header_without_context_line():
    act, ctx, body = split_header_body(f"{ACT}\n\nbody text")
    assert act == ACT and ctx == "" and body == "body text"


def test_no_blank_line_falls_back_without_swallowing_body():
    act, _ctx, body = split_header_body(f"{ACT}\nSection 3: a\nmore text\nand more")
    assert act == ACT and "more text" in body


def test_no_header_and_non_string():
    assert split_header_body("plain text") == ("", "", "plain text")
    assert split_header_body(None) == ("", "", "")


def test_clean_body_removes_noise_keeps_wording():
    raw = "## **K. Disclosures**\n\n**==> picture [41 x 24] intentionally omitted <==**\n\n\n\nText stays."
    out = clean_body(raw)
    assert "picture" not in out and "**" not in out and out.startswith("K. Disclosures")
    assert out.endswith("Text stays.")


def _row(act_id, chunk_id, url="u1", title="T", text=None, year=2025.0):
    return {"act_id": act_id, "chunk_id": chunk_id, "source_url": url, "title": title,
            "text": text or f"{ACT}\nSection 1: a\n\nbody", "year": year}


def test_dedupe_keeps_copy_with_most_chunks():
    df = pd.DataFrame([_row("A", "A1"), _row("B", "B1"), _row("B", "B2"), _row("C", "C1", url="u2")])
    out, dropped = drop_duplicate_instruments(df)
    assert dropped == ["A"] and set(out.act_id) == {"B", "C"}


def test_clean_regulator_year_dates_and_ref():
    df = pd.DataFrame([_row("A", "A1", year=1912.0), _row("B", "B1", url="u2", year=None)])
    out, rep = clean_regulator(df)
    assert out["year"].isna().all()
    assert out["updated_as_on"].iloc[0] == pd.Timestamp("2025-12-05")
    assert out["circular_ref"].iloc[0] == "RBI/DOR/2025-26/316" and out["ref_year"].iloc[0] == 2025
    assert rep["clean_chunks"] == 2 and rep["header_parsed_pct"] == 100.0

def test_clean_ctx_line_strips_markup_footnotes_and_caps_length():
    assert clean_ctx_line("Section 11: Need for Improved Risk Management[103]**") == "Section 11: Need for Improved Risk Management"
    assert clean_ctx_line("Chapter VI: ** | Section 201: General measurement principle") == "Chapter VI: | Section 201: General measurement principle"
    assert len(clean_ctx_line("x" * 3658)) == 300
    assert clean_ctx_line("") == ""