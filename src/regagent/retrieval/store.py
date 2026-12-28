"""Qdrant collection creation and payload indexing for hybrid dense + BM25 search."""
from __future__ import annotations

from qdrant_client import QdrantClient, models

PAYLOAD_INDEXES: dict[str, models.PayloadSchemaType] = {
    "status": models.PayloadSchemaType.KEYWORD,
    "entity_type": models.PayloadSchemaType.KEYWORD,
    "family": models.PayloadSchemaType.KEYWORD,
    "series": models.PayloadSchemaType.KEYWORD,
    "edition_date": models.PayloadSchemaType.DATETIME,
    "min_role": models.PayloadSchemaType.KEYWORD,
    "act_id": models.PayloadSchemaType.KEYWORD,
}

VALID_TEXT_VARIANTS = ("body", "ctx_body", "ctx_prefix_body")


def collection_name_for(base_name: str, variant: str = "ctx_body") -> str:
    """Return the Qdrant collection name for a given text variant."""
    if variant not in VALID_TEXT_VARIANTS:
        raise ValueError(f"Unknown text variant {variant!r}; expected one of {VALID_TEXT_VARIANTS}")
    return f"{base_name}_{variant}"


def derive_chunk_status(family: str) -> str:
    """Map chunk family to initial retrieval status (superseded/withdrawn vs current)."""
    if family == "edition":
        return "withdrawn"
    if family == "interim_circular":
        return "interim"
    if family == "internal_memo":
        return "current"
    return "current"


def ensure_collection(
    client: QdrantClient,
    collection_name: str,
    dense_size: int | None = 3072,
    qwen3_size: int | None = 1024,
    recreate: bool = False,
) -> None:
    """Create the named-vector collection and payload indexes if not already present."""
    exists = client.collection_exists(collection_name)
    if exists and recreate:
        client.delete_collection(collection_name)
        exists = False

    if not exists:
        vectors_config: dict[str, models.VectorParams] = {}
        if dense_size is not None:
            vectors_config["dense"] = models.VectorParams(
                size=dense_size,
                distance=models.Distance.COSINE,
            )
        if qwen3_size is not None:
            vectors_config["dense_qwen3"] = models.VectorParams(
                size=qwen3_size,
                distance=models.Distance.COSINE,
            )

        client.create_collection(
            collection_name=collection_name,
            vectors_config=vectors_config or {},
            sparse_vectors_config={
                "bm25": models.SparseVectorParams(modifier=models.Modifier.IDF),
            },
        )

    for field_name, schema_type in PAYLOAD_INDEXES.items():
        client.create_payload_index(
            collection_name=collection_name,
            field_name=field_name,
            field_schema=schema_type,
        )
