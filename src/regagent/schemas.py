"""Core Pydantic schemas for corpus chunks and agent verdicts."""
from __future__ import annotations

import hashlib
import math
import uuid
from typing import Literal

from pydantic import BaseModel, Field, field_validator

Family = Literal[
    "edition",
    "interim_circular",
    "direction_2025",
    "amendment",
    "statute",
]

Role = Literal["analyst", "compliance_officer"]

Verdict = Literal["answer", "flag_conflict", "clarify", "refuse"]


def make_chunk_id(
    act_id: str,
    section_path: str,
    body: str,
    source_chunk_id: str = "",
    part_index: int = 0,
) -> str:
    """Return a deterministic uuid5 derived from the SHA-256 of chunk identity fields."""
    payload = f"{act_id}\x1f{section_path}\x1f{source_chunk_id}\x1f{part_index}\x1f{body}"
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return str(uuid.uuid5(uuid.NAMESPACE_URL, digest))


class Chunk(BaseModel):
    """Canonical chunk unit written to `data/interim/chunks.parquet` and indexed in Qdrant."""

    chunk_id: str
    source_chunk_id: str
    act_id: str
    family: Family
    series: str
    entity_type: list[str] = Field(min_length=1)
    title: str
    section_path: str
    ctx_line: str
    body: str = Field(min_length=1)
    edition_date: str | None = None
    updated_as_on: str | None = None
    coverage_cutoff: str | None = None
    status_source: str
    source_url: str
    min_role: Role = "analyst"

    @field_validator("edition_date", "updated_as_on", "coverage_cutoff", mode="before")
    @classmethod
    def _nan_to_none(cls, value: object) -> object:
        """Convert pandas NaN/NA values to None for optional string metadata fields."""
        if isinstance(value, float) and math.isnan(value):
            return None
        if value is None or str(value).lower() in ("nan", "<na>", "nat"):
            return None
        return value
