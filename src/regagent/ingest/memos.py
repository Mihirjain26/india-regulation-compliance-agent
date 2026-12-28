"""Loader and Qdrant indexer for the synthetic compliance_officer RBAC memo slice."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from qdrant_client import QdrantClient, models

from regagent.config import Settings
from regagent.ingest.embed import format_chunk_text
from regagent.retrieval.store import ensure_collection
from regagent.schemas import Chunk, make_chunk_id


def _parse_frontmatter(raw: str, path: Path) -> tuple[dict[str, Any], str]:
    lines = raw.splitlines()
    if len(lines) < 3 or lines[0].strip() != "---":
        raise ValueError(f"Synthetic memo {path.name} missing YAML frontmatter delimiter '---'")
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        raise ValueError(f"Synthetic memo {path.name} missing closing frontmatter delimiter '---'")
    meta = yaml.safe_load("\n".join(lines[1:end_idx])) or {}
    body = "\n".join(lines[end_idx + 1 :]).strip()
    if not body:
        raise ValueError(f"Synthetic memo {path.name} has empty body")
    return meta, body


def load_synthetic_memos(memos_dir: Path | None = None) -> list[Chunk]:
    """Load and validate all `knowledge/synthetic_memos/*.md` files as `Chunk` models."""
    target_dir = memos_dir or Settings().synthetic_memos_dir
    if not target_dir.exists():
        return []

    chunks: list[Chunk] = []
    for path in sorted(target_dir.glob("*.md")):
        meta, body = _parse_frontmatter(path.read_text(encoding="utf-8"), path)
        act_id = str(meta["act_id"])
        section_path = str(meta.get("section_path") or "Section 1")
        entity_types = [str(e) for e in meta["entity_type"]]
        title = str(meta["title"])
        min_role = str(meta.get("min_role") or "compliance_officer")
        edition_date = str(meta.get("edition_date") or "2026-08-01")
        source_chunk_id = f"{act_id}_s001_p0"
        chunk_id = make_chunk_id(act_id, section_path, body, source_chunk_id=source_chunk_id, part_index=0)
        chunks.append(
            Chunk(
                chunk_id=chunk_id,
                source_chunk_id=source_chunk_id,
                act_id=act_id,
                family="internal_memo",
                series="synthetic_rbac_memos",
                entity_type=entity_types,
                title=title,
                section_path=section_path,
                ctx_line=f"Memo: {title} | {section_path} | Restricted: {min_role}",
                body=body,
                edition_date=edition_date,
                updated_as_on=edition_date,
                coverage_cutoff=None,
                status_source=f"synthetic://{path.name}",
                source_url=f"synthetic://{path.name}",
                min_role=min_role,  # type: ignore[arg-type]
            )
        )
    return chunks


def memo_chunk_to_hit(chunk: Chunk, *, score: float = 0.0) -> dict[str, Any]:
    """Convert a `Chunk` into the uniform retrieval hit payload returned by `hybrid.search()`."""
    return {
        "chunk_id": chunk.chunk_id,
        "score": float(score),
        "act_id": chunk.act_id,
        "title": chunk.title,
        "section_path": chunk.section_path,
        "edition_date": chunk.edition_date,
        "status": "current",
        "entity_type": list(chunk.entity_type),
        "family": chunk.family,
        "series": chunk.series,
        "ctx_line": chunk.ctx_line,
        "body": chunk.body,
        "source_url": chunk.source_url,
        "min_role": chunk.min_role,
    }


def index_synthetic_memos(
    *,
    client: QdrantClient | None = None,
    settings: Settings | None = None,
    memos_dir: Path | None = None,
    recreate: bool = False,
) -> dict[str, Any]:
    """Index synthetic RBAC memos into the dedicated `regagent_rbac_memos` Qdrant collection.

    Keeps the canonical `regagent_kyc_v1_ctx_body` benchmark collection completely untouched.
    """
    cfg = settings or Settings()
    memos = load_synthetic_memos(memos_dir or cfg.synthetic_memos_dir)
    owns_client = client is None
    qdrant = client or QdrantClient(
        url=cfg.qdrant_url,
        api_key=cfg.qdrant_api_key or None,
        timeout=cfg.qdrant_timeout_seconds,
    )
    try:
        col_name = cfg.rbac_memos_collection

        ensure_collection(
            qdrant,
            collection_name=col_name,
            dense_size=None,
            qwen3_size=None,
            recreate=recreate,
        )

        points: list[models.PointStruct] = []
        for chunk in memos:
            text = format_chunk_text(chunk.ctx_line, chunk.body, variant="ctx_body")
            payload = chunk.model_dump()
            payload["status"] = "current"
            points.append(
                models.PointStruct(
                    id=chunk.chunk_id,
                    vector={"bm25": models.Document(text=text, model="Qdrant/bm25")},
                    payload=payload,
                )
            )

        if points:
            qdrant.upsert(collection_name=col_name, points=points, wait=True)
        return {"collection": col_name, "memos_indexed": len(points)}
    finally:
        if owns_client:
            qdrant.close()
