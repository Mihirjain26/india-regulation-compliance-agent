import hashlib
import json
import re
from collections import Counter
from pathlib import Path

import pandas as pd
import pytest
import yaml
from rapidfuzz import fuzz

from regagent.schemas import GoldenQuery

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_PATH = REPO_ROOT / "eval" / "golden" / "golden_v1.jsonl"
REFS_PATH = REPO_ROOT / "eval" / "golden" / "golden_refs.json"
SLICE_PATH = REPO_ROOT / "configs" / "slice.yaml"
CHUNKS_PATH = REPO_ROOT / "data" / "interim" / "chunks.parquet"


def _load_golden() -> list[GoldenQuery]:
    lines = [
        line for line in GOLDEN_PATH.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    return [GoldenQuery.model_validate(json.loads(line)) for line in lines]


def _norm(text: str) -> str:
    return " ".join(text.lower().split())


def _body_sha1(text: str) -> str:
    return hashlib.sha1(_norm(text).encode("utf-8")).hexdigest()


def _entity_neutral(text: str) -> str:
    norm = _norm(text)
    return re.sub(r"\b(the\s+)?(bank|nbfc|aifi|arc)\b", "entity", norm)


def _content_tokens(text: str) -> set[str]:
    stop = {
        "the", "and", "for", "with", "that", "this", "from", "are", "was", "what",
        "which", "when", "where", "who", "how", "many", "much", "does", "must",
        "have", "into", "under", "about", "any", "their", "they", "can", "not",
    }
    return {t for t in re.findall(r"[a-z0-9]{3,}", text.lower()) if t not in stop}


def test_golden_v1_schema_taxonomy_and_counts():
    items = _load_golden()
    ids = [q.id for q in items]
    assert len(ids) == len(set(ids)), "Duplicate golden query IDs"

    counts = Counter(q.type for q in items)
    assert counts["direct_lookup"] == 14
    assert counts["exact_identifier"] == 8
    assert counts["entity_applicability"] == 10
    assert len(items) in (32, 64)

    slice_cfg = yaml.safe_load(SLICE_PATH.read_text(encoding="utf-8"))
    allowed_entities = set(slice_cfg["entity_types"])
    assert "authorised_persons" in allowed_entities

    for q in items:
        if q.entity is not None:
            assert q.entity in allowed_entities, f"{q.id}: unknown entity {q.entity!r}"
        if q.expected == "clarify":
            assert q.entity is None
        elif q.expected == "answer":
            assert len(q.gold) >= 1, f"{q.id}: answerable query needs at least 1 gold ref"
            assert len(q.answer_facts) >= 1, f"{q.id}: answerable query needs answer_facts"
            if q.type == "entity_applicability":
                assert len(q.gold_acts) >= 1, f"{q.id}: entity_applicability needs gold_acts"


def test_golden_refs_snapshot_and_lexical_overlap_ci_safe():
    items = _load_golden()
    refs = json.loads(REFS_PATH.read_text(encoding="utf-8"))

    for q in items:
        for ref in [*q.gold, *q.equivalents]:
            assert ref.chunk_id in refs, f"{q.id}: {ref.chunk_id} missing from golden_refs.json"
            entry = refs[ref.chunk_id]
            assert entry["act_id"] == ref.act_id, f"{q.id}: act_id mismatch in golden_refs.json"
            assert entry["section_path"] == ref.section_path, (
                f"{q.id}: section_path mismatch in golden_refs.json"
            )

        if q.type in ("direct_lookup", "entity_applicability") and q.gold:
            q_toks = _content_tokens(q.query)
            g_toks: set[str] = set()
            for g in q.gold:
                g_toks.update(refs[g.chunk_id]["tokens"])
            overlap = len(q_toks & g_toks) / max(1, len(q_toks))
            assert overlap <= 0.75, (
                f"{q.id}: high lexical overlap ({overlap:.2f}) with gold chunk: {q.query!r}"
            )


@pytest.mark.skipif(not CHUNKS_PATH.exists(), reason="chunks.parquet not present locally")
def test_equivalents_complete_facts_present_and_refs_match_parquet():
    items = _load_golden()
    refs = json.loads(REFS_PATH.read_text(encoding="utf-8"))
    df = pd.read_parquet(CHUNKS_PATH)
    df["chunk_id"] = df["chunk_id"].astype(str)

    by_id = df.set_index("chunk_id")
    hashes = {cid: _body_sha1(str(body)) for cid, body in zip(df["chunk_id"], df["body"], strict=True)}
    classes = df.groupby(df["body"].map(_body_sha1))["chunk_id"].apply(set)
    d25 = df[df["family"] == "direction_2025"]
    d25_neutral = {
        str(r.chunk_id): _entity_neutral(str(r.body))
        for r in d25[["chunk_id", "body"]].itertuples(index=False)
    }

    for q in items:
        for ref in [*q.gold, *q.equivalents]:
            assert ref.chunk_id in by_id.index, f"{q.id}: missing chunk_id {ref.chunk_id}"
            row = by_id.loc[ref.chunk_id]
            assert str(row["act_id"]) == ref.act_id
            assert str(row["section_path"]) == ref.section_path
            assert _body_sha1(str(row["body"])) == refs[ref.chunk_id]["body_sha1"], (
                f"{q.id}: body hash drift for {ref.chunk_id} — re-run scripts/build_golden_refs.py"
            )

        for fact in q.answer_facts:
            assert any(
                fact.lower() in str(by_id.loc[g.chunk_id, "body"]).lower() for g in q.gold
            ), f"{q.id}: answer_fact {fact!r} not found in gold chunks"

        if q.entity is None and q.gold:
            listed = {r.chunk_id for r in [*q.gold, *q.equivalents]}
            primary_id = q.gold[0].chunk_id
            missing_exact = classes[hashes[primary_id]] - listed
            assert not missing_exact, f"{q.id}: missing exact equivalents: {missing_exact}"

            # Also verify no high-similarity (>=95) near-duplicate across 2025 Directions was missed.
            primary_neutral = _entity_neutral(str(by_id.loc[primary_id, "body"]))
            missing_fuzzy = [
                cid
                for cid, neutral_text in d25_neutral.items()
                if cid not in listed and fuzz.ratio(primary_neutral, neutral_text) >= 95.0
            ]
            assert not missing_fuzzy, f"{q.id}: missing fuzzy (>=95) equivalents: {missing_fuzzy}"
