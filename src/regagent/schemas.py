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

QueryType = Literal[
    "direct_lookup",
    "exact_identifier",
    "entity_applicability",
    "as_of_temporal",
    "stale_status",
    "gap_2016_2025",
    "kyc_dpdp_multihop",
    "unanswerable",
    "injection",
]

SplitName = Literal["dev", "heldout"]

GoldMode = Literal["any_of", "all_required"]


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


class GoldRef(BaseModel):
    """Exact ground-truth chunk reference verified directly in `chunks.parquet`."""

    act_id: str
    section_path: str
    chunk_id: str


class GoldenQuery(BaseModel):
    """One line in `eval/golden/golden_v1.jsonl`.

    Multi-gold semantics (`gold_mode`):
    - `any_of`: retrieving any chunk in `gold` or `equivalents` counts as a hit; MRR uses best rank.
    - `all_required`: Recall@k is the fraction of `gold` items retrieved; every `gold` item is required.
    For document-level queries (`entity_applicability`), `gold_acts` holds the target `act_id`(s)
    and retrieval is scored at the `act_id` level.
    """

    id: str
    query: str = Field(min_length=5)
    type: QueryType
    as_of: str | None = None
    entity: str | None = None
    gold: list[GoldRef] = Field(default_factory=list)
    equivalents: list[GoldRef] = Field(default_factory=list)
    gold_acts: list[str] = Field(default_factory=list)
    gold_mode: GoldMode = "any_of"
    answer_facts: list[str] = Field(default_factory=list)
    expected: Verdict
    notes: str = ""
    split: SplitName = "dev"
