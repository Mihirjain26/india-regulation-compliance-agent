"""Unit tests for the Phase 6 E2E agent evaluator, Wilson CIs, flag P/R/F1, and held-out latch."""
from __future__ import annotations

import pytest

from eval.agent import (
    compute_flag_prf,
    compute_multi_run_variance,
    format_agent_eval_markdown,
    run_agent_eval,
    score_agent_case,
    summarize_agent_run,
    wilson_ci,
)
from regagent.schemas import GoldenQuery


def test_heldout_split_requires_explicit_confirmation() -> None:
    """Running `split='heldout'` without `--confirm-frozen-heldout` must fail closed."""
    with pytest.raises(ValueError, match="confirm-frozen-heldout"):
        run_agent_eval(split="heldout", confirm_frozen_heldout=False)


def test_wilson_ci_and_flag_prf_expose_false_positives() -> None:
    """Wilson 95% CIs bound small-n rates; per-flag P/R/F1 surfaces extra false-positive flags."""
    lo, hi = wilson_ci(18, 22) or (0.0, 0.0)
    assert 0.59 < lo < 0.65
    assert 0.90 < hi < 0.95
    assert wilson_ci(0, 0) is None

    rows = [
        {"expected_flags": ["not_yet_effective"], "got_flags": ["not_yet_effective"]},
        {"expected_flags": [], "got_flags": ["not_yet_effective"]},
        {"expected_flags": ["corpus_gap"], "got_flags": ["corpus_gap", "not_yet_effective"]},
    ]
    prf = compute_flag_prf(rows)
    assert prf["not_yet_effective"]["tp"] == 1
    assert prf["not_yet_effective"]["fp"] == 2
    assert prf["not_yet_effective"]["fn"] == 0
    assert prf["not_yet_effective"]["precision"] == round(1 / 3, 4)
    assert prf["not_yet_effective"]["recall"] == 1.0
    assert prf["corpus_gap"]["precision"] == 1.0
    assert prf["corpus_gap"]["recall"] == 1.0


def test_score_agent_case_handles_hitl_det_suppression_and_variance() -> None:
    """Deterministic mode suppresses `quote_grounded`; false interrupts & variance are tracked."""
    q_clarify = GoldenQuery(
        id="clr_test",
        query="What is the OTP e-KYC balance limit?",
        type="clarify_scope",
        expected="clarify",
        expected_flags=[],
    )
    row_clr = score_agent_case(
        q_clarify,
        {"__interrupt__": [{"value": {"kind": "clarify_entity"}}]},
        is_deterministic=True,
        latency_ms=12.4,
    )
    assert row_clr["got_verdict"] == "clarify"
    assert row_clr["verdict_correct"] is True
    assert row_clr["false_interrupt"] is False

    q_ans = GoldenQuery(
        id="ans_test",
        query="Under DPDP Rule 6, what safeguards apply?",
        type="direct_lookup",
        expected="answer",
        expected_flags=["not_yet_effective"],
        answer_facts=["reasonable security safeguards", "missing fact"],
        must_contain=["Rule 6"],
    )
    # Deterministic auto-resumed case: quote_grounded suppressed, false_interrupt flagged True
    row_det = score_agent_case(
        q_ans,
        {
            "verdict": "answer",
            "flags": ["not_yet_effective"],
            "answer": "Rule 6 prescribes reasonable security safeguards.",
            "verified_quotes": [{"act_id": "IN_MEITY_DPDP_RULES_2025", "section_path": "Rule 6", "quote": "reasonable security safeguards"}],
            "rejected_quotes": [],
            "citations": [{"act_id": "IN_MEITY_DPDP_RULES_2025"}],
            "retrieval_strategy": "single_hop",
        },
        is_deterministic=True,
        initial_interrupted=True,
        auto_resumed=True,
        latency_ms=42.0,
    )
    assert row_det["quote_grounded"] is None
    assert row_det["false_interrupt"] is True
    assert row_det["auto_resumed"] is True
    assert row_det["answer_facts_coverage"] == 0.5
    assert row_det["must_contain_coverage"] == 1.0

    summary = summarize_agent_run([row_clr, row_det])
    assert summary["verdict_correct"] == 2
    assert summary["false_interrupts"] == 1
    assert summary["non_clarify_queries"] == 1
    assert summary["false_interrupt_rate"] == 1.0
    assert summary["quote_grounded_rate"] is None

    # Multi-run variance detects flipped verdict across runs
    row_det_flip = {**row_det, "got_verdict": "refuse", "verdict_correct": False}
    sum2 = summarize_agent_run([row_clr, row_det_flip])
    mv = compute_multi_run_variance([summary, sum2], [[row_clr, row_det], [row_clr, row_det_flip]])
    assert mv["n_runs"] == 2
    assert mv["verdict_flipped_ids"] == ["ans_test"]

    md = format_agent_eval_markdown(
        {
            "timestamp_utc": "2026-12-19T14:00:00Z",
            "git_sha": "abc1234",
            "golden_sha256": "deadbeef",
            "split": "dev",
            "llm_mode": "deterministic_extractive",
            "temperature": 0.0,
            "n_runs": 1,
            "retrieval_mode": "hybrid",
            "k": 5,
            "use_oracle_metadata": False,
            "auto_resume_hitl": True,
            "eval_today": "2026-12-12",
            "judge_status": "deferred_uncalibrated",
            "summary": summary,
            "multi_run_variance": {"n_runs": 1},
            "rows": [row_clr, row_det],
        }
    )
    assert "Routing & Gating Only" in md
    assert "n/a (deterministic extractive)" in md
    assert "deadbeef" in md
    assert "False-Interrupt Rate" in md
