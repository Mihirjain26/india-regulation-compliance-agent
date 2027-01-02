"""Validate and SHA-256-freeze an independent `eval/v2/unseen.jsonl` split.

Never executes retrieval or agent code against `unseen.jsonl`. Checks:
- Valid `GoldenQuery` JSONL schema
- Zero exact or normalized-query overlap with `dev` (`golden_v1.jsonl`) and `regression.jsonl`
- Every `gold` / `equivalents` `chunk_id` exists in `data/interim/chunks.parquet`
- Writes frozen SHA-256 to `eval/v2/UNSEEN_SHA256.txt`
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from regagent.schemas import GoldenQuery

REPO_ROOT = Path(__file__).resolve().parents[2]
DEV_PATH = REPO_ROOT / "eval" / "golden" / "golden_v1.jsonl"
REGRESSION_PATH = REPO_ROOT / "eval" / "v2" / "regression.jsonl"
DEFAULT_UNSEEN = REPO_ROOT / "eval" / "v2" / "unseen.jsonl"
SHA_OUT = REPO_ROOT / "eval" / "v2" / "UNSEEN_SHA256.txt"
CHUNKS_PATH = REPO_ROOT / "data" / "interim" / "chunks.parquet"


def _norm_q(text: str) -> str:
    return " ".join((text or "").lower().split())


def validate_and_freeze_unseen(
    unseen_path: Path = DEFAULT_UNSEEN,
    *,
    dev_path: Path = DEV_PATH,
    regression_path: Path = REGRESSION_PATH,
    chunks_path: Path = CHUNKS_PATH,
    sha_out: Path = SHA_OUT,
    write_lock: bool = True,
) -> dict[str, Any]:
    """Validate `unseen.jsonl` strictly without running any model or retriever."""
    if not unseen_path.exists():
        raise FileNotFoundError(
            f"Unseen split not found at {unseen_path}. "
            "Author fresh queries per eval/v2/UNSEEN_AUTHORING_SPEC.md first."
        )

    existing_qs: set[str] = set()
    existing_ids: set[str] = set()
    for path in (dev_path, regression_path):
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("id"):
                existing_ids.add(str(row["id"]))
            if row.get("query"):
                existing_qs.add(_norm_q(str(row["query"])))

    valid_chunk_ids: set[str] | None = None
    if chunks_path.exists():
        import pandas as pd

        cdf = pd.read_parquet(chunks_path, columns=["chunk_id"])
        valid_chunk_ids = set(cdf["chunk_id"].astype(str).tolist())

    rows: list[GoldenQuery] = []
    seen_ids: set[str] = set()
    seen_qs: set[str] = set()
    errors: list[str] = []

    for lineno, line in enumerate(unseen_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        raw = json.loads(line)
        q = GoldenQuery.model_validate(raw)
        nq = _norm_q(q.query)
        if q.id in seen_ids or q.id in existing_ids:
            errors.append(f"Line {lineno}: duplicate id {q.id!r}")
        if nq in seen_qs or nq in existing_qs:
            errors.append(f"Line {lineno}: duplicate/overlapping query text for {q.id!r}")
        seen_ids.add(q.id)
        seen_qs.add(nq)
        if valid_chunk_ids is not None:
            for ref in (*q.gold, *q.equivalents):
                if ref.chunk_id not in valid_chunk_ids:
                    errors.append(f"Line {lineno} ({q.id}): chunk_id {ref.chunk_id!r} missing from chunks.parquet")
        rows.append(q)

    if errors:
        raise ValueError("Unseen split validation failed:\n  - " + "\n  - ".join(errors[:20]))

    sha = hashlib.sha256(unseen_path.read_bytes()).hexdigest()
    if write_lock:
        sha_out.parent.mkdir(parents=True, exist_ok=True)
        sha_out.write_text(f"{sha}  {unseen_path.name}\n", encoding="utf-8")

    return {
        "unseen_path": str(unseen_path),
        "n_queries": len(rows),
        "sha256": sha,
        "by_type": dict(sorted(Counter(r.type for r in rows).items())),
        "by_expected": dict(sorted(Counter(r.expected for r in rows).items())),
        "lock_written": str(sha_out) if write_lock else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate and freeze eval/v2/unseen.jsonl.")
    parser.add_argument("--path", type=Path, default=DEFAULT_UNSEEN)
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args()
    out = validate_and_freeze_unseen(args.path, write_lock=not args.no_write)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
