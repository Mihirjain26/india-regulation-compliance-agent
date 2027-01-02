"""Unit tests for v2 Day 9-12 unseen freezer and graph reranker/AP wiring."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from eval.v2.freeze_unseen import validate_and_freeze_unseen
from regagent.agent import (
    DeterministicExtractiveLlmClient,
    build_compliance_graph,
    run_agent_query,
)
from regagent.mcp.auth import CallerRbacContext
from regagent.mcp.server import InMemoryRegulationBackend
from regagent.retrieval.rerank import RerankOutcome


def test_freeze_unseen_rejects_overlap_and_locks_valid_split(tmp_path: Path) -> None:
    dev = tmp_path / "dev.jsonl"
    reg = tmp_path / "reg.jsonl"
    unseen = tmp_path / "unseen.jsonl"
    sha_out = tmp_path / "UNSEEN_SHA256.txt"
    dev.write_text(
        json.dumps({"id": "d1", "query": "Existing dev query?", "type": "direct_lookup", "expected": "answer"}) + "\n",
        encoding="utf-8",
    )
    reg.write_text("", encoding="utf-8")
    # Overlap must fail closed.
    unseen.write_text(
        json.dumps({"id": "u1", "query": "existing   dev query?", "type": "direct_lookup", "expected": "answer"}) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="overlapping"):
        validate_and_freeze_unseen(
            unseen, dev_path=dev, regression_path=reg, chunks_path=tmp_path / "missing.parquet", sha_out=sha_out
        )

    # Disjoint query locks SHA-256 cleanly.
    unseen.write_text(
        json.dumps({"id": "u1", "query": "Fresh unseen compliance query?", "type": "direct_lookup", "expected": "answer"}) + "\n",
        encoding="utf-8",
    )
    rep = validate_and_freeze_unseen(
        unseen, dev_path=dev, regression_path=reg, chunks_path=tmp_path / "missing.parquet", sha_out=sha_out
    )
    assert rep["n_queries"] == 1
    assert sha_out.exists()
    assert rep["sha256"] in sha_out.read_text(encoding="utf-8")


def test_build_compliance_graph_wires_reranker_and_ap_toggle() -> None:
    calls = {"rerank": 0}

    class _SpyReranker:
        def rerank(self, _q: str, hits: list[dict], *, top_k: int = 10) -> RerankOutcome:
            calls["rerank"] += 1
            return RerankOutcome(hits=[dict(h) for h in hits[:top_k]], rerank_ms=5.0, failed_open=False)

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
        "ctx_line": "KYC",
        "body": "Commercial banks must update KYC records within 30 days.",
        "source_url": "https://rbi.org.in",
        "min_role": "analyst",
    }
    graph = build_compliance_graph(
        backend=InMemoryRegulationBackend(public_hits=[pub_hit], memo_hits=[]),
        llm_client=DeterministicExtractiveLlmClient(),
        today=date(2026, 12, 12),
        reranker=_SpyReranker(),
    )
    ctx = CallerRbacContext(subject="u", role="analyst", allowed_roles=("analyst",), scopes=("read",))
    out = run_agent_query(graph, caller_ctx=ctx, query="Commercial banks KYC update days?")
    assert out["verdict"] == "answer"
    assert calls["rerank"] == 1
    assert out["rerank_ms"] == 5.0
