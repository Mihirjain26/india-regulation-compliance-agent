from __future__ import annotations

import hashlib
import json
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import pandas as pd
import pytest

from regagent.config import Settings
from regagent.retrieval.hybrid import search
from regagent.schemas import GoldenQuery
from regagent.temporal import TemporalGraph

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_PATH = REPO_ROOT / "eval" / "golden" / "golden_v1.jsonl"
QUERY_CACHE = REPO_ROOT / "data" / "interim" / "query_emb_gemini-embedding-001_3072.parquet"


def _qdrant_reachable(url: str) -> bool:
    try:
        with urlopen(f"{url.rstrip('/')}/collections", timeout=0.6) as resp:
            return int(resp.status) == 200
    except (URLError, TimeoutError, OSError):
        return False


@pytest.mark.integration
def test_tmp_04_temporal_act_id_filter_ranks_2015_gold_in_top_5() -> None:
    settings = Settings()
    if not QUERY_CACHE.exists():
        pytest.skip("Gemini query embedding cache missing")
    if not _qdrant_reachable(settings.qdrant_url):
        pytest.skip(f"Qdrant not reachable at {settings.qdrant_url}")

    tmp_04 = next(
        GoldenQuery.model_validate(json.loads(line))
        for line in GOLDEN_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip() and json.loads(line)["id"] == "tmp_04"
    )
    df = pd.read_parquet(QUERY_CACHE)
    qhash = hashlib.sha256(tmp_04.query.encode("utf-8")).hexdigest()
    match = df[df["query_hash"] == qhash] if "query_hash" in df.columns else df[df["query"] == tmp_04.query]
    if match.empty:
        pytest.skip("tmp_04 vector missing from Gemini query cache")
    precomputed = {tmp_04.query: [float(x) for x in match.iloc[0]["embedding"]]}

    tg = TemporalGraph.from_yaml()
    hits = search(
        tmp_04.query,
        mode="hybrid",
        filters={
            "entity_type": ["commercial_banks", "all_regulated_entities"],
            "edition_date_lte": "2015-08-01T23:59:59Z",
        },
        k=5,
        prefetch_limit=50,
        precomputed_query_vectors=precomputed,
        settings=settings,
        temporal_graph=tg,
        as_of=tmp_04.as_of,
        entity=tmp_04.entity,
    )
    top5_pairs = {(h["act_id"], h["section_path"]) for h in hits[:5]}
    gold_pair = (tmp_04.gold[0].act_id, tmp_04.gold[0].section_path)
    assert gold_pair in top5_pairs, f"Expected {gold_pair} in top 5, got {top5_pairs}"
