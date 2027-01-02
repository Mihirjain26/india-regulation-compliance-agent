"""FastMCP server exposing RBAC-enforced retrieval, temporal verification, and PII guardrails."""
from __future__ import annotations

import logging
import re
import threading
from collections.abc import Sequence
from datetime import date
from typing import Any, Literal, Protocol

from fastmcp import FastMCP
from google.genai import errors as genai_errors
from qdrant_client import QdrantClient

from regagent.config import Settings
from regagent.guardrails import (
    PiiGuard,
    SafeSinkDispatcher,
    SanitizedSinkError,
    install_handler_log_redaction,
    sanitize_error_message,
)
from regagent.ingest.embed import NETWORK_ERRORS, EmbedClient, GeminiEmbedClient
from regagent.ingest.memos import load_synthetic_memos, memo_chunk_to_hit
from regagent.mcp.auth import (
    REQUIRE_COMPLIANCE_OFFICER,
    BearerRbacTokenVerifier,
    filter_hits_by_role,
    resolve_caller_rbac,
)
from regagent.retrieval.extract import extract_query_filters
from regagent.retrieval.hybrid import SearchMode, build_filter
from regagent.retrieval.hybrid import search as hybrid_search
from regagent.temporal.check import TemporalCheckResult, check_temporal
from regagent.temporal.graph import TemporalGraph, parse_as_of

_mcp_logger = logging.getLogger("regagent.mcp")


class RegulationBackend(Protocol):
    """Backend retrieval interface queried by FastMCP server tools."""

    def search_public(
        self,
        query: str,
        *,
        filters: dict[str, Any],
        k: int,
        mode: SearchMode,
        temporal_graph: TemporalGraph | None,
        entity: str | None,
        as_of: str | None,
    ) -> list[dict[str, Any]]: ...

    def search_memos(
        self,
        query: str,
        *,
        filters: dict[str, Any],
        k: int,
    ) -> list[dict[str, Any]]: ...

    def list_memo_chunks(self, *, allowed_roles: Sequence[str]) -> list[dict[str, Any]]: ...


class InMemoryRegulationBackend:
    """Deterministic lexical backend over supplied public chunks + synthetic RBAC memos.

    Honors `min_role`, `entity_type`, `edition_date_lte`, and `exclude_statuses` payload
    filters locally for offline/CI unit tests without touching Docker Qdrant.
    """

    def __init__(
        self,
        public_hits: Sequence[dict[str, Any]] = (),
        memo_hits: Sequence[dict[str, Any]] | None = None,
    ) -> None:
        self._public = [dict(h) for h in public_hits]
        self._memos = (
            [dict(m) for m in memo_hits]
            if memo_hits is not None
            else [memo_chunk_to_hit(c) for c in load_synthetic_memos()]
        )

    @staticmethod
    def _matches_filters(hit: dict[str, Any], filters: dict[str, Any]) -> bool:
        allowed = filters.get("min_role")
        if allowed is not None:
            allowed_set = {allowed} if isinstance(allowed, str) else set(allowed)
            if str(hit.get("min_role") or "analyst") not in allowed_set:
                return False

        act_filter = filters.get("act_id")
        if act_filter is not None:
            act_set = {act_filter} if isinstance(act_filter, str) else set(act_filter)
            if str(hit.get("act_id") or "") not in act_set:
                return False

        ent_filter = filters.get("entity_type")
        if ent_filter:
            wanted = {ent_filter} if isinstance(ent_filter, str) else set(ent_filter)
            hit_ents = set(hit.get("entity_type") or [])
            if not (hit_ents & wanted):
                return False

        excl = set(filters.get("exclude_statuses") or [])
        if excl and str(hit.get("status") or "") in excl:
            return False

        lte_raw = filters.get("edition_date_lte")
        ed_raw = hit.get("edition_date")
        return not (lte_raw and ed_raw and str(ed_raw)[:10] > str(lte_raw)[:10])

    @staticmethod
    def _score_text(query: str, hit: dict[str, Any]) -> float:
        q_tokens = {t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) >= 2}
        if not q_tokens:
            return 0.0
        hay = " ".join(
            [str(hit.get("title") or ""), str(hit.get("section_path") or ""), str(hit.get("body") or "")]
        ).lower()
        hay_tokens = set(re.findall(r"[a-z0-9]+", hay))
        overlap = len(q_tokens & hay_tokens)
        return overlap / max(1, len(q_tokens))

    def _run_search(
        self,
        pool: Sequence[dict[str, Any]],
        query: str,
        filters: dict[str, Any],
        k: int,
    ) -> list[dict[str, Any]]:
        scored: list[dict[str, Any]] = []
        for hit in pool:
            if not self._matches_filters(hit, filters):
                continue
            sc = self._score_text(query, hit)
            if sc > 0:
                item = dict(hit)
                item["score"] = sc
                scored.append(item)
        scored.sort(key=lambda r: (-float(r["score"]), str(r.get("chunk_id") or "")))
        return scored[:k]

    def search_public(
        self,
        query: str,
        *,
        filters: dict[str, Any],
        k: int,
        mode: SearchMode,
        temporal_graph: TemporalGraph | None,
        entity: str | None,
        as_of: str | None,
    ) -> list[dict[str, Any]]:
        del mode
        if temporal_graph is not None:
            eligible = set(temporal_graph.eligible_act_ids(entity=entity, as_of=as_of))
            eff = {**filters}
            if "act_id" in eff and eff["act_id"] is not None:
                cur = {eff["act_id"]} if isinstance(eff["act_id"], str) else set(eff["act_id"])
                eff["act_id"] = list(cur & eligible)
            else:
                eff["act_id"] = list(eligible)
        else:
            eff = filters
        return self._run_search(self._public, query, eff, k)

    def search_memos(
        self,
        query: str,
        *,
        filters: dict[str, Any],
        k: int,
    ) -> list[dict[str, Any]]:
        return self._run_search(self._memos, query, filters, k)

    def list_memo_chunks(self, *, allowed_roles: Sequence[str]) -> list[dict[str, Any]]:
        return filter_hits_by_role(self._memos, allowed_roles)


class QdrantRegulationBackend:
    """Live Qdrant backend enforcing `min_role` filters in Qdrant payload queries."""

    def __init__(
        self,
        *,
        client: QdrantClient | None = None,
        embed_client: EmbedClient | None = None,
        settings: Settings | None = None,
        precomputed_query_vectors: dict[str, list[float]] | None = None,
    ) -> None:
        self._settings = settings or Settings()
        self._owns_client = client is None
        self._client = client or QdrantClient(
            url=self._settings.qdrant_url,
            api_key=self._settings.qdrant_api_key or None,
            timeout=self._settings.qdrant_timeout_seconds,
        )
        self._embed_client = embed_client
        self._embed_lock = threading.Lock()
        self._precomputed = precomputed_query_vectors

    def _get_embed_client(self) -> EmbedClient | None:
        if self._embed_client is not None:
            return self._embed_client
        if not self._settings.gemini_api_key:
            return None
        with self._embed_lock:
            if self._embed_client is None:
                self._embed_client = GeminiEmbedClient(
                    self._settings.gemini_api_key,
                    timeout_seconds=self._settings.embed_timeout_seconds,
                    max_retries=self._settings.embed_max_retries,
                )
        return self._embed_client

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def ping(self) -> bool:
        self._client.get_collections()
        return True

    def search_public(
        self,
        query: str,
        *,
        filters: dict[str, Any],
        k: int,
        mode: SearchMode,
        temporal_graph: TemporalGraph | None,
        entity: str | None,
        as_of: str | None,
    ) -> list[dict[str, Any]]:
        try:
            return hybrid_search(
                query,
                mode=mode,
                filters=filters,
                k=k,
                client=self._client,
                embed_client=self._get_embed_client(),
                precomputed_query_vectors=self._precomputed,
                settings=self._settings,
                temporal_graph=temporal_graph,
                entity=entity,
                as_of=as_of,
            )
        except (ValueError, genai_errors.APIError, *NETWORK_ERRORS) as exc:
            if mode == "bm25":
                raise
            _mcp_logger.warning(
                "Dense/hybrid retrieval mode=%s unavailable (%s); falling back to filtered BM25.",
                mode,
                type(exc).__name__,
            )
            hits = hybrid_search(
                query,
                mode="bm25",
                filters=filters,
                k=k,
                client=self._client,
                settings=self._settings,
                temporal_graph=temporal_graph,
                entity=entity,
                as_of=as_of,
            )
            for item in hits:
                item["retrieval_fallback"] = "bm25"
            return hits

    def search_memos(
        self,
        query: str,
        *,
        filters: dict[str, Any],
        k: int,
    ) -> list[dict[str, Any]]:
        col = self._settings.rbac_memos_collection
        if not self._client.collection_exists(col):
            return []
        memo_filters = {k_f: v_f for k_f, v_f in filters.items() if k_f in ("min_role", "entity_type", "edition_date_lte")}
        qfilter = build_filter(memo_filters)
        from qdrant_client import models

        resp = self._client.query_points(
            collection_name=col,
            query=models.Document(text=query, model="Qdrant/bm25"),
            using="bm25",
            query_filter=qfilter,
            limit=k,
            with_payload=True,
        )
        from regagent.retrieval.hybrid import _format_hits

        return _format_hits(resp.points)

    def list_memo_chunks(self, *, allowed_roles: Sequence[str]) -> list[dict[str, Any]]:
        col = self._settings.rbac_memos_collection
        qfilter = build_filter({"min_role": list(allowed_roles)})
        if not self._client.collection_exists(col):
            return filter_hits_by_role(
                [memo_chunk_to_hit(c) for c in load_synthetic_memos(self._settings.synthetic_memos_dir)],
                allowed_roles,
            )
        points, _ = self._client.scroll(
            collection_name=col,
            scroll_filter=qfilter,
            limit=50,
            with_payload=True,
        )
        return filter_hits_by_role([dict(p.payload or {}) for p in points], allowed_roles)


def _format_temporal_summary(tc: TemporalCheckResult) -> dict[str, Any]:
    return {
        "as_of": tc.as_of.isoformat(),
        "today": tc.today.isoformat(),
        "snapshot_date": tc.snapshot_date.isoformat(),
        "staleness_note": tc.staleness_note,
        "recommended_verdict": tc.recommended_verdict,
        "flags": list(tc.flags),
        "active_edition": (
            {
                "act_id": tc.active_edition.act_id,
                "title": tc.active_edition.title,
                "effective_date": tc.active_edition.effective_date.isoformat(),
            }
            if tc.active_edition
            else None
        ),
        "excluded_superseded_ids": list(tc.excluded_superseded_ids),
        "excluded_future_ids": list(tc.excluded_future_ids),
        "conflicts": [
            {
                "code": c.code,
                "severity": c.severity,
                "message": c.message,
                "act_id": c.act_id,
                "effective_date": c.effective_date.isoformat() if c.effective_date else None,
                "approximate": c.approximate,
            }
            for c in tc.conflicts
        ],
        "dpdp_provisions": [
            {
                "act_id": p.act_id,
                "section_key": p.section_key,
                "in_force": p.in_force,
                "effective_date": p.effective_date.isoformat(),
                "approximate": p.approximate,
                "notification_ref": p.notification_ref,
            }
            for p in tc.dpdp_provisions
        ],
        "unverified_edge_count": len(tc.unverified_edges),
    }


def _merge_public_and_memo_hits(
    public_hits: Sequence[dict[str, Any]],
    memo_hits: Sequence[dict[str, Any]],
    *,
    allowed_roles: Sequence[str],
    k: int,
) -> list[dict[str, Any]]:
    public_sorted = sorted(public_hits, key=lambda r: -float(r.get("score") or 0.0))
    memo_sorted = sorted(memo_hits, key=lambda r: -float(r.get("score") or 0.0))

    combined: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    use_rrf = bool(memo_sorted)
    max_memo_slots = min(2, max(1, k // 2)) if public_sorted else k

    for stream_order, stream in ((0, public_sorted), (1, memo_sorted[:max_memo_slots])):
        for idx, item in enumerate(stream):
            cid = str(item.get("chunk_id") or "")
            if cid and cid in seen_ids:
                continue
            if cid:
                seen_ids.add(cid)
            copied = dict(item)
            raw_score = float(copied.get("score") or 0.0)
            copied["_merge_rank_score"] = (1.0 / (60.0 + idx + 1)) if use_rrf else raw_score
            copied["_stream_order"] = stream_order
            combined.append(copied)

    # Belt-and-suspenders post-filter enforcing server-side role clearance.
    role_checked = filter_hits_by_role(combined, allowed_roles)
    # Interleave public and memo streams via RRF (public wins rank ties) while capping memos
    # to <=2 slots so BM25-only memos cannot crowd out primary statutory/RBI regulations.
    role_checked.sort(
        key=lambda r: (
            -float(r.get("_merge_rank_score") or 0.0),
            int(r.get("_stream_order") or 0),
            -float(r.get("score") or 0.0),
        )
    )
    for item in role_checked:
        item.pop("_merge_rank_score", None)
        item.pop("_stream_order", None)
    return role_checked[:k]


def create_mcp_server(
    *,
    auth_verifier: BearerRbacTokenVerifier | None = None,
    backend: RegulationBackend | None = None,
    graph: TemporalGraph | None = None,
    guard: PiiGuard | None = None,
    sinks: SafeSinkDispatcher | None = None,
    settings: Settings | None = None,
    today: date | str | None = None,
    name: str = "regagent-rbac-mcp",
    install_log_redaction: bool = True,
) -> FastMCP:
    """Construct a FastMCP server enforcing server-side RBAC and PII-scrubbed audit sinks."""
    cfg = settings or Settings()
    verifier = auth_verifier or BearerRbacTokenVerifier.from_settings(cfg)
    active_guard = guard or PiiGuard(audit_hmac_key=cfg.pii_audit_hmac_key or None)
    active_sinks = sinks or SafeSinkDispatcher(
        guard=active_guard,
        logger=_mcp_logger,
    )
    if install_log_redaction:
        install_handler_log_redaction(_mcp_logger, guard=active_guard, include_root_handlers=True)
    tg = graph or TemporalGraph.from_yaml(
        series_path=cfg.series_graph_path,
        slice_path=cfg.slice_config_path,
    )
    active_backend = backend or QdrantRegulationBackend(settings=cfg)

    mcp = FastMCP(name=name, auth=verifier, mask_error_details=True)

    @mcp.tool
    def search_regulations(
        query: str,
        entity: str | None = None,
        as_of: str | None = None,
        k: int = 10,
        mode: SearchMode = "hybrid",
    ) -> dict[str, Any]:
        """Search KYC/DPDP regulations with server-side RBAC filtering, PII scrubbing, and temporal checks.

        Does NOT accept role or min_role parameters from callers; clearance is read
        exclusively from the verified bearer token.
        """
        ctx = resolve_caller_rbac()
        try:
            safe_query, pii_audit = active_sinks.redact_input(query)
        except Exception as exc:  # noqa: BLE001 - fail closed if PII guard fails at ingress
            err_msg = sanitize_error_message(exc, guard=active_guard)
            active_sinks.write_trace("mcp.search_guard_blocked", {"subject": ctx.subject, "error": err_msg})
            active_sinks.write_ledger({"tool": "search_regulations", "subject": ctx.subject, "status": "blocked_guard_error"})
            raise SanitizedSinkError("PII ingress guard failed; search aborted safely.") from None

        extracted = extract_query_filters(safe_query)
        if entity and entity.strip():
            target_entities = [entity.strip()] if entity.strip() != "all_regulated_entities" else []
        else:
            target_entities = [e for e in extracted.entities if e != "all_regulated_entities"]

        eff_entity: str | None = (
            target_entities[0]
            if len(target_entities) == 1
            else (",".join(target_entities) if target_entities else None)
        )
        raw_as_of = as_of.strip() if isinstance(as_of, str) and as_of.strip() else extracted.as_of
        parsed_as_of = parse_as_of(raw_as_of) if raw_as_of else None
        eff_as_of = parsed_as_of.isoformat() if parsed_as_of else None

        filters: dict[str, Any] = {"min_role": list(ctx.allowed_roles)}
        if target_entities:
            filters["entity_type"] = [*target_entities, "all_regulated_entities"]
        elif extracted.filters and extracted.filters.get("entity_type"):
            filters["entity_type"] = extracted.filters["entity_type"]
        if len(target_entities) > 1:
            filters["act_id"] = sorted(
                {
                    aid
                    for ent in target_entities
                    for aid in tg.eligible_act_ids(entity=ent, as_of=parsed_as_of)
                }
            )
        if eff_as_of:
            filters["edition_date_lte"] = f"{eff_as_of}T23:59:59Z"

        top_k = max(1, min(int(k), 25))
        backend_entity = target_entities[0] if len(target_entities) == 1 else None
        public_hits = active_backend.search_public(
            safe_query,
            filters=filters,
            k=top_k,
            mode=mode,
            temporal_graph=tg,
            entity=backend_entity,
            as_of=eff_as_of,
        )
        # Skip querying regagent_rbac_memos completely unless caller clearance includes compliance_officer.
        memo_filters = {k_f: v_f for k_f, v_f in filters.items() if k_f != "act_id"}
        memo_hits = (
            active_backend.search_memos(safe_query, filters=memo_filters, k=top_k)
            if "compliance_officer" in ctx.allowed_roles
            else []
        )
        merged_hits = _merge_public_and_memo_hits(
            public_hits,
            memo_hits,
            allowed_roles=ctx.allowed_roles,
            k=top_k,
        )

        temporal = check_temporal(
            safe_query,
            as_of=eff_as_of,
            today=today,
            entity=target_entities[0] if len(target_entities) == 1 else "all_regulated_entities",
            chunks=merged_hits,
            graph=tg,
        )
        kept_hits = filter_hits_by_role(temporal.kept_chunks, ctx.allowed_roles)

        audit_entry = {
            "tool": "search_regulations",
            "subject": ctx.subject,
            "role": ctx.role,
            "allowed_roles": list(ctx.allowed_roles),
            "safe_query": safe_query,
            "entity": eff_entity,
            "as_of": temporal.as_of.isoformat(),
            "hit_act_ids": [str(h.get("act_id") or "") for h in kept_hits],
            "flags": list(temporal.flags),
            "pii_audit": pii_audit,
        }
        active_sinks.write_trace("mcp.search_regulations", audit_entry)
        active_sinks.write_ledger(audit_entry)

        citations = [
            {
                "act_id": h.get("act_id", ""),
                "section_path": h.get("section_path", ""),
                "chunk_id": h.get("chunk_id", ""),
                "title": h.get("title", ""),
                "min_role": h.get("min_role", "analyst"),
            }
            for h in kept_hits
        ]

        retrieval_mode = (
            "bm25_fallback"
            if any(h.get("retrieval_fallback") == "bm25" for h in public_hits)
            else mode
        )
        return {
            "caller_subject": ctx.subject,
            "caller_role": ctx.role,
            "allowed_roles": list(ctx.allowed_roles),
            "safe_query": safe_query,
            "effective_entity": eff_entity,
            "retrieval_mode": retrieval_mode,
            "hits": kept_hits,
            "citations": citations,
            "temporal": _format_temporal_summary(temporal),
            "pii_audit": pii_audit,
        }

    @mcp.tool
    def check_temporal_status(
        query: str,
        as_of: str | None = None,
        entity: str | None = None,
    ) -> dict[str, Any]:
        """Run deterministic RBI supersession, gap, and DPDP commencement verification."""
        ctx = resolve_caller_rbac()
        try:
            safe_query, pii_audit = active_sinks.redact_input(query)
        except Exception as exc:  # noqa: BLE001 - fail closed if PII guard fails
            err_msg = sanitize_error_message(exc, guard=active_guard)
            active_sinks.write_ledger({"tool": "check_temporal_status", "subject": ctx.subject, "status": "blocked_guard_error", "error": err_msg})
            raise SanitizedSinkError("PII ingress guard failed; temporal check aborted safely.") from None
        extracted = extract_query_filters(safe_query)
        eff_entity = entity.strip() if isinstance(entity, str) and entity.strip() else (extracted.entities[0] if extracted.entities else None)
        raw_as_of = as_of.strip() if isinstance(as_of, str) and as_of.strip() else extracted.as_of
        eff_as_of = parse_as_of(raw_as_of).isoformat() if raw_as_of else None

        temporal = check_temporal(
            safe_query,
            as_of=eff_as_of,
            today=today,
            entity=eff_entity,
            graph=tg,
        )
        audit_entry = {
            "tool": "check_temporal_status",
            "subject": ctx.subject,
            "role": ctx.role,
            "safe_query": safe_query,
            "flags": list(temporal.flags),
            "pii_audit": pii_audit,
        }
        active_sinks.write_trace("mcp.check_temporal_status", audit_entry)
        active_sinks.write_ledger(audit_entry)

        return {
            "caller_role": ctx.role,
            "safe_query": safe_query,
            "effective_entity": eff_entity,
            "temporal": _format_temporal_summary(temporal),
            "pii_audit": pii_audit,
        }

    @mcp.tool(auth=REQUIRE_COMPLIANCE_OFFICER)
    def list_compliance_memos() -> dict[str, Any]:
        """List restricted `compliance_officer` synthetic internal compliance memos."""
        ctx = resolve_caller_rbac()
        memos = active_backend.list_memo_chunks(allowed_roles=ctx.allowed_roles)
        audit_entry = {
            "tool": "list_compliance_memos",
            "subject": ctx.subject,
            "role": ctx.role,
            "memo_count": len(memos),
        }
        active_sinks.write_trace("mcp.list_compliance_memos", audit_entry)
        active_sinks.write_ledger(audit_entry)
        return {
            "caller_role": ctx.role,
            "memos": [
                {
                    "act_id": m.get("act_id"),
                    "title": m.get("title"),
                    "section_path": m.get("section_path"),
                    "entity_type": m.get("entity_type"),
                    "min_role": m.get("min_role"),
                }
                for m in memos
            ],
        }

    @mcp.tool
    def guard_user_text(text: str) -> dict[str, Any]:
        """Redact structured Indian KYC/DPDP identifiers from caller text without storing raw PII."""
        ctx = resolve_caller_rbac()
        try:
            redacted, audit = active_sinks.redact_input(text)
        except Exception as exc:  # noqa: BLE001 - fail closed if PII guard fails
            err_msg = sanitize_error_message(exc, guard=active_guard)
            active_sinks.write_ledger({"tool": "guard_user_text", "subject": ctx.subject, "status": "blocked_guard_error", "error": err_msg})
            raise SanitizedSinkError("PII redaction guard failed; input not echoed.") from None
        active_sinks.write_ledger(
            {
                "tool": "guard_user_text",
                "subject": ctx.subject,
                "role": ctx.role,
                "pii_audit": audit,
            }
        )
        return {"caller_role": ctx.role, "redacted_text": redacted, "pii_audit": audit}

    return mcp


def create_mcp_http_app(
    *,
    host_origin_protection: bool | Literal["auto"] = "auto",
    allowed_hosts: list[str] | None = None,
    allowed_origins: list[str] | None = None,
    **kwargs: Any,
) -> Any:
    """Create the FastMCP Streamable HTTP ASGI app with DNS-rebinding (`Origin`) protection."""
    server = create_mcp_server(**kwargs)
    return server.http_app(
        transport="http",
        host_origin_protection=host_origin_protection,
        allowed_hosts=allowed_hosts,
        allowed_origins=allowed_origins,
    )


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    cfg = Settings()
    verifier = BearerRbacTokenVerifier.from_settings(cfg, require_configured=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    app = create_mcp_http_app(auth_verifier=verifier, settings=cfg)
    # Keep root/library RedactingLoggingFilter intact instead of letting uvicorn overwrite dictConfig.
    uvicorn.run(app, host="127.0.0.1", port=8001, log_config=None)
