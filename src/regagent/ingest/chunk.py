"""Structure-aware hierarchical chunker (v2) with v1-compatible flat splitting helpers.

Design rationale (`v2_implementation_plan.md`, Priority 1):
- Flat v1 `\\n\\n` splitting produced 654/3,574 chunks <400 chars (499 in `direction_2025`)
  and sections with up to 93 fragments (e.g. pre-2016 Master Circulars labeled `Section 2`).
- V2 groups ordered chunks per `(act_id, section_path)` into:
  1. `parent` nodes (`embedding = NULL` in Postgres, <= `max_parent_chars=8000` chars)
     used strictly for expansion and verbatim quote grounding.
  2. `child` / `table` nodes pointing to `parent_chunk_id`: consecutive short prose
     fragments (< `min_chunk_chars=350`) are merged inside the same section without
     breaking markdown tables or exceeding `max_chunk_chars=3000`.
- Also provides `attach_parents_preserving_children()` as a zero-re-embedding fallback
  that keeps v1 child `chunk_id` / `body` (`text_hash` 100% cache hit) while adding
  explicit `parent_chunk_id`, `chunk_order`, `canonical_body_hash`, and `is_repeal_or_saving`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from regagent.config import Settings
from regagent.ingest.slice import build_corpus_slice
from regagent.schemas import Chunk, ChunkV2, NodeType, make_chunk_id

_SPLIT_SEPARATORS = ("\n\n", "\n", "<br>", " ")
_DUP_SUFFIX = re.compile(r"_d\d+$")
_TRAILING_SEC_NUM = re.compile(r"(\d+)$")
_NATURAL_SPLIT_RE = re.compile(r"(\d+)")
_REPEAL_BODY_RE = re.compile(
    r"(?:repeal\s+and\s+saving|\bstand\s+repealed\b)",
    re.IGNORECASE,
)
_TABLE_LINE_RE = re.compile(r"^\s*\|.*\|\s*$", re.MULTILINE)

DEFAULT_MIN_CHILD_CHARS = 350
DEFAULT_MAX_PARENT_CHARS = 8000


def _natural_sort_key(source_chunk_id: str) -> tuple[tuple[int, int | str], ...]:
    parts = _NATURAL_SPLIT_RE.split(source_chunk_id or "")
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in parts)


def canonical_body_hash(body: str) -> str:
    """Return SHA-256 of whitespace/case-normalized chunk text (cross-entity dedup signal)."""
    norm = " ".join((body or "").lower().split())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def is_table_body(body: str) -> bool:
    """Detect markdown pipe tables (>= 2 table lines) so table rows stay unmerged with prose."""
    return len(_TABLE_LINE_RE.findall(body or "")) >= 2


def is_repeal_or_saving_text(section_path: str, ctx_line: str, body: str) -> bool:
    """Tag genuine repeal-and-saving provisions strictly from section/opening body text.

    Deliberately ignores `ctx_line` chapter labels like `Chapter XI: Repeal and Other Provisions`,
    which upstream Vaquill attached to 514 non-repeal annexure chunks (UAPA asset freezing, etc.).
    """
    del ctx_line
    head = " ".join((section_path or "", (body or "")[:360]))
    return bool(_REPEAL_BODY_RE.search(head))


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
    """Split `body` on paragraph breaks (`\\n\\n`) into ordered pieces <= `max_chars`."""
    cleaned = body.strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]
    return [piece for piece in _split_unit(cleaned, max_chars, 0) if piece.strip()]


def chunk_slice(
    sliced_df: Any,
    max_chars: int = 3000,
) -> tuple[list[Chunk], dict[str, Any]]:
    """Convert pre-split rows into validated flat v1 `Chunk` objects with deterministic UUID5 IDs."""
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

    lengths = sorted(len(c.body) for c in chunks)
    by_family: dict[str, int] = {}
    for c in chunks:
        by_family[c.family] = by_family.get(c.family, 0) + 1

    median_len = lengths[len(lengths) // 2] if lengths else 0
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
        "median_chunk_chars": median_len,
        "chunks_by_family": by_family,
    }
    return chunks, report


def _merge_short_section_children(
    ordered_items: list[Chunk],
    *,
    min_child_chars: int,
    max_child_chars: int,
) -> list[tuple[Chunk, str, NodeType, list[str]]]:
    """Merge consecutive short non-table prose fragments within one section without text loss.

    Returns `(anchor_chunk, merged_body, node_type, member_source_ids)`.
    If a chunk is a standalone table or already >= `min_child_chars`, its exact body is kept
    untouched so its SHA-256 `text_hash` hits the existing Gemini embedding cache!
    """
    if not ordered_items:
        return []
    groups: list[list[Chunk]] = []
    for item in ordered_items:
        tbl = is_table_body(item.body)
        if not groups:
            groups.append([item])
            continue
        prev_group = groups[-1]
        prev_body = "\n\n".join(c.body.strip() for c in prev_group)
        prev_tbl = is_table_body(prev_group[0].body)
        cur_len = len(item.body.strip())
        # Never mix tables with prose, and never mutate an already-healthy (>= min_child_chars)
        # chunk so its SHA-256 text_hash continues hitting the cached Gemini embedding table.
        # Isolated short fragments still receive a section `parent_chunk_id` for expansion.
        can_merge = (
            not tbl
            and not prev_tbl
            and len(prev_body) < min_child_chars
            and cur_len < min_child_chars
            and (len(prev_body) + 2 + cur_len <= max_child_chars)
        )
        if can_merge:
            prev_group.append(item)
        else:
            groups.append([item])

    out: list[tuple[Chunk, str, NodeType, list[str]]] = []
    for grp in groups:
        anchor = grp[0]
        merged_body = anchor.body if len(grp) == 1 else "\n\n".join(c.body.strip() for c in grp)
        node_type: NodeType = "table" if is_table_body(merged_body) else "child"
        out.append((anchor, merged_body, node_type, [c.source_chunk_id for c in grp]))
    return out


def _group_into_parents(
    children: list[tuple[Chunk, str, NodeType, list[str]]],
    *,
    max_parent_chars: int,
) -> list[list[tuple[Chunk, str, NodeType, list[str]]]]:
    """Partition section children into ordered parent windows <= `max_parent_chars`."""
    windows: list[list[tuple[Chunk, str, NodeType, list[str]]]] = []
    cur: list[tuple[Chunk, str, NodeType, list[str]]] = []
    cur_len = 0
    for entry in children:
        entry_len = len(entry[1])
        if cur and cur_len + 2 + entry_len > max_parent_chars:
            windows.append(cur)
            cur = [entry]
            cur_len = entry_len
        else:
            cur.append(entry)
            cur_len = entry_len if not cur[:-1] else cur_len + 2 + entry_len
    if cur:
        windows.append(cur)
    return windows


def _chunk_text_hash(ctx_line: str | None, body: str) -> str:
    clean_ctx = (ctx_line or "").strip()
    clean_body = (body or "").strip()
    txt = f"{clean_ctx}\n\n{clean_body}".strip() if clean_ctx else clean_body
    return hashlib.sha256(txt.encode("utf-8")).hexdigest()


def build_hierarchical_chunks_v2(
    base_chunks: Sequence[Chunk],
    *,
    mode: Literal["hierarchical", "parent_only"] = "hierarchical",
    min_child_chars: int = DEFAULT_MIN_CHILD_CHARS,
    max_child_chars: int = 3000,
    max_parent_chars: int = DEFAULT_MAX_PARENT_CHARS,
    cached_hashes: set[str] | None = None,
) -> tuple[list[ChunkV2], dict[str, Any]]:
    """Convert flat `Chunk` rows into ordered `ChunkV2` parent + child/table records.

    - `mode="hierarchical"`: merges consecutive short fragments (`< min_child_chars`) inside
      each `(act_id, section_path)` while leaving tables and >= `min_child_chars` rows intact.
    - `mode="parent_only"`: preserves every v1 child `chunk_id` and `body` verbatim (0 re-embeds!)
      and emits only new `parent` rows (`embedding=NULL`) plus metadata annotations.
    """
    by_section: dict[tuple[str, str], list[Chunk]] = defaultdict(list)
    for ch in base_chunks:
        by_section[(ch.act_id, ch.section_path)].append(ch)

    records: list[ChunkV2] = []
    n_parents = 0
    n_children = 0
    n_tables = 0
    n_short_before = sum(1 for c in base_chunks if len(c.body) < 400)
    n_short_after = 0
    n_repeal = 0
    cache_hits = 0
    cache_misses = 0
    child_lengths: list[int] = []
    parent_lengths: list[int] = []
    body_hashes_child: set[str] = set()

    for (act_id, section_path) in sorted(by_section):
        ordered = sorted(by_section[(act_id, section_path)], key=lambda c: _natural_sort_key(c.source_chunk_id))
        if mode == "parent_only":
            child_entries: list[tuple[Chunk, str, NodeType, list[str]]] = [
                (c, c.body, "table" if is_table_body(c.body) else "child", [c.source_chunk_id])
                for c in ordered
            ]
        else:
            child_entries = _merge_short_section_children(
                ordered,
                min_child_chars=min_child_chars,
                max_child_chars=max_child_chars,
            )

        windows = _group_into_parents(child_entries, max_parent_chars=max_parent_chars)
        global_order = 0
        for win_idx, window in enumerate(windows):
            first_anchor = window[0][0]
            parent_id: str | None = None
            if len(window) > 1:
                parent_body = "\n\n".join(w[1].strip() for w in window if w[1].strip())
                parent_src = f"{first_anchor.source_chunk_id}__parent_w{win_idx}"
                parent_id = make_chunk_id(
                    act_id=act_id,
                    section_path=section_path,
                    body=parent_body,
                    source_chunk_id=parent_src,
                    part_index=win_idx,
                )
                rep_flag = is_repeal_or_saving_text(section_path, first_anchor.ctx_line, parent_body)
                records.append(
                    ChunkV2(
                        **first_anchor.model_dump(exclude={"chunk_id", "source_chunk_id", "body"}),
                        chunk_id=parent_id,
                        source_chunk_id=parent_src,
                        body=parent_body,
                        parent_chunk_id=None,
                        node_type="parent",
                        chunk_order=win_idx,
                        char_len=len(parent_body),
                        canonical_body_hash=canonical_body_hash(parent_body),
                        is_repeal_or_saving=rep_flag,
                    )
                )
                n_parents += 1
                parent_lengths.append(len(parent_body))

            for anchor, body, node_type, members in window:
                if len(members) == 1:
                    cid = anchor.chunk_id
                else:
                    cid = make_chunk_id(
                        act_id=act_id,
                        section_path=section_path,
                        body=body,
                        source_chunk_id=anchor.source_chunk_id,
                        part_index=global_order,
                    )
                rep_flag = is_repeal_or_saving_text(section_path, anchor.ctx_line, body)
                if rep_flag:
                    n_repeal += 1
                bhash = canonical_body_hash(body)
                body_hashes_child.add(bhash)
                if len(body) < 400:
                    n_short_after += 1
                child_lengths.append(len(body))
                if node_type == "table":
                    n_tables += 1
                else:
                    n_children += 1

                if cached_hashes is not None:
                    thash = _chunk_text_hash(anchor.ctx_line, body)
                    if thash in cached_hashes:
                        cache_hits += 1
                    else:
                        cache_misses += 1

                records.append(
                    ChunkV2(
                        **anchor.model_dump(exclude={"chunk_id", "body"}),
                        chunk_id=cid,
                        body=body,
                        parent_chunk_id=parent_id,
                        node_type=node_type,
                        chunk_order=global_order,
                        char_len=len(body),
                        canonical_body_hash=bhash,
                        is_repeal_or_saving=rep_flag,
                    )
                )
                global_order += 1

    all_ids = [r.chunk_id for r in records]
    if len(all_ids) != len(set(all_ids)):
        raise AssertionError(f"ChunkV2 ID collision: {len(all_ids)} total vs {len(set(all_ids))} unique")

    total_children = n_children + n_tables
    report: dict[str, Any] = {
        "mode": mode,
        "input_v1_chunks": len(base_chunks),
        "parent_nodes": n_parents,
        "child_nodes": total_children,
        "table_nodes": n_tables,
        "total_v2_rows": len(records),
        "short_under_400_before": n_short_before,
        "short_under_400_after": n_short_after,
        "short_reduction_pct": round(((n_short_before - n_short_after) / max(1, n_short_before)) * 100, 1),
        "repeal_or_saving_children": n_repeal,
        "unique_child_body_hashes": len(body_hashes_child),
        "cross_entity_dup_children": total_children - len(body_hashes_child),
        "median_child_chars": sorted(child_lengths)[len(child_lengths) // 2] if child_lengths else 0,
        "max_child_chars": max(child_lengths) if child_lengths else 0,
        "max_parent_chars": max(parent_lengths) if parent_lengths else 0,
        "cache_hits_text_hash": cache_hits if cached_hashes is not None else None,
        "cache_misses_need_embed": cache_misses if cached_hashes is not None else None,
    }
    return records, report


def run_chunk_pipeline(
    settings: Settings | None = None,
    out_path: Path | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Run slice -> split -> validate -> write `data/interim/chunks.parquet` and return report."""
    import pandas as pd

    cfg = settings or Settings()
    sliced_df, slice_report = build_corpus_slice(cfg)
    chunks, chunk_report = chunk_slice(sliced_df, max_chars=cfg.max_chunk_chars)

    out_df = pd.DataFrame([c.model_dump() for c in chunks])
    target = out_path or (cfg.interim_dir / "chunks.parquet")
    target.parent.mkdir(parents=True, exist_ok=True)
    out_df.to_parquet(target, index=False)

    return out_df, {"slice": slice_report, "chunk": chunk_report, "out_path": str(target)}


def dry_run_v2(
    *,
    settings: Settings | None = None,
    chunks_path: Path | None = None,
    min_child_chars: int = DEFAULT_MIN_CHILD_CHARS,
    max_parent_chars: int = DEFAULT_MAX_PARENT_CHARS,
    write_parquet: Path | None = None,
) -> dict[str, Any]:
    """Compare `hierarchical` vs `parent_only` v2 chunking against existing cached `text_hash`es."""
    import pandas as pd

    cfg = settings or Settings()
    src = chunks_path or (cfg.interim_dir / "chunks.parquet")
    df = pd.read_parquet(src)
    base_chunks = [Chunk.model_validate(r) for r in df.to_dict(orient="records")]

    cached_hashes: set[str] | None = None
    if cfg.embedding_cache_path.exists():
        edf = pd.read_parquet(cfg.embedding_cache_path, columns=["text_hash"])
        cached_hashes = set(edf["text_hash"].astype(str).tolist())

    hier_records, hier_rep = build_hierarchical_chunks_v2(
        base_chunks,
        mode="hierarchical",
        min_child_chars=min_child_chars,
        max_child_chars=cfg.max_chunk_chars,
        max_parent_chars=max_parent_chars,
        cached_hashes=cached_hashes,
    )
    _, parent_only_rep = build_hierarchical_chunks_v2(
        base_chunks,
        mode="parent_only",
        min_child_chars=min_child_chars,
        max_child_chars=cfg.max_chunk_chars,
        max_parent_chars=max_parent_chars,
        cached_hashes=cached_hashes,
    )
    if write_parquet is not None:
        write_parquet.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame([r.model_dump() for r in hier_records]).to_parquet(write_parquet, index=False)

    return {"hierarchical": hier_rep, "parent_only": parent_only_rep}


def main() -> None:
    parser = argparse.ArgumentParser(description="Chunk corpus slice (v1 flat or v2 hierarchical dry-run).")
    parser.add_argument("--dry-run-v2", action="store_true", help="Compare v2 hierarchical vs parent_only deltas.")
    parser.add_argument("--min-child-chars", type=int, default=DEFAULT_MIN_CHILD_CHARS)
    parser.add_argument("--max-parent-chars", type=int, default=DEFAULT_MAX_PARENT_CHARS)
    parser.add_argument("--write-v2", type=Path, default=None, help="Optional output path for chunks_v2.parquet.")
    args = parser.parse_args()
    if args.dry_run_v2:
        rep = dry_run_v2(
            min_child_chars=args.min_child_chars,
            max_parent_chars=args.max_parent_chars,
            write_parquet=args.write_v2,
        )
    else:
        _, rep = run_chunk_pipeline()
    print(json.dumps(rep, indent=2))


if __name__ == "__main__":
    main()
