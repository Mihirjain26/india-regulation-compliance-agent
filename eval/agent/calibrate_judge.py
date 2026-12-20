"""Calibrate the Groq cross-provider judge (`openai/gpt-oss-120b`) on the `dev` split only.

Workflow:
1. `--generate`: runs live `gemini-3.5-flash-lite` on `dev` answerable queries (`heldout`
   untouched), grades each emitted answer with Groq, saves Groq scores separately to
   `eval/results/judge_calibration_dev_groq.json`, and writes a **blind** CSV
   (`eval/results/judge_calibration_dev.csv`) without Groq scores so human labeling stays
   unbiased.
2. `--compute-kappa`: after a human fills `human_faithfulness_1_to_5` (1-5) or
   `human_supported_yes_no` (`yes`/`no`) in the CSV, computes unweighted binary Cohen's
   kappa (`>= 4` = supported) and quadratic-weighted Cohen's kappa over 1-5 ratings.
"""
from __future__ import annotations

import argparse
import csv
import json
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eval.agent.eval_agent import (
    DEFAULT_GOLDEN_PATH,
    DEFAULT_GROQ_MODEL,
    RESULTS_DIR,
    GroqJudgeClient,
    load_golden_split,
)
from regagent.agent import (
    GeminiLlmClient,
    build_compliance_graph,
    resume_agent_query,
    run_agent_query,
)
from regagent.config import Settings
from regagent.mcp.auth import CallerRbacContext
from regagent.mcp.server import QdrantRegulationBackend

DEFAULT_CSV_PATH = RESULTS_DIR / "judge_calibration_dev.csv"
DEFAULT_GROQ_JSON_PATH = RESULTS_DIR / "judge_calibration_dev_groq.json"
DEFAULT_REPORT_PATH = RESULTS_DIR / "judge_calibration_report.md"


def cohens_kappa_binary(y_true: Sequence[int], y_pred: Sequence[int]) -> float | None:
    """Compute binary Cohen's kappa between two equal-length 0/1 sequences."""
    n = len(y_true)
    if n == 0 or n != len(y_pred):
        return None
    po = sum(1 for a, b in zip(y_true, y_pred, strict=True) if a == b) / n
    p1_true = sum(y_true) / n
    p1_pred = sum(y_pred) / n
    pe = p1_true * p1_pred + (1.0 - p1_true) * (1.0 - p1_pred)
    if pe >= 1.0:
        return 1.0 if po >= 1.0 else 0.0
    return round((po - pe) / (1.0 - pe), 4)


def quadratic_weighted_kappa(y_true: Sequence[int], y_pred: Sequence[int], min_r: int = 1, max_r: int = 5) -> float | None:
    """Compute quadratic-weighted Cohen's kappa over integer ordinal ratings `[min_r, max_r]`."""
    n = len(y_true)
    k = max_r - min_r + 1
    if n == 0 or n != len(y_pred) or k < 2:
        return None

    obs = [[0.0] * k for _ in range(k)]
    hist_a = [0.0] * k
    hist_b = [0.0] * k
    for a, b in zip(y_true, y_pred, strict=True):
        ia = max(0, min(k - 1, int(a) - min_r))
        ib = max(0, min(k - 1, int(b) - min_r))
        obs[ia][ib] += 1.0
        hist_a[ia] += 1.0
        hist_b[ib] += 1.0

    denom_scale = float((k - 1) ** 2)
    num = 0.0
    den = 0.0
    for i in range(k):
        for j in range(k):
            w = ((i - j) ** 2) / denom_scale
            exp_ij = (hist_a[i] * hist_b[j]) / n
            num += w * obs[i][j]
            den += w * exp_ij
    if den <= 0.0:
        return 1.0 if num <= 0.0 else 0.0
    return round(1.0 - (num / den), 4)


def generate_calibration_set(
    *,
    golden_path: Path = DEFAULT_GOLDEN_PATH,
    csv_path: Path = DEFAULT_CSV_PATH,
    groq_json_path: Path = DEFAULT_GROQ_JSON_PATH,
    judge_model: str = DEFAULT_GROQ_MODEL,
    k: int = 5,
    eval_today: str = "2026-12-12",
    sleep_seconds: float = 0.8,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Generate blind `dev` CSV for human labeling and separate Groq judge scores JSON."""
    cfg = settings or Settings()
    if not cfg.groq_api_key.strip():
        raise ValueError("GROQ_API_KEY is required in .env to run judge calibration.")

    dev_queries = [q for q in load_golden_split(golden_path, "dev") if q.expected == "answer"]
    backend = QdrantRegulationBackend(settings=cfg)
    llm = GeminiLlmClient(cfg.gemini_api_key, model=cfg.llm_model, temperature=0.0)
    judge = GroqJudgeClient(cfg.groq_api_key, model=judge_model)
    graph = build_compliance_graph(backend=backend, llm_client=llm, settings=cfg, today=eval_today)
    ctx = CallerRbacContext(subject="judge_cal", role="analyst", allowed_roles=("analyst",), scopes=("read",))

    csv_rows: list[dict[str, str]] = []
    groq_scores: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, str]] = []

    for idx, q in enumerate(dev_queries, start=1):
        tid = f"cal-{q.id}-{int(time.time() * 1000)}"
        try:
            res = run_agent_query(
                graph,
                caller_ctx=ctx,
                query=q.query,
                entity=None,
                as_of=None,
                thread_id=tid,
                mode="hybrid",
                k=k,
                clarify_bare_bank=True,
            )
            if res.get("__interrupt__") and q.entity:
                res = resume_agent_query(graph, caller_ctx=ctx, thread_id=tid, resume_value=q.entity)

            if res.get("verdict") != "answer":
                continue

            answer = str(res.get("answer") or "")
            vquotes = list(res.get("verified_quotes") or [])
            jscore = judge.grade(query=q.query, answer=answer, verified_quotes=vquotes)
            groq_scores[q.id] = jscore

            quotes_flat = " || ".join(
                f"[{vq.get('act_id', '')} {vq.get('section_path', '')}] {str(vq.get('quote') or '')[:260]}"
                for vq in vquotes
            )
            csv_rows.append(
                {
                    "id": q.id,
                    "type": q.type,
                    "query": q.query,
                    "verified_quotes": quotes_flat,
                    "answer": answer,
                    "human_faithfulness_1_to_5": "",
                    "human_supported_yes_no": "",
                    "notes": "",
                }
            )
            print(f"[{idx}/{len(dev_queries)}] labeled_candidate={q.id} groq_faith={jscore['faithfulness']}")
        except Exception as exc:  # noqa: BLE001 - continue on transient rate limit / single-case failure
            errors.append({"id": q.id, "error": f"{type(exc).__name__}: {str(exc)[:160]}"})
            print(f"[{idx}/{len(dev_queries)}] SKIP {q.id}: {type(exc).__name__}")
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "id",
                "type",
                "query",
                "verified_quotes",
                "answer",
                "human_faithfulness_1_to_5",
                "human_supported_yes_no",
                "notes",
            ],
        )
        writer.writeheader()
        writer.writerows(csv_rows)

    meta = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "split": "dev",
        "generator_model": cfg.llm_model,
        "judge_provider": "groq",
        "judge_model": judge_model,
        "n_candidates": len(csv_rows),
        "n_errors": len(errors),
        "errors": errors,
        "scores": groq_scores,
    }
    groq_json_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {"n_candidates": len(csv_rows), "n_errors": len(errors), "csv_path": str(csv_path), "groq_json_path": str(groq_json_path)}


def compute_calibration_report(
    *,
    csv_path: Path = DEFAULT_CSV_PATH,
    groq_json_path: Path = DEFAULT_GROQ_JSON_PATH,
    report_path: Path = DEFAULT_REPORT_PATH,
) -> dict[str, Any]:
    """Compute binary and quadratic-weighted Cohen's kappa from completed human CSV + Groq JSON."""
    groq_data = json.loads(groq_json_path.read_text(encoding="utf-8"))
    scores = groq_data["scores"]

    bin_human: list[int] = []
    bin_groq: list[int] = []
    ord_human: list[int] = []
    ord_groq: list[int] = []
    disagreements: list[dict[str, Any]] = []

    with csv_path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            qid = row["id"].strip()
            if qid not in scores:
                continue
            g_faith = int(round(float(scores[qid]["faithfulness"])))
            g_bin = 1 if g_faith >= 4 else 0

            h_ord_raw = (row.get("human_faithfulness_1_to_5") or "").strip()
            h_bin_raw = (row.get("human_supported_yes_no") or "").strip().lower()

            if h_ord_raw.isdigit():
                hv = int(h_ord_raw)
                if 1 <= hv <= 5:
                    ord_human.append(hv)
                    ord_groq.append(g_faith)
                    if not h_bin_raw:
                        bin_human.append(1 if hv >= 4 else 0)
                        bin_groq.append(g_bin)
                        if (1 if hv >= 4 else 0) != g_bin:
                            disagreements.append({"id": qid, "human": hv, "groq": g_faith, "note": row.get("notes", "")})
            if h_bin_raw in ("yes", "y", "1", "true", "no", "n", "0", "false"):
                hb = 1 if h_bin_raw in ("yes", "y", "1", "true") else 0
                bin_human.append(hb)
                bin_groq.append(g_bin)
                if hb != g_bin:
                    disagreements.append({"id": qid, "human_bin": hb, "groq": g_faith, "note": row.get("notes", "")})

    bin_kappa = cohens_kappa_binary(bin_human, bin_groq)
    qwk = quadratic_weighted_kappa(ord_human, ord_groq)
    raw_agree = (
        round(sum(1 for a, b in zip(bin_human, bin_groq, strict=True) if a == b) / len(bin_human), 4)
        if bin_human
        else None
    )

    lines = [
        "# Groq Judge Calibration Report (`dev` split)",
        "",
        f"- **Judge model:** `{groq_data['judge_model']}` (provider: `groq`)",
        f"- **Generator model:** `{groq_data['generator_model']}`",
        f"- **Binary labeled pairs (`n`):** `{len(bin_human)}`",
        f"- **Ordinal 1–5 labeled pairs (`n`):** `{len(ord_human)}`",
        f"- **Raw binary agreement (`faith >= 4`):** `{'n/a' if raw_agree is None else f'{raw_agree * 100:.1f}%'}`",
        f"- **Binary Cohen's kappa:** `{bin_kappa}`",
        f"- **Quadratic-weighted Cohen's kappa (1–5):** `{qwk}`",
        "",
        f"## Binary Disagreements (`{len(disagreements)}`)",
        "",
    ]
    if not disagreements:
        lines.append("None (or no labels filled yet).")
    else:
        for d in disagreements:
            lines.append(f"- `{d['id']}`: `{d}`")

    report_text = "\n".join(lines) + "\n"
    report_path.write_text(report_text, encoding="utf-8")
    return {
        "n_binary": len(bin_human),
        "n_ordinal": len(ord_human),
        "raw_agreement": raw_agree,
        "binary_kappa": bin_kappa,
        "quadratic_weighted_kappa": qwk,
        "report_path": str(report_path),
        "report": report_text,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Calibrate Groq judge on dev split.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--generate", action="store_true")
    group.add_argument("--compute-kappa", action="store_true")
    parser.add_argument("--judge-model", default=DEFAULT_GROQ_MODEL)
    parser.add_argument("--sleep-seconds", type=float, default=0.8)
    args = parser.parse_args()

    if args.generate:
        out = generate_calibration_set(judge_model=args.judge_model, sleep_seconds=args.sleep_seconds)
        print(json.dumps(out, indent=2))
    else:
        out = compute_calibration_report()
        print(out["report"])


if __name__ == "__main__":
    main()
