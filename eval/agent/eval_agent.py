"""End-to-end LangGraph agent evaluator across Verdict, FlagType P/R/F1, HITL, and multi-run Gemini.

Design invariants:
- `split == "heldout"` is guarded by `--confirm-frozen-heldout` so development runs
  never touch the locked 22-query held-out split.
- Every report records `git_sha`, `golden_sha256`, exact model string, `temperature`,
  `k`, and `retrieval_mode` so frozen runs are cryptographically verifiable.
- Deterministic mode (`deterministic_extractive`) is labeled strictly as a **routing
  and gating** score — `quote_grounded` is suppressed because extractive outputs
  cannot fail substring checks.
- Cross-provider judging (`groq`) is deferred (`deferred_uncalibrated`) unless
  explicitly enabled after dev calibration (human labels + Cohen's kappa).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import subprocess
import time
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

import httpx

from regagent.agent import (
    DeterministicExtractiveLlmClient,
    GeminiLlmClient,
    build_compliance_graph,
    resume_agent_query,
    run_agent_query,
)
from regagent.config import Settings
from regagent.mcp.auth import CallerRbacContext
from regagent.mcp.server import QdrantRegulationBackend
from regagent.retrieval.hybrid import SearchMode
from regagent.retrieval.pgvector_store import PgVectorRegulationBackend
from regagent.schemas import FlagType, GoldenQuery
from regagent.temporal.graph import today_ist

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GOLDEN_PATH = REPO_ROOT / "eval" / "golden" / "golden_v1.jsonl"
RESULTS_DIR = REPO_ROOT / "eval" / "results"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"

ALL_FLAG_TYPES: tuple[FlagType, ...] = (
    "stale_source",
    "superseded",
    "not_yet_effective",
    "corpus_gap",
    "future_as_of",
    "beyond_snapshot",
    "entity_scoped",
)


def _git_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip()
    except (subprocess.SubprocessError, OSError):
        return "unknown"


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compute_corpus_hashes(cfg: Settings, backend_mode: str) -> dict[str, Any]:
    """Compute local `chunks.parquet` chunk-ID SHA-256 and live DB hash (when `pgvector`)."""
    out: dict[str, Any] = {
        "local_corpus_sha256": None,
        "local_chunk_count": None,
        "db_corpus_sha256": None,
        "db_chunk_count": None,
        "corpus_in_sync": None,
    }
    chunks_path = cfg.interim_dir / "chunks.parquet"
    local_ids: list[str] | None = None
    if chunks_path.exists():
        import pandas as pd

        cdf = pd.read_parquet(chunks_path, columns=["chunk_id"])
        local_ids = sorted(cdf["chunk_id"].astype(str).tolist())
        out["local_corpus_sha256"] = hashlib.sha256("\n".join(local_ids).encode("utf-8")).hexdigest()
        out["local_chunk_count"] = len(local_ids)
    if backend_mode == "pgvector" and cfg.postgres_dsn.strip():
        try:
            import psycopg

            with psycopg.connect(cfg.postgres_dsn.strip(), autocommit=True, prepare_threshold=None, connect_timeout=8) as conn:
                db_ids = [
                    r[0]
                    for r in conn.execute(
                        "SELECT chunk_id FROM regagent_chunks "
                        "WHERE COALESCE(node_type, 'child') <> 'parent' "
                        "ORDER BY chunk_id ASC"
                    ).fetchall()
                ]
            out["db_corpus_sha256"] = hashlib.sha256("\n".join(db_ids).encode("utf-8")).hexdigest()
            out["db_chunk_count"] = len(db_ids)
            if local_ids is not None:
                out["corpus_in_sync"] = db_ids == local_ids
        except Exception as exc:  # noqa: BLE001 - record connectivity error explicitly
            out["db_corpus_error"] = type(exc).__name__
    return out


def _percentile(values: Sequence[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 1)


def _norm_ws(text: str) -> str:
    return " ".join(text.lower().split())


def wilson_ci(successes: int, total: int, z: float = 1.959963984540054) -> tuple[float, float] | None:
    """Return 95% Wilson score interval `(low, high)` for binomial proportion `successes / total`."""
    if total <= 0:
        return None
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def load_golden_split(golden_path: Path, split: Literal["dev", "heldout"]) -> list[GoldenQuery]:
    """Load all golden queries belonging strictly to `split`."""
    queries: list[GoldenQuery] = []
    for line in golden_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        q = GoldenQuery.model_validate(json.loads(line))
        if q.split == split:
            queries.append(q)
    return queries


def _effective_verdict(result: dict[str, Any]) -> str:
    if result.get("__interrupt__"):
        return "clarify"
    return str(result.get("verdict") or "refuse")


def _fraction_contained(targets: Sequence[str], haystack: str) -> float | None:
    if not targets:
        return None
    norm_hay = _norm_ws(haystack)
    hits = sum(1 for item in targets if _norm_ws(item) in norm_hay)
    return hits / len(targets)


def score_agent_case(
    q: GoldenQuery,
    result: dict[str, Any],
    *,
    is_deterministic: bool = False,
    initial_interrupted: bool | None = None,
    auto_resumed: bool = False,
    latency_ms: float = 0.0,
    attempt_latency_ms: float | None = None,
    eval_attempts: int = 1,
    eval_retry_sleep_ms: float = 0.0,
    judge_score: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Score one agent execution deterministically (no raw corpus text stored)."""
    got_verdict = _effective_verdict(result)
    got_flags = sorted(set(result.get("flags") or []))
    exp_flags = sorted(set(q.expected_flags))

    init_int = bool(result.get("__interrupt__")) if initial_interrupted is None else bool(initial_interrupted)
    false_interrupt = init_int and (q.expected != "clarify")

    answer = str(result.get("answer") or "")
    verified_quotes = list(result.get("verified_quotes") or [])
    rejected_quotes = list(result.get("rejected_quotes") or [])
    evidence_text = " ".join([answer, *(str(vq.get("quote") or "") for vq in verified_quotes)])

    facts_cov = _fraction_contained(q.answer_facts, evidence_text) if q.expected == "answer" else None
    must_cov = _fraction_contained(q.must_contain, evidence_text) if q.expected == "answer" else None

    flag_set_got = set(got_flags)
    flag_set_exp = set(exp_flags)
    flag_recall = (len(flag_set_got & flag_set_exp) / len(flag_set_exp)) if flag_set_exp else None

    # Suppress meaningless quote-grounded score for deterministic extractive mode.
    quote_grounded: bool | None
    if is_deterministic or got_verdict != "answer":
        quote_grounded = None
    else:
        quote_grounded = len(verified_quotes) > 0

    row: dict[str, Any] = {
        "id": q.id,
        "type": q.type,
        "expected_verdict": q.expected,
        "got_verdict": got_verdict,
        "verdict_correct": got_verdict == q.expected,
        "initial_interrupted": init_int,
        "false_interrupt": false_interrupt,
        "auto_resumed": auto_resumed,
        "expected_flags": exp_flags,
        "got_flags": got_flags,
        "flags_exact": flag_set_got == flag_set_exp,
        "flag_recall": flag_recall,
        "retrieval_strategy": result.get("retrieval_strategy"),
        "retrieval_mode_used": result.get("retrieval_mode_used"),
        "router_mode_used": result.get("router_mode_used"),
        "router_intent": result.get("router_intent"),
        "router_event_date": result.get("router_event_date"),
        "router_date_span": result.get("router_date_span"),
        "router_date_rejected": bool(result.get("router_date_rejected")),
        "router_inferred_entities": list(result.get("router_inferred_entities") or ()),
        "router_fallback": bool(result.get("router_fallback")),
        "router_fallback_reason": result.get("router_fallback_reason"),
        "router_ms": round(float(result.get("router_ms") or 0.0), 1),
        "degraded": bool(result.get("router_fallback")) or (result.get("retrieval_mode_used") == "bm25_fallback"),
        "hit_chunk_ids": [str(h.get("chunk_id") or "") for h in (result.get("kept_hits") or ())],
        "token_usage": dict(result.get("token_usage") or {}),
        "gate_reason": result.get("gate_reason"),
        "verified_quote_count": len(verified_quotes),
        "rejected_quote_count": len(rejected_quotes),
        "quote_grounded": quote_grounded,
        "answer_facts_coverage": facts_cov,
        "must_contain_coverage": must_cov,
        "cited_acts": sorted({str(c.get("act_id") or "") for c in (result.get("citations") or []) if c.get("act_id")}),
        "latency_ms": round(latency_ms, 1),
        "attempt_latency_ms": round(latency_ms if attempt_latency_ms is None else attempt_latency_ms, 1),
        "eval_attempts": int(eval_attempts),
        "eval_retry_sleep_ms": round(float(eval_retry_sleep_ms), 1),
    }
    if judge_score is not None:
        row["judge"] = judge_score
    return row


def compute_flag_prf(rows: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Compute per-flag TP/FP/FN, Precision, Recall, and F1 across `rows`."""
    out: dict[str, dict[str, Any]] = {}
    for flag in ALL_FLAG_TYPES:
        tp = fp = fn = 0
        for r in rows:
            exp = flag in (r.get("expected_flags") or ())
            got = flag in (r.get("got_flags") or ())
            if exp and got:
                tp += 1
            elif got and not exp:
                fp += 1
            elif exp and not got:
                fn += 1
        if tp == 0 and fp == 0 and fn == 0:
            continue
        prec = (tp / (tp + fp)) if (tp + fp) > 0 else None
        rec = (tp / (tp + fn)) if (tp + fn) > 0 else None
        f1 = (2 * prec * rec / (prec + rec)) if (prec is not None and rec is not None and (prec + rec) > 0) else 0.0
        out[flag] = {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": round(prec, 4) if prec is not None else None,
            "recall": round(rec, 4) if rec is not None else None,
            "f1": round(f1, 4) if (prec is not None or rec is not None) else None,
        }
    return out


def summarize_agent_run(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Compute counts, Wilson 95% CIs, per-flag P/R/F1, interrupt rates, and per-type counts."""
    n = len(rows)
    if n == 0:
        return {"n_queries": 0, "by_type": {}, "flag_metrics": {}}

    def _mean(vals: Sequence[float]) -> float | None:
        return round(sum(vals) / len(vals), 4) if vals else None

    v_hits = sum(1 for r in rows if r["verdict_correct"])
    f_hits = sum(1 for r in rows if r["flags_exact"])
    init_ints = sum(1 for r in rows if r.get("initial_interrupted"))
    non_clarify_n = sum(1 for r in rows if r["expected_verdict"] != "clarify")
    false_ints = sum(1 for r in rows if r.get("false_interrupt"))
    auto_resumed_n = sum(1 for r in rows if r.get("auto_resumed"))

    grounded_rows = [r for r in rows if r["quote_grounded"] is not None]
    grounded_hits = sum(1 for r in grounded_rows if r["quote_grounded"])

    facts_vals = [float(r["answer_facts_coverage"]) for r in rows if r["answer_facts_coverage"] is not None]
    must_vals = [float(r["must_contain_coverage"]) for r in rows if r["must_contain_coverage"] is not None]
    flag_recall_vals = [float(r["flag_recall"]) for r in rows if r["flag_recall"] is not None]
    faith_vals = [
        float(r["judge"]["faithfulness"])
        for r in rows
        if isinstance(r.get("judge"), dict) and r["judge"].get("faithfulness") is not None
    ]
    rel_vals = [
        float(r["judge"]["relevance"])
        for r in rows
        if isinstance(r.get("judge"), dict) and r["judge"].get("relevance") is not None
    ]

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        grouped[str(r["type"])].append(r)

    by_type: dict[str, dict[str, Any]] = {}
    for qtype in sorted(grouped):
        items = grouped[qtype]
        by_type[qtype] = {
            "n": len(items),
            "verdict_correct": sum(1 for x in items if x["verdict_correct"]),
            "flags_exact": sum(1 for x in items if x["flags_exact"]),
            "false_interrupts": sum(1 for x in items if x.get("false_interrupt")),
            "answer_facts_mean": _mean(
                [float(x["answer_facts_coverage"]) for x in items if x["answer_facts_coverage"] is not None]
            ),
            "must_contain_mean": _mean(
                [float(x["must_contain_coverage"]) for x in items if x["must_contain_coverage"] is not None]
            ),
        }

    total_verified = sum(int(r["verified_quote_count"]) for r in rows)
    total_rejected = sum(int(r["rejected_quote_count"]) for r in rows)
    total_proposed = total_verified + total_rejected
    quote_rejection_rate = round(total_rejected / total_proposed, 4) if total_proposed > 0 else None

    expected_answer_rows = [r for r in rows if r["expected_verdict"] == "answer"]
    false_refusals = sum(1 for r in expected_answer_rows if r["got_verdict"] == "refuse")
    false_refusal_rate = round(false_refusals / len(expected_answer_rows), 4) if expected_answer_rows else None

    degraded_count = sum(1 for r in rows if r.get("degraded"))
    router_fallback_count = sum(1 for r in rows if r.get("router_fallback"))
    router_timeout_fallbacks = sum(1 for r in rows if r.get("router_fallback_reason") == "timeout")
    router_date_rejections = sum(1 for r in rows if r.get("router_date_rejected"))
    total_eval_retries = sum(max(0, int(r.get("eval_attempts") or 1) - 1) for r in rows)
    total_retry_sleep_ms = round(sum(float(r.get("eval_retry_sleep_ms") or 0.0) for r in rows), 1)
    latencies = [float(r["latency_ms"]) for r in rows]
    attempt_latencies = [float(r.get("attempt_latency_ms") or r["latency_ms"]) for r in rows]
    costs = [
        float(r["token_usage"]["est_cost_usd"])
        for r in rows
        if isinstance(r.get("token_usage"), dict) and r["token_usage"].get("est_cost_usd") is not None
    ]
    total_tokens = [
        int(r["token_usage"]["total_tokens"])
        for r in rows
        if isinstance(r.get("token_usage"), dict) and r["token_usage"].get("total_tokens") is not None
    ]

    return {
        "n_queries": n,
        "verdict_correct": v_hits,
        "verdict_acc": round(v_hits / n, 4),
        "verdict_ci95": wilson_ci(v_hits, n),
        "flags_exact": f_hits,
        "flags_exact_rate": round(f_hits / n, 4),
        "flags_exact_ci95": wilson_ci(f_hits, n),
        "flag_recall_mean": _mean(flag_recall_vals),
        "flag_metrics": compute_flag_prf(rows),
        "initial_interrupts": init_ints,
        "interrupt_rate": round(init_ints / n, 4),
        "non_clarify_queries": non_clarify_n,
        "false_interrupts": false_ints,
        "false_interrupt_rate": round(false_ints / non_clarify_n, 4) if non_clarify_n else None,
        "false_interrupt_ci95": wilson_ci(false_ints, non_clarify_n) if non_clarify_n else None,
        "auto_resumed_count": auto_resumed_n,
        "false_refusals": false_refusals,
        "expected_answer_queries": len(expected_answer_rows),
        "false_refusal_rate": false_refusal_rate,
        "false_refusal_ci95": wilson_ci(false_refusals, len(expected_answer_rows)) if expected_answer_rows else None,
        "quote_grounded_hits": grounded_hits if grounded_rows else None,
        "quote_grounded_total": len(grounded_rows) if grounded_rows else None,
        "quote_grounded_rate": round(grounded_hits / len(grounded_rows), 4) if grounded_rows else None,
        "quote_grounded_ci95": wilson_ci(grounded_hits, len(grounded_rows)) if grounded_rows else None,
        "total_verified_quotes": total_verified,
        "total_rejected_quotes": total_rejected,
        "quote_rejection_rate": quote_rejection_rate,
        "degraded_count": degraded_count,
        "router_fallback_count": router_fallback_count,
        "router_timeout_fallbacks": router_timeout_fallbacks,
        "router_date_rejections": router_date_rejections,
        "total_eval_retries": total_eval_retries,
        "total_retry_sleep_ms": total_retry_sleep_ms,
        "answer_facts_mean": _mean(facts_vals),
        "must_contain_mean": _mean(must_vals),
        "judge_faithfulness_mean": _mean(faith_vals),
        "judge_relevance_mean": _mean(rel_vals),
        "mean_latency_ms": round(sum(latencies) / n, 1),
        "p95_latency_ms": _percentile(latencies, 95.0),
        "mean_attempt_latency_ms": round(sum(attempt_latencies) / n, 1),
        "p95_attempt_latency_ms": _percentile(attempt_latencies, 95.0),
        "mean_total_tokens": round(sum(total_tokens) / len(total_tokens), 1) if total_tokens else None,
        "est_cost_usd_per_query": round(sum(costs) / len(costs), 6) if costs else None,
        "by_type": by_type,
    }


def compute_multi_run_variance(run_summaries: Sequence[dict[str, Any]], run_rows: Sequence[Sequence[dict[str, Any]]]) -> dict[str, Any]:
    """Summarize variance across `N` repeated evaluation runs at `temperature=0.0`."""
    if len(run_summaries) <= 1:
        return {"n_runs": len(run_summaries)}

    def _stats(key: str) -> dict[str, float] | None:
        vals = [float(s[key]) for s in run_summaries if s.get(key) is not None]
        if not vals:
            return None
        return {
            "mean": round(statistics.mean(vals), 4),
            "min": round(min(vals), 4),
            "max": round(max(vals), 4),
            "std": round(statistics.stdev(vals), 4) if len(vals) > 1 else 0.0,
        }

    # Count queries whose verdict or flag set differed across any two runs.
    per_id_verdicts: dict[str, set[str]] = defaultdict(set)
    per_id_flags: dict[str, set[tuple[str, ...]]] = defaultdict(set)
    for rows in run_rows:
        for r in rows:
            qid = str(r["id"])
            per_id_verdicts[qid].add(str(r["got_verdict"]))
            per_id_flags[qid].add(tuple(r["got_flags"]))

    return {
        "n_runs": len(run_summaries),
        "verdict_acc": _stats("verdict_acc"),
        "flags_exact_rate": _stats("flags_exact_rate"),
        "false_refusal_rate": _stats("false_refusal_rate"),
        "false_interrupt_rate": _stats("false_interrupt_rate"),
        "quote_rejection_rate": _stats("quote_rejection_rate"),
        "quote_grounded_rate": _stats("quote_grounded_rate"),
        "answer_facts_mean": _stats("answer_facts_mean"),
        "mean_latency_ms": _stats("mean_latency_ms"),
        "p95_latency_ms": _stats("p95_latency_ms"),
        "mean_attempt_latency_ms": _stats("mean_attempt_latency_ms"),
        "p95_attempt_latency_ms": _stats("p95_attempt_latency_ms"),
        "mean_total_tokens": _stats("mean_total_tokens"),
        "est_cost_usd_per_query": _stats("est_cost_usd_per_query"),
        "verdict_flipped_ids": sorted(qid for qid, vs in per_id_verdicts.items() if len(vs) > 1),
        "flag_flipped_ids": sorted(qid for qid, fs in per_id_flags.items() if len(fs) > 1),
    }


class GroqJudgeClient:
    """Cross-provider evaluator calling Groq's OpenAI-compatible chat API via `httpx`."""

    def __init__(
        self,
        api_key: str,
        *,
        model: str = DEFAULT_GROQ_MODEL,
        timeout_seconds: float = 30.0,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("GROQ_API_KEY is required for GroqJudgeClient.")
        self._api_key = api_key.strip()
        self._model = model
        self._timeout = timeout_seconds

    def grade(
        self,
        *,
        query: str,
        answer: str,
        verified_quotes: Sequence[dict[str, Any]],
    ) -> dict[str, Any]:
        """Grade faithfulness (1-5) and relevance (1-5) strictly from verified quotes + answer."""
        quotes_txt = "\n".join(
            f"- [{q.get('act_id', '')} | {q.get('section_path', '')}] {q.get('quote', '')}"
            for q in verified_quotes
        )
        prompt = (
            "You are a strict regulatory compliance evaluator. Score the assistant answer "
            "from 1 to 5 on:\n"
            "- faithfulness: every factual claim in the answer is supported by the verified quotes.\n"
            "- relevance: the answer directly addresses the user question.\n\n"
            f"Question: {query}\n"
            f"Verified quotes:\n{quotes_txt or '(none)'}\n\n"
            f"Answer: {answer}\n\n"
            'Respond with JSON ONLY: {"faithfulness": 1-5, "relevance": 1-5, "rationale": "<short>"}'
        )
        resp = httpx.post(
            GROQ_CHAT_URL,
            headers={"Authorization": f"Bearer {self._api_key}"},
            json={
                "model": self._model,
                "temperature": 0.0,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=self._timeout,
        )
        resp.raise_for_status()
        content = str(resp.json()["choices"][0]["message"]["content"])
        parsed = json.loads(content)
        return {
            "provider": "groq",
            "model": self._model,
            "faithfulness": float(parsed["faithfulness"]),
            "relevance": float(parsed["relevance"]),
            "rationale": str(parsed.get("rationale") or "")[:240],
        }


def _fmt_pct(val: float | None) -> str:
    return "n/a" if val is None else f"{val * 100:.1f}%"


def _fmt_ci(ci: Sequence[float] | None) -> str:
    if not ci or len(ci) != 2:
        return "n/a"
    return f"{ci[0] * 100:.1f}%–{ci[1] * 100:.1f}%"


def format_agent_eval_markdown(payload: dict[str, Any]) -> str:
    """Render concise Markdown report with counts, Wilson CIs, flag P/R/F1, and provenance."""
    s = payload["summary"]
    is_det = str(payload["llm_mode"]).startswith("deterministic")
    title_suffix = " — Routing & Gating Only (NOT Answer Quality)" if is_det else " — Live Synthesis"
    corpus = payload.get("corpus") or {}
    lines = [
        f"# E2E Agent Evaluation (`{payload['split']}`, `n = {s['n_queries']}`){title_suffix}",
        "",
        f"- **Timestamp (UTC):** `{payload['timestamp_utc']}`",
        f"- **Git SHA:** `{payload['git_sha']}`",
        f"- **Golden SHA-256:** `{payload['golden_sha256']}`",
        f"- **Corpus SHA-256 (local / db / in_sync):** `{corpus.get('local_corpus_sha256')}` / `{corpus.get('db_corpus_sha256')}` / `{corpus.get('corpus_in_sync')}`",
        f"- **Router:** `{payload.get('router_mode', 'regex')}` | **Backend:** `{payload.get('backend', 'qdrant')}` | **Degraded legs:** `{s.get('degraded_count', 0)}` (router fallbacks: `{s.get('router_fallback_count', 0)}`, timeouts: `{s.get('router_timeout_fallbacks', 0)}`, date rejections: `{s.get('router_date_rejections', 0)}`)",
        f"- **Model:** `{payload['llm_mode']}` (`temperature={payload['temperature']}`, `seed={payload.get('seed')}`, `runs={payload['n_runs']}`)",
        f"- **Retrieval:** `{payload['retrieval_mode']}` (`k={payload['k']}`)",
        f"- **Metadata mode:** `{'oracle (entity+as_of)' if payload['use_oracle_metadata'] else 'extracted (no gold labels)'}`",
        f"- **HITL auto-resume:** `{payload['auto_resume_hitl']}`",
        f"- **Clock (`today`):** `{payload['eval_today']}`",
        f"- **Cross-provider judge:** `{payload['judge_status']}`",
        "",
        "## Aggregate Metrics (Counts + 95% Wilson CI)",
        "",
        "| Metric | Count / Value | 95% Wilson CI |",
        "|---|---:|---:|",
        f"| Verdict Accuracy | {s['verdict_correct']}/{s['n_queries']} ({_fmt_pct(s['verdict_acc'])}) | {_fmt_ci(s['verdict_ci95'])} |",
        f"| Exact Flag Match | {s['flags_exact']}/{s['n_queries']} ({_fmt_pct(s['flags_exact_rate'])}) | {_fmt_ci(s['flags_exact_ci95'])} |",
        f"| False-Refusal Rate (expected answer) | {s.get('false_refusals', 0)}/{s.get('expected_answer_queries', 0)} ({_fmt_pct(s.get('false_refusal_rate'))}) | {_fmt_ci(s.get('false_refusal_ci95'))} |",
        f"| False-Interrupt Rate (non-clarify) | {s['false_interrupts']}/{s['non_clarify_queries']} ({_fmt_pct(s['false_interrupt_rate'])}) | {_fmt_ci(s['false_interrupt_ci95'])} |",
        f"| Total Initial Interrupts (auto-resumed) | {s['initial_interrupts']}/{s['n_queries']} ({s['auto_resumed_count']} resumed) | n/a |",
    ]
    if is_det:
        lines.append("| Quote-Rejection Rate | n/a (deterministic extractive) | n/a |")
    else:
        lines.append(
            f"| Quote-Rejection Rate (proposed quotes) | {s['total_rejected_quotes']}/{s['total_verified_quotes'] + s['total_rejected_quotes']} ({_fmt_pct(s.get('quote_rejection_rate'))}) | n/a |"
        )
        lines.append(
            f"| Verified / Rejected Quotes | {s['total_verified_quotes']} / {s['total_rejected_quotes']} *(verifier-enforced; not a faithfulness score)* | n/a |"
        )

    lines.extend(
        [
            f"| `answer_facts` Coverage (mean) | {_fmt_pct(s['answer_facts_mean'])} | n/a |",
            f"| `must_contain` Coverage (mean) | {_fmt_pct(s['must_contain_mean'])} | n/a |",
            f"| Mean / p95 Latency (wall ms) | {s['mean_latency_ms']:.1f} / {s.get('p95_latency_ms') or 0.0:.1f} | n/a |",
            f"| Mean / p95 Latency (excl. eval retry sleep) | {s.get('mean_attempt_latency_ms') or s['mean_latency_ms']:.1f} / {s.get('p95_attempt_latency_ms') or s.get('p95_latency_ms') or 0.0:.1f} (retries: {s.get('total_eval_retries', 0)}) | n/a |",
            f"| Mean Tokens / Est. Cost (USD) per Query | {s.get('mean_total_tokens') or 'n/a'} / {s.get('est_cost_usd_per_query') if s.get('est_cost_usd_per_query') is not None else 'n/a'} | n/a |",
        ]
    )

    mv = payload.get("multi_run_variance") or {}
    if mv.get("n_runs", 1) > 1:
        lines.extend(
            [
                "",
                f"## Multi-Run Variance (`n_runs = {mv['n_runs']}`, `temperature = {payload['temperature']}`)",
                "",
                f"- **Verdict accuracy:** {mv['verdict_acc']}",
                f"- **Exact flag rate:** {mv['flags_exact_rate']}",
                f"- **Quote-grounded rate:** {mv['quote_grounded_rate']}",
                f"- **Queries flipping verdict:** `{mv['verdict_flipped_ids']}`",
                f"- **Queries flipping flags:** `{mv['flag_flipped_ids']}`",
            ]
        )

    lines.extend(
        [
            "",
            "## Per-Flag Precision / Recall / F1",
            "",
            "| Flag | TP | FP | FN | Precision | Recall | F1 |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for flag, fm in (s.get("flag_metrics") or {}).items():
        lines.append(
            f"| `{flag}` | {fm['tp']} | {fm['fp']} | {fm['fn']} | "
            f"{_fmt_pct(fm['precision'])} | {_fmt_pct(fm['recall'])} | {_fmt_pct(fm['f1'])} |"
        )

    lines.extend(
        [
            "",
            "## Per-Type Counts (Small `n` — Raw Counts, Not Percentages)",
            "",
            "| Query Type | n | Verdict Correct | Flags Exact | False Int | `answer_facts` | `must_contain` |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for qtype, info in s["by_type"].items():
        lines.append(
            f"| `{qtype}` | {info['n']} | {info['verdict_correct']}/{info['n']} | "
            f"{info['flags_exact']}/{info['n']} | {info['false_interrupts']} | "
            f"{_fmt_pct(info['answer_facts_mean'])} | {_fmt_pct(info['must_contain_mean'])} |"
        )

    failures = [r for r in payload["rows"] if not r["verdict_correct"] or not r["flags_exact"]]
    lines.extend(["", f"## Verdict / Flag Mismatches (`{len(failures)}`)", ""])
    if not failures:
        lines.append("None.")
    else:
        lines.append("| ID | Type | Exp → Got Verdict | Exp → Got Flags | Auto-Resumed | Strategy | Gate |")
        lines.append("|---|---|---|---|---|---|---|")
        for r in failures:
            lines.append(
                f"| `{r['id']}` | `{r['type']}` | `{r['expected_verdict']}` → `{r['got_verdict']}` | "
                f"`{r['expected_flags']}` → `{r['got_flags']}` | `{r['auto_resumed']}` | "
                f"`{r['retrieval_strategy']}` | `{r['gate_reason']}` |"
            )
    return "\n".join(lines) + "\n"


def _execute_single_run(
    *,
    queries: Sequence[GoldenQuery],
    graph: Any,
    caller_ctx: CallerRbacContext,
    is_deterministic: bool,
    retrieval_mode: SearchMode,
    k: int,
    use_oracle_metadata: bool,
    auto_resume_hitl: bool,
    judge: GroqJudgeClient | None,
    sleep_seconds: float,
    run_label: str = "1/1",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx_q, q in enumerate(queries, start=1):
        tid = f"eval-{q.id}-{int(time.time() * 1000)}"
        t0 = time.perf_counter()
        t_attempt0 = t0
        eval_attempts = 0
        retry_sleep_ms = 0.0
        result: dict[str, Any] | None = None
        eval_error: str | None = None
        for attempt in range(3):
            eval_attempts = attempt + 1
            t_attempt0 = time.perf_counter()
            try:
                cur_tid = tid if attempt == 0 else f"{tid}-r{attempt}"
                result = run_agent_query(
                    graph,
                    caller_ctx=caller_ctx,
                    query=q.query,
                    entity=q.entity if use_oracle_metadata else None,
                    as_of=q.as_of if use_oracle_metadata else None,
                    thread_id=cur_tid,
                    mode=retrieval_mode,
                    k=k,
                    clarify_bare_bank=True,
                )
                tid = cur_tid
                break
            except Exception as exc:  # noqa: BLE001 - retry transient 429/503 spikes during eval
                msg = str(exc)
                is_transient = any(tok in msg for tok in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "circuit breaker", "Timeout"))
                if is_transient and attempt < 2:
                    sleep_s = 15.0 * (attempt + 1)
                    retry_sleep_ms += sleep_s * 1000.0
                    print(f"[eval {run_label}] {idx_q}/{len(queries)} {q.id} retry {attempt+1} after {sleep_s:.0f}s ({type(exc).__name__})", flush=True)
                    time.sleep(sleep_s)
                    continue
                eval_error = f"{type(exc).__name__}: {msg[:120]}"
                break

        if result is None:
            now_pc = time.perf_counter()
            latency_ms = (now_pc - t0) * 1000.0
            attempt_ms = (now_pc - t_attempt0) * 1000.0
            rows.append(
                score_agent_case(
                    q,
                    {"verdict": "refuse", "flags": [], "gate_reason": f"eval_error:{eval_error}"},
                    is_deterministic=is_deterministic,
                    initial_interrupted=False,
                    auto_resumed=False,
                    latency_ms=latency_ms,
                    attempt_latency_ms=attempt_ms,
                    eval_attempts=eval_attempts,
                    eval_retry_sleep_ms=retry_sleep_ms,
                )
            )
            if sleep_seconds > 0:
                time.sleep(sleep_seconds)
            continue

        init_int = bool(result.get("__interrupt__"))
        auto_resumed = False
        if init_int and auto_resume_hitl and q.expected != "clarify" and q.entity:
            for r_attempt in range(3):
                try:
                    result = resume_agent_query(
                        graph,
                        caller_ctx=caller_ctx,
                        thread_id=tid,
                        resume_value=q.entity,
                    )
                    auto_resumed = True
                    break
                except Exception as exc:  # noqa: BLE001 - retry transient 429/503/circuit-open on HITL resume
                    msg = str(exc)
                    is_transient = any(tok in msg for tok in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "circuit breaker", "Timeout"))
                    if is_transient and r_attempt < 2:
                        sleep_s = 15.0 * (r_attempt + 1)
                        retry_sleep_ms += sleep_s * 1000.0
                        eval_attempts += 1
                        time.sleep(sleep_s)
                        continue
                    eval_error = f"resume:{type(exc).__name__}: {msg[:100]}"
                    result = {"verdict": "refuse", "flags": [], "gate_reason": f"eval_error:{eval_error}"}
                    break
        now_pc = time.perf_counter()
        latency_ms = (now_pc - t0) * 1000.0
        attempt_ms = (now_pc - t_attempt0) * 1000.0

        judge_score: dict[str, Any] | None = None
        if judge is not None and _effective_verdict(result) == "answer":
            try:
                judge_score = judge.grade(
                    query=q.query,
                    answer=str(result.get("answer") or ""),
                    verified_quotes=result.get("verified_quotes") or (),
                )
            except Exception as exc:  # noqa: BLE001 - record judge failure explicitly
                judge_score = {"provider": "groq", "error": type(exc).__name__}

        rows.append(
            score_agent_case(
                q,
                result,
                is_deterministic=is_deterministic,
                initial_interrupted=init_int,
                auto_resumed=auto_resumed,
                latency_ms=latency_ms,
                attempt_latency_ms=attempt_ms,
                eval_attempts=eval_attempts,
                eval_retry_sleep_ms=retry_sleep_ms,
                judge_score=judge_score,
            )
        )
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    return rows, summarize_agent_run(rows)


def run_agent_eval(
    *,
    split: Literal["dev", "heldout"] = "dev",
    confirm_frozen_heldout: bool = False,
    golden_path: Path = DEFAULT_GOLDEN_PATH,
    llm_mode: Literal["deterministic", "gemini"] = "deterministic",
    retrieval_mode: SearchMode = "hybrid",
    backend_mode: Literal["auto", "qdrant", "pgvector"] = "auto",
    k: int = 10,
    temperature: float = 0.0,
    seed: int | None = 42,
    runs: int = 1,
    use_oracle_metadata: bool = False,
    auto_resume_hitl: bool = True,
    judge_provider: Literal["none", "groq"] = "none",
    judge_model: str | None = None,
    eval_today: date | str | None = None,
    use_query_cache: bool = False,
    router_mode: Literal["auto", "regex", "llm"] = "auto",
    fail_on_degradation: bool = False,
    tag: str | None = None,
    sleep_seconds: float = 0.0,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Run end-to-end LangGraph evaluation over `split` and save JSON/Markdown reports."""
    if split == "heldout" and not confirm_frozen_heldout:
        raise ValueError(
            "Refusing to run locked heldout split without --confirm-frozen-heldout. "
            "Freeze the codebase first and run heldout exactly once."
        )

    n_runs = max(1, int(runs))
    cfg = settings or Settings()
    eff_today = str(eval_today) if eval_today is not None else today_ist().isoformat()
    resolved_backend = cfg.retrieval_backend if backend_mode == "auto" else backend_mode
    corpus_info = compute_corpus_hashes(cfg, resolved_backend)
    if fail_on_degradation and corpus_info.get("corpus_in_sync") is False:
        raise RuntimeError(f"Corpus hash mismatch between local chunks.parquet and {resolved_backend}: {corpus_info}")
    queries = load_golden_split(golden_path, split)
    precomputed: dict[str, list[float]] | None = None
    if use_query_cache:
        import pandas as pd

        cache_path = REPO_ROOT / "data" / "interim" / "query_emb_gemini-embedding-001_3072.parquet"
        if cache_path.exists():
            cdf = pd.read_parquet(cache_path)
            by_hash = {str(r.query_hash): [float(x) for x in r.embedding] for r in cdf.itertuples(index=False)}
            precomputed = {}
            for q in queries:
                qh = hashlib.sha256(q.query.encode("utf-8")).hexdigest()
                if qh in by_hash:
                    precomputed[q.query] = by_hash[qh]
    backend: Any = (
        PgVectorRegulationBackend(
            dsn=cfg.postgres_dsn.strip(),
            settings=cfg,
            precomputed_query_vectors=precomputed,
        )
        if resolved_backend == "pgvector"
        else QdrantRegulationBackend(settings=cfg, precomputed_query_vectors=precomputed)
    )
    is_det = llm_mode == "deterministic"
    if llm_mode == "gemini":
        active_llm: Any = GeminiLlmClient(
            cfg.gemini_api_key,
            model=cfg.llm_model,
            temperature=temperature,
            seed=seed,
        )
        llm_label = f"gemini:{cfg.llm_model}"
    else:
        active_llm = DeterministicExtractiveLlmClient()
        llm_label = "deterministic_extractive"

    judge: GroqJudgeClient | None = None
    judge_status = "deferred_uncalibrated"
    if judge_provider == "groq":
        if cfg.groq_api_key.strip():
            eff_model = judge_model or cfg.judge_model.strip() or DEFAULT_GROQ_MODEL
            judge = GroqJudgeClient(cfg.groq_api_key, model=eff_model)
            judge_status = f"groq:{eff_model}"
        else:
            judge_status = "skipped_no_api_key"

    graph = build_compliance_graph(
        backend=backend,
        llm_client=active_llm,
        settings=cfg,
        today=eff_today,
        router_mode=router_mode,
    )
    caller_ctx = CallerRbacContext(
        subject="phase6_eval",
        role="analyst",
        allowed_roles=("analyst",),
        scopes=("read",),
    )

    all_run_rows: list[list[dict[str, Any]]] = []
    all_run_summaries: list[dict[str, Any]] = []
    try:
        for run_idx in range(n_runs):
            r_rows, r_sum = _execute_single_run(
                queries=queries,
                graph=graph,
                caller_ctx=caller_ctx,
                is_deterministic=is_det,
                retrieval_mode=retrieval_mode,
                k=k,
                use_oracle_metadata=use_oracle_metadata,
                auto_resume_hitl=auto_resume_hitl,
                judge=judge,
                sleep_seconds=sleep_seconds,
                run_label=f"{run_idx + 1}/{n_runs}",
            )
            all_run_rows.append(r_rows)
            all_run_summaries.append(r_sum)
            print(
                f"[eval {run_idx + 1}/{n_runs}] verdict={r_sum['verdict_correct']}/{r_sum['n_queries']} "
                f"flags={r_sum['flags_exact']}/{r_sum['n_queries']} retries={r_sum['total_eval_retries']} "
                f"fb={r_sum['router_fallback_count']} degraded={r_sum['degraded_count']}",
                flush=True,
            )
    finally:
        if hasattr(backend, "close"):
            backend.close()

    degraded_total = sum(int(s.get("degraded_count") or 0) for s in all_run_summaries)
    if fail_on_degradation and degraded_total > 0:
        raise RuntimeError(
            f"Eval aborted by --fail-on-degradation: {degraded_total} query leg(s) fell back to BM25 or regex router."
        )

    variance = compute_multi_run_variance(all_run_summaries, all_run_rows)
    payload: dict[str, Any] = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "git_sha": _git_sha(),
        "golden_sha256": _file_sha256(golden_path),
        "corpus": corpus_info,
        "split": split,
        "router_mode": router_mode,
        "llm_mode": llm_label,
        "temperature": temperature,
        "seed": seed,
        "n_runs": n_runs,
        "backend": resolved_backend,
        "retrieval_mode": retrieval_mode,
        "k": k,
        "use_oracle_metadata": use_oracle_metadata,
        "auto_resume_hitl": auto_resume_hitl,
        "eval_today": eff_today,
        "judge_status": judge_status,
        "summary": all_run_summaries[0],
        "multi_run_variance": variance,
        "run_summaries": all_run_summaries if n_runs > 1 else [],
        "rows": all_run_rows[0],
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    eff_tag = tag or f"{split}_{llm_mode}"
    json_path = RESULTS_DIR / f"agent_eval_{eff_tag}.json"
    md_path = RESULTS_DIR / f"agent_eval_{eff_tag}.md"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    md_text = format_agent_eval_markdown(payload)
    md_path.write_text(md_text, encoding="utf-8")
    return {"json_path": str(json_path), "md_path": str(md_path), "markdown": md_text, "payload": payload}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run end-to-end LangGraph agent evaluation.")
    parser.add_argument("--split", choices=("dev", "heldout"), default="dev")
    parser.add_argument(
        "--confirm-frozen-heldout",
        action="store_true",
        help="Required safety flag to run the locked 22-query heldout split once.",
    )
    parser.add_argument(
        "--golden",
        type=Path,
        default=DEFAULT_GOLDEN_PATH,
        help="Path to golden JSONL evaluation file.",
    )
    parser.add_argument("--llm", choices=("deterministic", "gemini"), default="deterministic")
    parser.add_argument("--mode", choices=("hybrid", "bm25", "dense"), default="hybrid")
    parser.add_argument("--backend", choices=("auto", "qdrant", "pgvector"), default="auto")
    parser.add_argument("-k", type=int, default=10)
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--use-oracle-metadata", action="store_true")
    parser.add_argument("--no-auto-resume", action="store_true")
    parser.add_argument("--judge", choices=("none", "groq"), default="none")
    parser.add_argument("--judge-model", default=None)
    parser.add_argument("--today", default=None, help="Override clock ISO date (defaults to today_ist()).")
    parser.add_argument(
        "--use-query-cache",
        action="store_true",
        help="Reuse precomputed Gemini 3072d query vectors from data/interim/ to conserve embedding quota.",
    )
    parser.add_argument("--router-mode", choices=("auto", "regex", "llm"), default="auto")
    parser.add_argument(
        "--fail-on-degradation",
        action="store_true",
        help="Fail the eval run if any retrieval leg falls back to BM25, router falls back, or corpus hash mismatches.",
    )
    parser.add_argument("--tag", default=None)
    parser.add_argument("--sleep-seconds", type=float, default=0.0)
    args = parser.parse_args()

    out = run_agent_eval(
        split=args.split,
        confirm_frozen_heldout=args.confirm_frozen_heldout,
        golden_path=args.golden,
        llm_mode=args.llm,
        retrieval_mode=args.mode,
        backend_mode=args.backend,
        k=args.k,
        temperature=args.temperature,
        seed=args.seed,
        runs=args.runs,
        use_oracle_metadata=args.use_oracle_metadata,
        auto_resume_hitl=not args.no_auto_resume,
        judge_provider=args.judge,
        judge_model=args.judge_model,
        eval_today=args.today,
        use_query_cache=args.use_query_cache,
        router_mode=args.router_mode,
        fail_on_degradation=args.fail_on_degradation,
        tag=args.tag,
        sleep_seconds=args.sleep_seconds,
    )
    print(out["markdown"])
    print(f"Saved: {out['json_path']} and {out['md_path']}")


if __name__ == "__main__":
    main()
