"""Hybrid dense + sparse BM25 (RRF) search and payload filter builder over Qdrant."""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from qdrant_client import QdrantClient, models

from regagent.config import Settings
from regagent.ingest.embed import EmbedClient, embed_query
from regagent.retrieval.store import collection_name_for
from regagent.temporal.check import exclude_superseded_chunks
from regagent.temporal.graph import TemporalGraph

SearchMode = Literal["dense", "bm25", "hybrid", "dense_qwen3", "hybrid_qwen3"]

_KEYWORD_FIELDS = ("entity_type", "family", "series", "act_id", "status", "min_role")


def _match_condition(key: str, value: str | list[str]) -> models.FieldCondition:
    if isinstance(value, str):
        return models.FieldCondition(key=key, match=models.MatchValue(value=value))
    values = [str(v) for v in value if str(v).strip()]
    if len(values) == 1:
        return models.FieldCondition(key=key, match=models.MatchValue(value=values[0]))
    return models.FieldCondition(key=key, match=models.MatchAny(any=values))


def build_filter(filters: dict[str, Any] | None) -> models.Filter | None:
    """Build a Qdrant `Filter` from structured entity, temporal, and RBAC filter keys."""
    if not filters:
        return None

    must: list[models.Condition] = []
    must_not: list[models.Condition] = []

    for field in _KEYWORD_FIELDS:
        val = filters.get(field)
        if val is not None and val != []:
            must.append(_match_condition(field, val))

    lte_date = filters.get("edition_date_lte")
    gte_date = filters.get("edition_date_gte")
    if lte_date or gte_date:
        must.append(
            models.FieldCondition(
                key="edition_date",
                range=models.DatetimeRange(lte=lte_date, gte=gte_date),
            )
        )

    excl = filters.get("exclude_statuses")
    if excl:
        must_not.append(_match_condition("status", list(excl)))

    if not must and not must_not:
        return None
    return models.Filter(must=must or None, must_not=must_not or None)


def _format_hits(points: list[models.ScoredPoint]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for pt in points:
        payload = dict(pt.payload or {})
        results.append(
            {
                "chunk_id": payload.get("chunk_id", str(pt.id)),
                "score": float(pt.score),
                "act_id": payload.get("act_id", ""),
                "title": payload.get("title", ""),
                "section_path": payload.get("section_path", ""),
                "edition_date": payload.get("edition_date"),
                "status": payload.get("status", ""),
                "entity_type": payload.get("entity_type", []),
                "family": payload.get("family", ""),
                "series": payload.get("series", ""),
                "ctx_line": payload.get("ctx_line", ""),
                "body": payload.get("body", ""),
                "source_url": payload.get("source_url", ""),
                "min_role": payload.get("min_role", "analyst"),
            }
        )
    return results


def apply_temporal_pre_filter(
    filters: dict[str, Any] | None = None,
    *,
    entity: str | None = None,
    as_of: date | str | None = None,
    graph: TemporalGraph | None = None,
    include_dpdp: bool = True,
    include_interim: bool = True,
    include_consolidated: bool = True,
) -> dict[str, Any]:
    """Attach graph-derived `act_id` eligibility before running Qdrant search."""
    tg = graph or TemporalGraph.from_yaml()
    eligible = tg.eligible_act_ids(
        entity=entity,
        as_of=as_of,
        include_dpdp=include_dpdp,
        include_interim=include_interim,
        include_consolidated=include_consolidated,
    )
    out = dict(filters or {})
    existing = out.get("act_id")
    if existing:
        existing_set = {existing} if isinstance(existing, str) else set(existing)
        out["act_id"] = [aid for aid in eligible if aid in existing_set]
    else:
        out["act_id"] = eligible
    return out


def search(
    query: str,
    mode: SearchMode = "hybrid",
    filters: dict[str, Any] | None = None,
    k: int = 10,
    *,
    prefetch_limit: int = 50,
    collection_name: str | None = None,
    variant: str | None = None,
    client: QdrantClient | None = None,
    embed_client: EmbedClient | None = None,
    precomputed_query_vectors: dict[str, list[float]] | None = None,
    settings: Settings | None = None,
    temporal_graph: TemporalGraph | None = None,
    as_of: date | str | None = None,
    entity: str | None = None,
    include_consolidated: bool = True,
) -> list[dict[str, Any]]:
    """Run dense, BM25, or hybrid (prefetch + RRF) search against Qdrant."""
    cfg = settings or Settings()
    owns_client = client is None
    qdrant = client or QdrantClient(
        url=cfg.qdrant_url,
        api_key=cfg.qdrant_api_key or None,
        timeout=cfg.qdrant_timeout_seconds,
    )
    try:
        target_collection = collection_name or collection_name_for(
            cfg.qdrant_collection,
            variant or cfg.embedding_text_variant,
        )
        effective_filters = (
            apply_temporal_pre_filter(
                filters,
                entity=entity,
                as_of=as_of,
                graph=temporal_graph,
                include_consolidated=include_consolidated,
            )
            if temporal_graph is not None
            else filters
        )
        if effective_filters is not None and effective_filters.get("act_id") == []:
            return []
        qfilter = build_filter(effective_filters)

        if mode == "bm25":
            resp = qdrant.query_points(
                collection_name=target_collection,
                query=models.Document(text=query, model="Qdrant/bm25"),
                using="bm25",
                query_filter=qfilter,
                limit=k,
                with_payload=True,
            )
        elif mode in ("dense", "dense_qwen3", "hybrid", "hybrid_qwen3"):
            if mode in ("dense_qwen3", "hybrid_qwen3") and (
                precomputed_query_vectors is None or query not in precomputed_query_vectors
            ):
                raise ValueError(
                    f"Mode {mode!r} requires precomputed 1024d Qwen3 query vectors; "
                    "cannot substitute Gemini 3072d embeddings."
                )
            query_vec = embed_query(
                query,
                client=embed_client,
                settings=cfg,
                precomputed=precomputed_query_vectors,
            )
            if mode in ("dense", "dense_qwen3"):
                resp = qdrant.query_points(
                    collection_name=target_collection,
                    query=query_vec,
                    using=mode,
                    query_filter=qfilter,
                    limit=k,
                    with_payload=True,
                )
            else:
                dense_slot = "dense" if mode == "hybrid" else "dense_qwen3"
                resp = qdrant.query_points(
                    collection_name=target_collection,
                    prefetch=[
                        models.Prefetch(
                            query=query_vec,
                            using=dense_slot,
                            filter=qfilter,
                            limit=prefetch_limit,
                        ),
                        models.Prefetch(
                            query=models.Document(text=query, model="Qdrant/bm25"),
                            using="bm25",
                            filter=qfilter,
                            limit=prefetch_limit,
                        ),
                    ],
                    query=models.FusionQuery(fusion=models.Fusion.RRF),
                    limit=k,
                    with_payload=True,
                )
        else:
            raise ValueError(f"Unsupported search mode: {mode!r}")

        hits = _format_hits(resp.points)
        if temporal_graph is not None:
            hits, _, _ = exclude_superseded_chunks(hits, as_of=as_of, graph=temporal_graph)
        return hits[:k]
    finally:
        if owns_client:
            qdrant.close()
