"""End-to-end ablation runner comparing plain hybrid RAG vs +filters vs +temporal gate (V11-10).

NOTE: Does NOT run automatically in CI because live Gemini generation consumes API quota.
Invoke explicitly with a configured GEMINI_API_KEY and retrieval backend:
    uv run python -m eval.agent.run_e2e_baseline --split dev --limit 20
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

from regagent.agent import (
    DeterministicExtractiveLlmClient,
    GeminiLlmClient,
    build_compliance_graph,
    build_synthesis_prompt,
    parse_llm_json_payload,
    run_agent_query,
)
from regagent.config import Settings
from regagent.mcp.auth import CallerRbacContext
from regagent.mcp.server import QdrantRegulationBackend
from regagent.retrieval.extract import extract_query_filters
from regagent.retrieval.pgvector_store import PgVectorRegulationBackend
from regagent.temporal import TemporalGraph
from regagent.temporal.graph import today_ist

DEFAULT_GOLDEN = Path("eval/golden/golden_v1.jsonl")
DEFAULT_OUT = Path("eval/results/e2e_baseline_dev.json")


def _load_split(path: Path, split: str, limit: int) -> list[dict[str, Any]]:
    rows = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    filtered = [r for r in rows if r.get("split") == split]
    return filtered[:limit] if limit > 0 else filtered


def _run_plain_hybrid(
    *,
    backend: Any,
    llm_client: Any,
    query: str,
    use_filters: bool,
    k: int,
) -> dict[str, Any]:
    filters: dict[str, Any] = {"min_role": ["analyst"]}
    entity: str | None = None
    as_of: str | None = None
    if use_filters:
        ext = extract_query_filters(query)
        if ext.entities:
            filters["entity_type"] = [*ext.entities, "all_regulated_entities"]
            entity = ext.entities[0] if len(ext.entities) == 1 else None
        as_of = ext.as_of
    hits = backend.search_public(
        query,
        filters=filters,
        k=k,
        mode="hybrid",
        temporal_graph=None,
        entity=entity,
        as_of=as_of,
    )
    xml_blocks = "\n".join(
        f'<retrieved_evidence idx="{i}" act_id="{h.get("act_id","")}" '
        f'section_path="{h.get("section_path","")}" title="{h.get("title","")}" '
        f'min_role="{h.get("min_role","analyst")}">{h.get("body","")}</retrieved_evidence>'
        for i, h in enumerate(hits)
    )
    prompt = build_synthesis_prompt(
        safe_query=query,
        quarantined_xml=xml_blocks or "<retrieved_evidence_empty />",
        temporal_summary={"as_of": as_of or "", "flags": [], "conflicts": []},
    )
    parsed = parse_llm_json_payload(llm_client.generate(prompt))
    return {"verdict": str(parsed.get("verdict") or "refuse"), "flags": []}


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare plain hybrid RAG vs +filters vs full regagent.")
    parser.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
    parser.add_argument("--split", default="dev", choices=["dev"])
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--dry-run-det", action="store_true", help="Use offline deterministic LLM (zero Gemini synthesis cost).")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    cfg = Settings()
    tg = TemporalGraph.from_yaml()
    backend: Any = (
        PgVectorRegulationBackend(dsn=cfg.postgres_dsn.strip(), settings=cfg)
        if cfg.retrieval_backend == "pgvector"
        else QdrantRegulationBackend(settings=cfg)
    )
    llm_client = (
        DeterministicExtractiveLlmClient()
        if args.dry_run_det
        else GeminiLlmClient.from_settings(cfg)
    )
    compiled = build_compliance_graph(
        backend=backend,
        temporal_graph=tg,
        llm_client=llm_client,
        settings=cfg,
        today=today_ist(),
    )
    caller = CallerRbacContext(subject="eval_runner", role="analyst", allowed_roles=("analyst",), scopes=("read",))
    cases = _load_split(args.golden, args.split, args.limit)

    totals = {"plain_hybrid": 0, "hybrid_plus_filters": 0, "full_regagent": 0, "flag_match_full": 0}
    records: list[dict[str, Any]] = []
    t0 = time.perf_counter()

    try:
        for row in cases:
            q = row["query"]
            exp_v = row["expected"]
            exp_f = sorted(row.get("expected_flags") or [])
            plain = _run_plain_hybrid(backend=backend, llm_client=llm_client, query=q, use_filters=False, k=args.k)
            filt = _run_plain_hybrid(backend=backend, llm_client=llm_client, query=q, use_filters=True, k=args.k)
            full = run_agent_query(compiled, caller_ctx=caller, query=q, mode="hybrid", k=args.k)
            full_v = full.get("verdict")
            full_f = sorted(full.get("flags") or [])
            if plain["verdict"] == exp_v:
                totals["plain_hybrid"] += 1
            if filt["verdict"] == exp_v:
                totals["hybrid_plus_filters"] += 1
            if full_v == exp_v:
                totals["full_regagent"] += 1
            if full_f == exp_f:
                totals["flag_match_full"] += 1
            records.append(
                {
                    "id": row["id"],
                    "expected": exp_v,
                    "expected_flags": exp_f,
                    "plain_verdict": plain["verdict"],
                    "filtered_verdict": filt["verdict"],
                    "full_verdict": full_v,
                    "full_flags": full_f,
                }
            )
    finally:
        if hasattr(backend, "close"):
            backend.close()

    n = len(cases)
    report = {
        "split": args.split,
        "n": n,
        "llm": "deterministic_extractive" if args.dry_run_det else cfg.llm_model,
        "backend": cfg.retrieval_backend,
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "verdict_accuracy": {k: f"{v}/{n} ({(v / n * 100):.1f}%)" if n else "0/0" for k, v in totals.items()},
        "records": records,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report["verdict_accuracy"], indent=2))


if __name__ == "__main__":
    main()
