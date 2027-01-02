"""Unit tests for v2 retrieval ablation guards, expanded-ID scoring, and per-section cap."""
from __future__ import annotations

from pathlib import Path

import pytest

from eval.retrieval.v2_ablation import load_answerable_split, score_hits_v2
from regagent.retrieval.parent_expand import cap_per_section
from regagent.schemas import GoldenQuery, GoldRef


def test_unseen_split_requires_explicit_freeze_flag() -> None:
    with pytest.raises(ValueError, match="unseen"):
        load_answerable_split(Path("eval/golden/golden_v1.jsonl"), "unseen", allow_unseen=False)


def test_cap_per_section_preserves_order_and_limits_duplicates() -> None:
    hits = [
        {"chunk_id": "a1", "act_id": "ACT1", "section_path": "Sec 1"},
        {"chunk_id": "a2", "act_id": "ACT1", "section_path": "Sec 1"},
        {"chunk_id": "a3", "act_id": "ACT1", "section_path": "Sec 1"},
        {"chunk_id": "b1", "act_id": "ACT2", "section_path": "Sec 9"},
    ]
    assert [h["chunk_id"] for h in cap_per_section(hits, max_per_section=1)] == ["a1", "b1"]
    assert [h["chunk_id"] for h in cap_per_section(hits, max_per_section=2)] == ["a1", "a2", "b1"]
    assert [h["chunk_id"] for h in cap_per_section(hits, max_per_section=None)] == ["a1", "a2", "a3", "b1"]


def test_score_hits_v2_counts_expanded_chunk_ids_and_all_required() -> None:
    q = GoldenQuery(
        id="q1",
        query="Test dual obligation query",
        type="kyc_dpdp_multihop",
        expected="answer",
        gold_mode="all_required",
        gold=[
            GoldRef(act_id="ACT1", section_path="Sec 1", chunk_id="target_1"),
            GoldRef(act_id="ACT2", section_path="Sec 2", chunk_id="target_2"),
        ],
    )
    hits = [
        {
            "chunk_id": "sibling_0",
            "act_id": "ACT1",
            "section_path": "Sec 1",
            "body": "x" * 100,
            "expanded_chunk_ids": ["sibling_0", "target_1"],
        }
    ]
    sc = score_hits_v2(q, hits, k=5)
    assert sc["cid_recall"] == 0.5
    assert sc["sec_recall"] == 0.5
    assert sc["cid_mrr"] == 1.0
    assert sc["chars"] == 100
