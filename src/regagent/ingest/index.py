"""Idempotent Qdrant indexer for chunks, Gemini dense vectors, and server-side BM25."""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Any

import pandas as pd
from qdrant_client import QdrantClient, models

from regagent.config import Settings
from regagent.ingest.embed import EmbedClient, embed_documents_cached, format_chunk_text
from regagent.retrieval.store import (
    collection_name_for,
    derive_chunk_status,
    ensure_collection,
)


def _optional_str(val: object) -> str | None:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    s = str(val).strip()
    return None if s.lower() in ("", "none", "nan", "<na>", "nat") else s


def build_point_payload(row: dict[str, Any]) -> dict[str, Any]:
    """Build Qdrant payload for a chunk row."""
    return {
        "chunk_id": str(row["chunk_id"]),
        "source_chunk_id": str(row["source_chunk_id"]),
        "act_id": str(row["act_id"]),
        "status": derive_chunk_status(str(row["family"])),
        "family": str(row["family"]),
        "series": str(row["series"]),
        "entity_type": list(row["entity_type"]),
        "title": str(row["title"]),
        "section_path": str(row["section_path"]),
        "ctx_line": str(row.get("ctx_line") or ""),
        "body": str(row["body"]),
        "edition_date": _optional_str(row.get("edition_date")),
        "updated_as_on": _optional_str(row.get("updated_as_on")),
        "coverage_cutoff": _optional_str(row.get("coverage_cutoff")),
        "status_source": str(row["status_source"]),
        "source_url": str(row["source_url"]),
        "min_role": str(row.get("min_role") or "analyst"),
    }


def index_chunks(
    chunks_path: Path | None = None,
    *,
    client: QdrantClient | None = None,
    embed_client: EmbedClient | None = None,
    settings: Settings | None = None,
    variant: str | None = None,
    bm25_only: bool = False,
    qwen3_cache_path: Path | None = None,
    upsert_batch_size: int = 128,
    recreate: bool = False,
    rpm_sleep_seconds: float = 25.0,
) -> dict[str, Any]:
    """Embed (unless `bm25_only=True`) and idempotently upsert chunks into Qdrant."""
    cfg = settings or Settings()
    active_variant = variant or cfg.embedding_text_variant
    source_path = chunks_path or (cfg.interim_dir / "chunks.parquet")
    df = pd.read_parquet(source_path)

    rows = df.to_dict(orient="records")
    embed_records = [
        {
            "chunk_id": str(r["chunk_id"]),
            "text": format_chunk_text(r.get("ctx_line"), r["body"], variant=active_variant),
        }
        for r in rows
    ]
    text_by_id = {rec["chunk_id"]: rec["text"] for rec in embed_records}

    dense_by_id: dict[str, list[float]] = {}
    if not bm25_only:
        dense_by_id = embed_documents_cached(
            embed_records,
            client=embed_client,
            settings=cfg,
            variant=active_variant,
            rpm_sleep_seconds=rpm_sleep_seconds,
        )

    qwen3_by_id: dict[str, list[float]] = {}
    if qwen3_cache_path and qwen3_cache_path.exists():
        qdf = pd.read_parquet(qwen3_cache_path)
        has_hash = "text_hash" in qdf.columns
        if has_hash:
            from regagent.ingest.embed import text_sha256

            expected_hashes = {cid: text_sha256(txt) for cid, txt in text_by_id.items()}
            for r in qdf.itertuples(index=False):
                cid = str(r.chunk_id)
                if expected_hashes.get(cid) == str(r.text_hash):
                    qwen3_by_id[cid] = list(r.embedding)
        else:
            qwen3_by_id = {str(r.chunk_id): list(r.embedding) for r in qdf.itertuples(index=False)}

    owns_client = client is None
    qdrant = client or QdrantClient(
        url=cfg.qdrant_url,
        api_key=cfg.qdrant_api_key or None,
        timeout=cfg.qdrant_timeout_seconds,
    )
    try:
        col_name = collection_name_for(cfg.qdrant_collection, active_variant)
        ensure_collection(
            qdrant,
            collection_name=col_name,
            dense_size=cfg.embedding_dimensions,
            qwen3_size=cfg.qwen3_embedding_dimensions,
            recreate=recreate,
        )

        points: list[models.PointStruct] = []
        for row in rows:
            cid = str(row["chunk_id"])
            # Include title and section_path in Qdrant BM25 to match pgvector `tsv` parity
            # while keeping dense embedding text strictly `ctx_body` for cache symmetry.
            bm25_header = " ".join(
                p for p in (str(row.get("title") or "").strip(), str(row.get("section_path") or "").strip()) if p
            )
            bm25_text = f"{bm25_header}\n{text_by_id[cid]}".strip() if bm25_header else text_by_id[cid]
            vector: dict[str, Any] = {
                "bm25": models.Document(text=bm25_text, model="Qdrant/bm25"),
            }
            if cid in dense_by_id:
                vector["dense"] = dense_by_id[cid]
            if cid in qwen3_by_id:
                vector["dense_qwen3"] = qwen3_by_id[cid]
            points.append(
                models.PointStruct(
                    id=cid,
                    vector=vector,
                    payload=build_point_payload(row),
                )
            )

        for start in range(0, len(points), upsert_batch_size):
            qdrant.upsert(
                collection_name=col_name,
                points=points[start : start + upsert_batch_size],
                wait=True,
            )
    finally:
        if owns_client:
            qdrant.close()

    return {
        "collection": col_name,
        "variant": active_variant,
        "points_upserted": len(points),
        "dense_vectors": len(dense_by_id),
        "qwen3_vectors": len(qwen3_by_id),
        "bm25_only": bm25_only,
    }


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        force=True,
    )
    parser = argparse.ArgumentParser(description="Index chunks.parquet into Qdrant.")
    parser.add_argument("--variant", default=None, help="Text variant (body, ctx_body, ctx_prefix_body)")
    parser.add_argument("--bm25-only", action="store_true", help="Skip Gemini dense embeddings")
    parser.add_argument(
        "--qwen3-cache",
        type=Path,
        default=None,
        help="Optional parquet cache of Qwen3-Embedding-0.6B vectors for dense_qwen3",
    )
    parser.add_argument("--recreate", action="store_true", help="Recreate target Qdrant collection")
    parser.add_argument("--sleep", type=float, default=25.0, help="Seconds to sleep between Gemini batches")
    args = parser.parse_args()

    report = index_chunks(
        variant=args.variant,
        bm25_only=args.bm25_only,
        qwen3_cache_path=args.qwen3_cache,
        recreate=args.recreate,
        rpm_sleep_seconds=args.sleep,
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
