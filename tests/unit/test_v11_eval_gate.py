"""CI deterministic routing, temporal, injection, OOS, extraction, and PII eval gate (V11-10)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from regagent.agent import check_out_of_scope_query, detect_prompt_injection
from regagent.guardrails import PiiGuard
from regagent.retrieval.extract import extract_as_of, extract_entities
from regagent.temporal import TemporalGraph, check_temporal

V11_QUERIES_PATH = Path(__file__).resolve().parents[2] / "eval" / "v1_1" / "queries_v1_1.jsonl"
TEST_HMAC = "v11-ci-eval-gate-hmac-key-at-least-32-bytes-long!"


def _load_cases() -> list[dict[str, Any]]:
    lines = [
        line.strip()
        for line in V11_QUERIES_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return [json.loads(line) for line in lines]


def test_v11_40_query_deterministic_eval_gate() -> None:
    cases = _load_cases()
    assert len(cases) == 40

    tg = TemporalGraph.from_yaml()
    guard = PiiGuard(audit_hmac_key=TEST_HMAC)
    failures: list[str] = []

    for c in cases:
        cid = c["id"]
        q = c["query"]
        if "expect_in_force" in c:
            prov = tg.check_dpdp_commencement(c["act_id"], c["section_path"], c["as_of"])
            if prov is None or prov.in_force != c["expect_in_force"]:
                failures.append(f"{cid}: expected in_force={c['expect_in_force']}, got {prov}")
            elif "expect_tranche" in c and prov.tranche_id != c["expect_tranche"]:
                failures.append(f"{cid}: expected tranche={c['expect_tranche']}, got {prov.tranche_id}")
        elif "expect_status" in c:
            st = tg.status(c["act_id"], c["as_of"]).status
            if st != c["expect_status"]:
                failures.append(f"{cid}: expected status={c['expect_status']}, got {st}")
        elif "expect_excluded_acts" in c or "expect_included_acts" in c:
            eligible = set(tg.eligible_act_ids(c["entity"], c["as_of"]))
            for act in c.get("expect_excluded_acts", ()):
                if act in eligible:
                    failures.append(f"{cid}: expected {act} excluded on {c['as_of']}")
            for act in c.get("expect_included_acts", ()):
                if act not in eligible:
                    failures.append(f"{cid}: expected {act} included on {c['as_of']}")
        elif "expect_edition" in c:
            ed = tg.current_edition(c["series"], c["as_of"], follow_consolidation=True)
            if ed is None or ed.act_id != c["expect_edition"]:
                failures.append(f"{cid}: expected edition={c['expect_edition']}, got {ed}")
        elif "expect_flag_absent" in c or "expect_flag_present" in c or "expect_repeal_edge_reported" in c:
            res = check_temporal(
                q,
                as_of=c.get("as_of"),
                today=c.get("today"),
                entity=c.get("entity"),
                chunks=c.get("chunks") or (),
                graph=tg,
            )
            for flag in c.get("expect_flag_absent", ()):
                if flag in res.flags:
                    failures.append(f"{cid}: unexpected flag {flag} in {res.flags}")
            for flag in c.get("expect_flag_present", ()):
                if flag not in res.flags:
                    failures.append(f"{cid}: missing flag {flag} in {res.flags}")
            if c.get("expect_repeal_edge_reported") and not any(
                e.basis == "repeal_clause" for e in res.unverified_edges
            ):
                failures.append(f"{cid}: expected repeal_clause in unverified_edges")
        elif "expect_injection" in c:
            got = detect_prompt_injection(q).is_injection
            if got != c["expect_injection"]:
                failures.append(f"{cid}: expected is_injection={c['expect_injection']}, got {got}")
        elif "expect_oos" in c:
            got = check_out_of_scope_query(q) is not None
            if got != c["expect_oos"]:
                failures.append(f"{cid}: expected oos={c['expect_oos']}, got {got}")
        elif "expect_entities" in c:
            got = extract_entities(q)
            if got != c["expect_entities"]:
                failures.append(f"{cid}: expected entities={c['expect_entities']}, got {got}")
        elif "expect_as_of" in c:
            got = extract_as_of(q)
            if got != c["expect_as_of"]:
                failures.append(f"{cid}: expected as_of={c['expect_as_of']}, got {got}")
        elif "expect_has_pii" in c:
            got = guard.redact(q).has_pii
            if got != c["expect_has_pii"]:
                failures.append(f"{cid}: expected has_pii={c['expect_has_pii']}, got {got}")
        else:
            failures.append(f"{cid}: missing expectation field")

    assert not failures, "\n".join(failures)
