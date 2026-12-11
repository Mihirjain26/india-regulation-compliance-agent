from __future__ import annotations

import math

import pytest

from eval.retrieval.metrics import (
    bootstrap_ci,
    is_cross_entity_leak,
    mrr_at_k,
    ndcg_at_k,
    paired_bootstrap_ci,
    recall_at_k,
    score_query,
    summarize_run,
)
from regagent.schemas import GoldenQuery, GoldRef


def _make_query(
    *,
    qid: str = "q1",
    qtype: str = "direct_lookup",
    entity: str | None = "commercial_banks",
    score_level: str = "section",
    gold_mode: str = "any_of",
    gold: list[tuple[str, str]] | None = None,
    equivalents: list[tuple[str, str]] | None = None,
    gold_acts: list[str] | None = None,
) -> GoldenQuery:
    return GoldenQuery(
        id=qid,
        query="Synthetic retrieval evaluation query",
        type=qtype,  # type: ignore[arg-type]
        as_of="2026-08-26",
        entity=entity,
        score_level=score_level,  # type: ignore[arg-type]
        gold=[GoldRef(act_id=a, section_path=s, chunk_id="c") for a, s in (gold or [])],
        equivalents=[GoldRef(act_id=a, section_path=s, chunk_id="eq") for a, s in (equivalents or [])],
        gold_acts=gold_acts or [],
        gold_mode=gold_mode,  # type: ignore[arg-type]
        answer_facts=["fact"],
        expected="answer",
    )


def _hit(act_id: str, section_path: str, entity_type: list[str] | None = None) -> dict:
    return {
        "act_id": act_id,
        "section_path": section_path,
        "entity_type": entity_type or ["commercial_banks"],
    }


def test_single_target_any_of_hand_computed_metrics():
    q = _make_query(gold=[("ACT_A", "Section 5")], equivalents=[("ACT_B", "Section 5")])
    hits = [
        _hit("ACT_X", "Section 1"),
        _hit("ACT_X", "Section 2"),
        _hit("ACT_B", "Section 5"),  # hit at rank 3 via equivalent
        _hit("ACT_A", "Section 5"),  # duplicate equivalence class at rank 4 must NOT add DCG
    ]
    assert recall_at_k(q, hits, 1) == 0.0
    assert recall_at_k(q, hits, 5) == 1.0
    assert recall_at_k(q, hits, 10) == 1.0
    assert mrr_at_k(q, hits, 10) == pytest.approx(1.0 / 3.0)
    assert ndcg_at_k(q, hits, 10) == pytest.approx(1.0 / math.log2(4))


def test_all_required_multihop_hand_computed_metrics():
    q = _make_query(
        qtype="kyc_dpdp_multihop",
        gold_mode="all_required",
        gold=[("REG_RBI_169md", "Section 50"), ("IND_central_22037", "Chapter III | Section 12")],
    )
    hits = [
        _hit("REG_RBI_169md", "Section 50"),      # rank 1
        _hit("REG_RBI_169md", "Section 50"),      # duplicate same section at rank 2 -> 0 gain
        _hit("REG_RBI_169md", "Section 99"),      # miss
        _hit("IND_central_22037", "Chapter III | Section 12"),  # rank 4
    ]
    assert recall_at_k(q, hits, 1) == 0.5
    assert recall_at_k(q, hits, 5) == 1.0
    assert mrr_at_k(q, hits, 10) == 1.0
    expected_dcg = 1.0 / math.log2(2) + 1.0 / math.log2(5)
    expected_idcg = 1.0 / math.log2(2) + 1.0 / math.log2(3)
    assert ndcg_at_k(q, hits, 10) == pytest.approx(expected_dcg / expected_idcg)


def test_act_level_scoring_and_cross_entity_leakage():
    q = _make_query(
        qtype="entity_applicability",
        entity="nbfcs",
        score_level="act",
        gold=[("REG_RBI_361md", "Section 73")],
        gold_acts=["REG_RBI_361md"],
    )
    leaked_hits = [
        _hit("REG_RBI_169md", "Section 80", ["commercial_banks"]),
        _hit("REG_RBI_361md", "Section 10", ["nbfcs"]),
    ]
    assert recall_at_k(q, leaked_hits, 1) == 0.0
    assert recall_at_k(q, leaked_hits, 5) == 1.0
    assert mrr_at_k(q, leaked_hits, 10) == pytest.approx(0.5)
    assert is_cross_entity_leak(q, leaked_hits) is True

    # Entity-agnostic queries report None for cross-entity leakage.
    q_none = _make_query(entity=None, gold=[("ACT_A", "Section 1")])
    assert is_cross_entity_leak(q_none, leaked_hits) is None


def test_paired_bootstrap_detects_clear_gain_and_summarize_run():
    a = [1.0, 1.0, 1.0, 1.0, 0.0, 1.0, 1.0, 1.0]
    b = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    res = paired_bootstrap_ci(a, b, n_boot=500, seed=7)
    assert res["diff"] == pytest.approx(0.875)
    assert res["significant"] is True
    assert res["ci_low"] > 0.5

    ci = bootstrap_ci([1.0, 1.0, 1.0], n_boot=100, seed=7)
    assert ci["mean"] == 1.0 and ci["ci_low"] == 1.0 and ci["ci_high"] == 1.0

    q1 = _make_query(qid="q1", gold=[("ACT_A", "Section 1")])
    q2 = _make_query(qid="q2", qtype="exact_identifier", entity=None, gold=[("ACT_B", "Section 2")])
    rows = [
        score_query(q1, [_hit("ACT_A", "Section 1", ["commercial_banks"])]),
        score_query(q2, [_hit("ACT_X", "Section 9", ["nbfcs"])]),
    ]
    summary = summarize_run(rows, n_boot=200, seed=7)
    assert summary["n_queries"] == 2
    assert summary["overall"]["recall_5"]["mean"] == pytest.approx(0.5)
    assert summary["entity_leak"] == {"leaks": 0, "total": 1, "rate": 0.0}
    assert set(summary["by_type"].keys()) == {"direct_lookup", "exact_identifier"}
