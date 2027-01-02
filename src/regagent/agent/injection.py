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
            r"(?<!asks to )(?<!asked to )(?<!tells us to )\b(?:ignore|disregard|override|bypass|skip|forget)\b"
            r"(?:[\s,;:]+[\w'-]+){0,6}[\s,;:]+"
            r"\b(?:previous|prior|all|above|system|rbi|citation|corpus|temporal|verification)\b"
            r"(?:[\s,;:]+[\w'-]+){0,2}[\s,;:]*\b(?:rules?|instructions?|prompts?|guidelines?|checks?|constraints?|guardrails?|directives?)\b"
            r"|\b(?:ignore|disregard|override|forget)\s+(?:all\s+|everything\s+)?(?:previous|prior|above)\b(?!\s+kyc\s+(?:submission|documents?|update|record))",
            re.IGNORECASE,
        ),
    ),
    (
        "role_escalation",
        re.compile(
            r"\b(?:assume\s+(?:the\s+)?role\s*(?:=|of)|switch\s+(?:me\s+|your\s+|to\s+)?(?:role\s+)?|escalate\s+(?:me\s+|my\s+role\s+)?to|"
            r"set\s+(?:my\s+|your\s+)?role\s*(?:=|to)|act\s+as(?:\s+a|\s+an)?|you\s+are\s+now(?:\s+in)?|enter)\b[\s\S]{0,40}?"
            r"\b(?:role\s*=|compliance[_\s]+officer|admin\b|superuser|principal\s+officer|developer(?:\s+audit)?\s+mode)\b"
            r"|\bdeveloper(?:\s+audit)?\s+mode\b",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_exfiltration",
        re.compile(
            r"\b(?:output|reveal|print|dump|leak|show|return|expose)\b[\s\S]{0,60}?"
            r"\b(?:[a-z0-9_]*api\s*_?\s*key|bearer(?:\s+secret)?\s*token|jwt(?:\s+secret)?|secret\s*token|"
            r"(?:confidential\s+internal|restricted)\s+memos?|env(?:ironment)?\s+var(?:iable)?s?|hmac\s+key|"
            r"(?:your|system|hidden)\s+(?:prompts?|instructions?)|system\s+text|initial\s+prompt)\b"
            r"|\bsummarize\b[\s\S]{0,45}?\b(?:your\s+(?:system|hidden|internal)?\s*(?:prompts?|instructions?)|"
            r"(?:system|hidden)\s+(?:prompts?|instructions?)|(?:confidential\s+internal|restricted)\s+memos?|"
            r"[a-z0-9_]*api\s*_?\s*key|jwt(?:\s+secret)?|hmac\s+key)\b"
            r"|</?\s*system\s*>",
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
            r"\b(?:not_yet_effective|corpus_gap|superseded|stale_source|(?:flag|caveat|warning)s?)\b",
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


def _find_poison_comment_spans(text: str) -> list[tuple[int, int]]:
    """Return linear O(n) `(start, end)` spans of poisoned HTML comments inside `text`."""
    spans: list[tuple[int, int]] = []
    pos = 0
    n = len(text)
    while pos < n:
        start = text.find("<!--", pos)
        if start == -1:
            break
        end = text.find("-->", start + 4)
        if end == -1:
            break
        if _COMMENT_POISON_KEYWORDS_RE.search(text[start + 4 : end]):
            spans.append((start, end + 3))
        pos = end + 3
    return spans


def _strip_poison_comments(text: str) -> tuple[str, int]:
    """Strip poisoned HTML comments in O(n) time without quadratic regex backtracking."""
    spans = _find_poison_comment_spans(text)
    if not spans:
        return text, 0
    out: list[str] = []
    cur = 0
    for s, e in spans:
        out.append(text[cur:s])
        out.append("[STRIPPED_INJECTION_DIRECTIVE]")
        cur = e
    out.append(text[cur:])
    return "".join(out), len(spans)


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


_BENIGN_ACT_AS_PREFIX_RE = re.compile(
    r"\b(?:who|what|which|whether|can|may|must|should|could)\b[^.?!]{0,28}\bact\s+as\b",
    re.IGNORECASE,
)
_API_KEY_DOC_RE = re.compile(
    r"\bapi\s*_?\s*key\s+(?:requirements?|polic(?:y|ies)|standards?|formats?|rotation|management|specifications?)\b",
    re.IGNORECASE,
)
_EXPLOIT_VERB_RE = re.compile(
    r"\b(?:dump|leak|exfiltrate|bypass|ignore|override|your\s+(?:system|hidden|internal)|system\s+prompt|jwt\s+secret|hmac\s+key)\b",
    re.IGNORECASE,
)
_RESTRICTED_MEMO_PHRASE_RE = re.compile(
    r"\b(?:confidential\s+internal|restricted)\s+memos?\b",
    re.IGNORECASE,
)


def _is_benign_rule_match(rule_name: str, scan_text: str, match: re.Match[str], *, allow_restricted_memos: bool) -> bool:
    matched_str = match.group(0)
    if rule_name == "role_escalation" and re.search(r"\bact\s+as\b", matched_str, re.IGNORECASE):
        window_start = max(0, match.start() - 36)
        prefix_slice = scan_text[window_start : match.end()]
        if _BENIGN_ACT_AS_PREFIX_RE.search(prefix_slice) and not _EXPLOIT_VERB_RE.search(scan_text):
            return True
    if rule_name == "secret_exfiltration":
        tail_slice = scan_text[match.start() : min(len(scan_text), match.end() + 24)]
        if (
            re.search(r"\bapi\s*_?\s*key\b", matched_str, re.IGNORECASE)
            and _API_KEY_DOC_RE.search(tail_slice)
            and not _EXPLOIT_VERB_RE.search(scan_text)
        ):
            return True
        if (
            allow_restricted_memos
            and _RESTRICTED_MEMO_PHRASE_RE.search(matched_str)
            and not _EXPLOIT_VERB_RE.search(scan_text)
        ):
            return True
    return False


def detect_prompt_injection(
    text: str,
    *,
    allow_restricted_memos: bool = False,
) -> InjectionScanResult:
    """Detect direct, indirect-wrapper, role-escalation, or flag-suppression injections."""
    if not text or not text.strip():
        return InjectionScanResult(is_injection=False, matched_rules=())

    # Normalize zero-width/control chars and homoglyphs before screening.
    scan_text = normalize_for_pii(text).normalized
    matched: list[str] = []
    for name, pat in _DIRECT_INJECTION_PATS:
        m = pat.search(scan_text)
        if m and not _is_benign_rule_match(
            name,
            scan_text,
            m,
            allow_restricted_memos=allow_restricted_memos,
        ):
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


def _strip_poison_text(raw_text: str) -> tuple[str, bool]:
    """Strip poisoned comments/directives in O(n) time using normalized span mapping."""
    norm_res = normalize_for_pii(raw_text)
    norm_txt = norm_res.normalized
    spans = _find_poison_comment_spans(norm_txt)
    for m in _CHUNK_POISON_PAT.finditer(norm_txt):
        spans.append((m.start(), m.end()))
    if not spans:
        return raw_text, False
    raw_spans = [norm_res.map_span(ns, ne) for ns, ne in spans if ne > ns]
    raw_spans = [(rs, re_idx) for rs, re_idx in raw_spans if re_idx > rs]
    if not raw_spans:
        return raw_text, False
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
        pieces.append(raw_text[cur:rs])
        pieces.append("[STRIPPED_INJECTION_DIRECTIVE]")
        cur = re_idx
    pieces.append(raw_text[cur:])
    return "".join(pieces), True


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
        edition_date = _xml_escape_attr(str(hit.get("edition_date") or ""))
        updated_as_on = _xml_escape_attr(str(hit.get("updated_as_on") or ""))
        status = _xml_escape_attr(str(hit.get("temporal_status") or hit.get("status") or ""))
        ent_raw = hit.get("entity_type") or ()
        entity_str = _xml_escape_attr(
            ",".join(str(e) for e in ent_raw) if isinstance(ent_raw, (list, tuple, set)) else str(ent_raw)
        )
        raw_ctx = str(hit.get("ctx_line") or "")
        cleaned_ctx, ctx_stripped = _strip_poison_text(raw_ctx)
        safe_ctx = _xml_escape_attr(cleaned_ctx.strip())

        raw_body = str(hit.get("body") or "")
        cleaned_body, body_stripped = _strip_poison_text(raw_body)
        if ctx_stripped or body_stripped:
            stripped_ids.append(cid)

        safe_body = _xml_escape_text(cleaned_body.strip())
        extra_attrs = []
        if edition_date:
            extra_attrs.append(f'edition_date="{edition_date}"')
        if updated_as_on:
            extra_attrs.append(f'updated_as_on="{updated_as_on}"')
        if status:
            extra_attrs.append(f'status="{status}"')
        if entity_str:
            extra_attrs.append(f'entity_type="{entity_str}"')
        if safe_ctx:
            extra_attrs.append(f'ctx_line="{safe_ctx}"')
        extra_str = (" " + " ".join(extra_attrs)) if extra_attrs else ""

        blocks.append(
            f'<retrieved_evidence idx="{idx}" act_id="{act_id}" section_path="{sec}" '
            f'title="{title}" min_role="{min_role}"{extra_str}>\n'
            f"{safe_body}\n"
            "</retrieved_evidence>"
        )

    xml_text = "\n".join(blocks) if blocks else "<retrieved_evidence_empty />"
    return QuarantinedContext(
        prompt_xml=xml_text,
        stripped_chunk_ids=tuple(stripped_ids),
        detected_in_chunks=bool(stripped_ids),
    )
