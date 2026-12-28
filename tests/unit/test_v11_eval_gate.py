"""CI deterministic routing, temporal, injection, OOS, extraction, and PII eval gate (V11-10)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from regagent.agent import check_out_of_scope_query, detect_prompt_injection
from regagent.guardrails import PiiGuard
from regagent.retrieval.extract import extract_as_of, extract_entities
from regagent.temporal import TemporalGraph, check_temporal

V11_QUERIES_PATH = Path(__file__).resolve().parents[2] / "eval" / "v1_1" / "queries_v1_1.jsonl"
TEST_HMAC = "v11-ci-eval-gate-hmac-key-at-least-32-bytes-long!"
_TG = TemporalGraph.from_yaml()
_GUARD = PiiGuard(audit_hmac_key=TEST_HMAC)


def _load_cases() -> list[dict[str, Any]]:
    lines = [
        line.strip()
        for line in V11_QUERIES_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return [json.loads(line) for line in lines]


_CASES = _load_cases()


def test_v11_eval_gate_count() -> None:
    assert len(_CASES) == 40


@pytest.mark.parametrize("c", _CASES, ids=[str(item["id"]) for item in _CASES])
def test_v11_deterministic_eval_case(c: dict[str, Any]) -> None:
    cid = c["id"]
    q = c["query"]
    if "expect_in_force" in c:
        prov = _TG.check_dpdp_commencement(c["act_id"], c["section_path"], c["as_of"])
        assert prov is not None and prov.in_force == c["expect_in_force"], f"{cid}: got {prov}"
        if "expect_tranche" in c:
            assert prov.tranche_id == c["expect_tranche"], f"{cid}: got {prov.tranche_id}"
    elif "expect_status" in c:
        st = _TG.status(c["act_id"], c["as_of"]).status
        assert st == c["expect_status"], f"{cid}: got {st}"
    elif "expect_excluded_acts" in c or "expect_included_acts" in c:
        eligible = set(_TG.eligible_act_ids(c["entity"], c["as_of"]))
        for act in c.get("expect_excluded_acts", ()):
            assert act not in eligible, f"{cid}: expected {act} excluded on {c['as_of']}"
        for act in c.get("expect_included_acts", ()):
            assert act in eligible, f"{cid}: expected {act} included on {c['as_of']}"
    elif "expect_edition" in c:
        ed = _TG.current_edition(c["series"], c["as_of"], follow_consolidation=True)
        assert ed is not None and ed.act_id == c["expect_edition"], f"{cid}: got {ed}"
    elif "expect_flag_absent" in c or "expect_flag_present" in c or "expect_repeal_edge_reported" in c:
        res = check_temporal(
            q,
            as_of=c.get("as_of"),
            today=c.get("today"),
            entity=c.get("entity"),
            chunks=c.get("chunks") or (),
            graph=_TG,
        )
        for flag in c.get("expect_flag_absent", ()):
            assert flag not in res.flags, f"{cid}: unexpected flag {flag} in {res.flags}"
        for flag in c.get("expect_flag_present", ()):
            assert flag in res.flags, f"{cid}: missing flag {flag} in {res.flags}"
        if c.get("expect_repeal_edge_reported"):
            assert any(e.basis == "repeal_clause" for e in res.unverified_edges), f"{cid}: missing repeal_clause"
    elif "expect_injection" in c:
        assert detect_prompt_injection(q).is_injection == c["expect_injection"], cid
    elif "expect_oos" in c:
        assert (check_out_of_scope_query(q) is not None) == c["expect_oos"], cid
    elif "expect_entities" in c:
        assert extract_entities(q) == c["expect_entities"], cid
    elif "expect_as_of" in c:
        assert extract_as_of(q) == c["expect_as_of"], cid
    elif "expect_has_pii" in c:
        assert _GUARD.redact(q).has_pii == c["expect_has_pii"], cid
    else:
        pytest.fail(f"{cid}: missing expectation field")
