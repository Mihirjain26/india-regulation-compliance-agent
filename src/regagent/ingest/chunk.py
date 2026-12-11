"""Split oversized chunks at paragraph boundaries, validate Chunk schemas, and save parquet."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pandas as pd

from regagent.config import Settings
from regagent.ingest.slice import build_corpus_slice
from regagent.schemas import Chunk, make_chunk_id

_SPLIT_SEPARATORS = ("\n\n", "\n", "<br>", " ")
_DUP_SUFFIX = re.compile(r"_d\d+$")
_TRAILING_SEC_NUM = re.compile(r"(\d+)$")


def _canonical_rank(chunk: Chunk) -> tuple[int, int, str]:
    """Sort key so non-`_dN` and higher-numbered sections win intra-act dedupe."""
    is_dup_suffix = 1 if _DUP_SUFFIX.search(chunk.source_chunk_id) else 0
    m = _TRAILING_SEC_NUM.search(chunk.section_path.strip())
    sec_num = int(m.group(1)) if m else 0
    return (is_dup_suffix, -sec_num, chunk.source_chunk_id)


def dedupe_within_instrument(chunks: list[Chunk]) -> tuple[list[Chunk], int]:
    """Drop exact normalized-body duplicates within the same `act_id`, never across entities."""
    best_by_key: dict[tuple[str, str], Chunk] = {}
    for ch in chunks:
        norm = " ".join(ch.body.lower().split())
        key = (ch.act_id, norm)
        cur = best_by_key.get(key)
        if cur is None or _canonical_rank(ch) < _canonical_rank(cur):
            best_by_key[key] = ch

    keep_ids = {ch.chunk_id for ch in best_by_key.values()}
    kept = [ch for ch in chunks if ch.chunk_id in keep_ids]
    return kept, len(chunks) - len(kept)


def _pack_units(units: list[str], sep: str, max_chars: int) -> list[str]:
    """Greedily pack text units separated by `sep` without exceeding `max_chars`."""
    packed: list[str] = []
    buf = ""
    for unit in units:
        if not buf:
            buf = unit
        elif len(buf) + len(sep) + len(unit) <= max_chars:
            buf = f"{buf}{sep}{unit}"
        else:
            packed.append(buf)
            buf = unit
    if buf:
        packed.append(buf)
    return packed


def _split_unit(text: str, max_chars: int, sep_idx: int) -> list[str]:
    """Split a single text block using `_SPLIT_SEPARATORS[sep_idx:]` without losing text."""
    if len(text) <= max_chars:
        return [text]
    if sep_idx >= len(_SPLIT_SEPARATORS):
        # Hard fallback only if a single unbroken token exceeds max_chars.
        return [text[i : i + max_chars] for i in range(0, len(text), max_chars)]

    sep = _SPLIT_SEPARATORS[sep_idx]
    parts = text.split(sep)
    if len(parts) == 1:
        return _split_unit(text, max_chars, sep_idx + 1)

    expanded: list[str] = []
    for part in parts:
        if len(part) <= max_chars:
            expanded.append(part)
        else:
            expanded.extend(_split_unit(part, max_chars, sep_idx + 1))

    return _pack_units(expanded, sep, max_chars)


def split_body(body: str, max_chars: int = 3000) -> list[str]:
    """Split `body` on paragraph breaks (`\\n\\n`) into ordered pieces <= `max_chars`.

    Falls back to line breaks, `<br>`, or spaces only if a single paragraph exceeds `max_chars`.
    Never merges across sections; preserves all non-empty text in order.
    """
    cleaned = body.strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]
    return [piece for piece in _split_unit(cleaned, max_chars, 0) if piece.strip()]


def chunk_slice(
    sliced_df: pd.DataFrame,
    max_chars: int = 3000,
) -> tuple[list[Chunk], dict[str, Any]]:
    """Convert pre-split rows into validated `Chunk` objects with deterministic UUID5 IDs."""
    chunks: list[Chunk] = []
    dropped_empty = 0
    rows_split = 0
    split_parts_added = 0

    for row in sliced_df.to_dict(orient="records"):
        body = str(row["body"] or "").strip()
        if not body:
            dropped_empty += 1
            continue

        parts = split_body(body, max_chars=max_chars)
        if len(parts) > 1:
            rows_split += 1
            split_parts_added += len(parts) - 1

        for part_idx, part_body in enumerate(parts):
            chunk_id = make_chunk_id(
                act_id=row["act_id"],
                section_path=row["section_path"],
                body=part_body,
                source_chunk_id=row["source_chunk_id"],
                part_index=part_idx,
            )
            chunks.append(
                Chunk(
                    chunk_id=chunk_id,
                    source_chunk_id=row["source_chunk_id"],
                    act_id=row["act_id"],
                    family=row["family"],
                    series=row["series"],
                    entity_type=list(row["entity_type"]),
                    title=row["title"],
                    section_path=row["section_path"],
                    ctx_line=row["ctx_line"],
                    body=part_body,
                    edition_date=row["edition_date"],
                    updated_as_on=row["updated_as_on"],
                    coverage_cutoff=row["coverage_cutoff"],
                    status_source=row["status_source"],
                    source_url=row["source_url"],
                    min_role=row["min_role"],
                )
            )

    chunks, dropped_intra_dupes = dedupe_within_instrument(chunks)

    ids = [c.chunk_id for c in chunks]
    if len(ids) != len(set(ids)):
        raise AssertionError(f"Chunk ID collision detected: {len(ids)} total vs {len(set(ids))} unique")

    lengths = [len(c.body) for c in chunks]
    by_family: dict[str, int] = {}
    for c in chunks:
        by_family[c.family] = by_family.get(c.family, 0) + 1

    report = {
        "input_rows": len(sliced_df),
        "dropped_empty_body_chunks": dropped_empty,
        "dropped_intra_act_duplicates": dropped_intra_dupes,
        "rows_split": rows_split,
        "split_parts_added": split_parts_added,
        "output_chunks": len(chunks),
        "unique_chunk_ids": len(set(ids)),
        "unique_instruments": len({c.act_id for c in chunks}),
        "max_chunk_chars": max(lengths) if lengths else 0,
        "median_chunk_chars": int(pd.Series(lengths).median()) if lengths else 0,
        "chunks_by_family": by_family,
    }
    return chunks, report


def run_chunk_pipeline(
    settings: Settings | None = None,
    out_path: Path | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Run slice -> split -> validate -> write `data/interim/chunks.parquet` and return report."""
    cfg = settings or Settings()
    sliced_df, slice_report = build_corpus_slice(cfg)
    chunks, chunk_report = chunk_slice(sliced_df, max_chars=cfg.max_chunk_chars)

    out_df = pd.DataFrame([c.model_dump() for c in chunks])
    target = out_path or (cfg.interim_dir / "chunks.parquet")
    target.parent.mkdir(parents=True, exist_ok=True)
    out_df.to_parquet(target, index=False)

    full_report = {
        "slice": slice_report,
        "chunk": chunk_report,
        "out_path": str(target),
    }
    return out_df, full_report


if __name__ == "__main__":
    import json

    _, rep = run_chunk_pipeline()
    print(json.dumps(rep, indent=2))
