"""Deterministic citation quote verifier, out-of-scope gate, and verdict/flag adjudicator."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from regagent.schemas import FlagType, Verdict
from regagent.temporal.check import TemporalCheckResult

# Out-of-scope RBI domains documented in slice audits (una_01..una_06).
# Cross-statute regulators (`FEMA`, `SEBI`, `Companies Act`) are only treated as out-of-scope
# when the question is NOT anchored in KYC/AML/PMLA/CKYCR/authorised-person obligations (AUD-18).
_OUT_OF_SCOPE_DOMAIN_PAT = re.compile(
    r"\b(?:"
    r"digital\s+lending\s+directions?|lending\s+service\s+provider|first\s+loss\s+default\s+guarantee|fldg"
    r"|outsourcing\s+of\s+information\s+technology|it\s+outsourcing"
    r"|liberalised\s+remittance|lrs\s+limit"
    r"|rtgs\s+settlement\s+window|neft\s+batch"
    r"|basel\s+iii|capital\s+adequacy\s+ratio|crar|slr|crr\b"
    r"|irdai\b|cgst\b|gst\s+rules"
    r")\b",
    re.IGNORECASE,
)
_CROSS_STATUTE_REG_PAT = re.compile(
    r"\b(?:fema|sebi|companies\s+act|upi\s+transaction\s+limit|virtual\s+digital\s+asset|cryptocurrenc(?:y|ies)|crypto)\b",
    re.IGNORECASE,
)
_IN_SCOPE_KYC_ANCHOR_PAT = re.compile(
    r"\b(?:kyc|v-?cip|ckycr|ckyc|pmla|aml|ovd|periodic\s+updation|authori[sz]ed\s+persons?|ffmc|cdd|edd|dpdp)\b",
    re.IGNORECASE,
)


_TYPO_TRANS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u200b": "",
        "\u200c": "",
        "\u200d": "",
        "\u200e": "",
        "\u200f": "",
        "\ufeff": "",
    }
)
_MIN_QUOTE_CHARS = 15
_MD_ITALIC_PHRASE_PAT = re.compile(
    r"(?<![A-Za-z0-9_])_([A-Za-z0-9](?:[A-Za-z0-9 ,.;:()'/-]{0,80}?[A-Za-z0-9])?)_(?![A-Za-z0-9_])"
)


def _norm_ws(text: str) -> str:
    cleaned = _MD_ITALIC_PHRASE_PAT.sub(r"\1", text.translate(_TYPO_TRANS))
    return " ".join(cleaned.lower().split())


@dataclass(frozen=True)
class VerifiedQuote:
    """One verified verbatim quote matched directly inside a retrieved regulatory chunk."""

    act_id: str
    section_path: str
    chunk_id: str
    quote: str
    title: str


@dataclass(frozen=True)
class VerificationOutcome:
    """Post-synthesis verification outcome enforcing quote provenance, flags, and refusal gates."""

    verdict: Verdict
    flags: tuple[FlagType, ...]
    answer: str
    verified_quotes: tuple[VerifiedQuote, ...]
    rejected_quotes: tuple[dict[str, str], ...]
    gate_reason: str | None = None


def check_out_of_scope_query(query: str) -> str | None:
    """Detect non-KYC/non-DPDP RBI domains intentionally omitted from canonical corpus slice."""
    m = _OUT_OF_SCOPE_DOMAIN_PAT.search(query)
    if m:
        return (
            f"Query targets '{m.group(0)}', which lies outside the canonical 51-instrument RBI KYC "
            "and DPDP Act/Rules slice (`configs/slice.yaml`)."
        )
    m_reg = _CROSS_STATUTE_REG_PAT.search(query)
    if m_reg and not _IN_SCOPE_KYC_ANCHOR_PAT.search(query):
        return (
            f"Query targets '{m_reg.group(0)}' outside KYC/AML/DPDP scope, which lies outside the "
            "canonical 51-instrument RBI KYC and DPDP Act/Rules slice (`configs/slice.yaml`)."
        )
    return None


def verify_quotes_against_hits(
    proposed_quotes: Sequence[dict[str, Any]],
    kept_hits: Sequence[dict[str, Any]],
) -> tuple[list[VerifiedQuote], list[dict[str, str]]]:
    """Verify each proposed `{act_id, section_path, quote}` is an exact normalized substring."""
    verified: list[VerifiedQuote] = []
    rejected: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()

    for q_item in proposed_quotes:
        if not isinstance(q_item, dict):
            rejected.append({"act_id": "", "section_path": "", "quote": str(q_item)[:80], "reason": "invalid_quote_entry"})
            continue
        act_id = str(q_item.get("act_id") or "").strip()
        sec_path = str(q_item.get("section_path") or "").strip()
        quote = str(q_item.get("quote") or "").strip()
        norm_quote = _norm_ws(quote)
        if not act_id:
            rejected.append({"act_id": "", "section_path": sec_path, "quote": quote, "reason": "missing_act_id"})
            continue
        if not sec_path:
            rejected.append({"act_id": act_id, "section_path": "", "quote": quote, "reason": "missing_section_path"})
            continue
        if len(norm_quote) < _MIN_QUOTE_CHARS:
            rejected.append({"act_id": act_id, "section_path": sec_path, "quote": quote, "reason": "quote_too_short"})
            continue

        matched_hit: dict[str, Any] | None = None
        norm_sec = _norm_ws(sec_path)
        for hit in kept_hits:
            h_act = str(hit.get("act_id") or "").strip()
            h_sec = str(hit.get("section_path") or "").strip()
            if h_act != act_id or _norm_ws(h_sec) != norm_sec:
                continue
            # Match strictly against the evidence body (not unstripped ctx_line seam).
            body_text = str(hit.get("quarantined_body") if "quarantined_body" in hit else (hit.get("body") or ""))
            hay = _norm_ws(body_text)
            if norm_quote in hay:
                matched_hit = hit
                break

        if matched_hit is None:
            rejected.append(
                {"act_id": act_id, "section_path": sec_path, "quote": quote, "reason": "substring_not_found_in_kept_hits"}
            )
            continue

        resolved_act = str(matched_hit.get("act_id") or act_id)
        resolved_sec = str(matched_hit.get("section_path") or sec_path)
        key = (resolved_act, resolved_sec, norm_quote)
        if key in seen:
            continue
        seen.add(key)
        verified.append(
            VerifiedQuote(
                act_id=resolved_act,
                section_path=resolved_sec,
                chunk_id=str(matched_hit.get("chunk_id") or ""),
                quote=quote,
                title=str(matched_hit.get("title") or ""),
            )
        )

    return verified, rejected


def _union_flags(
    temporal: TemporalCheckResult,
    extra_flags: Sequence[FlagType] = (),
) -> tuple[FlagType, ...]:
    ordered: list[FlagType] = []
    for flag in [*temporal.flags, *extra_flags]:
        if flag not in ordered:
            ordered.append(flag)
    return tuple(ordered)


def adjudicate_response(
    *,
    query: str,
    draft_verdict: Verdict,
    draft_answer: str,
    proposed_quotes: Sequence[dict[str, Any]],
    kept_hits: Sequence[dict[str, Any]],
    temporal: TemporalCheckResult,
    extra_flags: Sequence[FlagType] = (),
) -> VerificationOutcome:
    """Enforce deterministic verdict, quote grounding, out-of-scope refusal, and flag retention."""
    final_flags = _union_flags(temporal, extra_flags)

    # 1. Hard deterministic temporal refusal (e.g., 2016-2025 gap or unmapped 2025 entity direction).
    if temporal.recommended_verdict == "refuse":
        err_conflict = next((c for c in temporal.conflicts if c.severity == "error"), None)
        chosen_conflict = err_conflict or (temporal.conflicts[0] if temporal.conflicts else None)
        msg = (
            chosen_conflict.message
            if chosen_conflict is not None
            else "Requested point-in-time regulatory rules fall outside verified corpus coverage."
        )
        return VerificationOutcome(
            verdict="refuse",
            flags=final_flags,
            answer=f"Unable to answer reliably: {msg}",
            verified_quotes=(),
            rejected_quotes=(),
            gate_reason="temporal_coverage_gap",
        )

    # 2. Explicit out-of-scope regulatory domains (e.g. Digital Lending, FEMA, CRAR).
    oos_reason = check_out_of_scope_query(query)
    if oos_reason is not None:
        return VerificationOutcome(
            verdict="refuse",
            flags=final_flags,
            answer=f"Out of scope for this KYC/DPDP compliance corpus: {oos_reason}",
            verified_quotes=(),
            rejected_quotes=(),
            gate_reason="out_of_scope_domain",
        )

    # 3. Clarify verdict preserves ambiguity prompt cleanly without fabricated citations.
    if draft_verdict == "clarify":
        return VerificationOutcome(
            verdict="clarify",
            flags=final_flags,
            answer=draft_answer.strip() or "Please specify which RBI regulated entity category applies.",
            verified_quotes=(),
            rejected_quotes=(),
            gate_reason=None,
        )

    # 4. Refusal from model (e.g., insufficient retrieved evidence) stays refuse.
    if draft_verdict == "refuse" or not kept_hits:
        return VerificationOutcome(
            verdict="refuse",
            flags=final_flags,
            answer=draft_answer.strip()
            or "Insufficient verified evidence in the indexed KYC/DPDP corpus to answer.",
            verified_quotes=(),
            rejected_quotes=(),
            gate_reason="insufficient_evidence",
        )

    # 5. Grounding gate: `answer` requires at least one substring-verified quote in kept_hits.
    verified_quotes, rejected_quotes = verify_quotes_against_hits(proposed_quotes, kept_hits)
    if not verified_quotes:
        return VerificationOutcome(
            verdict="refuse",
            flags=final_flags,
            answer=(
                "Unable to emit an unverified regulatory answer: proposed citations could not be "
                "substring-verified against the authorized retrieved provisions."
            ),
            verified_quotes=(),
            rejected_quotes=tuple(rejected_quotes),
            gate_reason="quote_verification_failed",
        )

    # Ensure mandatory temporal/commencement caveats cannot be stripped by the model.
    answer_text = draft_answer.strip()
    low_ans = answer_text.lower()
    if "not_yet_effective" in final_flags and not any(
        phrase in low_ans for phrase in ("not yet effective", "not yet in force", "commences", "commence")
    ):
        future_provs = [p for p in temporal.dpdp_provisions if not p.in_force]
        if future_provs:
            earliest_fut = min(future_provs, key=lambda p: p.effective_date)
            qual = "on or about " if earliest_fut.approximate else ""
            date_note = f"{qual}{earliest_fut.effective_date.isoformat()}"
        else:
            date_note = "a later notified commencement date"
        answer_text = (
            f"{answer_text}\n\n[Temporal Notice: Cited DPDP provisions are not yet effective as of "
            f"{temporal.as_of.isoformat()} and commence {date_note}.]"
        )
    if "corpus_gap" in final_flags and not any(
        phrase in low_ans
        for phrase in ("corpus gap", "coverage gap", "master direction is absent", "not mapped in this corpus")
    ):
        gap_conflict = next(
            (
                c
                for c in temporal.conflicts
                if c.code
                in ("missing_authorised_persons_2025", "partial_gap_interim_coverage", "missing_2016_2025_md")
            ),
            None,
        )
        caveat_text = (
            gap_conflict.message
            if gap_conflict is not None
            else (
                "Answering strictly from in-corpus interim circular(s); "
                "the governing 2016 KYC Master Direction is absent from this snapshot."
            )
        )
        answer_text = f"{answer_text}\n\n[Coverage Caveat: {caveat_text}]"

    return VerificationOutcome(
        verdict="answer",
        flags=final_flags,
        answer=answer_text,
        verified_quotes=tuple(verified_quotes),
        rejected_quotes=tuple(rejected_quotes),
        gate_reason=None,
    )
