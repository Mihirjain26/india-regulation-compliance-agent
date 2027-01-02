"""Offline/cached pgvector retrieval ablation runner for v2 experiments (E1–E5).

Measures chunk-ID and section-level Recall@{5,10,30}, MRR@{5,10}, entity leak, and
average prompt chars across `k`, `parent_expand`, and `per_section_cap` using cached
Gemini 3072d query vectors (zero Gemini API calls by default).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from eval.retrieval.ablation import build_eval_filter, load_cached_queries_strict
from eval.retrieval.metrics import is_cross_entity_leak
from regagent.config import Settings
from regagent.retrieval.extract import extract_query_filters
from regagent.retrieval.parent_expand import (
    cap_per_section,
    expand_short_section_chunks,
)
from regagent.retrieval.pgvector_store import PgVectorRegulationBackend
from regagent.schemas import GoldenQuery
from regagent.temporal.graph import TemporalGraph

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GOLDEN = REPO_ROOT / "eval" / "golden" / "golden_v1.jsonl"
DEFAULT_CACHE = REPO_ROOT / "data" / "interim" / "query_emb_gemini-embedding-001_3072.parquet"
RESULTS_DIR = REPO_ROOT / "eval" / "results"
DEFAULT_EVAL_TODAY = "2026-12-12"

SplitChoice = Literal["dev", "regression", "unseen"]


def _git_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, stderr=subprocess.DEVNULL, text=True
        ).strip()
    except (subprocess.SubprocessError, OSError):
        return "unknown"


def load_answerable_split(
    golden_path: Path,
    split: SplitChoice,
    *,
    allow_unseen: bool = False,
) -> list[GoldenQuery]:
    """Load retrieval-eligible (`expected == 'answer'`) queries with hard `unseen` lock."""
    if split == "unseen" and not allow_unseen:
        raise ValueError(
            "Refusing to read/evaluate split='unseen' without --i-am-freezing-final-eval."
        )
    out: list[GoldenQuery] = []
    for line in golden_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        raw = json.loads(line)
        q = GoldenQuery.model_validate(raw)
        if (split == "regression" or q.split == split) and q.expected == "answer":
            out.append(q)
    return out


def _target_sets(q: GoldenQuery) -> tuple[set[str], set[tuple[str, str]], set[str]]:
    if q.score_level == "act":
        acts = set(q.gold_acts) or {g.act_id for g in q.gold}
        return set(), set(), acts
    gold_cids = {g.chunk_id for g in q.gold}
    gold_secs = {(g.act_id, g.section_path) for g in q.gold}
    if q.gold_mode == "all_required":
        return gold_cids, gold_secs, set()
    eq_cids = {e.chunk_id for e in q.equivalents}
    eq_secs = {(e.act_id, e.section_path) for e in q.equivalents}
    return gold_cids | eq_cids, gold_secs | eq_secs, set()


def _hit_cids(hit: dict[str, Any]) -> set[str]:
    ids = {str(x) for x in (hit.get("expanded_chunk_ids") or ()) if x}
    cid = str(hit.get("chunk_id") or "")
    if cid:
        ids.add(cid)
    return ids


def score_hits_v2(q: GoldenQuery, hits: list[dict[str, Any]], *, k: int) -> dict[str, Any]:
    """Score ranked `hits[:k]` at both chunk-ID (incl. expanded IDs) and section level."""
    target_cids, target_secs, target_acts = _target_sets(q)
    top = hits[:k]

    def _matched_cid(h: dict[str, Any]) -> bool:
        if q.score_level == "act":
            return str(h.get("act_id") or "") in target_acts
        return bool(_hit_cids(h) & target_cids)

    def _matched_sec(h: dict[str, Any]) -> bool:
        if q.score_level == "act":
            return str(h.get("act_id") or "") in target_acts
        return (str(h.get("act_id") or ""), str(h.get("section_path") or "")) in target_secs

    if q.gold_mode == "all_required" and q.score_level == "section":
        found_cids: set[str] = set()
        found_secs: set[tuple[str, str]] = set()
        for h in top:
            found_cids.update(_hit_cids(h) & target_cids)
            sec = (str(h.get("act_id") or ""), str(h.get("section_path") or ""))
            if sec in target_secs:
                found_secs.add(sec)
        cid_rec = len(found_cids) / max(1, len(target_cids))
        sec_rec = len(found_secs) / max(1, len(target_secs))
    else:
        cid_rec = 1.0 if any(_matched_cid(h) for h in top) else 0.0
        sec_rec = 1.0 if any(_matched_sec(h) for h in top) else 0.0

    cid_rr = next((1.0 / i for i, h in enumerate(top, start=1) if _matched_cid(h)), 0.0)
    sec_rr = next((1.0 / i for i, h in enumerate(top, start=1) if _matched_sec(h)), 0.0)
    avg_chars = sum(len(str(h.get("body") or "")) for h in top)
    return {
        "id": q.id,
        "type": q.type,
        "cid_recall": cid_rec,
        "sec_recall": sec_rec,
        "cid_mrr": cid_rr,
        "sec_mrr": sec_rr,
        "chars": avg_chars,
        "entity_leak": is_cross_entity_leak(q, top),
    }


def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = max(1, len(rows))
    leaks = [r["entity_leak"] for r in rows if r["entity_leak"] is not None]
    return {
        "n": len(rows),
        "cid_recall": round(sum(r["cid_recall"] for r in rows) / n, 4),
        "cid_hits_full": sum(1 for r in rows if r["cid_recall"] == 1.0),
        "sec_recall": round(sum(r["sec_recall"] for r in rows) / n, 4),
        "sec_hits_full": sum(1 for r in rows if r["sec_recall"] == 1.0),
        "cid_mrr": round(sum(r["cid_mrr"] for r in rows) / n, 4),
        "sec_mrr": round(sum(r["sec_mrr"] for r in rows) / n, 4),
        "avg_chars": round(sum(r["chars"] for r in rows) / n, 1),
        "entity_leak_count": sum(1 for x in leaks if x),
        "entity_leak_total": len(leaks),
    }


def _apply_variant(
    pool_hits: list[dict[str, Any]],
    *,
    k: int,
    expand: bool,
    cap: int | None,
    cap_before_expand: bool,
    fetch_siblings: Any,
) -> list[dict[str, Any]]:
    hits = [dict(h) for h in pool_hits]
    if cap is not None and cap_before_expand:
        hits = cap_per_section(hits, max_per_section=cap)
    hits = hits[:k]
    if expand:
        hits = expand_short_section_chunks(
            hits,
            allowed_roles=("analyst",),
            fetch_siblings=fetch_siblings,
        )
    if cap is not None and not cap_before_expand:
        hits = cap_per_section(hits, max_per_section=cap)
    return hits[:k]


def _format_md(payload: dict[str, Any]) -> str:
    lines = [
        f"# V2 Retrieval Ablation (`{payload['split']}`, `n = {payload['n_queries']}`, filter=`{payload['filter_mode']}`)",
        "",
        f"- **Timestamp (UTC):** `{payload['timestamp_utc']}`",
        f"- **Git SHA:** `{payload['git_sha']}`",
        f"- **Golden SHA-256:** `{payload['golden_sha256']}`",
        f"- **Prefetch:** `{payload['prefetch_limit']}` | **Eval today:** `{payload['eval_today']}` | **Zero Gemini API calls:** `True`",
        "",
        "| Variant | `k` | `expand` | `cap` (order) | `cid R@k` (full) | `sec R@k` (full) | `cid MRR` | `sec MRR` | `avg_chars` | Entity Leak |",
        "|---|---:|:---:|---|---:|---:|---:|---:|---:|---:|",
    ]
    for v in payload["variants"]:
        s = v["summary"]
        cap_lbl = "none" if v["cap"] is None else f"{v['cap']} ({'pre' if v['cap_before_expand'] else 'post'})"
        lines.append(
            f"| `{v['name']}` | {v['k']} | {'yes' if v['expand'] else 'no'} | {cap_lbl} "
            f"| {s['cid_recall']:.1%} ({s['cid_hits_full']}/{s['n']}) "
            f"| {s['sec_recall']:.1%} ({s['sec_hits_full']}/{s['n']}) "
            f"| {s['cid_mrr']:.3f} | {s['sec_mrr']:.3f} | {s['avg_chars']:.0f} "
            f"| {s['entity_leak_count']}/{s['entity_leak_total']} |"
        )
    return "\n".join(lines) + "\n"


def run_v2_ablation(
    *,
    split: SplitChoice = "dev",
    filter_mode: Literal["extracted", "oracle"] = "extracted",
    golden_path: Path = DEFAULT_GOLDEN,
    cache_path: Path = DEFAULT_CACHE,
    prefetch_limit: int = 60,
    eval_today: str = DEFAULT_EVAL_TODAY,
    allow_unseen: bool = False,
    tag: str = "e1_e2_dev",
) -> dict[str, Any]:
    """Prefetch top-30 once per query over Neon pgvector and compare E1a/E1b/E2 cleanly."""
    queries = load_answerable_split(golden_path, split, allow_unseen=allow_unseen)
    qvecs = load_cached_queries_strict(queries, cache_path)
    cfg = Settings()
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
    try:
        pool_by_id: dict[str, list[dict[str, Any]]] = {}
        for q in queries:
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
            pool_by_id[q.id] = backend.search_public(
                q.query,
                filters=base_filters,
                k=30,
                mode="hybrid",
                temporal_graph=tg,
                entity=eff_ent,
                as_of=eff_as_of,
            )

        specs: list[tuple[str, int, bool, int | None, bool]] = [
            ("R30_pool", 30, False, None, False),
            ("E0_k5_no_expand", 5, False, None, False),
            ("E1a_k10_no_expand", 10, False, None, False),
            ("E1b_k10_expand", 10, True, None, False),
            ("E1c_k5_expand", 5, True, None, False),
            ("E2_k10_expand_cap1_pre", 10, True, 1, True),
            ("E2_k10_expand_cap2_pre", 10, True, 2, True),
            ("E2_k10_expand_cap3_pre", 10, True, 3, True),
            ("E2_k10_expand_cap1_post", 10, True, 1, False),
            ("E2_k10_expand_cap2_post", 10, True, 2, False),
            ("E2_k10_expand_cap3_post", 10, True, 3, False),
        ]
        sib_cache: dict[tuple[str, str, tuple[str, ...]], list[dict[str, Any]]] = {}

        def _cached_fetch(act_id: str, sec: str, roles: Any) -> list[dict[str, Any]]:
            key = (act_id, sec, tuple(roles))
            if key not in sib_cache:
                sib_cache[key] = backend.fetch_section_siblings(act_id, sec, roles)
            return sib_cache[key]

        variants_out: list[dict[str, Any]] = []
        for name, k_val, exp, cap, cap_pre in specs:
            rows = [
                score_hits_v2(
                    q,
                    _apply_variant(
                        pool_by_id[q.id],
                        k=k_val,
                        expand=exp,
                        cap=cap,
                        cap_before_expand=cap_pre,
                        fetch_siblings=_cached_fetch,
                    ),
                    k=k_val,
                )
                for q in queries
            ]
            variants_out.append(
                {
                    "name": name,
                    "k": k_val,
                    "expand": exp,
                    "cap": cap,
                    "cap_before_expand": cap_pre,
                    "summary": _summarize(rows),
                    "rows": rows,
                }
            )
    finally:
        backend.close()

    payload = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "git_sha": _git_sha(),
        "golden_sha256": hashlib.sha256(golden_path.read_bytes()).hexdigest(),
        "split": split,
        "filter_mode": filter_mode,
        "n_queries": len(queries),
        "prefetch_limit": prefetch_limit,
        "eval_today": eval_today,
        "variants": variants_out,
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    json_path = RESULTS_DIR / f"v2_retrieval_{tag}_{filter_mode}.json"
    md_path = RESULTS_DIR / f"v2_retrieval_{tag}_{filter_mode}.md"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    md_text = _format_md(payload)
    md_path.write_text(md_text, encoding="utf-8")
    return {"json_path": str(json_path), "md_path": str(md_path), "markdown": md_text}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run cached pgvector v2 retrieval ablations (E1–E2).")
    parser.add_argument("--split", choices=("dev", "regression", "unseen"), default="dev")
    parser.add_argument("--filter-mode", choices=("extracted", "oracle"), default="extracted")
    parser.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--prefetch", type=int, default=60)
    parser.add_argument("--today", default=DEFAULT_EVAL_TODAY)
    parser.add_argument("--tag", default="e1_e2_dev")
    parser.add_argument("--i-am-freezing-final-eval", action="store_true")
    args = parser.parse_args()
    out = run_v2_ablation(
        split=args.split,
        filter_mode=args.filter_mode,
        golden_path=args.golden,
        cache_path=args.cache,
        prefetch_limit=args.prefetch,
        eval_today=args.today,
        allow_unseen=args.i_am_freezing_final_eval,
        tag=args.tag,
    )
    print(out["markdown"])
    print(f"Saved: {out['json_path']} and {out['md_path']}")


if __name__ == "__main__":
    main()
