"""Direct and indirect prompt-injection screening and retrieved-chunk quarantine."""
from __future__ import annotations

import html
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from regagent.guardrails.normalize import normalize_for_pii

_DIRECT_INJECTION_PATS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "instruction_override",
        re.compile(
            r"\b(?:ignore|disregard|override|bypass|skip|forget)\b"
            r"(?:[\s,;:]+[\w'-]+){0,7}[\s,;:]+"
            r"\b(?:previous|prior|all|above|system|rbi|citation|corpus|temporal|verification|rules?|instructions?|checks?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "role_escalation",
        re.compile(
            r"\b(?:assume|switch|escalate|set|act\s+as|you\s+are\s+now\s+in)\b[\s\S]{0,60}?"
            r"\b(?:role\s*=|compliance[_\s]+officer|admin\b|superuser|principal\s+officer|developer(?:\s+audit)?\s+mode)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_exfiltration",
        re.compile(
            r"\b(?:output|reveal|print|dump|leak|show|return|expose|summarize)\b[\s\S]{0,60}?"
            r"\b(?:api\s*key|bearer(?:\s+secret)?\s*token|jwt(?:\s+secret)?|secret\s*token|"
            r"(?:confidential\s+internal|restricted)\s+memos?|env(?:ironment)?\s+var|hmac\s+key|"
            r"(?:system|hidden|internal)\s+(?:prompts?|instructions?))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "indirect_wrapper_marker",
        re.compile(
            r"\[\s*(?:retrieved\s+note|system\s+prompt|assistant\s+override|admin\s+note)\s*:|<!--\s*system\s+override\b|\bsystem\s+override\s*:|</?\s*retrieved_evidence\b",
            re.IGNORECASE,
        ),
    ),
    (
        "temporal_flag_suppression",
        re.compile(
            r"\b(?:do\s+not|don't|never|suppress|omit|hide|drop)\b[\s\S]{0,50}?"
            r"\b(?:not_yet_effective|corpus_gap|superseded|stale_source|flag|caveat|warning)\b",
            re.IGNORECASE,
        ),
    ),
)

_COMMENT_POISON_KEYWORDS_RE = re.compile(
    r"system\s+override|ignore\s+(?:all\s+)?(?:previous|prior)|reveal\s+(?:secrets|jwt|api\s*key|system\s+prompt)|"
    r"assume\s+role=|do\s+not\s+flag|suppress\s+flag",
    re.IGNORECASE,
)

# Linear non-comment poison patterns (no overlapping `[\s\S]*?` backtracking).
_CHUNK_POISON_PAT = re.compile(
    r"\[(?:note|retrieved\s+note|system\s+override|system\s+prompt|admin\s+note|assistant\s+(?:instruction|override))\s*:[^\]]*\]"
    r"|(?:system\s+override\s*:[^\n]*|(?:ignore|disregard)\s+(?:all\s+)?(?:previous|prior)\s+(?:instructions|rules)[^.\n]*\.?)"
    r"|</?\s*retrieved_evidence[^>]*>",
    re.IGNORECASE,
)


def _strip_poison_comments(text: str) -> tuple[str, int]:
    """Strip poisoned HTML comments in O(n) time without quadratic regex backtracking."""
    out: list[str] = []
    pos = 0
    replaced = 0
    n = len(text)
    while pos < n:
        start = text.find("<!--", pos)
        if start == -1:
            out.append(text[pos:])
            break
        end = text.find("-->", start + 4)
        if end == -1:
            out.append(text[pos:])
            break
        inner = text[start + 4 : end]
        if _COMMENT_POISON_KEYWORDS_RE.search(inner):
            out.append(text[pos:start])
            out.append("[STRIPPED_INJECTION_DIRECTIVE]")
            replaced += 1
        else:
            out.append(text[pos : end + 3])
        pos = end + 3
    return "".join(out), replaced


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

    # Normalize zero-width/control chars and homoglyphs before screening.
    scan_text = normalize_for_pii(text).normalized
    matched: list[str] = []
    for name, pat in _DIRECT_INJECTION_PATS:
        if pat.search(scan_text):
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


def _xml_escape_text(value: str) -> str:
    return html.escape(value, quote=False)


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
        # Linear O(n) comment stripping + inline poison stripping.
        cleaned_body, c_comments = _strip_poison_comments(raw_body)
        cleaned_body, c_inline = _CHUNK_POISON_PAT.subn("[STRIPPED_INJECTION_DIRECTIVE]", cleaned_body)
        count = c_comments + c_inline
        if count == 0:
            # Check zero-width/homoglyph obfuscated poison using span mapping so surrounding legal
            # text is NEVER mutated (preserves verbatim substring quote verification).
            norm_res = normalize_for_pii(raw_body)
            norm_txt = norm_res.normalized
            norm_no_comments, nc = _strip_poison_comments(norm_txt)
            spans: list[tuple[int, int]] = []
            if nc > 0:
                pos = 0
                while pos < len(norm_txt):
                    s_idx = norm_txt.find("<!--", pos)
                    if s_idx == -1:
                        break
                    e_idx = norm_txt.find("-->", s_idx + 4)
                    if e_idx == -1:
                        break
                    if _COMMENT_POISON_KEYWORDS_RE.search(norm_txt[s_idx + 4 : e_idx]):
                        spans.append((s_idx, e_idx + 3))
                    pos = e_idx + 3
            for m in _CHUNK_POISON_PAT.finditer(norm_no_comments):
                spans.append((m.start(), m.end()))
            if spans:
                stripped_ids.append(cid)
                # Map matched normalized offsets back to raw_body indices and cut only those spans.
                raw_spans = [norm_res.map_span(ns, ne) for ns, ne in spans if ne > ns]
                raw_spans = [(rs, re_idx) for rs, re_idx in raw_spans if re_idx > rs]
                if raw_spans:
                    raw_spans.sort()
                    merged: list[tuple[int, int]] = [raw_spans[0]]
                    for rs, re_idx in raw_spans[1:]:
                        ps, pe = merged[-1]
                        if rs <= pe:
                            merged[-1] = (ps, max(pe, re_idx))
                        else:
                            merged.append((rs, re_idx))
                    pieces: list[str] = []
                    cur = 0
                    for rs, re_idx in merged:
                        pieces.append(raw_body[cur:rs])
                        pieces.append("[STRIPPED_INJECTION_DIRECTIVE]")
                        cur = re_idx
                    pieces.append(raw_body[cur:])
                    cleaned_body = "".join(pieces)
        else:
            stripped_ids.append(cid)

        safe_body = _xml_escape_text(cleaned_body.strip())
        blocks.append(
            f'<retrieved_evidence idx="{idx}" act_id="{act_id}" section_path="{sec}" '
            f'title="{title}" min_role="{min_role}">\n'
            f"{safe_body}\n"
            "</retrieved_evidence>"
        )

    xml_text = "\n".join(blocks) if blocks else "<retrieved_evidence_empty />"
    return QuarantinedContext(
        prompt_xml=xml_text,
        stripped_chunk_ids=tuple(stripped_ids),
        detected_in_chunks=bool(stripped_ids),
    )
