"""Run retrieval ablations on the locked dev split and save reproducible results."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import yaml
from qdrant_client import QdrantClient

from eval.retrieval.metrics import paired_bootstrap_ci, score_query, summarize_run
from regagent.config import Settings
from regagent.ingest.embed import GeminiEmbedClient
from regagent.retrieval.extract import extract_query_filters
from regagent.retrieval.hybrid import search
from regagent.retrieval.rerank import DEFAULT_RERANK_MODEL, rerank_hits
from regagent.schemas import GoldenQuery
from regagent.temporal import TemporalGraph

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = REPO_ROOT / "configs" / "retrieval.yaml"
RESULTS_DIR = REPO_ROOT / "eval" / "results"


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


def load_dev_answerable(golden_path: Path, split: str = "dev") -> list[GoldenQuery]:
    """Load only retrieval-eligible (`expected == 'answer'`) queries from `split`."""
    queries: list[GoldenQuery] = []
    for line in golden_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        q = GoldenQuery.model_validate(json.loads(line))
        if q.split == split and q.expected == "answer":
            queries.append(q)
    return queries


def build_eval_filter(q: GoldenQuery) -> dict[str, Any] | None:
    """Build deterministic entity + temporal payload filter for `q`."""
    filters: dict[str, Any] = {}
    if q.entity is not None and q.entity != "all_regulated_entities":
        # Allow all_regulated_entities chunks (e.g. DPDP Act/Rules) alongside entity-specific Directions.
        filters["entity_type"] = [q.entity, "all_regulated_entities"]

    if q.as_of:
        if q.as_of >= "2025-11-28":
            filters["exclude_statuses"] = ["withdrawn"]
        else:
            filters["edition_date_lte"] = f"{q.as_of}T23:59:59Z"

    return filters or None


def _load_cached_query_vectors(cache_path: Path) -> dict[str, list[float]]:
    """Load `{query_hash: embedding}` from a parquet cache (`query_hash` or `query` col)."""
    cached: dict[str, list[float]] = {}
    if not cache_path.exists():
        return cached
    df = pd.read_parquet(cache_path)
    has_hash = "query_hash" in df.columns
    for row in df.to_dict(orient="records"):
        qhash = (
            str(row["query_hash"])
            if has_hash
            else hashlib.sha256(str(row["query"]).encode("utf-8")).hexdigest()
        )
        cached[qhash] = [float(x) for x in row["embedding"]]
    return cached


def load_cached_queries_strict(queries: list[GoldenQuery], cache_path: Path) -> dict[str, list[float]]:
    """Return `{query_text: vector}` from a precomputed cache or raise if incomplete."""
    cached = _load_cached_query_vectors(cache_path)
    vectors: dict[str, list[float]] = {}
    missing = []
    for q in queries:
        qhash = hashlib.sha256(q.query.encode("utf-8")).hexdigest()
        if qhash in cached:
            vectors[q.query] = cached[qhash]
        else:
            missing.append(q.id)
    if missing:
        raise RuntimeError(
            f"{len(missing)} query vectors missing from {cache_path} ({missing[:5]}...)."
        )
    return vectors


def load_or_embed_gemini_queries(
    queries: list[GoldenQuery],
    cache_path: Path,
    cfg: Settings,
    *,
    allow_api: bool,
) -> dict[str, list[float]]:
    """Return `{query_text: vector}` using local parquet cache and optional Gemini API calls."""
    cached = _load_cached_query_vectors(cache_path)

    vectors: dict[str, list[float]] = {}
    missing: list[tuple[str, str]] = []
    for q in queries:
        qhash = hashlib.sha256(q.query.encode("utf-8")).hexdigest()
        if qhash in cached:
            vectors[q.query] = cached[qhash]
        else:
            missing.append((q.query, qhash))

    if missing:
        if not allow_api:
            raise RuntimeError(
                f"{len(missing)} query vectors missing from {cache_path}. "
                "Re-run with --allow-gemini-api (after user permission) or use --offline-only."
            )
        client = GeminiEmbedClient(cfg.gemini_api_key)
        texts = [t for t, _ in missing]
        embs = client.embed_batch(
            texts,
            model=cfg.embedding_model,
            task_type=cfg.embedding_task_query,
            dimensions=cfg.embedding_dimensions,
        )
        for (qtext, qhash), vec in zip(missing, embs, strict=True):
            cached[qhash] = vec
            vectors[qtext] = vec

        cache_path.parent.mkdir(parents=True, exist_ok=True)
        out_df = pd.DataFrame(
            [{"query_hash": h, "embedding": v} for h, v in cached.items()]
        )
        out_df.to_parquet(cache_path, index=False)

    return vectors


def format_markdown_report(payload: dict[str, Any]) -> str:
    """Render ablation metrics, CIs, paired tests, and per-type breakdown in Markdown."""
    lines = [
        f"# Retrieval Ablation Results ({payload['split']} split, n={payload['n_queries']})",
        "",
        f"- **Timestamp (UTC):** `{payload['timestamp_utc']}`",
        f"- **Git SHA:** `{payload['git_sha']}`",
        f"- **Snapshot:** `{payload['snapshot_version']}`",
        f"- **Seed / Bootstrap:** `{payload['seed']}` / `{payload['n_bootstrap']}`",
        "",
        "## Overall Metrics (with 95% Bootstrap CIs)",
        "",
        "| Variant | Recall@5 (95% CI) | Recall@10 | MRR | nDCG@10 (95% CI) | Entity Leak |",
        "|---|---:|---:|---:|---:|---:|",
    ]

    for v in payload["variants"]:
        s = v["summary"]
        r5 = s["overall"]["recall_5"]
        r10 = s["overall"]["recall_10"]
        mrr = s["overall"]["mrr"]
        ndcg = s["overall"]["ndcg_10"]
        leak = s["entity_leak"]
        lines.append(
            f"| `{v['name']}` ({v['label']}) "
            f"| {r5['mean']:.1%} ({r5['ci_low']:.1%}–{r5['ci_high']:.1%}) "
            f"| {r10['mean']:.1%} "
            f"| {mrr['mean']:.3f} "
            f"| {ndcg['mean']:.3f} ({ndcg['ci_low']:.3f}–{ndcg['ci_high']:.3f}) "
            f"| {leak['leaks']}/{leak['total']} ({leak['rate']:.1%}) |"
        )

    if payload.get("paired_comparisons"):
        lines.extend(
            [
                "",
                f"## Paired Bootstrap vs `{payload['baseline_variant']}`",
                "",
                "| Variant | ΔRecall@5 (`cand − base`, 95% CI) | Sig? | ΔnDCG@10 (`cand − base`, 95% CI) | Sig? |",
                "|---|---:|:---:|---:|:---:|",
            ]
        )
        for comp in payload["paired_comparisons"]:
            dr5 = comp["recall_5"]
            dnd = comp["ndcg_10"]
            lines.append(
                f"| `{comp['variant']}` "
                f"| {dr5['diff']:+.1%} ({dr5['ci_low']:+.1%} to {dr5['ci_high']:+.1%}) "
                f"| {'yes' if dr5['significant'] else 'no'} "
                f"| {dnd['diff']:+.3f} ({dnd['ci_low']:+.3f} to {dnd['ci_high']:+.3f}) "
                f"| {'yes' if dnd['significant'] else 'no'} |"
            )

    if payload.get("paired_vs_hybrid"):
        lines.extend(
            [
                "",
                "## Paired Bootstrap vs `D_hybrid_gemini_filtered`",
                "",
                "| Variant | ΔRecall@5 (`cand − base`, 95% CI) | Sig? | ΔnDCG@10 (`cand − base`, 95% CI) | Sig? |",
                "|---|---:|:---:|---:|:---:|",
            ]
        )
        for comp in payload["paired_vs_hybrid"]:
            dr5 = comp["recall_5"]
            dnd = comp["ndcg_10"]
            lines.append(
                f"| `{comp['variant']}` "
                f"| {dr5['diff']:+.1%} ({dr5['ci_low']:+.1%} to {dr5['ci_high']:+.1%}) "
                f"| {'yes' if dr5['significant'] else 'no'} "
                f"| {dnd['diff']:+.3f} ({dnd['ci_low']:+.3f} to {dnd['ci_high']:+.3f}) "
                f"| {'yes' if dnd['significant'] else 'no'} |"
            )

    lines.extend(["", "## Per-Type Recall@5 Breakdown", ""])
    all_types = sorted(
        {t for v in payload["variants"] for t in v["summary"]["by_type"]}
    )
    header = "| Query Type | n | " + " | ".join(f"`{v['name']}`" for v in payload["variants"]) + " |"
    sep = "|---|---:|" + "|".join("---:" for _ in payload["variants"]) + "|"
    lines.extend([header, sep])
    for qtype in all_types:
        n_q = payload["variants"][0]["summary"]["by_type"][qtype]["n"]
        vals = " | ".join(f"{v['summary']['by_type'][qtype]['recall_5']:.1%}" for v in payload["variants"])
        lines.append(f"| `{qtype}` | {n_q} | {vals} |")

    return "\n".join(lines) + "\n"


def _compute_paired_table(
    baseline_name: str,
    rows_by_name: dict[str, list[dict[str, Any]]],
    variant_outputs: list[dict[str, Any]],
    *,
    n_boot: int,
    seed: int,
) -> list[dict[str, Any]]:
    if baseline_name not in rows_by_name:
        return []
    base_rows = rows_by_name[baseline_name]
    base_r5 = [float(r["recall_5"]) for r in base_rows]
    base_nd = [float(r["ndcg_10"]) for r in base_rows]
    out: list[dict[str, Any]] = []
    for v in variant_outputs:
        if v["name"] == baseline_name:
            continue
        cand_rows = v["per_query"]
        out.append(
            {
                "variant": v["name"],
                "recall_5": paired_bootstrap_ci(
                    [float(r["recall_5"]) for r in cand_rows],
                    base_r5,
                    n_boot=n_boot,
                    seed=seed,
                ),
                "ndcg_10": paired_bootstrap_ci(
                    [float(r["ndcg_10"]) for r in cand_rows],
                    base_nd,
                    n_boot=n_boot,
                    seed=seed,
                ),
            }
        )
    return out


def run_ablation(
    config_path: Path = DEFAULT_CONFIG,
    *,
    offline_only: bool = False,
    allow_gemini_api: bool = False,
    variant_names: list[str] | None = None,
    tag: str = "dev",
    skip_missing_qwen3: bool = True,
    temporal_graph: TemporalGraph | None = None,
    include_consolidated: bool = False,
) -> dict[str, Any]:
    cfg_raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    settings = Settings()
    qdrant = QdrantClient(url=settings.qdrant_url, timeout=5.0)
    queries = load_dev_answerable(REPO_ROOT / cfg_raw["golden_path"], split=cfg_raw["split"])

    selected = list(cfg_raw["variants"])
    if variant_names:
        wanted = set(variant_names)
        selected = [v for v in selected if v["name"] in wanted]
    if offline_only:
        selected = [v for v in selected if v["mode"] == "bm25"]

    qwen3_cache_path = REPO_ROOT / cfg_raw["query_cache"]["qwen3"]
    qwen3_qvecs: dict[str, list[float]] = {}
    wants_qwen3 = any(v["mode"] in ("dense_qwen3", "hybrid_qwen3") for v in selected)
    if wants_qwen3:
        if not qwen3_cache_path.exists() and skip_missing_qwen3:
            print(f"[warn] Qwen3 query cache not found at {qwen3_cache_path}; skipping _qwen3 variants.")
            selected = [v for v in selected if v["mode"] not in ("dense_qwen3", "hybrid_qwen3")]
        else:
            qwen3_qvecs = load_cached_queries_strict(queries, qwen3_cache_path)

    needs_gemini = any(v["mode"] in ("dense", "hybrid") for v in selected)
    gemini_qvecs: dict[str, list[float]] = {}
    if needs_gemini:
        gemini_qvecs = load_or_embed_gemini_queries(
            queries,
            REPO_ROOT / cfg_raw["query_cache"]["gemini"],
            settings,
            allow_api=allow_gemini_api,
        )

    variant_outputs: list[dict[str, Any]] = []
    rows_by_name: dict[str, list[dict[str, Any]]] = {}
    k = int(cfg_raw["k"])
    prefetch_limit = int(cfg_raw["prefetch_limit"])
    seed = int(cfg_raw["seed"])
    n_boot = int(cfg_raw["n_bootstrap"])

    for v in selected:
        if v["mode"] in ("dense", "hybrid"):
            qvecs = gemini_qvecs
        elif v["mode"] in ("dense_qwen3", "hybrid_qwen3"):
            qvecs = qwen3_qvecs
        else:
            qvecs = None

        rerank_top_k = v.get("rerank_top_k")
        fetch_k = max(k, int(rerank_top_k)) if rerank_top_k else k

        per_query: list[dict[str, Any]] = []
        for q in queries:
            if v.get("extracted_filters"):
                qfilter = extract_query_filters(q.query).filters
            elif v.get("filtered"):
                qfilter = build_eval_filter(q)
            else:
                qfilter = None
            hits = search(
                q.query,
                mode=v["mode"],
                filters=qfilter,
                k=fetch_k,
                prefetch_limit=max(prefetch_limit, fetch_k),
                variant=v["text_variant"],
                client=qdrant,
                precomputed_query_vectors=qvecs,
                settings=settings,
                temporal_graph=temporal_graph if (temporal_graph and v.get("filtered")) else None,
                as_of=q.as_of,
                entity=q.entity,
                include_consolidated=include_consolidated,
            )
            if rerank_top_k:
                hits = rerank_hits(
                    q.query,
                    hits,
                    top_k=k,
                    model_name=str(v.get("rerank_model", DEFAULT_RERANK_MODEL)),
                )
            per_query.append(score_query(q, hits))

        summary = summarize_run(per_query, n_boot=n_boot, seed=seed)
        variant_outputs.append(
            {
                "name": v["name"],
                "label": v["label"],
                "config": v,
                "summary": summary,
                "per_query": per_query,
            }
        )
        rows_by_name[v["name"]] = per_query

    baseline_name = str(cfg_raw.get("baseline_variant") or "")
    paired_comparisons = _compute_paired_table(
        baseline_name,
        rows_by_name,
        variant_outputs,
        n_boot=n_boot,
        seed=seed,
    )
    paired_vs_hybrid = _compute_paired_table(
        "D_hybrid_gemini_filtered",
        rows_by_name,
        variant_outputs,
        n_boot=n_boot,
        seed=seed,
    )

    payload = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "git_sha": _git_sha(),
        "snapshot_version": cfg_raw["snapshot_version"],
        "split": cfg_raw["split"],
        "n_queries": len(queries),
        "seed": seed,
        "n_bootstrap": n_boot,
        "baseline_variant": baseline_name,
        "config": cfg_raw,
        "variants": variant_outputs,
        "paired_comparisons": paired_comparisons,
        "paired_vs_hybrid": paired_vs_hybrid,
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    suffix = "_bm25_offline" if offline_only else f"_{tag}"
    json_path = RESULTS_DIR / f"ablation{suffix}.json"
    md_path = RESULTS_DIR / f"ablation{suffix}.md"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    md_text = format_markdown_report(payload)
    md_path.write_text(md_text, encoding="utf-8")
    return {"json_path": str(json_path), "md_path": str(md_path), "markdown": md_text}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run retrieval ablations on dev set.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--offline-only", action="store_true", help="Run only BM25 variants (zero API calls)")
    parser.add_argument(
        "--allow-gemini-api",
        action="store_true",
        help="Allow calling Gemini Embeddings API for uncached dev query vectors",
    )
    parser.add_argument("--variants", nargs="*", default=None, help="Optional subset of variant names")
    parser.add_argument("--tag", default="dev", help="Output filename suffix (e.g. dev)")
    parser.add_argument(
        "--require-qwen3",
        action="store_true",
        help="Fail instead of skipping if Qwen3 query cache is missing",
    )
    parser.add_argument(
        "--temporal-filter",
        action="store_true",
        help="Apply graph-derived act_id eligibility filter alongside oracle entity/as_of",
    )
    parser.add_argument(
        "--include-consolidated",
        action="store_true",
        help="Include pre-2016 consolidated interim circulars alongside in-force acts",
    )
    args = parser.parse_args()

    tg = TemporalGraph.from_yaml() if args.temporal_filter else None
    out = run_ablation(
        config_path=args.config,
        offline_only=args.offline_only,
        allow_gemini_api=args.allow_gemini_api,
        variant_names=args.variants,
        tag=args.tag,
        skip_missing_qwen3=not args.require_qwen3,
        temporal_graph=tg,
        include_consolidated=args.include_consolidated,
    )
    print(out["markdown"])
    print(f"Saved: {out['json_path']} and {out['md_path']}")


if __name__ == "__main__":
    main()
