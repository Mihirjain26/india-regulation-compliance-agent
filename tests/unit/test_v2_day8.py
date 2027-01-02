"""Unit tests for v2 Day 8 generalisation fixes, E6 AP toggle, and reranker wiring in tools.py."""
from __future__ import annotations

from datetime import date
from typing import Any

from regagent.agent.tools import run_routed_retrieval
from regagent.mcp.auth import CallerRbacContext
from regagent.mcp.server import InMemoryRegulationBackend
from regagent.retrieval.rerank import RerankOutcome
from regagent.temporal.applicability import AP_2025_NBFC_ACT_ID
from regagent.temporal.check import check_temporal
from regagent.temporal.graph import TemporalGraph


def test_gap_interim_uses_metadata_not_hardcoded_query_regex() -> None:
    tg = TemporalGraph.from_yaml()
    gap_hit = {
        "act_id": "REG_RBI_not144ed8cd10e7a134b159c395d06b02d8db0",
        "section_path": "Section 1",
        "body": "Extension of deadline applies to low-risk accounts.",
    }
    # Queries NOT asking for the absent 2016 Master Direction answer with gap caveat.
    res = check_temporal(
        "What extension applied to periodic KYC updates during 2021?",
        as_of="2021-12-30",
        today="2026-12-12",
        chunks=[gap_hit],
        graph=tg,
    )
    assert "corpus_gap" in res.flags
    assert res.recommended_verdict == "answer"

    # Generic question asking for the absent 2016 Master Direction refuses cleanly.
    res_md = check_temporal(
        "What did Section 38 of the 2016 KYC Master Direction mandate?",
        as_of="2021-06-01",
        today="2026-12-12",
        chunks=[gap_hit],
        graph=tg,
    )
    assert "corpus_gap" in res_md.flags
    assert res_md.recommended_verdict == "refuse"


def test_e6_enable_ap_2025_mapping_toggle_in_check_temporal() -> None:
    tg = TemporalGraph.from_yaml()
    off = check_temporal(
        "Which KYC direction applies to Authorised Persons?",
        entity="authorised_persons",
        as_of="2026-12-12",
        today="2026-12-12",
        chunks=[],
        graph=tg,
        enable_ap_2025_mapping=False,
    )
    assert "corpus_gap" in off.flags
    assert off.recommended_verdict == "refuse"

    on = check_temporal(
        "Which KYC direction applies to Authorised Persons?",
        entity="authorised_persons",
        as_of="2026-12-12",
        today="2026-12-12",
        chunks=[],
        graph=tg,
        enable_ap_2025_mapping=True,
    )
    assert "corpus_gap" in on.flags
    assert on.recommended_verdict is None  # no false refusal!
    assert any(c.act_id == AP_2025_NBFC_ACT_ID for c in on.conflicts)


def test_run_routed_retrieval_invokes_reranker_and_preserves_rbac() -> None:
    pub_hits = [
        {
            "chunk_id": f"c{i}",
            "source_chunk_id": f"REG_RBI_169md_s00{i}",
            "act_id": "REG_RBI_169md",
            "title": "Commercial Banks KYC Directions, 2025",
            "section_path": f"Section {i}",
            "edition_date": "2025-11-28",
            "status": "in_force",
            "entity_type": ["commercial_banks"],
            "family": "direction_2025",
            "series": "directions_2025",
            "ctx_line": "KYC",
            "body": f"KYC rule clause number {i} for commercial banks with sufficient length. " * 10,
            "source_url": "https://rbi.org.in",
            "min_role": "analyst",
        }
        for i in range(1, 5)
    ]

    class _FakeReranker:
        def __init__(self) -> None:
            self.seen_k = 0

        def rerank(self, _q: str, hits: Any, *, top_k: int = 10) -> RerankOutcome:
            self.seen_k = len(hits)
            # Attempt to inject a restricted memo (must be dropped by RBAC double-check!).
            rogue = {**dict(hits[0]), "chunk_id": "rogue_memo", "min_role": "compliance_officer"}
            reordered = [rogue, *reversed(hits)]
            return RerankOutcome(
                hits=reordered[:top_k],
                rerank_ms=12.5,
                failed_open=False,
                usage={"total_tokens": 500},
            )

    rr = _FakeReranker()
    out = run_routed_retrieval(
        backend=InMemoryRegulationBackend(public_hits=pub_hits, memo_hits=[]),
        temporal_graph=TemporalGraph.from_yaml(),
        caller_ctx=CallerRbacContext(subject="u", role="analyst", allowed_roles=("analyst",), scopes=("read",)),
        safe_query="KYC rule commercial banks",
        entities=["commercial_banks"],
        as_of=None,
        k=2,
        mode="hybrid",
        multihop_dpdp=False,
        repeal_boost=False,
        today=date(2026, 12, 12),
        reranker=rr,
        rerank_prefetch_k=4,
    )
    assert rr.seen_k == 4
    assert all(h["chunk_id"] != "rogue_memo" for h in out.hits)
    assert out.rerank_ms == 12.5
    assert out.rerank_usage == {"total_tokens": 500}
