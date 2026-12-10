"""Build `eval/golden/golden_refs.json` from `golden_v1.jsonl` and `chunks.parquet`."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pandas as pd

from regagent.schemas import GoldenQuery

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_PATH = REPO_ROOT / "eval" / "golden" / "golden_v1.jsonl"
CHUNKS_PATH = REPO_ROOT / "data" / "interim" / "chunks.parquet"
REFS_PATH = REPO_ROOT / "eval" / "golden" / "golden_refs.json"


def norm_body_sha1(text: str) -> str:
    """Normalized whitespace lowercase SHA-1 used for equivalence & drift checks."""
    norm = " ".join(text.lower().split())
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()


def nonstop_tokens(text: str) -> list[str]:
    """Lowercase alphanumeric tokens >= 3 chars for lexical overlap checks."""
    return sorted(set(re.findall(r"[a-z0-9]{3,}", text.lower())))


def main() -> None:
    queries = [
        GoldenQuery.model_validate(json.loads(line))
        for line in GOLDEN_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    df = pd.read_parquet(CHUNKS_PATH)
    df["chunk_id"] = df["chunk_id"].astype(str)
    by_id = df.set_index("chunk_id")

    referenced_ids: list[str] = []
    for q in queries:
        for ref in [*q.gold, *q.equivalents]:
            if ref.chunk_id not in referenced_ids:
                referenced_ids.append(ref.chunk_id)

    refs: dict[str, dict] = {}
    for cid in referenced_ids:
        row = by_id.loc[cid]
        body = str(row["body"])
        refs[cid] = {
            "act_id": str(row["act_id"]),
            "section_path": str(row["section_path"]),
            "entity_type": [str(e) for e in row["entity_type"]],
            "body_sha1": norm_body_sha1(body),
            "tokens": nonstop_tokens(body),
        }

    REFS_PATH.write_text(json.dumps(refs, indent=2, sort_keys=True), encoding="utf-8")
    print(f"Wrote {len(refs)} golden chunk references to {REFS_PATH}")


if __name__ == "__main__":
    main()
