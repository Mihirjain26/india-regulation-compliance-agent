"""RBAC-scoped tool adapters binding FastMCP backend logic for LangGraph execution."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from regagent.ingest.chunk import is_repeal_or_saving_text
from regagent.mcp.auth import CallerRbacContext, filter_hits_by_role
from regagent.mcp.server import RegulationBackend, _merge_public_and_memo_hits
from regagent.retrieval.hybrid import SearchMode
from regagent.retrieval.parent_expand import expand_short_section_chunks
from regagent.retrieval.rerank import ListwiseReranker
from regagent.temporal.graph import (
    DPDP_ACT_ID,
    DPDP_RULES_ID,
    TemporalGraph,
    parse_as_of,
    today_ist,
)


@dataclass(frozen=True)
class RoutedSearchOutput:
    """Merged RBAC-safe public + memo retrieval hits plus strategy & reranker telemetry."""

    hits: list[dict[str, Any]]
    public_hits: list[dict[str, Any]]
    memo_hits: list[dict[str, Any]]
    retrieval_mode: str
    retrieval_strategy: str
    rerank_ms: float = 0.0
    rerank_failed_open: bool = False
    rerank_fail_reason: str | None = None
    rerank_usage: dict[str, int] | None = None


def _interleave_dedup(
    primary: Sequence[dict[str, Any]],
    secondary: Sequence[dict[str, Any]],
    *,
    k: int,
) -> list[dict[str, Any]]:
    """Round-robin interleave two hit lists by `chunk_id` so secondary hops aren't crowded out."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    max_len = max(len(primary), len(secondary))
    for i in range(max_len):
        for stream in (primary, secondary):
            if i >= len(stream):
                continue
            item = dict(stream[i])
            cid = str(item.get("chunk_id") or f"anon_{len(out)}")
            if cid in seen:
                continue
            seen.add(cid)
            out.append(item)
            if len(out) >= k:
                return out
    return out


def _prepend_secondary(
    primary: Sequence[dict[str, Any]],
    boost_hits: Sequence[dict[str, Any]],
    *,
    k: int,
    anchor_rank: int = 1,
) -> list[dict[str, Any]]:
    """Insert `boost_hits` cleanly near the top of `primary` without dropping top-1 context."""
    head = [dict(h) for h in primary[:anchor_rank]]
    tail = [dict(h) for h in primary[anchor_rank:]]
    ordered = [*head, *(dict(h) for h in boost_hits), *tail]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in ordered:
        cid = str(item.get("chunk_id") or f"anon_{len(out)}")
        if cid in seen:
            continue
        seen.add(cid)
        out.append(item)
        if len(out) >= k:
            break
    return out


_MULTIHOP_SPLIT_RE = re.compile(
    r"(?:\band\s+(?:how|what|when|which)\s+(?:does|do|must|should|under)\s+(?:a\s+|the\s+)?dpdp\b"
    r"|\band\s+(?:how|what)\s+under\s+dpdp\b"
    r"|\band\s+(?:the\s+)?dpdp\s+rules?\b"
    r"|,\s+(?:and\s+)?(?:what|how|does|can)\s+[^?]*?\bdpdp\b"
    r"|,?\s+while\s+)",
    re.IGNORECASE,
)
_DPDP_CLAUSE_EXTRACT_RE = re.compile(
    r"[^,;.?!]*\b(?:dpdp|digital\s+personal\s+data|data\s+fiduciar|data\s+principal|privacy\s+notice|data\s+breach|erasure|consent\s+manager|unauthorized[- ]access\s+log)\b[^;.?!]*",
    re.IGNORECASE,
)


def _extract_dpdp_subquery(safe_query: str) -> str:
    """Focus the DPDP retrieval leg on the DPDP clause when queries ask dual RBI+DPDP questions."""
    parts = _MULTIHOP_SPLIT_RE.split(safe_query, maxsplit=1)
    if len(parts) == 2 and parts[1].strip():
        tail = parts[1].strip()
        if "dpdp" in tail.lower() or "data" in tail.lower() or "privacy" in tail.lower():
            return f"DPDP {tail}"
    matched_clauses = [m.group(0).strip() for m in _DPDP_CLAUSE_EXTRACT_RE.finditer(safe_query)]
    if matched_clauses:
        focused = " ".join(matched_clauses).strip()
        if focused and focused != safe_query.strip():
            return focused if "dpdp" in focused.lower() else f"DPDP {focused}"
    return safe_query


def run_routed_retrieval(
    *,
    backend: RegulationBackend,
    temporal_graph: TemporalGraph,
    caller_ctx: CallerRbacContext,
    safe_query: str,
    entities: Sequence[str],
    as_of: str | None,
    k: int,
    mode: SearchMode,
    multihop_dpdp: bool,
    repeal_boost: bool,
    include_historical: bool = False,
    today: date | str | None = None,
    reranker: ListwiseReranker | None = None,
    rerank_prefetch_k: int = 30,
) -> RoutedSearchOutput:
    """Execute server-RBAC retrieval with multi-hop DPDP splitting, repeal boost, and historical events."""
    top_k = max(1, min(int(k), 25))
    fetch_k = max(top_k, min(int(rerank_prefetch_k), 40)) if reranker is not None else top_k
    target_entities = [e for e in entities if e != "all_regulated_entities"]
    backend_entity = target_entities[0] if len(target_entities) == 1 else None
    effective_today = parse_as_of(today) if today is not None else today_ist()
    retrieval_as_of = as_of or effective_today.isoformat()
    eff_graph: TemporalGraph | None = None if (include_historical and not as_of) else temporal_graph

    base_filters: dict[str, Any] = {"min_role": list(caller_ctx.allowed_roles)}
    if target_entities:
        base_filters["entity_type"] = [*target_entities, "all_regulated_entities"]
    if len(target_entities) > 1 and eff_graph is not None:
        base_filters["act_id"] = sorted(
            {
                aid
                for ent in target_entities
                for aid in eff_graph.eligible_act_ids(entity=ent, as_of=retrieval_as_of)
            }
        )
    if as_of:
        base_filters["edition_date_lte"] = f"{as_of}T23:59:59Z"

    strategy = "single_hop"
    if multihop_dpdp:
        # Split KYC entity leg vs DPDP statute leg so dense RBI section clusters never bury DPDP clauses,
        # even when bare-"bank" multi-hop queries omit a specific entity category.
        if target_entities:
            rbi_filters = {**base_filters, "entity_type": list(target_entities)}
        else:
            rbi_only_acts = [
                aid
                for aid in temporal_graph.eligible_act_ids(entity=None, as_of=retrieval_as_of)
                if aid not in (DPDP_ACT_ID, DPDP_RULES_ID)
            ]
            rbi_filters = {**base_filters, "act_id": rbi_only_acts}
        dpdp_filters: dict[str, Any] = {
            "min_role": list(caller_ctx.allowed_roles),
            "act_id": [DPDP_ACT_ID, DPDP_RULES_ID],
        }
        if as_of:
            dpdp_filters["edition_date_lte"] = f"{as_of}T23:59:59Z"

        rbi_hits = backend.search_public(
            safe_query,
            filters=rbi_filters,
            k=max(4, fetch_k),
            mode=mode,
            temporal_graph=temporal_graph,
            entity=backend_entity,
            as_of=retrieval_as_of,
        )
        dpdp_subquery = _extract_dpdp_subquery(safe_query)
        dpdp_hits = backend.search_public(
            dpdp_subquery,
            filters=dpdp_filters,
            k=max(4, (fetch_k + 1) // 2),
            mode=mode,
            temporal_graph=temporal_graph,
            entity=None,
            as_of=retrieval_as_of,
        )
        public_hits = _interleave_dedup(rbi_hits, dpdp_hits, k=fetch_k)
        strategy = "multihop_kyc_dpdp"
    else:
        public_hits = backend.search_public(
            safe_query,
            filters=base_filters,
            k=fetch_k,
            mode=mode,
            temporal_graph=eff_graph,
            entity=backend_entity,
            as_of=retrieval_as_of,
        )
        if repeal_boost:
            check_date: date | str = retrieval_as_of
            active_ed = (
                temporal_graph.current_edition(backend_entity, check_date)
                if backend_entity
                else None
            )
            if active_ed is not None:
                # Scope repeal boost strictly to the active governing Direction and cap to 1 slot
                # so boilerplate never evicts substantive provisions at k=5.
                repeal_filters = {**base_filters, "act_id": [active_ed.act_id]}
                repeal_hits = backend.search_public(
                    "Repeal and saving stand repealed earlier existing KYC instructions circulars",
                    filters=repeal_filters,
                    k=1,
                    mode=mode,
                    temporal_graph=temporal_graph,
                    entity=backend_entity,
                    as_of=retrieval_as_of,
                )
                if repeal_hits:
                    public_hits = _prepend_secondary(public_hits, repeal_hits, k=fetch_k, anchor_rank=1)
                    strategy = "repeal_boost"

    # Analysts never query regagent_rbac_memos at all.
    # Omit public `act_id` filter on memos so multi-entity queries retain MEMO_* chunks (BUG-17).
    memo_filters = {k_f: v_f for k_f, v_f in base_filters.items() if k_f != "act_id"}
    memo_hits = (
        backend.search_memos(safe_query, filters=memo_filters, k=top_k)
        if "compliance_officer" in caller_ctx.allowed_roles
        else []
    )
    merged = _merge_public_and_memo_hits(
        public_hits,
        memo_hits,
        allowed_roles=caller_ctx.allowed_roles,
        k=fetch_k,
    )
    public_safe = filter_hits_by_role(public_hits, caller_ctx.allowed_roles)
    memo_safe = filter_hits_by_role(memo_hits, caller_ctx.allowed_roles)
    merged = filter_hits_by_role(merged, caller_ctx.allowed_roles)
    rerank_ms = 0.0
    rerank_failed_open = False
    rerank_fail_reason: str | None = None
    rerank_usage: dict[str, int] | None = None
    if reranker is not None and merged:
        for h in merged:
            h.setdefault(
                "is_repeal_or_saving",
                is_repeal_or_saving_text(
                    str(h.get("section_path") or ""),
                    str(h.get("ctx_line") or ""),
                    str(h.get("body") or ""),
                ),
            )
        rr_out = reranker.rerank(safe_query, merged, top_k=top_k)
        merged = filter_hits_by_role(rr_out.hits, caller_ctx.allowed_roles)
        rerank_ms = rr_out.rerank_ms
        rerank_failed_open = rr_out.failed_open
        rerank_fail_reason = rr_out.fail_reason
        rerank_usage = dict(rr_out.usage) if rr_out.usage else None

    fetch_sibs = getattr(backend, "fetch_section_siblings", None)
    if callable(fetch_sibs):
        merged = expand_short_section_chunks(
            merged,
            allowed_roles=caller_ctx.allowed_roles,
            fetch_siblings=fetch_sibs,
        )
        merged = filter_hits_by_role(merged, caller_ctx.allowed_roles)
    eff_mode = (
        "bm25_fallback"
        if any(h.get("retrieval_fallback") == "bm25" for h in public_safe)
        else mode
    )
    return RoutedSearchOutput(
        hits=merged,
        public_hits=public_safe,
        memo_hits=memo_safe,
        retrieval_mode=eff_mode,
        retrieval_strategy=strategy,
        rerank_ms=rerank_ms,
        rerank_failed_open=rerank_failed_open,
        rerank_fail_reason=rerank_fail_reason,
        rerank_usage=rerank_usage,
    )
