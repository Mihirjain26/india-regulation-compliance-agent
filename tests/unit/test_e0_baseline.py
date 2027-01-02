"""Regression tests for v2 Day 1 (E0) baseline fixes."""
from __future__ import annotations

import inspect
from datetime import date
from unittest.mock import patch

from eval.agent import eval_agent
from regagent.agent import (
    DeterministicExtractiveLlmClient,
    build_compliance_graph,
    run_agent_query,
)
from regagent.agent.graph import _temporal_result_from_summary
from regagent.mcp.auth import CallerRbacContext
from regagent.mcp.server import InMemoryRegulationBackend
from regagent.temporal.check import check_temporal as real_check_temporal


def test_eval_agent_default_k_matches_runtime_k10() -> None:
    sig = inspect.signature(eval_agent.run_agent_eval)
    assert sig.parameters["k"].default == 10


def test_run_agent_query_calls_check_temporal_once_per_turn() -> None:
    pub_hit = {
        "chunk_id": "c1",
        "source_chunk_id": "REG_RBI_169md_s041_1",
        "act_id": "REG_RBI_169md",
        "title": "Commercial Banks KYC Directions, 2025",
        "section_path": "Section 41",
        "edition_date": "2025-11-28",
        "status": "in_force",
        "entity_type": ["commercial_banks"],
        "family": "direction_2025",
        "series": "directions_2025",
        "ctx_line": "KYC updation",
        "body": "Commercial banks shall submit KYC updates within 30 days.",
        "source_url": "https://rbi.org.in",
        "min_role": "analyst",
    }
    graph = build_compliance_graph(
        backend=InMemoryRegulationBackend(public_hits=[pub_hit], memo_hits=[]),
        llm_client=DeterministicExtractiveLlmClient(),
        today=date(2026, 12, 12),
    )
    ctx = CallerRbacContext(
        subject="test_analyst",
        role="analyst",
        allowed_roles=("analyst",),
        scopes=("read",),
    )
    with patch("regagent.agent.graph.check_temporal", wraps=real_check_temporal) as spy:
        out = run_agent_query(
            graph,
            caller_ctx=ctx,
            query="For commercial banks, within how many days must KYC updates be submitted?",
        )
    assert out["verdict"] == "answer"
    assert spy.call_count == 1


def test_temporal_result_from_summary_preserves_fields() -> None:
    summary = {
        "as_of": "2026-12-12",
        "today": "2026-12-12",
        "snapshot_date": "2026-08-26",
        "staleness_note": None,
        "recommended_verdict": "answer",
        "flags": ["not_yet_effective"],
        "excluded_superseded_ids": ["REG_OLD"],
        "excluded_future_ids": [],
        "conflicts": [
            {
                "code": "dpdp_not_yet_effective",
                "severity": "warning",
                "message": "Not effective yet.",
                "act_id": "IN_MEITY_DPDP_RULES_2025",
                "effective_date": "2027-05-13",
                "approximate": True,
            }
        ],
        "dpdp_provisions": [
            {
                "act_id": "IN_MEITY_DPDP_RULES_2025",
                "section_key": "Rule 6",
                "in_force": False,
                "effective_date": "2027-05-13",
                "approximate": True,
                "notification_ref": "G.S.R. 846(E)",
            }
        ],
    }
    res = _temporal_result_from_summary(
        summary,
        kept_hits=[],
        fallback_today=date(2026, 12, 12),
        snapshot_cutoff=date(2026, 8, 26),
    )
    assert res.as_of == date(2026, 12, 12)
    assert res.flags == ("not_yet_effective",)
    assert res.recommended_verdict == "answer"
    assert res.excluded_superseded_ids == ("REG_OLD",)
    assert res.conflicts[0].code == "dpdp_not_yet_effective"
    assert res.dpdp_provisions[0].section_key == "Rule 6"
    assert res.dpdp_provisions[0].in_force is False
