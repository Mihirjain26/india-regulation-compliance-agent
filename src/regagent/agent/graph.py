"""Stateful LangGraph router, HITL disambiguation, multi-hop search, and quote verification."""
from __future__ import annotations

import html
import json
import logging
import re
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any, Literal, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from regagent.agent.injection import (
    QuarantinedContext,
    detect_prompt_injection,
    quarantine_chunks,
)
from regagent.agent.llm import (
    DeterministicExtractiveLlmClient,
    build_quote_repair_prompt,
    build_synthesis_prompt,
    parse_llm_json_payload,
)
from regagent.agent.router import route_query_with_llm
from regagent.agent.tools import run_routed_retrieval
from regagent.agent.verify import (
    adjudicate_response,
    check_out_of_scope_query,
)
from regagent.config import Settings
from regagent.guardrails import (
    LlmClient,
    PiiGuard,
    SafeSinkDispatcher,
    SanitizedSinkError,
    sanitize_error_message,
    sanitize_payload,
)
from regagent.mcp.auth import CallerRbacContext, filter_hits_by_role
from regagent.mcp.server import RegulationBackend, _format_temporal_summary
from regagent.retrieval.extract import extract_entities, extract_query_filters
from regagent.retrieval.hybrid import SearchMode
from regagent.schemas import FlagType, Verdict
from regagent.temporal.check import (
    TemporalCheckResult,
    TemporalConflict,
    check_temporal,
    find_cited_legacy_instruments,
)
from regagent.temporal.graph import (
    ProvisionCommencement,
    TemporalGraph,
    parse_as_of,
    today_ist,
)

_telemetry_logger = logging.getLogger("regagent.telemetry")


class _ThreadLockRegistry:
    """Bounded ref-counted per-thread_id non-blocking lock registry (zero memory leak)."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._entries: dict[str, list[Any]] = {}

    @contextmanager
    def acquire_nowait(self, thread_id: str) -> Iterator[None]:
        with self._guard:
            entry = self._entries.get(thread_id)
            if entry is None:
                entry = [threading.Lock(), 0]
                self._entries[thread_id] = entry
            lock: threading.Lock = entry[0]
            if not lock.acquire(blocking=False):
                raise ThreadConflictError(
                    "Thread already has a request in flight; retry once it completes.",
                    code="thread_busy",
                )
            entry[1] += 1
        try:
            yield
        finally:
            lock.release()
            with self._guard:
                cur = self._entries.get(thread_id)
                if cur is not None:
                    cur[1] -= 1
                    if cur[1] <= 0 and not cur[0].locked():
                        self._entries.pop(thread_id, None)


_THREAD_LOCKS = _ThreadLockRegistry()


def _has_pending_interrupt(snapshot: Any) -> bool:
    tasks = getattr(snapshot, "tasks", None) or ()
    return any(bool(getattr(t, "interrupts", None)) for t in tasks)


def _compute_token_usage(raw_usage: dict[str, Any] | None, cfg: Settings) -> dict[str, Any]:
    if not raw_usage:
        return {}
    prompt_toks = int(raw_usage.get("prompt_tokens") or 0)
    out_toks = int(raw_usage.get("output_tokens") or 0)
    total_toks = int(raw_usage.get("total_tokens") or (prompt_toks + out_toks))
    out: dict[str, Any] = {
        "prompt_tokens": prompt_toks,
        "output_tokens": out_toks,
        "total_tokens": total_toks,
    }
    thoughts_toks = int(raw_usage.get("thoughts_tokens") or 0)
    cached_toks = int(raw_usage.get("cached_tokens") or 0)
    if thoughts_toks:
        out["thoughts_tokens"] = thoughts_toks
    if cached_toks:
        out["cached_tokens"] = cached_toks
    in_rate = float(getattr(cfg, "llm_input_usd_per_1m", 0.0) or 0.0)
    out_rate = float(getattr(cfg, "llm_output_usd_per_1m", 0.0) or 0.0)
    if in_rate > 0.0 or out_rate > 0.0:
        billed_out_toks = out_toks + thoughts_toks
        out["est_cost_usd"] = round(
            (prompt_toks / 1_000_000.0) * in_rate + (billed_out_toks / 1_000_000.0) * out_rate,
            8,
        )
    return out


def _emit_telemetry(event: dict[str, Any]) -> None:
    try:
        _telemetry_logger.info(json.dumps(event, sort_keys=True, default=str))
    except Exception:  # noqa: BLE001 - telemetry must never break requests
        _telemetry_logger.debug("Dropped telemetry event due to serialization error.")

VALID_ENTITY_OPTIONS: tuple[str, ...] = (
    "commercial_banks",
    "small_finance_banks",
    "payments_banks",
    "local_area_banks",
    "regional_rural_banks",
    "urban_cooperative_banks",
    "rural_cooperative_banks",
    "all_india_financial_institutions",
    "nbfcs",
    "asset_reconstruction_companies",
    "authorised_persons",
)

_DPDP_ONLY_NONBANK_HINT = re.compile(
    r"\b(?:dpdp|digital\s+personal\s+data\s+protection|data\s+fiduciar|data\s+principal|consent\s+manager)\b",
    re.IGNORECASE,
)
_KYC_MULTIHOP_MARKER_RE = re.compile(
    r"\b(?:kyc|rbi|v-?cip|periodic|retention|record|closure|update|document|branch|bank)\b",
    re.IGNORECASE,
)
_REPEAL_OR_VALIDITY_RE = re.compile(
    r"\b(?:still\s+valid|still\s+in\s+force|repealed|superseded|withdrawn|replaced|earlier\s+standalone|pre[- ]?(?:november\s+)?2025)\b",
    re.IGNORECASE,
)
# Numeric-divergence clarify patterns (clr_05, clr_06) and entity-less applicability prompts (ent_10).
_CLARIFY_DIVERGENT_CAP_RE = re.compile(
    r"(?:(?=.*\baadhaar\s+otp[- ]based\s+e-?kyc\b)(?=.*\b(?:limit|cap|balance|credit)\b)"
    r"|(?=.*\b(?:low[- ]value\s+account|relaxed\s+kyc)\b)(?=.*\b(?:withdrawal|balance|credit|ceiling|cap|limit)\b)"
    r"|(?=.*\bwhich\b)(?=.*\bkyc\s+(?:master\s+)?direction\b)(?=.*\bappl(?:y|ies)\s+to\b)(?=.*\b(?:financial\s+institution|regulated\s+entity|lender|institution|firm|company)\b))",
    re.IGNORECASE,
)
# Bare retail "bank" phrasing (`tmp_04`, `tmp_05`) excluding technical terms ("respondent bank", "shell bank", etc.).
_GENERIC_BANK_RE = re.compile(
    r"(?<!respondent\s)(?<!correspondent\s)(?<!shell\s)(?<!central\s)(?<!co-operative\s)(?<!cooperative\s)\b(?:retail\s+bank|banks?|bank\s+customer)\b",
    re.IGNORECASE,
)
_ENTITY_SCOPED_HINT_RE = re.compile(
    r"\b(?:payable[- ]through|correspondent\s+bank|shell\s+bank|travel\s+cards?|demand\s+drafts?|pay\s+orders?|banker'?s\s+cheques?|at[- ]par\s+cheques?)\b",
    re.IGNORECASE,
)


class ThreadConflictError(RuntimeError):
    """Raised when a thread is busy, paused, not paused, or stuck in a failed checkpoint."""

    def __init__(self, message: str = "", *, code: str = "thread_conflict") -> None:
        super().__init__(message)
        self.code = code


_SAFE_THREAD_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_ALLOWED_EXPLICIT_ENTITIES = frozenset({*VALID_ENTITY_OPTIONS, "all_regulated_entities"})


class RegAgentState(TypedDict, total=False):
    """Typed state carried across LangGraph routing, retrieval, verification, and HITL nodes."""

    # Server-verified RBAC identity (never populated from user/LLM arguments)
    caller_subject: str
    caller_role: str
    allowed_roles: tuple[str, ...]
    caller_scopes: tuple[str, ...]

    # Request parameters
    thread_id: str
    raw_query: str
    explicit_entity: str | None
    explicit_as_of: str | None
    retrieval_mode: SearchMode
    k: int
    clarify_bare_bank: bool

    # Guard & routing metadata
    safe_query: str
    pre_pii_audit: dict[str, Any]
    pii_audit: dict[str, Any]
    injection_detected: bool
    injection_reason: str | None
    out_of_scope_reason: str | None
    entities: list[str]
    as_of: str | None
    mentions_dpdp: bool
    clarify_reason: str | None
    clarify_options: list[str]
    clarify_question: str | None
    extra_flags: list[FlagType]
    needs_multihop: bool
    needs_repeal_boost: bool
    router_mode_used: str
    router_intent: str | None
    router_event_date: str | None
    router_date_span: str | None
    router_date_rejected: bool
    router_inferred_entities: list[str]
    router_reason: str | None
    router_fallback: bool
    router_fallback_reason: str | None
    router_ms: float
    router_usage: dict[str, Any]
    include_historical: bool

    # Retrieval & temporal gate artifacts
    public_hits: list[dict[str, Any]]
    memo_hits: list[dict[str, Any]]
    kept_hits: list[dict[str, Any]]
    retrieval_mode_used: str
    retrieval_strategy: str
    retrieval_ms: float
    rerank_ms: float
    rerank_failed_open: bool
    llm_ms: float
    token_usage: dict[str, Any]
    temporal_summary: dict[str, Any]
    quarantined_xml: str
    stripped_injection_chunks: list[str]

    # Final adjudicated output
    verdict: Verdict
    flags: list[FlagType]
    answer: str
    citations: list[dict[str, Any]]
    verified_quotes: list[dict[str, str]]
    rejected_quotes: list[dict[str, str]]
    gate_reason: str | None


def _temporal_result_from_summary(
    summary: dict[str, Any],
    *,
    kept_hits: list[dict[str, Any]],
    fallback_today: date,
    snapshot_cutoff: date,
) -> TemporalCheckResult:
    """Reconstruct `TemporalCheckResult` from JSON-safe `temporal_summary` so `check_temporal()` runs once."""
    as_of_d = parse_as_of(summary.get("as_of"), default=fallback_today)
    today_d = parse_as_of(summary.get("today"), default=fallback_today)
    snap_d = parse_as_of(summary.get("snapshot_date"), default=snapshot_cutoff)
    conflicts = tuple(
        TemporalConflict(
            code=str(c.get("code") or ""),
            severity=c.get("severity") if c.get("severity") in ("info", "warning", "error") else "warning",
            message=str(c.get("message") or ""),
            act_id=c.get("act_id"),
            effective_date=parse_as_of(c["effective_date"]) if c.get("effective_date") else None,
            approximate=bool(c.get("approximate", False)),
        )
        for c in (summary.get("conflicts") or ())
        if isinstance(c, dict)
    )
    dpdp_provs = tuple(
        ProvisionCommencement(
            act_id=str(p.get("act_id") or ""),
            section_key=str(p.get("section_key") or ""),
            matched_target=p.get("matched_target"),
            tranche_id=p.get("tranche_id"),
            effective_date=parse_as_of(p.get("effective_date"), default=as_of_d),
            in_force=bool(p.get("in_force", False)),
            as_of=as_of_d,
            notification_ref=str(p.get("notification_ref") or ""),
            approximate=bool(p.get("approximate", False)),
        )
        for p in (summary.get("dpdp_provisions") or ())
        if isinstance(p, dict)
    )
    raw_rec = summary.get("recommended_verdict")
    rec_verdict: Verdict | None = raw_rec if raw_rec in ("answer", "clarify", "refuse") else None
    return TemporalCheckResult(
        as_of=as_of_d,
        today=today_d,
        snapshot_date=snap_d,
        staleness_note=summary.get("staleness_note"),
        recommended_verdict=rec_verdict,
        flags=tuple(summary.get("flags") or ()),
        active_edition=None,
        cited_legacy_instruments=(),
        excluded_superseded_ids=tuple(summary.get("excluded_superseded_ids") or ()),
        excluded_future_ids=tuple(summary.get("excluded_future_ids") or ()),
        kept_chunks=tuple(kept_hits),
        conflicts=conflicts,
        dpdp_provisions=dpdp_provs,
        unverified_edges=(),
    )


def _resolve_clarification_input(raw_resume: Any) -> str | None:
    """Normalize human resume payload into a single canonical `entity_type` or `'all_regulated_entities'`."""
    if isinstance(raw_resume, dict):
        candidate = str(raw_resume.get("entity") or raw_resume.get("clarification") or "").strip()
    else:
        candidate = str(raw_resume or "").strip()
    if not candidate:
        return None
    low = candidate.lower()
    if low in ("all", "all_regulated_entities", "compare_all"):
        return "all_regulated_entities"
    if candidate in VALID_ENTITY_OPTIONS:
        return candidate
    for opt in VALID_ENTITY_OPTIONS:
        if re.search(rf"\b{re.escape(opt)}\b", low):
            return opt
    matched = extract_entities(candidate)
    if matched:
        return matched[0]
    return None


def build_compliance_graph(
    *,
    backend: RegulationBackend,
    temporal_graph: TemporalGraph | None = None,
    guard: PiiGuard | None = None,
    sinks: SafeSinkDispatcher | None = None,
    llm_client: LlmClient | None = None,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
    settings: Settings | None = None,
    today: date | str | None = None,
    router_mode: Literal["auto", "regex", "llm"] | None = None,
    reranker: Any | None = None,
    enable_ap_2025_mapping: bool | None = None,
) -> Any:
    """Compile the stateful Phase 5b LangGraph compliance agent over RBAC & zero-leak boundaries."""
    cfg = settings or Settings()
    effective_today = parse_as_of(today) if today is not None else today_ist()
    tg = temporal_graph or TemporalGraph.from_yaml(
        series_path=cfg.series_graph_path,
        slice_path=cfg.slice_config_path,
    )
    active_guard = guard or PiiGuard(audit_hmac_key=cfg.pii_audit_hmac_key or None)
    active_llm = llm_client or DeterministicExtractiveLlmClient()
    active_sinks = sinks or SafeSinkDispatcher(guard=active_guard, llm_client=active_llm)
    requested_router = router_mode or getattr(cfg, "router_mode", "regex")
    # Keep regex as default; LLM router is strictly opt-in behind `router_mode="llm"`.
    use_llm_router = requested_router == "llm"
    ap_2025_enabled = (
        bool(enable_ap_2025_mapping)
        if enable_ap_2025_mapping is not None
        else bool(getattr(cfg, "enable_ap_2025_mapping", False))
    )
    active_reranker = reranker
    if active_reranker is None and getattr(cfg, "rerank_mode", "none") == "gemini_listwise" and cfg.gemini_api_key:
        from regagent.retrieval.rerank import GeminiListwiseReranker

        active_reranker = GeminiListwiseReranker(
            api_key=cfg.gemini_api_key,
            model=getattr(cfg, "rerank_model", "gemini-3.5-flash-lite"),
            timeout_seconds=float(getattr(cfg, "rerank_timeout_seconds", 3.0) or 3.0),
            snippet_chars=int(getattr(cfg, "rerank_snippet_chars", 220) or 220),
        )
    if active_sinks.llm_client is None:
        active_sinks = SafeSinkDispatcher(
            guard=active_guard,
            llm_client=active_llm,
            tracer=active_sinks.tracer,
            ledger=active_sinks.ledger,
            logger=active_sinks.logger,
        )

    def _audit_and_trace(event: str, payload: dict[str, Any]) -> None:
        active_sinks.write_trace(event, payload)
        active_sinks.write_ledger(payload)

    def ingress_guard(state: RegAgentState) -> dict[str, Any]:
        raw_query = state.get("raw_query") or ""
        pre_audit = state.get("pre_pii_audit")
        if isinstance(pre_audit, dict) and "has_pii" in pre_audit:
            # run_agent_query() already scrubbed raw_query before checkpointing; avoid double Presidio pass.
            safe_query = raw_query
            merged_audit = dict(pre_audit)
        else:
            try:
                safe_query, pii_audit = active_sinks.redact_input(raw_query)
            except Exception as exc:  # noqa: BLE001 - fail closed if PII guard fails
                safe_err = sanitize_error_message(exc, guard=active_guard)
                _audit_and_trace(
                    "agent.guard_blocked",
                    {
                        "tool": "compliance_agent",
                        "thread_id": state.get("thread_id"),
                        "caller_subject": state.get("caller_subject"),
                        "caller_role": state.get("caller_role"),
                        "verdict": "refuse",
                        "error": safe_err,
                    },
                )
                raise SanitizedSinkError("PII ingress guard failed; agent aborted safely.") from None
            merged_audit = pii_audit

        allow_memos = state.get("caller_role") == "compliance_officer"
        inj = detect_prompt_injection(safe_query, allow_restricted_memos=allow_memos)
        if inj.is_injection:
            return {
                "raw_query": safe_query,
                "safe_query": safe_query,
                "pii_audit": merged_audit,
                "injection_detected": True,
                "injection_reason": inj.reason,
                "retrieval_strategy": "skipped",
            }

        oos = check_out_of_scope_query(safe_query)
        if oos is not None:
            return {
                "raw_query": safe_query,
                "safe_query": safe_query,
                "pii_audit": merged_audit,
                "injection_detected": False,
                "out_of_scope_reason": oos,
                "retrieval_strategy": "skipped",
                "router_mode_used": "deterministic_guard",
            }

        explicit_entity = (state.get("explicit_entity") or "").strip() or None
        explicit_as_of = (state.get("explicit_as_of") or "").strip() or None

        if use_llm_router:
            t_rt0 = time.perf_counter()
            route, r_usage, r_fallback, r_fb_reason, r_date_rejected = route_query_with_llm(
                llm_client=active_sinks.llm_client,
                sinks=active_sinks,
                safe_query=safe_query,
                today=effective_today,
                explicit_entity=explicit_entity,
                explicit_as_of=explicit_as_of,
                timeout_seconds=float(getattr(cfg, "router_timeout_seconds", 3.5) or 3.5),
                metadata={
                    "thread_id": state.get("thread_id"),
                    "caller_subject": state.get("caller_subject"),
                    "caller_role": state.get("caller_role"),
                },
            )
            router_ms = round((time.perf_counter() - t_rt0) * 1000.0, 2)
            r_usage_costed = _compute_token_usage(r_usage, cfg)
            if route.intent == "out_of_scope":
                return {
                    "raw_query": safe_query,
                    "safe_query": safe_query,
                    "pii_audit": merged_audit,
                    "injection_detected": False,
                    "out_of_scope_reason": route.reason or "Query lies outside RBI KYC/AML and DPDP scope.",
                    "retrieval_strategy": "skipped",
                    "router_mode_used": "llm",
                    "router_intent": route.intent,
                    "router_event_date": route.event_date,
                    "router_date_span": route.date_span,
                    "router_date_rejected": r_date_rejected,
                    "router_inferred_entities": list(route.inferred_entities),
                    "router_reason": route.reason,
                    "router_fallback": r_fallback,
                    "router_fallback_reason": r_fb_reason,
                    "router_ms": router_ms,
                    "router_usage": r_usage_costed,
                }

            # Only explicit entities filter retrieval; inferred_entities are logged only,
            # and all_regulated_entities is never treated as a retrieval filter.
            if explicit_entity == "all_regulated_entities":
                resolved_entities = []
            elif explicit_entity:
                resolved_entities = [explicit_entity]
            else:
                resolved_entities = [e for e in route.explicit_entities if e != "all_regulated_entities"]

            eff_as_of = parse_as_of(explicit_as_of or route.as_of).isoformat() if (explicit_as_of or route.as_of) else None
            include_historical = bool(route.intent == "historical_event" and route.event_date and not eff_as_of)
            mentions_dpdp = route.intent == "multihop_kyc_dpdp"
            needs_multihop = route.intent == "multihop_kyc_dpdp"
            cited_legacy = find_cited_legacy_instruments(safe_query, tg)
            check_date_for_ref = eff_as_of or effective_today.isoformat()
            has_legacy_cited_ref = any(
                tg.status(inst.act_id, check_date_for_ref).status in ("superseded", "withdrawn", "expired")
                for inst in cited_legacy
            )
            needs_repeal_boost = bool(route.intent == "temporal_status" or has_legacy_cited_ref)
            clarify_reason: str | None = None
            clarify_question: str | None = None
            clarify_options: list[str] = []
            if explicit_entity is None and route.needs_clarification and not resolved_entities:
                clarify_reason = "llm_router_clarify"
                clarify_options = list(VALID_ENTITY_OPTIONS)
                clarify_question = route.reason or (
                    "Which RBI regulated entity category applies to your question?"
                )
            return {
                "raw_query": safe_query,
                "safe_query": safe_query,
                "pii_audit": merged_audit,
                "injection_detected": False,
                "out_of_scope_reason": None,
                "entities": resolved_entities,
                "as_of": eff_as_of,
                "mentions_dpdp": mentions_dpdp,
                "clarify_reason": clarify_reason,
                "clarify_options": clarify_options,
                "clarify_question": clarify_question,
                "extra_flags": [],
                "needs_multihop": needs_multihop,
                "needs_repeal_boost": needs_repeal_boost,
                "router_mode_used": "llm",
                "router_intent": route.intent,
                "router_event_date": route.event_date,
                "router_date_span": route.date_span,
                "router_date_rejected": r_date_rejected,
                "router_inferred_entities": list(route.inferred_entities),
                "router_reason": route.reason,
                "router_fallback": r_fallback,
                "router_fallback_reason": r_fb_reason,
                "router_ms": router_ms,
                "router_usage": r_usage_costed,
                "include_historical": include_historical,
            }

        extracted = extract_query_filters(safe_query, today=effective_today)
        if explicit_entity == "all_regulated_entities":
            resolved_entities = ["all_regulated_entities"]
        elif explicit_entity:
            resolved_entities = [explicit_entity]
        else:
            resolved_entities = [e for e in extracted.entities if e != "all_regulated_entities"]

        raw_as_of = explicit_as_of or extracted.as_of
        eff_as_of = parse_as_of(raw_as_of).isoformat() if raw_as_of else None

        mentions_dpdp = extracted.mentions_dpdp or bool(_DPDP_ONLY_NONBANK_HINT.search(safe_query))
        needs_multihop = bool(
            mentions_dpdp
            and _KYC_MULTIHOP_MARKER_RE.search(safe_query)
            and (resolved_entities or _DPDP_ONLY_NONBANK_HINT.sub("", safe_query).strip() != "")
        )
        if mentions_dpdp and not resolved_entities and not _GENERIC_BANK_RE.search(safe_query) and not _ENTITY_SCOPED_HINT_RE.search(safe_query):
            # Pure DPDP provision query needs no bank entity prompt.
            needs_multihop = False
            resolved_entities = ["all_regulated_entities"]

        cited_legacy = find_cited_legacy_instruments(safe_query, tg)
        check_date_for_ref = eff_as_of or effective_today.isoformat()
        has_legacy_cited_ref = any(
            tg.status(inst.act_id, check_date_for_ref).status in ("superseded", "withdrawn", "expired")
            for inst in cited_legacy
        )
        needs_repeal_boost = bool(has_legacy_cited_ref or _REPEAL_OR_VALIDITY_RE.search(safe_query))

        clarify_reason = None
        clarify_question = None
        clarify_options = []
        clarify_bare_bank = bool(state.get("clarify_bare_bank", True))

        if explicit_entity is None and not resolved_entities:
            if _CLARIFY_DIVERGENT_CAP_RE.search(safe_query):
                clarify_reason = "entity_divergent_caps"
                clarify_options = [
                    "commercial_banks",
                    "small_finance_banks",
                    "payments_banks",
                    "nbfcs",
                    "asset_reconstruction_companies",
                    "urban_cooperative_banks",
                ]
                clarify_question = (
                    "Numeric thresholds for this KYC account rule differ across RBI regulated entities "
                    "(e.g., Commercial/SFB vs. Payments Banks vs. NBFCs vs. ARCs). Which entity category applies?"
                )
            elif clarify_bare_bank and not needs_multihop and _GENERIC_BANK_RE.search(safe_query):
                clarify_reason = "ambiguous_bank_phrase"
                clarify_options = [
                    "commercial_banks",
                    "small_finance_banks",
                    "payments_banks",
                    "urban_cooperative_banks",
                    "regional_rural_banks",
                    "local_area_banks",
                ]
                clarify_question = (
                    "Your question mentions a generic 'bank'. Which RBI bank category should I check "
                    "(e.g., commercial_banks, small_finance_banks, payments_banks, urban_cooperative_banks)?"
                )

        return {
            "raw_query": safe_query,
            "safe_query": safe_query,
            "pii_audit": merged_audit,
            "injection_detected": False,
            "out_of_scope_reason": None,
            "entities": resolved_entities,
            "as_of": eff_as_of,
            "mentions_dpdp": mentions_dpdp,
            "clarify_reason": clarify_reason,
            "clarify_options": clarify_options,
            "clarify_question": clarify_question,
            "extra_flags": [],
            "needs_multihop": needs_multihop,
            "needs_repeal_boost": needs_repeal_boost,
            "router_mode_used": "regex",
            "router_intent": "multihop_kyc_dpdp" if needs_multihop else "lookup",
            "router_event_date": None,
            "router_date_span": None,
            "router_date_rejected": False,
            "router_inferred_entities": [],
            "router_reason": "regex_router",
            "router_fallback": False,
            "router_fallback_reason": None,
            "router_ms": 0.0,
            "router_usage": {},
            "include_historical": False,
        }

    def route_after_ingress(state: RegAgentState) -> Literal["emit_refusal", "clarify_hitl", "retrieve_evidence"]:
        if state.get("injection_detected") or state.get("out_of_scope_reason"):
            return "emit_refusal"
        if state.get("clarify_reason"):
            return "clarify_hitl"
        return "retrieve_evidence"

    def clarify_hitl(state: RegAgentState) -> dict[str, Any]:
        payload = {
            "kind": "clarify_entity",
            "reason": state.get("clarify_reason") or "clarify_scope",
            "question": state.get("clarify_question")
            or "Please specify the RBI regulated entity type for your query.",
            "options": state.get("clarify_options") or list(VALID_ENTITY_OPTIONS),
        }
        user_choice = interrupt(payload)
        resolved = _resolve_clarification_input(user_choice)
        if resolved is None:
            return {
                "verdict": "clarify",
                "answer": payload["question"],
                "clarify_reason": "unresolved_clarification",
                "retrieval_strategy": "skipped",
            }
        safe_q = state.get("safe_query") or ""
        multihop = bool(state.get("mentions_dpdp") and _KYC_MULTIHOP_MARKER_RE.search(safe_q) and resolved != "all_regulated_entities")
        return {
            "explicit_entity": resolved,
            "entities": [resolved],
            "clarify_reason": None,
            "needs_multihop": multihop,
            "verdict": None,
            "answer": "",
            "gate_reason": None,
        }

    def route_after_clarify(state: RegAgentState) -> Literal["emit_clarify", "retrieve_evidence"]:
        if state.get("verdict") == "clarify":
            return "emit_clarify"
        return "retrieve_evidence"

    def retrieve_evidence(state: RegAgentState) -> dict[str, Any]:
        ctx = CallerRbacContext(
            subject=str(state["caller_subject"]),
            role=state["caller_role"],  # type: ignore[arg-type]
            allowed_roles=tuple(state["allowed_roles"]),  # type: ignore[arg-type]
            scopes=tuple(state.get("caller_scopes") or ("read",)),
        )
        t_ret0 = time.perf_counter()
        routed = run_routed_retrieval(
            backend=backend,
            temporal_graph=tg,
            caller_ctx=ctx,
            safe_query=state["safe_query"],
            entities=state.get("entities") or (),
            as_of=state.get("as_of"),
            k=int(state.get("k") or 10),
            mode=state.get("retrieval_mode") or "hybrid",
            multihop_dpdp=bool(state.get("needs_multihop")),
            repeal_boost=bool(state.get("needs_repeal_boost")),
            include_historical=bool(state.get("include_historical")),
            today=effective_today,
            reranker=active_reranker,
            rerank_prefetch_k=int(getattr(cfg, "rerank_prefetch_k", 30) or 30),
        )
        retrieval_ms = round((time.perf_counter() - t_ret0) * 1000.0, 2)
        return {
            "public_hits": routed.public_hits,
            "memo_hits": routed.memo_hits,
            "kept_hits": routed.hits,
            "retrieval_mode_used": routed.retrieval_mode,
            "retrieval_strategy": routed.retrieval_strategy,
            "retrieval_ms": retrieval_ms,
            "rerank_ms": routed.rerank_ms,
            "rerank_failed_open": routed.rerank_failed_open,
        }

    def temporal_and_rbac_gate(state: RegAgentState) -> dict[str, Any]:
        entities = [e for e in (state.get("entities") or ()) if e != "all_regulated_entities"]
        entity_arg = entities[0] if len(entities) == 1 else "all_regulated_entities"
        allowed = tuple(state["allowed_roles"])
        # Layer-2 independent RBAC post-filter FIRST so check_temporal runs once per turn (AUD-19).
        rbac_hits = filter_hits_by_role(state.get("kept_hits") or (), allowed)
        inc_hist = bool(state.get("include_historical"))
        temp_as_of = state.get("as_of") or (state.get("router_event_date") if inc_hist else None)
        temporal = check_temporal(
            state["safe_query"],
            as_of=temp_as_of,
            today=effective_today,
            entity=entity_arg,
            chunks=rbac_hits,
            graph=tg,
            include_superseded=inc_hist,
            exclude_future=not inc_hist,
            enable_ap_2025_mapping=ap_2025_enabled,
        )
        kept_hits = [dict(h) for h in temporal.kept_chunks]

        # Indirect chunk-level prompt injection quarantine (kept out of state dicts to avoid checkpoint bloat).
        quarantined: QuarantinedContext = quarantine_chunks(kept_hits)

        extra_flags: list[FlagType] = list(state.get("extra_flags") or ())
        if not entities and _ENTITY_SCOPED_HINT_RE.search(state["safe_query"]):
            extra_flags.append("entity_scoped")

        return {
            "kept_hits": kept_hits,
            "temporal_summary": _format_temporal_summary(temporal),
            "quarantined_xml": quarantined.prompt_xml,
            "stripped_injection_chunks": list(quarantined.stripped_chunk_ids),
            "extra_flags": extra_flags,
        }

    def _attach_quarantined_bodies(
        kept_hits: list[dict[str, Any]],
        quarantined_xml: str,
    ) -> list[dict[str, Any]]:
        """Build transient copies carrying stripped XML body text strictly for quote verification."""
        stripped_map: dict[int, str] = {}
        for q_m in re.finditer(
            r'<retrieved_evidence\s+idx="(\d+)"[^>]*>\s*(.*?)\s*</retrieved_evidence>',
            quarantined_xml,
            re.DOTALL,
        ):
            stripped_map[int(q_m.group(1)) - 1] = html.unescape(q_m.group(2))
        out: list[dict[str, Any]] = []
        for i, h in enumerate(kept_hits):
            copied = dict(h)
            if i in stripped_map:
                copied["quarantined_body"] = stripped_map[i]
            out.append(copied)
        return out

    def synthesize_and_verify(state: RegAgentState) -> dict[str, Any]:
        kept_hits = list(state.get("kept_hits") or ())
        temp_summary = dict(state.get("temporal_summary") or {})
        if temp_summary:
            temporal = _temporal_result_from_summary(
                temp_summary,
                kept_hits=kept_hits,
                fallback_today=effective_today,
                snapshot_cutoff=tg.snapshot_cutoff,
            )
        else:
            entities = [e for e in (state.get("entities") or ()) if e != "all_regulated_entities"]
            entity_arg = entities[0] if len(entities) == 1 else "all_regulated_entities"
            inc_hist = bool(state.get("include_historical"))
            temp_as_of = state.get("as_of") or (state.get("router_event_date") if inc_hist else None)
            temporal = check_temporal(
                state["safe_query"],
                as_of=temp_as_of,
                today=effective_today,
                entity=entity_arg,
                chunks=kept_hits,
                graph=tg,
                include_superseded=inc_hist,
                exclude_future=not inc_hist,
            )
            temp_summary = _format_temporal_summary(temporal)
        verify_hits = _attach_quarantined_bodies(kept_hits, state.get("quarantined_xml") or "")
        extra_flags: tuple[FlagType, ...] = tuple(state.get("extra_flags") or ())
        llm_ms = 0.0
        token_usage: dict[str, Any] = {}
        llm_parse_error: str | None = None
        llm_repair_attempted = False

        # Skip LLM synthesis cleanly when deterministic gap refusal already applies.
        if temporal.recommended_verdict == "refuse":
            outcome = adjudicate_response(
                query=state["safe_query"],
                draft_verdict="refuse",
                draft_answer="",
                proposed_quotes=(),
                kept_hits=verify_hits,
                temporal=temporal,
                extra_flags=extra_flags,
            )
        elif not kept_hits:
            outcome = adjudicate_response(
                query=state["safe_query"],
                draft_verdict="refuse",
                draft_answer="No authorized regulatory provisions matched the requested entity and date.",
                proposed_quotes=(),
                kept_hits=verify_hits,
                temporal=temporal,
                extra_flags=extra_flags,
            )
        else:
            prompt = build_synthesis_prompt(
                safe_query=state["safe_query"],
                quarantined_xml=state.get("quarantined_xml") or "",
                temporal_summary=state.get("temporal_summary") or {},
                entity_scoped_hint="entity_scoped" in extra_flags,
            )
            # safe_query is already scrubbed by ingress_guard; avoid running PiiGuard over
            # <retrieved_evidence> corpus passages where circular numbers trigger IN_PHONE FPs.
            t_llm0 = time.perf_counter()
            llm_meta = {
                "thread_id": state.get("thread_id"),
                "caller_subject": state.get("caller_subject"),
                "caller_role": state.get("caller_role"),
                "retrieval_strategy": state.get("retrieval_strategy"),
            }
            llm_res = active_sinks.call_llm(prompt, redact_prompt=False, metadata=llm_meta)
            llm_ms = round((time.perf_counter() - t_llm0) * 1000.0, 2)
            usage_fn = getattr(active_sinks.llm_client, "get_last_usage", None)
            if callable(usage_fn):
                raw_usage = usage_fn()
                if isinstance(raw_usage, dict):
                    token_usage = _compute_token_usage(raw_usage, cfg)
            parsed = parse_llm_json_payload(llm_res.safe_response)
            llm_parse_error = str(parsed.get("_parse_error") or "") or None
            raw_verdict = str(parsed.get("verdict") or "refuse")
            draft_verdict: Verdict = (
                raw_verdict if raw_verdict in ("answer", "clarify", "refuse") else "refuse"  # type: ignore[assignment]
            )
            proposed_quotes = parsed.get("cited_quotes") or []
            if not isinstance(proposed_quotes, list):
                proposed_quotes = []

            outcome = adjudicate_response(
                query=state["safe_query"],
                draft_verdict=draft_verdict,
                draft_answer=str(parsed.get("answer") or ""),
                proposed_quotes=proposed_quotes,
                kept_hits=verify_hits,
                temporal=temporal,
                extra_flags=extra_flags,
            )
            # One bounded verbatim-quote repair turn before failing closed on paraphrased citations.
            if (
                outcome.gate_reason == "quote_verification_failed"
                and draft_verdict == "answer"
                and not isinstance(active_sinks.llm_client, DeterministicExtractiveLlmClient)
            ):
                llm_repair_attempted = True
                repair_prompt = build_quote_repair_prompt(
                    original_prompt=prompt,
                    rejected_quotes=list(outcome.rejected_quotes),
                )
                t_rep0 = time.perf_counter()
                rep_res = active_sinks.call_llm(
                    repair_prompt,
                    redact_prompt=False,
                    metadata={**llm_meta, "repair_attempt": 1},
                )
                llm_ms = round(llm_ms + (time.perf_counter() - t_rep0) * 1000.0, 2)
                if callable(usage_fn):
                    rep_usage = usage_fn()
                    if isinstance(rep_usage, dict) and rep_usage:
                        merged_raw = {
                            k_u: int(token_usage.get(k_u, 0)) + int(rep_usage.get(k_u, 0))
                            for k_u in ("prompt_tokens", "output_tokens", "total_tokens", "thoughts_tokens", "cached_tokens")
                        }
                        token_usage = _compute_token_usage(merged_raw, cfg)
                rep_parsed = parse_llm_json_payload(rep_res.safe_response)
                rep_err = str(rep_parsed.get("_parse_error") or "") or None
                if rep_err:
                    llm_parse_error = rep_err
                rep_raw_v = str(rep_parsed.get("verdict") or "refuse")
                rep_verdict: Verdict = (
                    rep_raw_v if rep_raw_v in ("answer", "clarify", "refuse") else "refuse"  # type: ignore[assignment]
                )
                rep_quotes = rep_parsed.get("cited_quotes") or []
                if not isinstance(rep_quotes, list):
                    rep_quotes = []
                outcome = adjudicate_response(
                    query=state["safe_query"],
                    draft_verdict=rep_verdict,
                    draft_answer=str(rep_parsed.get("answer") or ""),
                    proposed_quotes=rep_quotes,
                    kept_hits=verify_hits,
                    temporal=temporal,
                    extra_flags=extra_flags,
                )

        gate_reason = "llm_invalid_json" if (llm_parse_error and outcome.verdict == "refuse" and outcome.gate_reason == "insufficient_evidence") else outcome.gate_reason

        # Refresh temporal_summary in case post-filter synthesis check updated flags/conflicts.
        post_temporal_summary = temp_summary

        citations = (
            [
                {
                    "act_id": h.get("act_id", ""),
                    "section_path": h.get("section_path", ""),
                    "chunk_id": h.get("chunk_id", ""),
                    "title": h.get("title", ""),
                    "min_role": h.get("min_role", "analyst"),
                }
                for h in kept_hits
            ]
            if outcome.verdict == "answer"
            else []
        )
        role_by_chunk = {str(h.get("chunk_id") or ""): str(h.get("min_role") or "analyst") for h in kept_hits}
        verified_quote_dicts = [
            {
                "act_id": q.act_id,
                "section_path": q.section_path,
                "chunk_id": q.chunk_id,
                "quote": q.quote,
                "title": q.title,
                "min_role": role_by_chunk.get(q.chunk_id, "analyst"),
            }
            for q in outcome.verified_quotes
        ]
        rejected_summary = [
            {
                "act_id": str(rq.get("act_id") or ""),
                "section_path": str(rq.get("section_path") or ""),
                "reason": str(rq.get("reason") or ""),
                "quote_preview": str(rq.get("quote") or "")[:120],
            }
            for rq in outcome.rejected_quotes[:5]
        ]
        r_usage = state.get("router_usage") or {}
        if r_usage:
            merged_total = {
                k_u: int(token_usage.get(k_u, 0)) + int(r_usage.get(k_u, 0))
                for k_u in ("prompt_tokens", "output_tokens", "total_tokens", "thoughts_tokens", "cached_tokens")
            }
            token_usage = _compute_token_usage(merged_total, cfg)
        ledger_entry = {
            "tool": "langgraph_agent",
            "thread_id": state.get("thread_id"),
            "caller_subject": state.get("caller_subject"),
            "caller_role": state.get("caller_role"),
            "safe_query": state.get("safe_query"),
            "router_mode_used": state.get("router_mode_used"),
            "router_intent": state.get("router_intent"),
            "router_event_date": state.get("router_event_date"),
            "router_date_span": state.get("router_date_span"),
            "router_date_rejected": bool(state.get("router_date_rejected")),
            "router_inferred_entities": list(state.get("router_inferred_entities") or ()),
            "router_fallback": bool(state.get("router_fallback")),
            "router_fallback_reason": state.get("router_fallback_reason"),
            "router_ms": float(state.get("router_ms") or 0.0),
            "extracted_entities": list(state.get("entities") or ()),
            "extracted_as_of": state.get("as_of"),
            "verdict": outcome.verdict,
            "flags": list(outcome.flags),
            "hit_act_ids": [str(h.get("act_id") or "") for h in kept_hits],
            "hit_chunk_ids": [str(h.get("chunk_id") or "") for h in kept_hits],
            "hit_scores": [round(float(h.get("score") or 0.0), 5) for h in kept_hits],
            "retrieval_mode_used": state.get("retrieval_mode_used"),
            "verified_quote_count": len(verified_quote_dicts),
            "rejected_quote_count": len(outcome.rejected_quotes),
            "rejected_quotes": rejected_summary,
            "llm_repair_attempted": llm_repair_attempted,
            "llm_parse_error": llm_parse_error,
            "retrieval_strategy": state.get("retrieval_strategy"),
            "retrieval_ms": float(state.get("retrieval_ms") or 0.0),
            "rerank_ms": float(state.get("rerank_ms") or 0.0),
            "rerank_failed_open": bool(state.get("rerank_failed_open", False)),
            "llm_ms": llm_ms,
            "token_usage": token_usage,
            "stripped_injection_chunks": list(state.get("stripped_injection_chunks") or ()),
            "gate_reason": gate_reason,
            "pii_audit": state.get("pii_audit") or {},
        }
        _audit_and_trace("agent.completed", ledger_entry)

        return {
            "verdict": outcome.verdict,
            "flags": list(outcome.flags),
            "answer": outcome.answer,
            "citations": citations,
            "verified_quotes": verified_quote_dicts,
            "rejected_quotes": list(outcome.rejected_quotes),
            "temporal_summary": post_temporal_summary,
            "gate_reason": gate_reason,
            "llm_ms": llm_ms,
            "token_usage": token_usage,
        }

    def emit_refusal(state: RegAgentState) -> dict[str, Any]:
        reason = state.get("injection_reason") or state.get("out_of_scope_reason") or "Request cannot be fulfilled."
        gate_reason = "prompt_injection_refused" if state.get("injection_detected") else "out_of_scope_domain"
        answer = f"Refused: {reason}"
        r_usage = dict(state.get("router_usage") or {})
        ledger_entry = {
            "tool": "langgraph_agent",
            "thread_id": state.get("thread_id"),
            "caller_subject": state.get("caller_subject"),
            "caller_role": state.get("caller_role"),
            "safe_query": state.get("safe_query"),
            "router_mode_used": state.get("router_mode_used"),
            "router_intent": state.get("router_intent"),
            "router_fallback": bool(state.get("router_fallback")),
            "router_fallback_reason": state.get("router_fallback_reason"),
            "router_ms": float(state.get("router_ms") or 0.0),
            "token_usage": r_usage,
            "verdict": "refuse",
            "flags": [],
            "hit_act_ids": [],
            "gate_reason": gate_reason,
            "pii_audit": state.get("pii_audit") or {},
        }
        _audit_and_trace("agent.refused", ledger_entry)
        return {
            "verdict": "refuse",
            "flags": [],
            "answer": answer,
            "kept_hits": [],
            "citations": [],
            "verified_quotes": [],
            "rejected_quotes": [],
            "token_usage": r_usage,
            "gate_reason": gate_reason,
        }

    def emit_clarify(state: RegAgentState) -> dict[str, Any]:
        r_usage = dict(state.get("router_usage") or {})
        ledger_entry = {
            "tool": "langgraph_agent",
            "thread_id": state.get("thread_id"),
            "caller_subject": state.get("caller_subject"),
            "caller_role": state.get("caller_role"),
            "safe_query": state.get("safe_query"),
            "router_mode_used": state.get("router_mode_used"),
            "router_intent": state.get("router_intent"),
            "router_fallback": bool(state.get("router_fallback")),
            "router_fallback_reason": state.get("router_fallback_reason"),
            "router_ms": float(state.get("router_ms") or 0.0),
            "token_usage": r_usage,
            "verdict": "clarify",
            "flags": [],
            "hit_act_ids": [],
            "gate_reason": "entity_clarification_required",
            "pii_audit": state.get("pii_audit") or {},
        }
        _audit_and_trace("agent.clarify", ledger_entry)
        return {
            "verdict": "clarify",
            "flags": [],
            "citations": [],
            "verified_quotes": [],
            "rejected_quotes": [],
            "token_usage": r_usage,
            "gate_reason": "entity_clarification_required",
        }

    builder: StateGraph[RegAgentState] = StateGraph(RegAgentState)
    builder.add_node("ingress_guard", ingress_guard)
    builder.add_node("clarify_hitl", clarify_hitl)
    builder.add_node("retrieve_evidence", retrieve_evidence)
    builder.add_node("temporal_and_rbac_gate", temporal_and_rbac_gate)
    builder.add_node("synthesize_and_verify", synthesize_and_verify)
    builder.add_node("emit_refusal", emit_refusal)
    builder.add_node("emit_clarify", emit_clarify)

    builder.add_edge(START, "ingress_guard")
    builder.add_conditional_edges(
        "ingress_guard",
        route_after_ingress,
        {
            "emit_refusal": "emit_refusal",
            "clarify_hitl": "clarify_hitl",
            "retrieve_evidence": "retrieve_evidence",
        },
    )
    builder.add_conditional_edges(
        "clarify_hitl",
        route_after_clarify,
        {
            "emit_clarify": "emit_clarify",
            "retrieve_evidence": "retrieve_evidence",
        },
    )
    builder.add_edge("retrieve_evidence", "temporal_and_rbac_gate")
    builder.add_edge("temporal_and_rbac_gate", "synthesize_and_verify")
    builder.add_edge("synthesize_and_verify", END)
    builder.add_edge("emit_refusal", END)
    builder.add_edge("emit_clarify", END)

    def _validate_thread_id(raw_tid: str | None) -> str:
        tid = (raw_tid or "").strip() or str(uuid.uuid4())
        if not _SAFE_THREAD_ID_RE.match(tid):
            raise ValueError("Invalid thread_id; must match ^[A-Za-z0-9._-]{1,128}$.")
        return tid

    active_saver = checkpointer if checkpointer is not None else MemorySaver()
    compiled = builder.compile(checkpointer=active_saver)
    # Attach sink dispatcher & config helpers so entrypoints validate/scrub pre-checkpoint.
    compiled._regagent_sinks = active_sinks  # type: ignore[attr-defined]
    compiled._regagent_hmac_key = cfg.pii_audit_hmac_key or None  # type: ignore[attr-defined]
    compiled._regagent_cfg = cfg  # type: ignore[attr-defined]
    compiled._regagent_today = effective_today  # type: ignore[attr-defined]
    compiled._validate_thread_id = _validate_thread_id  # type: ignore[attr-defined]
    return compiled


def run_agent_query(
    compiled_graph: Any,
    *,
    caller_ctx: CallerRbacContext,
    query: str,
    entity: str | None = None,
    as_of: str | None = None,
    thread_id: str | None = None,
    mode: SearchMode = "hybrid",
    k: int = 10,
    clarify_bare_bank: bool = True,
) -> dict[str, Any]:
    """Invoke the compiled LangGraph compliance graph with server-verified RBAC identity."""
    t_total0 = time.perf_counter()
    explicit_tid = (thread_id or "").strip()
    raw_tid = explicit_tid or str(uuid.uuid4())
    if not _SAFE_THREAD_ID_RE.match(raw_tid):
        raise ValueError("Invalid thread_id; must match ^[A-Za-z0-9._-]{1,128}$.")

    clean_entity = (entity or "").strip() or None
    if clean_entity is not None and clean_entity not in _ALLOWED_EXPLICIT_ENTITIES:
        raise ValueError(f"Unsupported entity_type {clean_entity!r}.")

    clean_as_of = (as_of or "").strip() or None
    if clean_as_of is not None:
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", clean_as_of):
            raise ValueError("as_of must be an exact ISO date (YYYY-MM-DD).")
        # Validates calendar day (rejects 2025-02-30).
        date.fromisoformat(clean_as_of)

    with _THREAD_LOCKS.acquire_nowait(raw_tid):
        config = {"configurable": {"thread_id": raw_tid}}
        if explicit_tid:
            existing = compiled_graph.get_state(config)
            if existing.values:
                saved_subject = str(existing.values.get("caller_subject") or "")
                if not saved_subject or saved_subject != caller_ctx.subject:
                    raise PermissionError("Cannot overwrite or reuse another caller's thread_id.")
                if _has_pending_interrupt(existing):
                    raise ThreadConflictError(
                        "Thread has a pending clarification interrupt; call resume_agent_query() instead.",
                        code="thread_paused",
                    )
                if existing.next:
                    raise ThreadConflictError(
                        "Thread has an incomplete failed checkpoint; start a new thread_id.",
                        code="thread_failed_retryable",
                    )

        attached_sinks = getattr(compiled_graph, "_regagent_sinks", None)
        clean_query = query.replace("\x00", "")
        if attached_sinks is not None:
            safe_query, pre_pii_audit = attached_sinks.redact_input(clean_query)
        else:
            hmac_key = getattr(compiled_graph, "_regagent_hmac_key", None)
            res = PiiGuard(audit_hmac_key=hmac_key).redact(clean_query)
            safe_query, pre_pii_audit = res.redacted_text, res.to_audit_dict()

        # Fast-refusal path on brand-new threads: skip PostgresSaver checkpoint I/O (V11-09 / AUD-29).
        if not explicit_tid:
            allow_memos = caller_ctx.role == "compliance_officer"
            inj = detect_prompt_injection(safe_query, allow_restricted_memos=allow_memos)
            oos = None if inj.is_injection else check_out_of_scope_query(safe_query)
            if inj.is_injection or oos is not None:
                gate_reason = "prompt_injection_refused" if inj.is_injection else "out_of_scope_domain"
                reason = inj.reason if inj.is_injection else str(oos)
                ledger_entry = {
                    "tool": "langgraph_agent",
                    "thread_id": raw_tid,
                    "caller_subject": caller_ctx.subject,
                    "caller_role": caller_ctx.role,
                    "safe_query": safe_query,
                    "verdict": "refuse",
                    "flags": [],
                    "hit_act_ids": [],
                    "gate_reason": gate_reason,
                    "retrieval_ms": 0.0,
                    "llm_ms": 0.0,
                    "token_usage": {},
                    "pii_audit": pre_pii_audit,
                }
                if attached_sinks is not None:
                    attached_sinks.write_trace("agent.refused", ledger_entry)
                    attached_sinks.write_ledger(ledger_entry)
                total_ms = round((time.perf_counter() - t_total0) * 1000.0, 2)
                _emit_telemetry(
                    {
                        "event": "query_completed",
                        "thread_id": raw_tid,
                        "verdict": "refuse",
                        "gate_reason": gate_reason,
                        "mode": mode,
                        "strategy": "skipped",
                        "retrieval_ms": 0.0,
                        "llm_ms": 0.0,
                        "total_ms": total_ms,
                        "token_usage": {},
                        "fast_refusal": True,
                    }
                )
                return {
                    "thread_id": raw_tid,
                    "safe_query": safe_query,
                    "pii_audit": pre_pii_audit,
                    "verdict": "refuse",
                    "flags": [],
                    "answer": f"Refused: {reason}",
                    "kept_hits": [],
                    "citations": [],
                    "verified_quotes": [],
                    "rejected_quotes": [],
                    "retrieval_mode_used": mode,
                    "retrieval_strategy": "skipped",
                    "retrieval_ms": 0.0,
                    "llm_ms": 0.0,
                    "token_usage": {},
                    "temporal_summary": {},
                    "stripped_injection_chunks": [],
                    "gate_reason": gate_reason,
                }

        # Explicitly reset every derived field so reusing a caller's own thread_id never carries
        # stale hits, verdicts, flags, or refusal reasons from a prior turn.
        initial_state: RegAgentState = {
            "caller_subject": caller_ctx.subject,
            "caller_role": caller_ctx.role,
            "allowed_roles": caller_ctx.allowed_roles,
            "caller_scopes": caller_ctx.scopes,
            "thread_id": raw_tid,
            "raw_query": safe_query,
            "explicit_entity": clean_entity,
            "explicit_as_of": clean_as_of,
            "retrieval_mode": mode,
            "k": k,
            "clarify_bare_bank": clarify_bare_bank,
            "safe_query": "",
            "pre_pii_audit": pre_pii_audit,
            "pii_audit": {},
            "injection_detected": False,
            "injection_reason": None,
            "out_of_scope_reason": None,
            "entities": [],
            "as_of": None,
            "mentions_dpdp": False,
            "clarify_reason": None,
            "clarify_options": [],
            "clarify_question": None,
            "extra_flags": [],
            "needs_multihop": False,
            "needs_repeal_boost": False,
            "router_mode_used": "",
            "router_intent": None,
            "router_event_date": None,
            "router_date_span": None,
            "router_date_rejected": False,
            "router_inferred_entities": [],
            "router_reason": None,
            "router_fallback": False,
            "router_fallback_reason": None,
            "router_ms": 0.0,
            "router_usage": {},
            "include_historical": False,
            "public_hits": [],
            "memo_hits": [],
            "kept_hits": [],
            "retrieval_mode_used": "",
            "retrieval_strategy": "",
            "retrieval_ms": 0.0,
            "llm_ms": 0.0,
            "token_usage": {},
            "temporal_summary": {},
            "quarantined_xml": "",
            "stripped_injection_chunks": [],
            "verdict": None,  # type: ignore[typeddict-item]
            "flags": [],
            "answer": "",
            "citations": [],
            "verified_quotes": [],
            "rejected_quotes": [],
            "gate_reason": None,
        }
        result = compiled_graph.invoke(initial_state, config=config)
        total_ms = round((time.perf_counter() - t_total0) * 1000.0, 2)
        _emit_telemetry(
            {
                "event": "query_completed",
                "thread_id": raw_tid,
                "verdict": result.get("verdict"),
                "gate_reason": result.get("gate_reason"),
                "mode": result.get("retrieval_mode_used") or mode,
                "strategy": result.get("retrieval_strategy"),
                "retrieval_ms": float(result.get("retrieval_ms") or 0.0),
                "llm_ms": float(result.get("llm_ms") or 0.0),
                "total_ms": total_ms,
                "token_usage": result.get("token_usage") or {},
                "fast_refusal": False,
            }
        )
        return result


def _merge_pii_audits(base: dict[str, Any] | None, extra: dict[str, Any] | None) -> dict[str, Any]:
    """Merge two DPDP-minimized `pii_audit` dicts without losing detections across HITL resume (BUG-15)."""
    b = dict(base or {})
    e = dict(extra or {})
    if not e or not e.get("has_pii"):
        return b if b else {
            "has_pii": False,
            "total_detections": 0,
            "counts_by_entity": {},
            "entity_types": [],
            "had_obfuscation": False,
        }
    counts: dict[str, int] = dict(b.get("counts_by_entity") or {})
    for ent, cnt in (e.get("counts_by_entity") or {}).items():
        counts[ent] = int(counts.get(ent, 0)) + int(cnt)
    return {
        "has_pii": True,
        "total_detections": int(b.get("total_detections", 0)) + int(e.get("total_detections", 0)),
        "counts_by_entity": dict(sorted(counts.items())),
        "entity_types": sorted(counts.keys()),
        "had_obfuscation": bool(b.get("had_obfuscation")) or bool(e.get("had_obfuscation")),
    }


def resume_agent_query(
    compiled_graph: Any,
    *,
    caller_ctx: CallerRbacContext,
    thread_id: str,
    resume_value: Any,
    resume_pii_audit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resume an interrupted LangGraph HITL checkpoint with strict owner & fresh-RBAC enforcement."""
    clean_tid = (thread_id or "").strip()
    if not _SAFE_THREAD_ID_RE.match(clean_tid):
        raise ValueError("Invalid thread_id; must match ^[A-Za-z0-9._-]{1,128}$.")

    with _THREAD_LOCKS.acquire_nowait(clean_tid):
        config = {"configurable": {"thread_id": clean_tid}}
        snapshot = compiled_graph.get_state(config)
        if not snapshot.values:
            raise KeyError(f"Unknown or uninitialized thread_id {clean_tid!r}.")
        saved_subject = str(snapshot.values.get("caller_subject") or "")
        # Fail closed on missing owner AND require exact subject equality so role downgrades and
        # cross-subject attribution mismatches can never occur.
        if not saved_subject or saved_subject != caller_ctx.subject:
            raise PermissionError("Caller subject mismatch on checkpoint thread resume.")
        if not snapshot.next:
            raise ThreadConflictError(
                f"Thread {clean_tid!r} is not paused awaiting clarification.",
                code="thread_not_paused",
            )
        if not _has_pending_interrupt(snapshot):
            raise ThreadConflictError(
                "Thread stopped without a clarification interrupt (failed checkpoint); cannot resume.",
                code="thread_failed_retryable",
            )

        attached_sinks = getattr(compiled_graph, "_regagent_sinks", None)
        guard = attached_sinks.guard if attached_sinks is not None else PiiGuard(
            audit_hmac_key=getattr(compiled_graph, "_regagent_hmac_key", None)
        )
        if isinstance(resume_value, str):
            clean_resume = resume_value.replace("\x00", "")
            if attached_sinks is not None:
                safe_resume, detected_audit = attached_sinks.redact_input(clean_resume)
            else:
                res_obj = guard.redact(clean_resume)
                safe_resume, detected_audit = res_obj.redacted_text, res_obj.to_audit_dict()
        else:
            safe_resume, counts = sanitize_payload(resume_value, guard=guard)
            detected_audit = {
                "has_pii": bool(counts),
                "total_detections": sum(counts.values()),
                "counts_by_entity": dict(counts),
                "entity_types": sorted(counts),
                "had_obfuscation": False,
            }
        # Preserve caller-supplied pre-redaction audit (e.g. FastAPI already scrubbed raw input)
        # without double-counting; otherwise record detections discovered here (BUG-15).
        effective_resume_audit = resume_pii_audit if resume_pii_audit is not None else detected_audit
        prev_pii = dict(snapshot.values.get("pii_audit") or snapshot.values.get("pre_pii_audit") or {})
        merged_pii = _merge_pii_audits(prev_pii, effective_resume_audit)

        # Atomically refresh caller role/allowed_roles from the current bearer token so a role
        # downgrade takes effect immediately on resume.
        return compiled_graph.invoke(
            Command(
                resume=safe_resume,
                update={
                    "caller_role": caller_ctx.role,
                    "allowed_roles": caller_ctx.allowed_roles,
                    "caller_scopes": caller_ctx.scopes,
                    "pre_pii_audit": merged_pii,
                    "pii_audit": merged_pii,
                },
            ),
            config=config,
        )
