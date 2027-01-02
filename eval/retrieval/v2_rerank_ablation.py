"""Day 6 (E4) ablation: metadata-aware `GeminiListwiseReranker` on `dev` (`n = 45`).

Calls `gemini-3.5-flash-lite` ONCE per query (top-30 -> ranked 30, `thinking_level=MINIMAL`,
client-side 3.0s timeout, fail-open) with Free-Tier-safe pacing, then scores both:
- `E4b` (`30 -> 5`) vs hybrid RRF `k=5`
- `E4a` (`30 -> 10`) vs hybrid RRF `k=10`
- `E4c` (`30 -> 10 + short_expand`) vs `E1b` (`k=10 + short_expand`)
Reports strict `cid` and `sec` Recall@k, MRR, fail-open rate, latency mean/p95,
token/cost estimates, and exact per-query wins/losses on `ent_*`/`stl_*`/`dl_*`/`tmp_*`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv

from eval.retrieval.ablation import build_eval_filter, load_cached_queries_strict
from eval.retrieval.v2_ablation import load_answerable_split, score_hits_v2
from regagent.config import Settings
from regagent.ingest.chunk import is_repeal_or_saving_text
from regagent.retrieval.extract import extract_query_filters
from regagent.retrieval.parent_expand import expand_short_section_chunks
from regagent.retrieval.pgvector_store import PgVectorRegulationBackend
from regagent.retrieval.rerank import GeminiListwiseReranker
from regagent.schemas import GoldenQuery
from regagent.temporal.graph import TemporalGraph

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GOLDEN = REPO_ROOT / "eval" / "golden" / "golden_v1.jsonl"
DEFAULT_CACHE = REPO_ROOT / "data" / "interim" / "query_emb_gemini-embedding-001_3072.parquet"
RESULTS_DIR = REPO_ROOT / "eval" / "results"
DEFAULT_EVAL_TODAY = "2026-12-12"


def _git_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, stderr=subprocess.DEVNULL, text=True
        ).strip()
    except (subprocess.SubprocessError, OSError):
        return "unknown"


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(0.95 * len(ordered)) - 1))
    return round(ordered[idx], 1)


def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = max(1, len(rows))
    return {
        "n": len(rows),
        "cid_recall": round(sum(r["cid_recall"] for r in rows) / n, 4),
        "cid_full": sum(1 for r in rows if r["cid_recall"] == 1.0),
        "sec_recall": round(sum(r["sec_recall"] for r in rows) / n, 4),
        "sec_full": sum(1 for r in rows if r["sec_recall"] == 1.0),
        "cid_mrr": round(sum(r["cid_mrr"] for r in rows) / n, 4),
        "sec_mrr": round(sum(r["sec_mrr"] for r in rows) / n, 4),
        "avg_chars": round(sum(r["chars"] for r in rows) / n, 1),
    }


def _first_cid_rank(q: GoldenQuery, hits: list[dict[str, Any]]) -> int | None:
    if q.score_level == "act":
        acts = set(q.gold_acts) or {g.act_id for g in q.gold}
        return next((i for i, h in enumerate(hits, 1) if h.get("act_id") in acts), None)
    cids = {g.chunk_id for g in q.gold}
    if q.gold_mode != "all_required":
        cids |= {e.chunk_id for e in q.equivalents}
    return next((i for i, h in enumerate(hits, 1) if h.get("chunk_id") in cids), None)


def _format_md(payload: dict[str, Any]) -> str:
    tel = payload["reranker_telemetry"]
    lines = [
        f"# E4: `GeminiListwiseReranker` Ablation (`{payload['split']}`, `n = {payload['n_queries']}`, filter=`{payload['filter_mode']}`)",
        "",
        f"- **Timestamp (UTC):** `{payload['timestamp_utc']}`",
        f"- **Git SHA:** `{payload['git_sha']}`",
        f"- **Golden SHA-256:** `{payload['golden_sha256']}`",
        f"- **Model:** `{tel['model']}` | `thinking_level=MINIMAL` | `timeout={tel['timeout_s']}s` | `snippet={tel['snippet_chars']}c`",
        f"- **Latency (mean / p95):** `{tel['mean_ms']} ms` / `{tel['p95_ms']} ms` | **Fail-open:** `{tel['fail_open_count']}/{tel['n']}` (`{tel['fail_reasons']}`)",
        f"- **Tokens (mean / total) & Est. Paid Cost:** `{tel['mean_tokens']}` / `{tel['total_tokens']}` (`thoughts={tel['total_thoughts']}`, paid est `${tel['est_paid_usd_per_query']}`/q, actual `$0` Free Tier)",
        "",
        "| Variant | `k` | `cid R@k` (full) | `sec R@k` (full) | `cid MRR` | `sec MRR` | `avg_chars` |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for v in payload["variants"]:
        s = v["summary"]
        lines.append(
            f"| `{v['name']}` | {v['k']} "
            f"| {s['cid_recall']:.1%} ({s['cid_full']}/{s['n']}) "
            f"| {s['sec_recall']:.1%} ({s['sec_full']}/{s['n']}) "
            f"| {s['cid_mrr']:.3f} | {s['sec_mrr']:.3f} | {s['avg_chars']:.0f} |"
        )
    lines.extend(["", "## Notable Rank Moves (`cid` rank: RRF → Gemini Listwise)", ""])
    lines.append("| ID | Type | RRF rank | Rerank rank | Delta | Failed? | `ms` |")
    lines.append("|---|---|---:|---:|---:|:---:|---:|")
    for mv in payload["rank_moves"]:
        r0 = str(mv["rrf_rank"]) if mv["rrf_rank"] is not None else ">30"
        r1 = str(mv["rerank_rank"]) if mv["rerank_rank"] is not None else ">30"
        delta = mv["delta"] if mv["delta"] is not None else "n/a"
        lines.append(
            f"| `{mv['id']}` | `{mv['type']}` | {r0} | {r1} | {delta} | {mv['failed_open']} | {mv['ms']} |"
        )
    lines.extend(["", "## Ship Gate Check (`v2_implementation_plan.md`)", ""])
    g = payload["ship_gate"]
    lines.append(f"- **E4b (`30→5`) Δ`cid R@5`:** `{g['e4b_delta_cid_r5']:+.1%}` (bar `>= +4.4 pp`)")
    lines.append(f"- **E4b (`30→5`) Δ`cid MRR@5`:** `{g['e4b_delta_mrr5']:+.3f}` (bar `>= +0.050`)")
    lines.append(f"- **E4a (`30→10`) Δ`cid MRR@10`:** `{g['e4a_delta_mrr10']:+.3f}` (bar `>= +0.050`)")
    lines.append(f"- **E4c (`30→10+exp`) Δ`cid R@10`:** `{g['e4c_delta_cid_r10']:+.1%}`")
    lines.append(f"- **`ent_*`/`stl_*` top-5 regressions:** `{g['ent_stl_top5_regressions']}`")
    lines.append(f"- **Decision:** **{g['decision']}**")
    return "\n".join(lines) + "\n"


def run_e4_ablation(
    *,
    split: Literal["dev", "regression", "unseen"] = "dev",
    filter_mode: Literal["extracted", "oracle"] = "extracted",
    golden_path: Path = DEFAULT_GOLDEN,
    cache_path: Path = DEFAULT_CACHE,
    prefetch_limit: int = 60,
    eval_today: str = DEFAULT_EVAL_TODAY,
    timeout_seconds: float = 3.0,
    snippet_chars: int = 350,
    sleep_seconds: float = 4.5,
    allow_unseen: bool = False,
    tag: str = "e4_rerank_dev",
) -> dict[str, Any]:
    load_dotenv(REPO_ROOT / ".env")
    cfg = Settings()
    queries = load_answerable_split(golden_path, split, allow_unseen=allow_unseen)
    qvecs = load_cached_queries_strict(queries, cache_path)
    tg = TemporalGraph.from_yaml(
        series_path=cfg.series_graph_path,
        slice_path=cfg.slice_config_path,
    )
    backend = PgVectorRegulationBackend(
        dsn=cfg.postgres_dsn.strip(),
        settings=cfg,
        precomputed_query_vectors=qvecs,
        prefetch_limit=prefetch_limit,
    )
    reranker = GeminiListwiseReranker(
        api_key=cfg.gemini_api_key,
        model=cfg.rerank_model,
        timeout_seconds=timeout_seconds,
        snippet_chars=snippet_chars,
    )
    sib_cache: dict[tuple[str, str, tuple[str, ...]], list[dict[str, Any]]] = {}

    def _cached_fetch(act_id: str, sec: str, roles: Any) -> list[dict[str, Any]]:
        key = (act_id, sec, tuple(roles))
        if key not in sib_cache:
            sib_cache[key] = backend.fetch_section_siblings(act_id, sec, roles)
        return sib_cache[key]

    pools: dict[str, list[dict[str, Any]]] = {}
    reranked_pools: dict[str, list[dict[str, Any]]] = {}
    latencies: list[float] = []
    fail_reasons: dict[str, int] = {}
    fail_count = 0
    total_prompt = 0
    total_out = 0
    total_thoughts = 0
    total_tokens = 0
    rank_moves: list[dict[str, Any]] = []

    try:
        for idx, q in enumerate(queries, start=1):
            if filter_mode == "oracle":
                base_filters = build_eval_filter(q) or {}
                eff_ent = q.entity
                eff_as_of = q.as_of or eval_today
            else:
                ext = extract_query_filters(q.query, default_as_of=eval_today, today=eval_today)
                base_filters = dict(ext.filters or {})
                eff_ent = ext.entities[0] if len(ext.entities) == 1 else None
                eff_as_of = ext.as_of or eval_today
            base_filters["min_role"] = ["analyst"]
            pool = backend.search_public(
                q.query,
                filters=base_filters,
                k=30,
                mode="hybrid",
                temporal_graph=tg,
                entity=eff_ent,
                as_of=eff_as_of,
            )
            for h in pool:
                h["is_repeal_or_saving"] = is_repeal_or_saving_text(
                    str(h.get("section_path") or ""),
                    str(h.get("ctx_line") or ""),
                    str(h.get("body") or ""),
                )
            pools[q.id] = pool

            res = reranker.rerank(q.query, pool, top_k=30)
            reranked_pools[q.id] = res.hits
            latencies.append(res.rerank_ms)
            if res.failed_open:
                fail_count += 1
                rk = res.fail_reason or "unknown"
                fail_reasons[rk] = fail_reasons.get(rk, 0) + 1
            total_prompt += int(res.usage.get("prompt_tokens", 0))
            total_out += int(res.usage.get("output_tokens", 0))
            total_thoughts += int(res.usage.get("thoughts_tokens", 0))
            total_tokens += int(res.usage.get("total_tokens", 0))

            r0 = _first_cid_rank(q, pool)
            r1 = _first_cid_rank(q, res.hits)
            delta = (r0 - r1) if (r0 is not None and r1 is not None) else None
            if r0 != r1 or res.failed_open or q.id.startswith(("ent_", "stl_", "dl_01", "tmp_03")):
                rank_moves.append(
                    {
                        "id": q.id,
                        "type": q.type,
                        "rrf_rank": r0,
                        "rerank_rank": r1,
                        "delta": delta,
                        "failed_open": res.failed_open,
                        "ms": round(res.rerank_ms, 1),
                    }
                )
            print(
                f"[e4 {idx}/{len(queries)}] {q.id:7s} rrf={r0} -> rr={r1} "
                f"ms={res.rerank_ms:.0f} fail={res.fail_reason} tok={res.usage.get('total_tokens', 0)}",
                flush=True,
            )
            if idx < len(queries) and sleep_seconds > 0:
                time.sleep(sleep_seconds)

        def _eval_arm(src: dict[str, list[dict[str, Any]]], k_val: int, expand: bool) -> tuple[list[dict[str, Any]], dict[str, Any]]:
            rows = []
            for q in queries:
                top = [dict(h) for h in src[q.id][:k_val]]
                if expand:
                    top = expand_short_section_chunks(
                        top,
                        allowed_roles=("analyst",),
                        fetch_siblings=_cached_fetch,
                    )[:k_val]
                rows.append(score_hits_v2(q, top, k=k_val))
            return rows, _summarize(rows)

        arm_specs = [
            ("RRF_k5", pools, 5, False),
            ("E4b_gemini_k5", reranked_pools, 5, False),
            ("RRF_k10", pools, 10, False),
            ("E4a_gemini_k10", reranked_pools, 10, False),
            ("E1b_RRF_k10_expand", pools, 10, True),
            ("E4c_gemini_k10_expand", reranked_pools, 10, True),
        ]
        variants_out: list[dict[str, Any]] = []
        arm_rows: dict[str, list[dict[str, Any]]] = {}
        arm_sum: dict[str, dict[str, Any]] = {}
        for name, src, kv, exp in arm_specs:
            rows, s = _eval_arm(src, kv, exp)
            arm_rows[name] = rows
            arm_sum[name] = s
            variants_out.append({"name": name, "k": kv, "expand": exp, "summary": s, "rows": rows})
    finally:
        backend.close()

    # Check ent_*/stl_* regressions at top-5.
    ent_stl_regs: list[str] = []
    for base_r, rr_r in zip(arm_rows["RRF_k5"], arm_rows["E4b_gemini_k5"], strict=True):
        if base_r["id"].startswith(("ent_", "stl_")) and rr_r["cid_recall"] < base_r["cid_recall"]:
            ent_stl_regs.append(base_r["id"])

    d_cid_r5 = round(arm_sum["E4b_gemini_k5"]["cid_recall"] - arm_sum["RRF_k5"]["cid_recall"], 4)
    d_mrr5 = round(arm_sum["E4b_gemini_k5"]["cid_mrr"] - arm_sum["RRF_k5"]["cid_mrr"], 4)
    d_mrr10 = round(arm_sum["E4a_gemini_k10"]["cid_mrr"] - arm_sum["RRF_k10"]["cid_mrr"], 4)
    d_cid_r10_exp = round(arm_sum["E4c_gemini_k10_expand"]["cid_recall"] - arm_sum["E1b_RRF_k10_expand"]["cid_recall"], 4)
    p95_ms = _p95(latencies)
    fail_rate = fail_count / max(1, len(queries))
    pass_e4b = d_cid_r5 >= 0.044 and d_mrr5 >= 0.05 and len(ent_stl_regs) == 0
    pass_e4a = d_mrr10 >= 0.05 and len(ent_stl_regs) <= 1
    latency_ok = p95_ms <= 3000.0 and fail_rate <= 0.05
    if latency_ok and (pass_e4b or pass_e4a):
        decision = "PASS (ship candidate)"
    elif not latency_ok:
        decision = f"FAIL (latency/fail-open gate: p95={p95_ms}ms, fail_rate={fail_rate:.1%})"
    else:
        decision = "REJECT (record Negative Result #3; keep RRF + parent_expand)"

    est_paid_per_q = (
        (total_prompt / 1_000_000.0) * cfg.llm_input_usd_per_1m
        + ((total_out + total_thoughts) / 1_000_000.0) * cfg.llm_output_usd_per_1m
    ) / max(1, len(queries))

    payload = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "git_sha": _git_sha(),
        "golden_sha256": hashlib.sha256(golden_path.read_bytes()).hexdigest(),
        "split": split,
        "filter_mode": filter_mode,
        "n_queries": len(queries),
        "reranker_telemetry": {
            "model": cfg.rerank_model,
            "timeout_s": timeout_seconds,
            "snippet_chars": snippet_chars,
            "n": len(queries),
            "mean_ms": round(sum(latencies) / max(1, len(latencies)), 1),
            "p95_ms": p95_ms,
            "fail_open_count": fail_count,
            "fail_reasons": fail_reasons,
            "mean_tokens": round(total_tokens / max(1, len(queries)), 1),
            "total_tokens": total_tokens,
            "total_thoughts": total_thoughts,
            "est_paid_usd_per_query": round(est_paid_per_q, 6),
        },
        "variants": variants_out,
        "rank_moves": rank_moves,
        "ship_gate": {
            "e4b_delta_cid_r5": d_cid_r5,
            "e4b_delta_mrr5": d_mrr5,
            "e4a_delta_mrr10": d_mrr10,
            "e4c_delta_cid_r10": d_cid_r10_exp,
            "ent_stl_top5_regressions": ent_stl_regs,
            "latency_ok": latency_ok,
            "decision": decision,
        },
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    json_path = RESULTS_DIR / f"v2_{tag}_{filter_mode}.json"
    md_path = RESULTS_DIR / f"v2_{tag}_{filter_mode}.md"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    md_text = _format_md(payload)
    md_path.write_text(md_text, encoding="utf-8")
    return {"json_path": str(json_path), "md_path": str(md_path), "markdown": md_text}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Day 6 E4 GeminiListwiseReranker ablation.")
    parser.add_argument("--split", choices=("dev", "regression", "unseen"), default="dev")
    parser.add_argument("--filter-mode", choices=("extracted", "oracle"), default="extracted")
    parser.add_argument("--timeout", type=float, default=3.0)
    parser.add_argument("--snippet-chars", type=int, default=350)
    parser.add_argument("--sleep-seconds", type=float, default=4.5)
    parser.add_argument("--tag", default="e4_rerank_dev")
    parser.add_argument("--i-am-freezing-final-eval", action="store_true")
    args = parser.parse_args()
    out = run_e4_ablation(
        split=args.split,
        filter_mode=args.filter_mode,
        timeout_seconds=args.timeout,
        snippet_chars=args.snippet_chars,
        sleep_seconds=args.sleep_seconds,
        allow_unseen=args.i_am_freezing_final_eval,
        tag=args.tag,
    )
    print(out["markdown"])
    print(f"Saved: {out['json_path']} and {out['md_path']}")


if __name__ == "__main__":
    main()
