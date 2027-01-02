"""Deterministic rule-based entity and as-of date extraction for query pre-filtering.

No LLM calls; maps common Indian financial-sector aliases (derived from
`configs/slice.yaml`) and explicit temporal qualifiers into structured Qdrant
filter dictionaries while preserving `all_regulated_entities` for cross-cutting
statutes such as DPDP.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

DEFAULT_AS_OF_DATE = "2026-08-26"
DIRECTIONS_EFFECTIVE_DATE = "2025-11-28"

# Ordered longest/most-specific patterns first so narrower bank categories
# (e.g. "small finance bank", "urban co-operative bank") are matched before
# broader phrases, and generic "bank" alone is intentionally excluded.
# Tuple entries are `(pattern, ignore_case)` so ambiguous short acronyms
# (`ARC`, `LAB`, `PB`) require uppercase and avoid false hits on "arc"/"lab".
_ENTITY_ALIAS_RULES: tuple[tuple[str, tuple[tuple[str, bool], ...]], ...] = (
    (
        "small_finance_banks",
        (
            (r"\bsmall\s+finance\s+banks?\b", True),
            (r"\bsfbs?\b", True),
            (r"लघु\s+वित्त\s+बैंक", False),
        ),
    ),
    (
        "payments_banks",
        (
            (r"\bpayments?\s+banks?\b", True),
            (r"\bPBs?\b", False),
            (r"भुगतान\s+बैंक", False),
        ),
    ),
    (
        "local_area_banks",
        (
            (r"\blocal\s+area\s+banks?\b", True),
            (r"\bLABs?\b", False),
        ),
    ),
    (
        "regional_rural_banks",
        (
            (r"\bregional\s+rural\s+banks?\b", True),
            (r"\brrbs?\b", True),
            (r"क्षेत्रीय\s+ग्रामीण\s+बैंक", False),
        ),
    ),
    (
        "urban_cooperative_banks",
        (
            (r"\bprimary\s*\(\s*urban\s*\)\s*co-?op(?:erative)?\s+banks?\b", True),
            (r"\burban\s+co-?operative\s+banks?\b", True),
            (r"\burban\s+co-?op(?:erative)?\s+banks?\b", True),
            (r"\bprimary\s+co-?operative\s+banks?\b", True),
            (r"\bucbs?\b", True),
            (r"शहरी\s+सहकारी\s+बैंक", False),
        ),
    ),
    (
        "rural_cooperative_banks",
        (
            (r"\brural\s+co-?operative\s+banks?\b", True),
            (r"\brural\s+co-?op(?:erative)?\s+banks?\b", True),
            (r"\bstate\s+co-?operative\s+banks?\b", True),
            (r"\b(?:district\s+)?central\s+co-?operative\s+banks?\b", True),
            (r"\bstcbs?\b", True),
            (r"\bdccbs?\b", True),
            (r"\brcbs?\b", True),
            (r"ग्रामीण\s+सहकारी\s+बैंक", False),
        ),
    ),
    (
        "all_india_financial_institutions",
        (
            (r"\ball[- ]india\s+financial\s+institutions?\b", True),
            (r"\baifis?\b", True),
        ),
    ),
    (
        "asset_reconstruction_companies",
        (
            (r"\basset\s+reconstruction\s+compan(?:y|ies)\b", True),
            (r"\bARCs?\b", False),
        ),
    ),
    (
        "nbfcs",
        (
            (r"\bnon[- ]banking\s+financial\s+compan(?:y|ies)\b", True),
            (r"\bnbfcs?\b", True),
            (r"गैर[- ]?बैंकिंग\s+वित्तीय", False),
        ),
    ),
    (
        "authorised_persons",
        (
            (r"\bauthori[sz]ed\s+persons?\b", True),
            (r"\bfull[- ]fledged\s+money\s+changers?\b", True),
            (r"\bffmcs?\b", True),
        ),
    ),
    (
        "commercial_banks",
        (
            (r"\bscheduled\s+commercial\s+banks?\b", True),
            (r"\bcommercial\s+banks?\b", True),
            (r"\bscbs?\b", True),
            (r"\bprivate\s+sector\s+banks?\b", True),
            (r"\bpublic\s+sector\s+banks?\b", True),
            (r"वाणिज्यिक\s+बैंक", False),
        ),
    ),
)

_COMPILED_ENTITY_RULES: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = tuple(
    (
        entity,
        tuple(re.compile(pat, re.IGNORECASE if ic else 0) for pat, ic in pats),
    )
    for entity, pats in _ENTITY_ALIAS_RULES
)

_DPDP_MARKER_RE = re.compile(
    r"\b(?:dpdp|digital\s+personal\s+data\s+protection|data\s+fiduciar(?:y|ies)|data\s+principals?|data\s+protection\s+board|consent\s+managers?)\b",
    re.IGNORECASE,
)

# Strip parenthetical official edition dates such as "(Updated as on December 29, 2025)"
# before extracting `as_of` so citation titles never time-travel queries (AUD-14).
_TITLE_DATE_PAREN_RE = re.compile(
    r"\(\s*(?:updated|amended|consolidated|revised)\s+(?:as\s+(?:on|of)|up\s+to)\s+[^)]+\)"
    r"|\b(?:updated|amended|consolidated|revised)\s+(?:as\s+(?:on|of)|up\s+to)\s+"
    r"(?:(?:january|february|march|april|may|june|july|august|september|october|november|december"
    r"|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\s+\d{1,2},?\s+(?:19|20)\d{2}"
    r"|\d{1,2}(?:st|nd|rd|th)?\s+(?:january|february|march|april|may|june|july|august|september|october|november|december"
    r"|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec),?\s+(?:19|20)\d{2}"
    r"|(?:19|20)\d{2}-\d{2}-\d{2})",
    re.IGNORECASE,
)

_MONTHS = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}
_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))

_TEMPORAL_ISO_RE = re.compile(
    r"\b(?:as\s+of|as\s+on|on|in\s+force\s+(?:on|as\s+of)|effective(?:\s+on)?|during)\s+"
    r"(?P<year>(?:19|20)\d{2})-(?P<month>0[1-9]|1[0-2])-(?P<day>0[1-9]|[12]\d|3[01])\b",
    re.IGNORECASE,
)
_TEMPORAL_INDIAN_NUM_RE = re.compile(
    r"\b(?:as\s+of|as\s+on|on|in\s+force\s+(?:on|as\s+of)|effective(?:\s+on)?)\s+"
    r"(?P<day>0?[1-9]|[12]\d|3[01])[/-](?P<month>0?[1-9]|1[0-2])[/-](?P<year>(?:19|20)\d{2})\b",
    re.IGNORECASE,
)
_TEMPORAL_DMY_RE = re.compile(
    rf"\b(?:as\s+of|as\s+on|on|in\s+force\s+(?:on|as\s+of)|effective(?:\s+on)?)\s+"
    rf"(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<month>{_MONTH_ALT}),?\s+(?P<year>(?:19|20)\d{{2}})\b",
    re.IGNORECASE,
)
_TEMPORAL_MDY_RE = re.compile(
    rf"\b(?:as\s+of|as\s+on|on|in\s+force\s+(?:on|as\s+of)|effective(?:\s+on)?)\s+"
    rf"(?P<month>{_MONTH_ALT})\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<year>(?:19|20)\d{{2}})\b",
    re.IGNORECASE,
)
_TEMPORAL_FY_RE = re.compile(
    r"\bFY\s*(?P<start_year>(?:19|20)\d{2})\s*[-–/]\s*(?P<end_yy>\d{2})\b",
    re.IGNORECASE,
)
_TEMPORAL_MY_RE = re.compile(
    rf"\b(?:as\s+of|as\s+on|by|in|during|in\s+force\s+(?:in|during)|post[- ]?|under\s+the|after\s+the)\s*"
    rf"(?P<month>{_MONTH_ALT}),?\s+(?P<year>(?:19|20)\d{{2}})\b",
    re.IGNORECASE,
)
_PRESENT_DAY_ANCHOR_RE = re.compile(
    r"\b(?:today|currently|at\s+present|right\s+now|still\s+(?:valid|active|in\s+force|applicable))\b",
    re.IGNORECASE,
)
_TEMPORAL_BEFORE_YEAR_RE = re.compile(
    r"\bbefore\s+(?P<year>(?:19|20)\d{2})\b(?!\s*[-–]\s*\d{2}\b)",
    re.IGNORECASE,
)
_TEMPORAL_YEAR_RE = re.compile(
    r"\b(?:as\s+of|as\s+on|in\s+force\s+(?:in|during)|in\s+the\s+year|in|during)\s+"
    r"(?P<year>(?:19|20)\d{2})\b(?!\s*[-–]\s*\d{2}\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ExtractedQueryParams:
    """Extracted query entities, `as_of` date, and ready-to-use Qdrant filters."""

    entities: list[str]
    as_of: str | None
    mentions_dpdp: bool
    filters: dict[str, Any] | None


def extract_entities(query: str) -> list[str]:
    """Return deduplicated canonical `entity_type` IDs matched in `query`."""
    matched: list[str] = []
    for entity_id, patterns in _COMPILED_ENTITY_RULES:
        if any(pat.search(query) for pat in patterns):
            matched.append(entity_id)
    return matched


def extract_as_of(query: str, *, today: date | str | None = None) -> str | None:
    """Extract an explicit `YYYY-MM-DD` query point-in-time date, or `None` if implicit.

    For the current calendar year (e.g. bare `"in 2026"` asked on `2026-12-12`), clamps
    to `min(Dec 31, today)` so present-year queries never emit spurious `future_as_of`.
    """
    from regagent.temporal.graph import parse_as_of, today_ist

    eff_today = parse_as_of(today) if today is not None else today_ist()
    cleaned = _TITLE_DATE_PAREN_RE.sub(" ", query or "")
    for pat, fmt in (
        (_TEMPORAL_ISO_RE, "iso"),
        (_TEMPORAL_INDIAN_NUM_RE, "num_dmy"),
        (_TEMPORAL_DMY_RE, "dmy"),
        (_TEMPORAL_MDY_RE, "mdy"),
    ):
        m = pat.search(cleaned)
        if m:
            y = int(m.group("year"))
            mo = (
                int(m.group("month"))
                if fmt in ("iso", "num_dmy")
                else _MONTHS[m.group("month").lower()]
            )
            d = int(m.group("day"))
            try:
                return date(y, mo, d).isoformat()
            except ValueError:
                continue

    m_fy = _TEMPORAL_FY_RE.search(cleaned)
    if m_fy:
        sy = int(m_fy.group("start_year"))
        end_yy = m_fy.group("end_yy")
        ey = (sy // 100) * 100 + int(end_yy)
        if end_yy == "00" and sy % 100 == 99:
            ey += 100
        if ey == sy + 1:
            return date(ey, 3, 31).isoformat()

    m_my = _TEMPORAL_MY_RE.search(cleaned)
    if m_my:
        matched_prefix = m_my.group(0).lower()
        framed_only = matched_prefix.startswith(("under the", "after the"))
        if not (framed_only and _PRESENT_DAY_ANCHOR_RE.search(cleaned)):
            y = int(m_my.group("year"))
            mo = _MONTHS[m_my.group("month").lower()]
            last_day = calendar.monthrange(y, mo)[1]
            return date(y, mo, last_day).isoformat()

    m_bef = _TEMPORAL_BEFORE_YEAR_RE.search(cleaned)
    if m_bef:
        y = int(m_bef.group("year"))
        return date(y - 1, 12, 31).isoformat()

    m_y = _TEMPORAL_YEAR_RE.search(cleaned)
    if m_y:
        y = int(m_y.group("year"))
        # For pre-2025 Master Circular years ("in 2013"), use mid-year July 1 issue date;
        # for >=2025 years, use Dec 31 clamped to min(Dec 31, today) when y == today.year.
        if y < 2025:
            return date(y, 7, 1).isoformat()
        year_end = date(y, 12, 31)
        if y == eff_today.year and year_end > eff_today:
            return eff_today.isoformat()
        return year_end.isoformat()
    return None


def extract_query_filters(
    query: str,
    *,
    default_as_of: str | None = None,
    today: date | str | None = None,
) -> ExtractedQueryParams:
    """Extract entity + temporal Qdrant filters solely from raw user `query` text."""
    from regagent.temporal.graph import parse_as_of, today_ist

    eff_today = parse_as_of(today) if today is not None else today_ist()
    entities = extract_entities(query)
    explicit_as_of = extract_as_of(query, today=eff_today)
    effective_as_of = explicit_as_of or default_as_of or eff_today.isoformat()
    mentions_dpdp = bool(_DPDP_MARKER_RE.search(query))

    filters: dict[str, Any] = {}
    if entities:
        filters["entity_type"] = [*entities, "all_regulated_entities"]

    if effective_as_of >= DIRECTIONS_EFFECTIVE_DATE:
        filters["exclude_statuses"] = ["withdrawn"]
    else:
        filters["edition_date_lte"] = f"{effective_as_of}T23:59:59Z"

    return ExtractedQueryParams(
        entities=entities,
        as_of=explicit_as_of,
        mentions_dpdp=mentions_dpdp,
        filters=filters or None,
    )
