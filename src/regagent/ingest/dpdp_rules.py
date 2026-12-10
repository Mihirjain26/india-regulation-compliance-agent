"""Extract and clean the Digital Personal Data Protection Rules, 2025 PDF."""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
import pypdf

DPDP_RULES_ACT_ID = "IN_MEITY_DPDP_RULES_2025"
DPDP_RULES_TITLE = "Digital Personal Data Protection Rules, 2025"
DPDP_RULES_EDITION_DATE = "2025-11-13"
DPDP_RULES_GAZETTE_REF = "G.S.R. 846(E)"
DPDP_RULES_STATUS_SOURCE = (
    "Gazette of India Extraordinary, Part II, Sec. 3(i), G.S.R. 846(E) (2025-11-13)"
)
DPDP_RULES_SOURCE_URL = (
    "https://www.meity.gov.in/documents/act-and-policies/"
    "digital-personal-data-protection-rules-2025-gDOxUjMtQWa"
)

_EN_HEADER = re.compile(
    r"^\s*\d+\s+THE GAZETTE OF INDIA\s*:\s*EXTRAORDINARY\s*\[PART II[—-]SEC\.\s*3\(i\)\]\s*$",
    re.MULTILINE,
)
_HI_HEADER = re.compile(
    r"^\s*\[भाग\s*II[—-]खण्\s*ड\s*3\(i\)\]\s*भारत\s*का\s*रा[जि]पत्र\s*:\s*असाधारण\s*\d+\s*$",
    re.MULTILINE,
)
_PRINTER_FOOTER = re.compile(
    r"^\s*(?:Uploaded by Dte\. of Printing.*|and Published by the Controller of Publications.*)\s*$",
    re.MULTILINE,
)

# Lines that start a distinct clause, heading, table item, or note and should begin a new paragraph.
_PARA_START = re.compile(
    r"^(?:"
    r"\(\d{1,2}\)\s"
    r"|\([a-z]{1,2}\)\s"
    r"|\([ivx]{1,4}\)\s"
    r"|\d{1,2}\.\s*[A-Za-z]"
    r"|(?:FIRST|SECOND|THIRD|FOURTH|FIFTH|SIXTH|SEVENTH)\s+SCHEDULE\b"
    r"|PART\s+[AB]\b"
    r"|\[See\s+rule"
    r"|Illustration\."
    r"|Case\s+\d+\s*:"
    r"|Note\s*:"
    r"|MINISTRY OF ELECTRONICS"
    r"|NOTIFICATION\b"
    r"|New Delhi,"
    r"|G\.S\.R\.\s*846\(E\)"
    r"|And whereas\b"
    r"|Now,\s*therefore\b"
    r"|\[F\.\s*No\."
    r"|AJIT KUMAR"
    r"|S\.\s*No\."
    r")"
)

_SCHEDULE_ORDINALS = [
    ("FIRST SCHEDULE", "1"),
    ("SECOND SCHEDULE", "2"),
    ("THIRD SCHEDULE", "3"),
    ("FOURTH SCHEDULE", "4"),
    ("FIFTH SCHEDULE", "5"),
    ("SIXTH SCHEDULE", "6"),
    ("SEVENTH SCHEDULE", "7"),
]

_RULE_START = re.compile(r"^(\d{1,2})\.\s*(.+?)(?:\s*[.—–-]+\s*|\Z)")


def strip_gazette_chrome(page_text: str) -> str:
    """Remove Gazette running headers, printer footer, and trailing line spaces."""
    text = _EN_HEADER.sub("", page_text)
    text = _HI_HEADER.sub("", text)
    text = _PRINTER_FOOTER.sub("", text)
    lines = [line.rstrip() for line in text.splitlines()]
    # Drop leading/trailing empty lines created by stripped chrome.
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def reflow_clauses(text: str) -> str:
    """Join visual PDF line wraps inside clauses while keeping paragraph breaks between clauses."""
    # Preserve real hyphens broken across PDF lines (e.g. non-\nadherence, sub-\nsection).
    text = re.sub(r"(\w+)-\s*\n\s*(\w+)", r"\1-\2", text)
    paragraphs: list[str] = []
    current: list[str] = []
    for raw_line in text.splitlines():
        line = re.sub(r"[ \t]+", " ", raw_line).strip()
        if not line:
            if current:
                paragraphs.append(" ".join(current))
                current = []
            continue
        if _PARA_START.match(line) and current:
            paragraphs.append(" ".join(current))
            current = [line]
        else:
            current.append(line)
    if current:
        paragraphs.append(" ".join(current))
    return "\n\n".join(paragraphs).strip()


def _extract_rule_title(para: str) -> str:
    """Return the short title from a Rule's opening paragraph."""
    # Split before the em-dash / en-dash introducing the rule body, e.g.
    # "6. Reasonable security safeguards. — (1) ..."
    head = re.split(r"\s*[—–]\s*", para, maxsplit=1)[0]
    head = re.sub(r"^\d{1,2}\.\s*", "", head).strip().rstrip(".")
    return head


def _split_rules_block(rules_text: str) -> list[dict]:
    """Split the pre-Schedule text into Preamble + Rules 1..23 in strict numeric order."""
    paras = [p for p in rules_text.split("\n\n") if p.strip()]
    expected_num = 1
    rule_indices: list[tuple[int, int]] = []
    for idx, para in enumerate(paras):
        m = re.match(rf"^{expected_num}\.\s*[A-Za-z]", para)
        if m:
            rule_indices.append((expected_num, idx))
            expected_num += 1
    if expected_num != 24:
        raise ValueError(f"Expected Rules 1..23, stopped before Rule {expected_num}")

    sections: list[dict] = []
    first_rule_idx = rule_indices[0][1]
    if first_rule_idx > 0:
        sections.append(
            {
                "section_key": "b000",
                "section_number": "Preamble",
                "section_title": "Notification Preamble (G.S.R. 846(E))",
                "body": "\n\n".join(paras[:first_rule_idx]),
            }
        )

    for i, (rule_num, start_idx) in enumerate(rule_indices):
        end_idx = rule_indices[i + 1][1] if i + 1 < len(rule_indices) else len(paras)
        rule_paras = paras[start_idx:end_idx]
        title = _extract_rule_title(rule_paras[0])
        sections.append(
            {
                "section_key": f"r{rule_num:03d}",
                "section_number": str(rule_num),
                "section_title": title,
                "body": "\n\n".join(rule_paras),
            }
        )
    return sections


_SCHEDULE_TITLES = {
    "1": "First Schedule — Conditions and Obligations of Consent Manager",
    "2": "Second Schedule — Standards for Processing by State and Instrumentalities",
    "3": "Third Schedule — Time Period for Erasure of Personal Data",
    "4": "Fourth Schedule — Exemptions from Certain Child Data Obligations",
    "5": "Fifth Schedule — Terms and Conditions of Service of Chairperson and Members",
    "6": "Sixth Schedule — Terms and Conditions of Service of Board Officers and Employees",
    "7": "Seventh Schedule — Purposes for Calling Information and One-Year Retention",
}


def _split_schedules_block(sched_text: str) -> list[dict]:
    """Split from FIRST SCHEDULE onward into the 7 Schedules."""
    paras = [p for p in sched_text.split("\n\n") if p.strip()]
    sched_starts: list[tuple[str, str, int]] = []
    for idx, para in enumerate(paras):
        for label, num in _SCHEDULE_ORDINALS:
            if para == label or para.startswith((f"{label}\n", f"{label} ")):
                sched_starts.append((label, num, idx))
                break

    if len(sched_starts) != 7:
        found = [x[0] for x in sched_starts]
        raise ValueError(f"Expected 7 schedules, found {len(sched_starts)}: {found}")

    sections: list[dict] = []
    for i, (_label, num, start_idx) in enumerate(sched_starts):
        end_idx = sched_starts[i + 1][2] if i + 1 < len(sched_starts) else len(paras)
        sched_paras = paras[start_idx:end_idx]
        sections.append(
            {
                "section_key": f"sch{num}",
                "section_number": f"Schedule {num}",
                "section_title": _SCHEDULE_TITLES[num],
                "body": "\n\n".join(sched_paras),
            }
        )
    return sections


def split_dpdp_rules_sections(cleaned_text: str) -> list[dict]:
    """Split cleaned DPDP Rules 2025 text into Preamble, Rules 1..23, and Schedules 1..7."""
    marker = "FIRST SCHEDULE"
    pos = cleaned_text.find(marker)
    if pos == -1:
        raise ValueError("Could not locate 'FIRST SCHEDULE' in cleaned text")
    rules_block = cleaned_text[:pos].strip()
    sched_block = cleaned_text[pos:].strip()
    return _split_rules_block(rules_block) + _split_schedules_block(sched_block)


def clean_dpdp_rules_pages(page_texts: list[str]) -> str:
    """Strip Gazette chrome from each page and reflow clauses across page breaks."""
    stripped = [strip_gazette_chrome(p) for p in page_texts if p and p.strip()]
    joined = "\n".join(stripped)
    return reflow_clauses(joined)


def extract_dpdp_rules_df(pdf_path: Path = Path("data/raw/dpdp_rules_2025.pdf")) -> pd.DataFrame:
    """Extract, clean, and structure DPDP Rules 2025 into a section-level DataFrame."""
    reader = pypdf.PdfReader(str(pdf_path))
    page_texts = [page.extract_text() or "" for page in reader.pages]
    cleaned_text = clean_dpdp_rules_pages(page_texts)
    sections = split_dpdp_rules_sections(cleaned_text)

    rows = []
    for sec in sections:
        sec_num = sec["section_number"]
        prefix = "Rule " if sec_num.isdigit() else ""
        ctx_line = f"{prefix}{sec_num}: {sec['section_title']}"[:300]
        rows.append(
            {
                "act_id": DPDP_RULES_ACT_ID,
                "chunk_id": f"{DPDP_RULES_ACT_ID}_{sec['section_key']}",
                "title": DPDP_RULES_TITLE,
                "family": "statute",
                "series": "dpdp",
                "entity_type": "all_regulated_entities",
                "section_number": sec_num,
                "section_title": sec["section_title"],
                "ctx_line": ctx_line,
                "body": sec["body"],
                "edition_date": DPDP_RULES_EDITION_DATE,
                "coverage_cutoff": None,
                "gazette_ref": DPDP_RULES_GAZETTE_REF,
                "status_source": DPDP_RULES_STATUS_SOURCE,
                "source_url": DPDP_RULES_SOURCE_URL,
                "min_role": "analyst",
            }
        )
    return pd.DataFrame(rows)


def save_cleaned_dpdp_rules(
    pdf_path: Path = Path("data/raw/dpdp_rules_2025.pdf"),
    out_path: Path = Path("data/interim/dpdp_rules_2025.parquet"),
) -> tuple[pd.DataFrame, dict]:
    """Extract, clean, save `data/interim/dpdp_rules_2025.parquet`, and return (df, report)."""
    df = extract_dpdp_rules_df(pdf_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out_path, index=False)
    lengths = df["body"].str.len()
    report = {
        "sections": len(df),
        "rules": int(df["section_number"].str.isdigit().sum()),
        "schedules": int(df["section_number"].str.startswith("Schedule ").sum()),
        "total_chars": int(lengths.sum()),
        "max_section_chars": int(lengths.max()),
        "over_3000_chars": int((lengths > 3000).sum()),
        "out_path": str(out_path),
    }
    return df, report


if __name__ == "__main__":
    _, rep = save_cleaned_dpdp_rules()
    print(rep)
