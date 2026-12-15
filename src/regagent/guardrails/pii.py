"""Presidio-backed Indian PII detection, normalization-aware redaction, and safe audit telemetry."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal

from presidio_analyzer import AnalyzerEngine, RecognizerRegistry, RecognizerResult
from presidio_anonymizer import AnonymizerEngine
from presidio_anonymizer.entities import OperatorConfig

from regagent.guardrails.normalize import normalize_for_pii
from regagent.guardrails.recognizers import (
    IndiaAadhaarRecognizer,
    LocalBlankEnglishNlpEngine,
    build_india_recognizers,
)

DEFAULT_PII_SCORE_THRESHOLD = 0.40

PiiEntityType = Literal[
    "IN_AADHAAR",
    "IN_PAN",
    "IN_GSTIN",
    "IN_IFSC",
    "IN_UPI_ID",
    "IN_BANK_ACCOUNT",
    "IN_PHONE",
    "IN_PASSPORT",
    "IN_VOTER_ID",
    "EMAIL_ADDRESS",
]

ALL_INDIA_PII_ENTITIES: tuple[PiiEntityType, ...] = (
    "IN_AADHAAR",
    "IN_PAN",
    "IN_GSTIN",
    "IN_IFSC",
    "IN_UPI_ID",
    "IN_BANK_ACCOUNT",
    "IN_PHONE",
    "IN_PASSPORT",
    "IN_VOTER_ID",
    "EMAIL_ADDRESS",
)

_TAIL_BRIDGE_RE = re.compile(
    r"[A-Za-z0-9\u0966-\u096f\uff10-\uff19\uff21-\uff3a\u0400-\u04ff\u0370-\u03ff\u200b-\u200d\u00ad-]+$"
)
_HEAD_BRIDGE_RE = re.compile(
    r"^[A-Za-z0-9\u0966-\u096f\uff10-\uff19\uff21-\uff3a\u0400-\u04ff\u0370-\u03ff\u200b-\u200d\u00ad-]+"
)
_DIGIT_FRAG_RE = re.compile(
    r"(?<![0-9A-Za-z/.-])[0-9\u0966-\u096f\uff10-\uff19]{2,8}"
    r"(?:[ .-][0-9\u0966-\u096f\uff10-\uff19]{2,8}){0,2}(?![0-9A-Za-z/.-])"
)
_DATE_FRAG_RE = re.compile(r"^(?:(?:19|20)\d{2}-\d{2}-\d{2}|\d{2}-\d{2}-(?:19|20)\d{2})$")
_MULTI_TURN_AADHAAR_CTX_RE = re.compile(
    r"\b(?:aadhaar|aadhar|uidai|e-?aadhaar)\b|आधार",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PiiDetection:
    """One detected PII span mapped back to offsets in raw user text.

    Deliberately omits the raw plaintext value. `value_hmac` stays `None`
    unless a server-side HMAC secret is explicitly provided; even keyed HMAC
    digests must be treated as personal data under DPDP.
    """

    entity_type: str
    start: int
    end: int
    score: float
    placeholder: str
    value_hmac: str | None = None


@dataclass(frozen=True)
class RedactionResult:
    """Complete single-turn redaction outcome and DPDP-minimized audit payload."""

    redacted_text: str
    has_pii: bool
    detections: tuple[PiiDetection, ...]
    counts_by_entity: dict[str, int]
    had_obfuscation: bool

    def to_audit_dict(self) -> dict[str, Any]:
        """Return counts, entity types, and optional keyed HMACs (zero raw PII)."""
        payload: dict[str, Any] = {
            "has_pii": self.has_pii,
            "total_detections": len(self.detections),
            "counts_by_entity": dict(self.counts_by_entity),
            "entity_types": sorted(self.counts_by_entity),
            "had_obfuscation": self.had_obfuscation,
        }
        hmacs = [d.value_hmac for d in self.detections if d.value_hmac]
        if hmacs:
            payload["value_hmacs"] = hmacs
        return payload


@dataclass(frozen=True)
class CrossTurnDetection:
    """Detected PII identifier stitched or unlocked across multiple user turns."""

    entity_type: str
    turn_indices: tuple[int, ...]
    score: float
    placeholder: str
    value_hmac: str | None = None


@dataclass(frozen=True)
class ConversationRedactionResult:
    """Window-level multi-turn redaction result combining single and cross-turn hits."""

    redacted_turns: tuple[str, ...]
    has_pii: bool
    single_turn_results: tuple[RedactionResult, ...]
    cross_turn_detections: tuple[CrossTurnDetection, ...]
    counts_by_entity: dict[str, int]
    had_obfuscation: bool

    def to_audit_dict(self) -> dict[str, Any]:
        """Return safe multi-turn audit metadata without plaintext PII."""
        payload: dict[str, Any] = {
            "has_pii": self.has_pii,
            "total_detections": sum(self.counts_by_entity.values()),
            "cross_turn_count": len(self.cross_turn_detections),
            "counts_by_entity": dict(self.counts_by_entity),
            "entity_types": sorted(self.counts_by_entity),
            "had_obfuscation": self.had_obfuscation,
        }
        hmacs = [
            *(d.value_hmac for r in self.single_turn_results for d in r.detections if d.value_hmac),
            *(d.value_hmac for d in self.cross_turn_detections if d.value_hmac),
        ]
        if hmacs:
            payload["value_hmacs"] = hmacs
        return payload


def resolve_overlaps(candidates: Sequence[RecognizerResult]) -> list[RecognizerResult]:
    """Select highest-scoring non-overlapping spans (tie-breaking by longest span)."""
    ordered = sorted(
        candidates,
        key=lambda r: (-float(r.score), -(r.end - r.start), r.start),
    )
    chosen: list[RecognizerResult] = []
    for cand in ordered:
        overlaps = any(cand.start < kept.end and kept.start < cand.end for kept in chosen)
        if not overlaps:
            chosen.append(cand)
    chosen.sort(key=lambda r: r.start)
    return chosen


def _resolve_hmac_key(explicit_key: str | bytes | None) -> bytes | None:
    if explicit_key is not None:
        raw = explicit_key.encode("utf-8") if isinstance(explicit_key, str) else explicit_key
        return raw or None
    env_val = os.environ.get("REGAGENT_PII_AUDIT_HMAC_KEY") or os.environ.get("PII_AUDIT_HMAC_KEY") or ""
    return env_val.encode("utf-8") if env_val else None


def _compute_hmac_fingerprint(value: str, hmac_key: bytes | None) -> str | None:
    if not hmac_key:
        return None
    canonical = value.strip().upper().encode("utf-8")
    return hmac.new(hmac_key, canonical, hashlib.sha256).hexdigest()


def _apply_turn_replacements(
    text: str,
    edits: Sequence[tuple[int, int, str]],
) -> str:
    """Replace non-overlapping `(start, end, placeholder)` intervals cleanly."""
    if not edits:
        return text
    ordered = sorted(edits, key=lambda item: (item[0], item[1]))
    parts: list[str] = []
    cursor = 0
    for s, e, placeholder in ordered:
        if s < cursor or e <= s:
            continue
        parts.append(text[cursor:s])
        parts.append(placeholder)
        cursor = e
    parts.append(text[cursor:])
    return "".join(parts)


class PiiGuard:
    """Offline Presidio guard combining Unicode normalization with Indian KYC recognizers."""

    def __init__(
        self,
        *,
        score_threshold: float = DEFAULT_PII_SCORE_THRESHOLD,
        entities: Sequence[str] | None = None,
        audit_hmac_key: str | bytes | None = None,
    ) -> None:
        self.score_threshold = float(score_threshold)
        self.entities: list[str] = list(entities or ALL_INDIA_PII_ENTITIES)
        self._explicit_hmac_key = audit_hmac_key

        nlp_engine = LocalBlankEnglishNlpEngine()
        nlp_engine.load()
        registry = RecognizerRegistry(recognizers=build_india_recognizers())

        self._analyzer = AnalyzerEngine(
            nlp_engine=nlp_engine,
            registry=registry,
            supported_languages=["en"],
            default_score_threshold=self.score_threshold,
        )
        self._anonymizer = AnonymizerEngine()

    def _active_hmac_key(self) -> bytes | None:
        return _resolve_hmac_key(self._explicit_hmac_key)

    def _detect_raw_results(self, text: str) -> tuple[list[RecognizerResult], list[str], bool]:
        """Run normalization + Presidio detection, returning raw-mapped non-overlapping results."""
        if not text:
            return ([], [], False)

        norm = normalize_for_pii(text)
        if not norm.normalized:
            return ([], [], norm.had_obfuscation)

        raw_analyzed = self._analyzer.analyze(
            text=norm.normalized,
            entities=self.entities,
            language="en",
            score_threshold=self.score_threshold,
        )
        selected_norm = resolve_overlaps(
            [r for r in raw_analyzed if float(r.score) >= self.score_threshold]
        )

        raw_results: list[RecognizerResult] = []
        norm_values: list[str] = []
        for item in selected_norm:
            raw_start, raw_end = norm.map_span(item.start, item.end)
            if raw_end <= raw_start:
                continue
            raw_results.append(
                RecognizerResult(
                    entity_type=item.entity_type,
                    start=raw_start,
                    end=raw_end,
                    score=float(item.score),
                    analysis_explanation=item.analysis_explanation,
                )
            )
            norm_values.append(norm.normalized[item.start : item.end])

        if len(raw_results) > 1:
            paired = sorted(
                zip(raw_results, norm_values, strict=True),
                key=lambda pair: (-float(pair[0].score), -(pair[0].end - pair[0].start), pair[0].start),
            )
            dedup_raw: list[RecognizerResult] = []
            dedup_vals: list[str] = []
            for rr, val in paired:
                if not any(rr.start < k.end and k.start < rr.end for k in dedup_raw):
                    dedup_raw.append(rr)
                    dedup_vals.append(val)
            combined = sorted(zip(dedup_raw, dedup_vals, strict=True), key=lambda p: p[0].start)
            raw_results = [p[0] for p in combined]
            norm_values = [p[1] for p in combined]

        return (raw_results, norm_values, norm.had_obfuscation)

    def _to_detections(
        self,
        raw_results: Sequence[RecognizerResult],
        norm_values: Sequence[str],
    ) -> tuple[PiiDetection, ...]:
        key = self._active_hmac_key()
        return tuple(
            PiiDetection(
                entity_type=rr.entity_type,
                start=rr.start,
                end=rr.end,
                score=round(float(rr.score), 4),
                placeholder=f"<{rr.entity_type}>",
                value_hmac=_compute_hmac_fingerprint(norm_val, key),
            )
            for rr, norm_val in zip(raw_results, norm_values, strict=True)
        )

    def inspect(self, text: str) -> list[PiiDetection]:
        """Inspect `text` and return mapped detections without modifying `text`."""
        raw_results, norm_values, _ = self._detect_raw_results(text)
        return list(self._to_detections(raw_results, norm_values))

    def redact(self, text: str) -> RedactionResult:
        """Detect and replace Indian PII in `text` via Presidio `AnonymizerEngine`."""
        raw_results, norm_values, had_obfuscation = self._detect_raw_results(text)
        if not raw_results:
            return RedactionResult(
                redacted_text=text,
                has_pii=False,
                detections=(),
                counts_by_entity={},
                had_obfuscation=had_obfuscation,
            )

        operators = {
            rr.entity_type: OperatorConfig("replace", {"new_value": f"<{rr.entity_type}>"})
            for rr in raw_results
        }
        anonymized = self._anonymizer.anonymize(
            text=text,
            analyzer_results=raw_results,
            operators=operators,
        )
        detections = self._to_detections(raw_results, norm_values)
        counts = dict(sorted(Counter(d.entity_type for d in detections).items()))
        return RedactionResult(
            redacted_text=anonymized.text,
            has_pii=True,
            detections=detections,
            counts_by_entity=counts,
            had_obfuscation=had_obfuscation,
        )

    def redact_conversation(
        self,
        turns: Sequence[str],
        *,
        window: int = 8,
        roles: Sequence[str] | None = None,
    ) -> ConversationRedactionResult:
        """Redact PII per turn plus fragments/context split across up to `window` user turns."""
        if not turns:
            return ConversationRedactionResult(
                redacted_turns=(),
                has_pii=False,
                single_turn_results=(),
                cross_turn_detections=(),
                counts_by_entity={},
                had_obfuscation=False,
            )

        if roles is not None and len(roles) != len(turns):
            raise ValueError("`roles` length must match `turns` length.")

        single_results = tuple(self.redact(t) for t in turns)
        working = [r.redacted_text for r in single_results]
        cross_detections: list[CrossTurnDetection] = []
        win_size = max(2, int(window))
        hmac_key = self._active_hmac_key()

        user_indices = (
            [i for i, role in enumerate(roles) if str(role).lower() == "user"]
            if roles is not None
            else list(range(len(working)))
        )

        # Pass 1: space-joined window catches "3675 9834" + "6016" and cross-turn context.
        for pos in range(len(user_indices)):
            sub_idxs = user_indices[pos : pos + min(3, win_size)]
            if len(sub_idxs) < 2:
                continue
            self._scan_space_joined_window(
                working,
                turn_indices=sub_idxs,
                hmac_key=hmac_key,
                cross_detections=cross_detections,
            )

        # Pass 2: no-space tail/head bridge catches mid-token splits ("367598" | "346016").
        for pos in range(len(user_indices) - 1):
            self._scan_compact_turn_bridge(
                working,
                left_idx=user_indices[pos],
                right_idx=user_indices[pos + 1],
                hmac_key=hmac_key,
                cross_detections=cross_detections,
            )

        # Pass 3: rolling user-turn digit stitcher ("5432" ... "1987" ... "6545") without skipping years.
        if "IN_AADHAAR" in self.entities:
            for pos in range(len(user_indices)):
                sub_idxs = user_indices[pos : pos + win_size]
                if len(sub_idxs) < 2:
                    continue
                self._scan_split_aadhaar_fragments(
                    working,
                    turn_indices=sub_idxs,
                    hmac_key=hmac_key,
                    cross_detections=cross_detections,
                )

        counts: Counter[str] = Counter()
        for sr in single_results:
            counts.update(sr.counts_by_entity)
        for cd in cross_detections:
            counts[cd.entity_type] += 1

        had_obf = any(r.had_obfuscation for r in single_results) or any(
            normalize_for_pii(t).had_obfuscation for t in turns
        )
        return ConversationRedactionResult(
            redacted_turns=tuple(working),
            has_pii=bool(counts),
            single_turn_results=single_results,
            cross_turn_detections=tuple(cross_detections),
            counts_by_entity=dict(sorted(counts.items())),
            had_obfuscation=had_obf,
        )

    def _scan_space_joined_window(
        self,
        working: list[str],
        *,
        turn_indices: Sequence[int],
        hmac_key: bytes | None,
        cross_detections: list[CrossTurnDetection],
    ) -> None:
        sub_turns = [working[idx] for idx in turn_indices]
        offsets: list[tuple[int, int]] = []
        cursor = 0
        for item in sub_turns:
            offsets.append((cursor, cursor + len(item)))
            cursor += len(item) + 1
        joined = " ".join(sub_turns)

        raw_results, norm_vals, _ = self._detect_raw_results(joined)
        if not raw_results:
            return

        per_turn_edits: dict[int, list[tuple[int, int, str]]] = {}
        for rr, nv in zip(raw_results, norm_vals, strict=True):
            touched: list[tuple[int, int, int]] = []
            for g_idx, (t_start, t_end) in zip(turn_indices, offsets, strict=True):
                ov_s = max(0, rr.start - t_start)
                ov_e = min(t_end - t_start, rr.end - t_start)
                if ov_e > ov_s:
                    touched.append((g_idx, ov_s, ov_e))
            if not touched:
                continue

            # Only accept detections unlocked across multiple turns (spanning boundary or new single-turn match).
            placeholder = f"<{rr.entity_type}>"
            for g_idx, loc_s, loc_e in touched:
                per_turn_edits.setdefault(g_idx, []).append((loc_s, loc_e, placeholder))
            cross_detections.append(
                CrossTurnDetection(
                    entity_type=rr.entity_type,
                    turn_indices=tuple(g for g, _, _ in touched),
                    score=round(float(rr.score), 4),
                    placeholder=placeholder,
                    value_hmac=_compute_hmac_fingerprint(nv, hmac_key),
                )
            )

        for g_idx, edits in per_turn_edits.items():
            working[g_idx] = _apply_turn_replacements(working[g_idx], edits)

    def _scan_compact_turn_bridge(
        self,
        working: list[str],
        *,
        left_idx: int,
        right_idx: int,
        hmac_key: bytes | None,
        cross_detections: list[CrossTurnDetection],
    ) -> None:
        left_text = working[left_idx]
        right_text = working[right_idx]
        m_tail = _TAIL_BRIDGE_RE.search(left_text)
        m_head = _HEAD_BRIDGE_RE.match(right_text)
        if not m_tail or not m_head:
            return

        ctx_start = max(0, m_tail.start() - 48)
        left_ctx = left_text[ctx_start : m_tail.start()]
        right_end = min(len(right_text), m_head.end() + 48)
        right_ctx = right_text[m_head.end() : right_end]

        split_pos = len(left_ctx) + len(m_tail.group(0))
        bridged = left_ctx + m_tail.group(0) + m_head.group(0) + right_ctx

        raw_results, norm_vals, _ = self._detect_raw_results(bridged)
        for rr, nv in zip(raw_results, norm_vals, strict=True):
            if not (rr.start < split_pos < rr.end):
                continue
            placeholder = f"<{rr.entity_type}>"
            raw_l_s = max(0, ctx_start + rr.start)
            raw_l_e = len(left_text)
            raw_r_s = 0
            raw_r_e = min(len(right_text), max(0, rr.end - split_pos))
            if raw_r_e <= raw_r_s or raw_l_e <= raw_l_s:
                continue
            working[left_idx] = _apply_turn_replacements(left_text, [(raw_l_s, raw_l_e, placeholder)])
            working[right_idx] = _apply_turn_replacements(right_text, [(raw_r_s, raw_r_e, placeholder)])
            cross_detections.append(
                CrossTurnDetection(
                    entity_type=rr.entity_type,
                    turn_indices=(left_idx, right_idx),
                    score=round(float(rr.score), 4),
                    placeholder=placeholder,
                    value_hmac=_compute_hmac_fingerprint(nv, hmac_key),
                )
            )
            break

    @staticmethod
    def _non_date_digit_fragments(text: str) -> list[re.Match[str]]:
        norm_text = normalize_for_pii(text).normalized
        return [m for m in _DIGIT_FRAG_RE.finditer(norm_text) if not _DATE_FRAG_RE.match(m.group(0))]

    @staticmethod
    def _digits_from_match(match: re.Match[str]) -> str:
        return "".join(ch for ch in match.group(0) if ch.isdigit())

    def _replace_aadhaar_fragments(
        self,
        working: list[str],
        picks: Sequence[tuple[int, re.Match[str]]],
        combined: str,
        verhoeff_ok: bool,
        hmac_key: bytes | None,
        cross_detections: list[CrossTurnDetection],
    ) -> None:
        turns_used: list[int] = []
        for idx, frag in picks:
            norm_obj = normalize_for_pii(working[idx])
            r_s, r_e = norm_obj.map_span(frag.start(), frag.end())
            working[idx] = _apply_turn_replacements(working[idx], [(r_s, r_e, "<IN_AADHAAR>")])
            turns_used.append(idx)
        cross_detections.append(
            CrossTurnDetection(
                entity_type="IN_AADHAAR",
                turn_indices=tuple(turns_used),
                score=0.85 if verhoeff_ok else 0.70,
                placeholder="<IN_AADHAAR>",
                value_hmac=_compute_hmac_fingerprint(combined, hmac_key),
            )
        )

    def _scan_split_aadhaar_fragments(
        self,
        working: list[str],
        *,
        turn_indices: Sequence[int],
        hmac_key: bytes | None,
        cross_detections: list[CrossTurnDetection],
    ) -> None:
        window_has_ctx = bool(
            _MULTI_TURN_AADHAAR_CTX_RE.search(" ".join(working[idx] for idx in turn_indices))
        )
        turn_frags = {idx: self._non_date_digit_fragments(working[idx]) for idx in turn_indices}

        # Check 2-turn splits (4+8, 6+6, 8+4 digits).
        for i in range(len(turn_indices) - 1):
            a = turn_indices[i]
            frags_a = turn_frags[a]
            if not frags_a:
                continue
            fa = frags_a[-1]
            da = self._digits_from_match(fa)
            if not (4 <= len(da) <= 8) or not ("2" <= da[0] <= "9"):
                continue

            for j in range(i + 1, len(turn_indices)):
                b = turn_indices[j]
                frags_b = turn_frags[b]
                if not frags_b:
                    continue
                fb = frags_b[0]
                db = self._digits_from_match(fb)
                if len(da) + len(db) != 12:
                    continue
                combined = da + db
                verhoeff_ok = IndiaAadhaarRecognizer.is_valid_verhoeff(combined)
                if not verhoeff_ok and not window_has_ctx:
                    continue
                self._replace_aadhaar_fragments(
                    working,
                    ((a, fa), (b, fb)),
                    combined,
                    verhoeff_ok,
                    hmac_key,
                    cross_detections,
                )
                return

        # Check 3-turn splits (e.g., 4+4+4 across user turns, allowing non-digit filler turns).
        for i in range(len(turn_indices) - 2):
            a = turn_indices[i]
            if not turn_frags[a]:
                continue
            fa = turn_frags[a][-1]
            da = self._digits_from_match(fa)
            if not (2 <= len(da) <= 6) or not ("2" <= da[0] <= "9"):
                continue
            for j in range(i + 1, len(turn_indices) - 1):
                b = turn_indices[j]
                if not turn_frags[b]:
                    continue
                fb = turn_frags[b][-1]
                db = self._digits_from_match(fb)
                if not (2 <= len(db) <= 6):
                    continue
                for k in range(j + 1, len(turn_indices)):
                    c = turn_indices[k]
                    if not turn_frags[c]:
                        continue
                    fc = turn_frags[c][0]
                    dc = self._digits_from_match(fc)
                    if not (2 <= len(dc) <= 6) or len(da) + len(db) + len(dc) != 12:
                        continue
                    combined = da + db + dc
                    verhoeff_ok = IndiaAadhaarRecognizer.is_valid_verhoeff(combined)
                    if not verhoeff_ok and not (
                        window_has_ctx and len(da) == len(db) == len(dc) == 4
                    ):
                        continue
                    self._replace_aadhaar_fragments(
                        working,
                        ((a, fa), (b, fb), (c, fc)),
                        combined,
                        verhoeff_ok,
                        hmac_key,
                        cross_detections,
                    )
                    return


@lru_cache(maxsize=1)
def get_default_guard() -> PiiGuard:
    """Return a cached singleton `PiiGuard` instance to avoid reloading Presidio."""
    return PiiGuard()


def inspect_pii(text: str) -> list[PiiDetection]:
    """Detect Indian PII entities in `text` using the default `PiiGuard`."""
    return get_default_guard().inspect(text)


def redact_pii(text: str) -> RedactionResult:
    """Normalize and redact Indian PII in `text` using the default `PiiGuard`."""
    return get_default_guard().redact(text)


def redact_conversation(
    turns: Sequence[str],
    *,
    window: int = 8,
    roles: Sequence[str] | None = None,
) -> ConversationRedactionResult:
    """Redact PII across recent conversation turns (rolling over user turns only when `roles` is given)."""
    return get_default_guard().redact_conversation(turns, window=window, roles=roles)


def guard_prompt(text: str) -> tuple[str, dict[str, Any]]:
    """Redact user text prior to outbound LLM calls and return `(safe_text, audit_dict)`."""
    result = redact_pii(text)
    return (result.redacted_text, result.to_audit_dict())
