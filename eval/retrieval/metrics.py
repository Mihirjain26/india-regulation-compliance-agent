"""Retrieval evaluation metrics, paired bootstrap CIs, and cross-entity leakage scoring."""
from __future__ import annotations

import math
import random
from collections import defaultdict
from typing import Any

from regagent.schemas import GoldenQuery


def _hit_key(q: GoldenQuery, hit: dict[str, Any]) -> str | tuple[str, str]:
    if q.score_level == "act":
        return str(hit.get("act_id", ""))
    return (str(hit.get("act_id", "")), str(hit.get("section_path", "")))


def _target_keys(q: GoldenQuery) -> tuple[set[Any], int]:
    """Return `(allowed_keys, ideal_num_relevant)` for `q` respecting `score_level` & `gold_mode`."""
    if q.score_level == "act":
        acts = set(q.gold_acts) or {g.act_id for g in q.gold}
        return acts, 1

    gold_keys = {(g.act_id, g.section_path) for g in q.gold}
    if q.gold_mode == "all_required":
        return gold_keys, max(1, len(gold_keys))

    allowed = gold_keys | {(e.act_id, e.section_path) for e in q.equivalents}
    return allowed, 1


def recall_at_k(q: GoldenQuery, hits: list[dict[str, Any]], k: int) -> float:
    """Compute Recall@k under explicit `score_level` (`act` vs `section`) and `gold_mode`."""
    allowed, ideal_n = _target_keys(q)
    if not allowed or not hits:
        return 0.0

    matched = {_hit_key(q, h) for h in hits[:k]} & allowed
    if q.gold_mode == "all_required" and q.score_level == "section":
        return len(matched) / ideal_n
    return 1.0 if matched else 0.0


def mrr_at_k(q: GoldenQuery, hits: list[dict[str, Any]], k: int = 10) -> float:
    """Compute Reciprocal Rank of the first relevant hit within top `k` results."""
    allowed, _ = _target_keys(q)
    if not allowed or not hits:
        return 0.0

    for rank_idx, h in enumerate(hits[:k], start=1):
        if _hit_key(q, h) in allowed:
            return 1.0 / rank_idx
    return 0.0


def ndcg_at_k(q: GoldenQuery, hits: list[dict[str, Any]], k: int = 10) -> float:
    """Compute binary-relevance nDCG@k with deduplicated target hits."""
    allowed, ideal_n = _target_keys(q)
    if not allowed or not hits:
        return 0.0

    seen: set[Any] = set()
    dcg = 0.0
    for idx, h in enumerate(hits[:k]):
        key = _hit_key(q, h)
        if key in allowed:
            if q.gold_mode == "all_required" and q.score_level == "section":
                if key not in seen:
                    seen.add(key)
                    dcg += 1.0 / math.log2(idx + 2)
            elif not seen:
                # For any_of / act-level scoring, count only the best-ranked hit in the equivalence class.
                seen.add(key)
                dcg += 1.0 / math.log2(idx + 2)

    idcg = sum(1.0 / math.log2(i + 2) for i in range(min(k, ideal_n)))
    return dcg / idcg if idcg > 0 else 0.0


def is_cross_entity_leak(q: GoldenQuery, hits: list[dict[str, Any]]) -> bool | None:
    """Return True if an entity-specific query's top-1 chunk belongs to the wrong entity."""
    if q.entity is None or q.entity == "all_regulated_entities":
        return None
    if not hits:
        return True
    top_entities = hits[0].get("entity_type") or []
    return q.entity not in top_entities and "all_regulated_entities" not in top_entities


def score_query(q: GoldenQuery, hits: list[dict[str, Any]]) -> dict[str, Any]:
    """Score one retrieval-eligible `GoldenQuery` against ranked `hits`."""
    return {
        "id": q.id,
        "type": q.type,
        "score_level": q.score_level,
        "gold_mode": q.gold_mode,
        "rank1": recall_at_k(q, hits, 1),
        "recall_5": recall_at_k(q, hits, 5),
        "recall_10": recall_at_k(q, hits, 10),
        "mrr": mrr_at_k(q, hits, 10),
        "ndcg_10": ndcg_at_k(q, hits, 10),
        "entity_leak": is_cross_entity_leak(q, hits),
        "top1_act": hits[0].get("act_id") if hits else None,
        "top1_section": hits[0].get("section_path") if hits else None,
    }


def bootstrap_ci(
    values: list[float],
    *,
    n_boot: int = 2000,
    seed: int = 42,
    alpha: float = 0.05,
) -> dict[str, float]:
    """Non-parametric percentile bootstrap mean and `(1 - alpha)` confidence interval."""
    if not values:
        return {"mean": 0.0, "ci_low": 0.0, "ci_high": 0.0}
    n = len(values)
    mean_val = sum(values) / n
    if n == 1:
        return {"mean": mean_val, "ci_low": mean_val, "ci_high": mean_val}

    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(n_boot):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
    means.sort()
    lo_idx = max(0, int((alpha / 2.0) * n_boot))
    hi_idx = min(n_boot - 1, int((1.0 - alpha / 2.0) * n_boot))
    return {"mean": mean_val, "ci_low": means[lo_idx], "ci_high": means[hi_idx]}


def paired_bootstrap_ci(
    candidate: list[float],
    baseline: list[float],
    *,
    n_boot: int = 2000,
    seed: int = 42,
    alpha: float = 0.05,
) -> dict[str, Any]:
    """Paired bootstrap CI on per-query differences `candidate[i] - baseline[i]`."""
    if len(candidate) != len(baseline):
        raise ValueError(f"Mismatched lengths: {len(candidate)} vs {len(baseline)}")
    diffs = [c - b for c, b in zip(candidate, baseline, strict=True)]
    stats = bootstrap_ci(diffs, n_boot=n_boot, seed=seed, alpha=alpha)
    significant = (stats["ci_low"] > 0.0) or (stats["ci_high"] < 0.0)
    return {
        "diff": stats["mean"],
        "ci_low": stats["ci_low"],
        "ci_high": stats["ci_high"],
        "significant": significant,
    }


def summarize_run(
    rows: list[dict[str, Any]],
    *,
    n_boot: int = 2000,
    seed: int = 42,
) -> dict[str, Any]:
    """Aggregate overall metrics (with 95% CIs), entity leakage, and per-type breakdown."""
    metric_keys = ("rank1", "recall_5", "recall_10", "mrr", "ndcg_10")
    overall = {
        m: bootstrap_ci([float(r[m]) for r in rows], n_boot=n_boot, seed=seed)
        for m in metric_keys
    }

    leak_rows = [r["entity_leak"] for r in rows if r["entity_leak"] is not None]
    leak_count = sum(1 for x in leak_rows if x)
    leak_rate = (leak_count / len(leak_rows)) if leak_rows else 0.0

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        grouped[str(r["type"])].append(r)

    by_type: dict[str, Any] = {}
    for qtype, qrows in grouped.items():
        t_leaks = [r["entity_leak"] for r in qrows if r["entity_leak"] is not None]
        by_type[qtype] = {
            "n": len(qrows),
            "rank1": sum(float(r["rank1"]) for r in qrows) / len(qrows),
            "recall_5": sum(float(r["recall_5"]) for r in qrows) / len(qrows),
            "recall_10": sum(float(r["recall_10"]) for r in qrows) / len(qrows),
            "mrr": sum(float(r["mrr"]) for r in qrows) / len(qrows),
            "ndcg_10": sum(float(r["ndcg_10"]) for r in qrows) / len(qrows),
            "entity_leak_rate": (
                sum(1 for x in t_leaks if x) / len(t_leaks) if t_leaks else None
            ),
        }

    return {
        "n_queries": len(rows),
        "overall": overall,
        "entity_leak": {
            "leaks": leak_count,
            "total": len(leak_rows),
            "rate": leak_rate,
        },
        "by_type": by_type,
    }
