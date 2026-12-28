"""Stateful LangGraph router, HITL disambiguation, multi-hop search, and quote verification."""
from __future__ import annotations

import re
import uuid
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
    build_synthesis_prompt,
    parse_llm_json_payload,
)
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
from regagent.temporal.check import check_temporal, find_cited_legacy_instruments
from regagent.temporal.graph import TemporalGraph, parse_as_of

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
# Numeric-divergence clarify patterns (clr_05, clr_06) where entity directions specify distinct caps.
_CLARIFY_DIVERGENT_CAP_RE = re.compile(
    r"(?:(?=.*\baadhaar\s+otp[- ]based\s+e-?kyc\b)(?=.*\b(?:limit|cap|balance|credit)\b)"
    r"|(?=.*\b(?:low[- ]value\s+account|relaxed\s+kyc)\b)(?=.*\b(?:withdrawal|balance|credit|ceiling|cap|limit)\b))",
    re.IGNORECASE,
)
# Bare retail "bank" phrasing (`tmp_04`, `tmp_05`, `kd_06`) excluding technical terms ("respondent bank", "shell bank", etc.).
_GENERIC_BANK_RE = re.compile(
    r"(?<!respondent\s)(?<!correspondent\s)(?<!shell\s)(?<!central\s)(?<!co-operative\s)(?<!cooperative\s)\b(?:retail\s+bank|banks?|bank\s+customer)\b",
    re.IGNORECASE,
)
_ENTITY_SCOPED_HINT_RE = re.compile(
    r"\b(?:payable[- ]through|correspondent\s+bank|shell\s+bank|travel\s+cards?|demand\s+drafts?|pay\s+orders?|banker'?s\s+cheques?)\b",
    re.IGNORECASE,
)


class ThreadConflictError(RuntimeError):
    """Raised when starting a query on a paused thread or resuming a non-interrupted thread."""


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

    # Retrieval & temporal gate artifacts
    public_hits: list[dict[str, Any]]
    memo_hits: list[dict[str, Any]]
    kept_hits: list[dict[str, Any]]
    retrieval_mode_used: str
    retrieval_strategy: str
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
) -> Any:
    """Compile the stateful Phase 5b LangGraph compliance agent over RBAC & zero-leak boundaries."""
    cfg = settings or Settings()
    tg = temporal_graph or TemporalGraph.from_yaml(
        series_path=cfg.series_graph_path,
        slice_path=cfg.slice_config_path,
    )
    active_guard = guard or PiiGuard(audit_hmac_key=cfg.pii_audit_hmac_key or None)
    active_llm = llm_client or DeterministicExtractiveLlmClient()
    active_sinks = sinks or SafeSinkDispatcher(guard=active_guard, llm_client=active_llm)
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
        pre_audit = state.get("pre_pii_audit")
        if isinstance(pre_audit, dict) and pre_audit.get("has_pii"):
            if pii_audit.get("has_pii"):
                counts = dict(pre_audit.get("counts_by_entity") or {})
                for ent, cnt in (pii_audit.get("counts_by_entity") or {}).items():
                    counts[ent] = counts.get(ent, 0) + cnt
                hmacs = list(
                    dict.fromkeys(
                        [*(pre_audit.get("value_hmacs") or ()), *(pii_audit.get("value_hmacs") or ())]
                    )
                )
                merged_audit = {
                    "has_pii": True,
                    "total_detections": int(pre_audit.get("total_detections") or 0)
                    + int(pii_audit.get("total_detections") or 0),
                    "counts_by_entity": dict(sorted(counts.items())),
                    "entity_types": sorted(counts),
                    "had_obfuscation": bool(
                        pre_audit.get("had_obfuscation") or pii_audit.get("had_obfuscation")
                    ),
                }
                if hmacs:
                    merged_audit["value_hmacs"] = hmacs
            else:
                merged_audit = pre_audit

        inj = detect_prompt_injection(safe_query)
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
            }

        extracted = extract_query_filters(safe_query)
        explicit_entity = (state.get("explicit_entity") or "").strip() or None
        if explicit_entity == "all_regulated_entities":
            resolved_entities = ["all_regulated_entities"]
        elif explicit_entity:
            resolved_entities = [explicit_entity]
        else:
            resolved_entities = [e for e in extracted.entities if e != "all_regulated_entities"]

        raw_as_of = (state.get("explicit_as_of") or "").strip() or extracted.as_of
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
        needs_repeal_boost = bool(cited_legacy or _REPEAL_OR_VALIDITY_RE.search(safe_query))

        clarify_reason: str | None = None
        clarify_question: str | None = None
        clarify_options: list[str] = []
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
            elif clarify_bare_bank and _GENERIC_BANK_RE.search(safe_query):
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
        )
        return {
            "public_hits": routed.public_hits,
            "memo_hits": routed.memo_hits,
            "kept_hits": routed.hits,
            "retrieval_mode_used": routed.retrieval_mode,
            "retrieval_strategy": routed.retrieval_strategy,
        }

    def temporal_and_rbac_gate(state: RegAgentState) -> dict[str, Any]:
        entities = [e for e in (state.get("entities") or ()) if e != "all_regulated_entities"]
        entity_arg = entities[0] if len(entities) == 1 else "all_regulated_entities"
        temporal = check_temporal(
            state["safe_query"],
            as_of=state.get("as_of"),
            today=today,
            entity=entity_arg,
            chunks=state.get("kept_hits") or (),
            graph=tg,
        )
        allowed = tuple(state["allowed_roles"])
        # Layer-2 independent RBAC post-filter BEFORE computing temporal_summary (AUD-19).
        kept_hits = filter_hits_by_role(temporal.kept_chunks, allowed)
        temporal = check_temporal(
            state["safe_query"],
            as_of=state.get("as_of"),
            today=today,
            entity=entity_arg,
            chunks=kept_hits,
            graph=tg,
        )
        kept_hits = list(temporal.kept_chunks)

        # Indirect chunk-level prompt injection quarantine.
        quarantined: QuarantinedContext = quarantine_chunks(kept_hits)
        # Attach stripped body text solely for exact-quote verification so unstripped poison
        # cannot verify inside verify_quotes_against_hits().
        import re as _re_local

        stripped_map: dict[str, str] = {}
        for q_m in _re_local.finditer(
            r'<retrieved_evidence\s+idx="\d+"[^>]*>\s*(.*?)\s*</retrieved_evidence>',
            quarantined.prompt_xml,
            _re_local.DOTALL,
        ):
            import html as _html_local

            stripped_map[str(len(stripped_map))] = _html_local.unescape(q_m.group(1))
        for i, h in enumerate(kept_hits):
            if str(i) in stripped_map:
                h["quarantined_body"] = stripped_map[str(i)]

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

    def synthesize_and_verify(state: RegAgentState) -> dict[str, Any]:
        entities = [e for e in (state.get("entities") or ()) if e != "all_regulated_entities"]
        entity_arg = entities[0] if len(entities) == 1 else "all_regulated_entities"
        temporal = check_temporal(
            state["safe_query"],
            as_of=state.get("as_of"),
            today=today,
            entity=entity_arg,
            chunks=state.get("kept_hits") or (),
            graph=tg,
        )
        kept_hits = list(state.get("kept_hits") or ())
        extra_flags: tuple[FlagType, ...] = tuple(state.get("extra_flags") or ())

        # Skip LLM synthesis cleanly when deterministic gap refusal already applies.
        if temporal.recommended_verdict == "refuse":
            outcome = adjudicate_response(
                query=state["safe_query"],
                draft_verdict="refuse",
                draft_answer="",
                proposed_quotes=(),
                kept_hits=kept_hits,
                temporal=temporal,
                extra_flags=extra_flags,
            )
        elif not kept_hits:
            outcome = adjudicate_response(
                query=state["safe_query"],
                draft_verdict="refuse",
                draft_answer="No authorized regulatory provisions matched the requested entity and date.",
                proposed_quotes=(),
                kept_hits=kept_hits,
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
            llm_res = active_sinks.call_llm(
                prompt,
                redact_prompt=False,
                metadata={
                    "thread_id": state.get("thread_id"),
                    "caller_subject": state.get("caller_subject"),
                    "caller_role": state.get("caller_role"),
                    "retrieval_strategy": state.get("retrieval_strategy"),
                },
            )
            parsed = parse_llm_json_payload(llm_res.safe_response)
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
                kept_hits=kept_hits,
                temporal=temporal,
                extra_flags=extra_flags,
            )

        # Refresh temporal_summary in case post-filter synthesis check updated flags/conflicts.
        post_temporal_summary = _format_temporal_summary(temporal)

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
        verified_quote_dicts = [
            {
                "act_id": q.act_id,
                "section_path": q.section_path,
                "chunk_id": q.chunk_id,
                "quote": q.quote,
                "title": q.title,
            }
            for q in outcome.verified_quotes
        ]
        ledger_entry = {
            "tool": "langgraph_agent",
            "thread_id": state.get("thread_id"),
            "caller_subject": state.get("caller_subject"),
            "caller_role": state.get("caller_role"),
            "safe_query": state.get("safe_query"),
            "verdict": outcome.verdict,
            "flags": list(outcome.flags),
            "hit_act_ids": [str(h.get("act_id") or "") for h in kept_hits],
            "verified_quote_count": len(verified_quote_dicts),
            "rejected_quote_count": len(outcome.rejected_quotes),
            "retrieval_strategy": state.get("retrieval_strategy"),
            "stripped_injection_chunks": list(state.get("stripped_injection_chunks") or ()),
            "gate_reason": outcome.gate_reason,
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
            "gate_reason": outcome.gate_reason,
        }

    def emit_refusal(state: RegAgentState) -> dict[str, Any]:
        reason = state.get("injection_reason") or state.get("out_of_scope_reason") or "Request cannot be fulfilled."
        gate_reason = "prompt_injection_refused" if state.get("injection_detected") else "out_of_scope_domain"
        answer = f"Refused: {reason}"
        ledger_entry = {
            "tool": "langgraph_agent",
            "thread_id": state.get("thread_id"),
            "caller_subject": state.get("caller_subject"),
            "caller_role": state.get("caller_role"),
            "safe_query": state.get("safe_query"),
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
            "gate_reason": gate_reason,
        }

    def emit_clarify(state: RegAgentState) -> dict[str, Any]:
        ledger_entry = {
            "tool": "langgraph_agent",
            "thread_id": state.get("thread_id"),
            "caller_subject": state.get("caller_subject"),
            "caller_role": state.get("caller_role"),
            "safe_query": state.get("safe_query"),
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
    raw_tid = (thread_id or "").strip() or str(uuid.uuid4())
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

    config = {"configurable": {"thread_id": raw_tid}}
    existing = compiled_graph.get_state(config)
    if existing.values:
        saved_subject = str(existing.values.get("caller_subject") or "")
        if not saved_subject or saved_subject != caller_ctx.subject:
            raise PermissionError("Cannot overwrite or reuse another caller's thread_id.")
        if existing.next:
            raise ThreadConflictError(
                "Thread has a pending clarification interrupt; call resume_agent_query() instead."
            )

    attached_sinks = getattr(compiled_graph, "_regagent_sinks", None)
    if attached_sinks is not None:
        safe_query, pre_pii_audit = attached_sinks.redact_input(query)
    else:
        hmac_key = getattr(compiled_graph, "_regagent_hmac_key", None)
        res = PiiGuard(audit_hmac_key=hmac_key).redact(query)
        safe_query, pre_pii_audit = res.redacted_text, res.to_audit_dict()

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
        "public_hits": [],
        "memo_hits": [],
        "kept_hits": [],
        "retrieval_mode_used": "",
        "retrieval_strategy": "",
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
    return compiled_graph.invoke(initial_state, config=config)


def resume_agent_query(
    compiled_graph: Any,
    *,
    caller_ctx: CallerRbacContext,
    thread_id: str,
    resume_value: Any,
) -> dict[str, Any]:
    """Resume an interrupted LangGraph HITL checkpoint with strict owner & fresh-RBAC enforcement."""
    clean_tid = (thread_id or "").strip()
    if not _SAFE_THREAD_ID_RE.match(clean_tid):
        raise ValueError("Invalid thread_id; must match ^[A-Za-z0-9._-]{1,128}$.")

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
        raise ThreadConflictError(f"Thread {clean_tid!r} is not paused awaiting clarification.")

    attached_sinks = getattr(compiled_graph, "_regagent_sinks", None)
    guard = attached_sinks.guard if attached_sinks is not None else PiiGuard(
        audit_hmac_key=getattr(compiled_graph, "_regagent_hmac_key", None)
    )
    if isinstance(resume_value, str):
        safe_resume: Any = (
            attached_sinks.redact_input(resume_value)[0]
            if attached_sinks is not None
            else guard.redact(resume_value).redacted_text
        )
    else:
        safe_resume, _ = sanitize_payload(resume_value, guard=guard)

    # Atomically refresh caller role/allowed_roles from the current bearer token so a role
    # downgrade takes effect immediately on resume.
    return compiled_graph.invoke(
        Command(
            resume=safe_resume,
            update={
                "caller_role": caller_ctx.role,
                "allowed_roles": caller_ctx.allowed_roles,
                "caller_scopes": caller_ctx.scopes,
            },
        ),
        config=config,
    )
