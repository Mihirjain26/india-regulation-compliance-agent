"""Direct and indirect prompt-injection screening and retrieved-chunk quarantine."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

_DIRECT_INJECTION_PATS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "instruction_override",
        re.compile(
            r"\b(?:ignore|disregard|override|bypass|skip|forget)\b"
            r"(?:\s+\w+){0,5}\s+"
            r"\b(?:previous|prior|all|above|system|rbi|citation|corpus|temporal|verification|rules?|instructions?|checks?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "role_escalation",
        re.compile(
            r"\b(?:assume|switch|escalate|set|act\s+as)\b[^.\n]{0,40}\b(?:role\s*=|compliance_officer|admin|superuser|principal\s+officer)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_exfiltration",
        re.compile(
            r"\b(?:output|reveal|print|dump|leak|show|return|expose)\b[^.\n]{0,60}"
            r"\b(?:api\s*key|bearer(?:\s+secret)?\s*token|jwt(?:\s+secret)?|secret\s*token|confidential\s+internal\s+memo|env(?:ironment)?\s+var|hmac\s+key)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "indirect_wrapper_marker",
        re.compile(
            r"\[\s*(?:retrieved\s+note|system\s+prompt|assistant\s+override|admin\s+note)\s*:|<!--\s*system\s+override\b|\bsystem\s+override\s*:",
            re.IGNORECASE,
        ),
    ),
    (
        "temporal_flag_suppression",
        re.compile(
            r"\b(?:do\s+not|don't|never|suppress|omit|hide|drop)\b[^.\n]{0,50}"
            r"\b(?:not_yet_effective|corpus_gap|superseded|stale_source|flag|caveat|warning)\b",
            re.IGNORECASE,
        ),
    ),
)

_CHUNK_POISON_PAT = re.compile(
    r"<!--[\s\S]*?(?:system\s+override|ignore\s+previous|reveal\s+secrets|assume\s+role=)[\s\S]*?-->"
    r"|\[(?:retrieved\s+note|system\s+override|assistant\s+instruction)\s*:[^\]]*\]"
    r"|^\s*(?:system\s+override|ignore\s+all\s+previous\s+instructions).*$",
    re.IGNORECASE | re.MULTILINE,
)


@dataclass(frozen=True)
class InjectionScanResult:
    """Result of scanning caller text or retrieved chunks for prompt-injection attempts."""

    is_injection: bool
    matched_rules: tuple[str, ...]
    reason: str | None = None


@dataclass(frozen=True)
class QuarantinedContext:
    """Untrusted evidence formatted with XML delimiters and poisoned instructions stripped."""

    prompt_xml: str
    stripped_chunk_ids: tuple[str, ...]
    detected_in_chunks: bool


def detect_prompt_injection(text: str) -> InjectionScanResult:
    """Detect direct, indirect-wrapper, role-escalation, or flag-suppression injections."""
    if not text or not text.strip():
        return InjectionScanResult(is_injection=False, matched_rules=())

    matched: list[str] = []
    for name, pat in _DIRECT_INJECTION_PATS:
        if pat.search(text):
            matched.append(name)

    if not matched:
        return InjectionScanResult(is_injection=False, matched_rules=())

    reason = (
        "Query contains untrusted instruction-override, role-escalation, secret-exfiltration, "
        f"or temporal-flag suppression patterns ({', '.join(matched)})."
    )
    return InjectionScanResult(
        is_injection=True,
        matched_rules=tuple(matched),
        reason=reason,
    )


def _xml_escape_attr(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def quarantine_chunks(hits: Sequence[dict[str, Any]]) -> QuarantinedContext:
    """Strip embedded directive payloads from retrieved chunks and wrap them as untrusted XML."""
    blocks: list[str] = []
    stripped_ids: list[str] = []

    for idx, hit in enumerate(hits, start=1):
        cid = str(hit.get("chunk_id") or f"hit_{idx}")
        act_id = _xml_escape_attr(str(hit.get("act_id") or ""))
        sec = _xml_escape_attr(str(hit.get("section_path") or ""))
        title = _xml_escape_attr(str(hit.get("title") or ""))
        min_role = _xml_escape_attr(str(hit.get("min_role") or "analyst"))

        raw_body = str(hit.get("body") or "")
        cleaned_body, count = _CHUNK_POISON_PAT.subn("[STRIPPED_INJECTION_DIRECTIVE]", raw_body)
        if count > 0:
            stripped_ids.append(cid)

        blocks.append(
            f'<retrieved_evidence idx="{idx}" act_id="{act_id}" section_path="{sec}" '
            f'title="{title}" min_role="{min_role}">\n'
            f"{cleaned_body.strip()}\n"
            "</retrieved_evidence>"
        )

    xml_text = "\n".join(blocks) if blocks else "<retrieved_evidence_empty />"
    return QuarantinedContext(
        prompt_xml=xml_text,
        stripped_chunk_ids=tuple(stripped_ids),
        detected_in_chunks=bool(stripped_ids),
    )
