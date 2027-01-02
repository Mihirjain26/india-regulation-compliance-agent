"""RBAC-safe, natural-order short-clause parent/sibling expansion over section chunks.

Design rationale (`eval/results/retrieval_r30_rerank_ablation.md`):
- Raw `per_section_cap` without expansion dropped `dev` chunk R@5 (`73.3% -> 68.9%`).
- `BAAI/bge-reranker-v2-m3-int8` improved MRR (+0.093) and fixed `dl_01`/`tmp_03`,
  but dropped R@5 (`-6.6 pp`) & sec R@5 (`-13.3 pp`) on repeal boilerplate at `16.3s` CPU/query.
- Expanding short fragments (`< 400` chars, e.g. `dl_02` 85-char Small Account clause) in
  `source_chunk_id` natural order up to `max_section_chars=3200` preserves sibling lead-in
  context at `<5 ms` latency and `0 MB` extra RAM while deduplicating overlapping siblings.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Any

from regagent.mcp.auth import filter_hits_by_role

DEFAULT_SHORT_BELOW_CHARS = 400
DEFAULT_MAX_SECTION_CHARS = 3200
_NATURAL_SPLIT_RE = re.compile(r"(\d+)")

SiblingFetcher = Callable[[str, str, Sequence[str]], list[dict[str, Any]]]


def _natural_sort_key(source_chunk_id: str) -> tuple[Any, ...]:
    raw = source_chunk_id or ""
    # Place section preamble chunks (`_p0`, `_p1`, ...) strictly before numbered clauses (`_1`, `_2`, ...).
    preamble_match = re.match(r"^(.*)_p(\d+)$", raw)
    if preamble_match:
        prefix, p_idx = preamble_match.group(1), int(preamble_match.group(2))
        return (*_split_nat(prefix), (0, -1), (0, p_idx))
    parts = _split_nat(raw)
    return (*parts, (0, 0))


def _split_nat(text: str) -> list[tuple[int, int | str]]:
    return [(0, int(p)) if p.isdigit() else (1, p) for p in _NATURAL_SPLIT_RE.split(text)]


def _select_ordered_window(
    siblings: list[dict[str, Any]],
    anchor_chunk_id: str,
    max_section_chars: int,
) -> list[dict[str, Any]]:
    ordered = sorted(siblings, key=lambda h: _natural_sort_key(str(h.get("source_chunk_id") or "")))
    full_len = sum(len(str(h.get("body") or "")) for h in ordered)
    if full_len <= max_section_chars:
        return ordered

    pos = next(
        (i for i, h in enumerate(ordered) if str(h.get("chunk_id") or "") == anchor_chunk_id),
        0,
    )
    chosen_idxs = {pos}
    cur_len = len(str(ordered[pos].get("body") or ""))
    for step in range(1, len(ordered)):
        added = False
        for idx in (pos - step, pos + step):
            if 0 <= idx < len(ordered) and idx not in chosen_idxs:
                nxt_len = len(str(ordered[idx].get("body") or ""))
                if cur_len + nxt_len <= max_section_chars:
                    chosen_idxs.add(idx)
                    cur_len += nxt_len
                    added = True
        if not added:
            break
    return [ordered[i] for i in sorted(chosen_idxs)]


def expand_short_section_chunks(
    hits: Sequence[dict[str, Any]],
    *,
    allowed_roles: Sequence[str],
    fetch_siblings: SiblingFetcher | None,
    short_below_chars: int = DEFAULT_SHORT_BELOW_CHARS,
    max_section_chars: int = DEFAULT_MAX_SECTION_CHARS,
) -> list[dict[str, Any]]:
    """Expand short public sub-chunks with ordered, RBAC-filtered section siblings.

    Returns new hit dicts (never mutates `hits`). Overlapping siblings folded into an
    earlier expanded chunk are deduplicated so prompt context never repeats a section.
    """
    if not hits or fetch_siblings is None or max_section_chars <= 0:
        return [dict(h) for h in hits]

    allowed_tuple = tuple(allowed_roles)
    sibling_cache: dict[tuple[str, str], list[dict[str, Any]]] = {}
    covered_cids: set[str] = set()
    out: list[dict[str, Any]] = []

    for raw_hit in hits:
        hit = dict(raw_hit)
        cid = str(hit.get("chunk_id") or "")
        act_id = str(hit.get("act_id") or "")
        sec = str(hit.get("section_path") or "")
        body = str(hit.get("body") or "")

        if cid and cid in covered_cids:
            continue

        # Never expand private memos or non-short standalone chunks.
        is_public = act_id and not act_id.startswith("MEMO_") and sec
        if not is_public or len(body) >= short_below_chars:
            if cid:
                covered_cids.add(cid)
            out.append(hit)
            continue

        key = (act_id, sec)
        if key not in sibling_cache:
            raw_sibs = fetch_siblings(act_id, sec, allowed_tuple)
            sibling_cache[key] = filter_hits_by_role(raw_sibs, allowed_tuple)
        sibs = sibling_cache[key]
        if len(sibs) <= 1:
            if cid:
                covered_cids.add(cid)
            out.append(hit)
            continue

        window = _select_ordered_window(sibs, cid, max_section_chars)
        if len(window) <= 1:
            if cid:
                covered_cids.add(cid)
            out.append(hit)
            continue

        merged_bodies = [str(w.get("body") or "").strip() for w in window if str(w.get("body") or "").strip()]
        expanded_ids = [str(w.get("chunk_id") or "") for w in window if w.get("chunk_id")]
        hit["body"] = "\n\n".join(merged_bodies)
        hit["expanded_chunk_ids"] = expanded_ids
        covered_cids.update(expanded_ids)
        out.append(hit)

    return out


def cap_per_section(
    hits: Sequence[dict[str, Any]],
    *,
    max_per_section: int | None,
) -> list[dict[str, Any]]:
    """Keep at most `max_per_section` chunks per `(act_id, section_path)` preserving rank order."""
    if not hits or max_per_section is None or max_per_section <= 0:
        return [dict(h) for h in hits]
    counts: dict[tuple[str, str], int] = {}
    out: list[dict[str, Any]] = []
    for raw_hit in hits:
        act_id = str(raw_hit.get("act_id") or "")
        sec = str(raw_hit.get("section_path") or "")
        if not act_id or not sec:
            out.append(dict(raw_hit))
            continue
        key = (act_id, sec)
        cur = counts.get(key, 0)
        if cur >= max_per_section:
            continue
        counts[key] = cur + 1
        out.append(dict(raw_hit))
    return out


__all__ = [
    "DEFAULT_MAX_SECTION_CHARS",
    "DEFAULT_SHORT_BELOW_CHARS",
    "SiblingFetcher",
    "cap_per_section",
    "expand_short_section_chunks",
]
