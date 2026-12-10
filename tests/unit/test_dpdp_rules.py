from pathlib import Path

import pytest

from regagent.ingest.dpdp_rules import (
    DPDP_RULES_ACT_ID,
    clean_dpdp_rules_pages,
    extract_dpdp_rules_df,
    reflow_clauses,
    split_dpdp_rules_sections,
    strip_gazette_chrome,
)

PDF_PATH = Path(__file__).resolve().parents[2] / "data" / "raw" / "dpdp_rules_2025.pdf"


def test_strip_gazette_chrome_removes_headers_and_footer():
    page = (
        "26  THE GAZETTE OF INDIA : EXTRAORDINARY    [PART II—SEC. 3(i)] \n"
        "6. Reasonable security safeguards. — (1) Keep data safe.\n"
        "[भाग II—खण् ड 3(i)] भारत का रािपत्र : असाधारण  27 \n"
        "Uploaded by Dte. of Printing at Government of India Press\n"
        "and Published by the Controller of Publications, Delhi-110054. \n"
    )
    cleaned = strip_gazette_chrome(page)
    assert "GAZETTE OF INDIA" not in cleaned
    assert "रािपत्र" not in cleaned
    assert "Uploaded by Dte" not in cleaned
    assert cleaned == "6. Reasonable security safeguards. — (1) Keep data safe."


def test_reflow_clauses_joins_wraps_and_keeps_hyphens():
    raw = (
        "4. Registration. — (1) Inform the Consent Manager of such non-\n"
        "adherence under clause (b) of sub-\n"
        "section (2).\n"
        "(a) first item across\n"
        "two lines;\n"
        "(b) second item."
    )
    out = reflow_clauses(raw)
    assert "non-adherence" in out
    assert "sub-section (2)." in out
    assert out.split("\n\n") == [
        "4. Registration. — (1) Inform the Consent Manager of such non-adherence under clause (b) of sub-section (2).",
        "(a) first item across two lines;",
        "(b) second item.",
    ]


def test_split_dpdp_rules_sections_requires_all_23_rules_and_7_schedules():
    sample = clean_dpdp_rules_pages(["1. Short title. — (1) Rules.\nFIRST SCHEDULE\n1. Item."])
    with pytest.raises(ValueError, match="Expected Rules 1..23"):
        split_dpdp_rules_sections(sample)


@pytest.mark.skipif(not PDF_PATH.exists(), reason="DPDP Rules PDF not present locally")
def test_dpdp_rules_pdf_extracts_all_rules_and_schedules():
    df = extract_dpdp_rules_df(PDF_PATH)
    assert len(df) == 31
    assert (df["act_id"] == DPDP_RULES_ACT_ID).all()
    assert df["section_number"].tolist() == (
        ["Preamble"] + [str(i) for i in range(1, 24)] + [f"Schedule {i}" for i in range(1, 8)]
    )
    assert not df["body"].str.contains("GAZETTE OF INDIA|Uploaded by Dte", regex=True).any()
    rule6 = df.loc[df["section_number"] == "6", "body"].iloc[0]
    assert "period of one year" in rule6
    rule8 = df.loc[df["section_number"] == "8", "body"].iloc[0]
    assert "minimum period of one year" in rule8
