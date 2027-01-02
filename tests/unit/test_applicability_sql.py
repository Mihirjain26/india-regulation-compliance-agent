"""Unit tests for compiled applicability intervals, E6 AP toggle, and SQL lookup parity."""
from __future__ import annotations

from datetime import date
from typing import Any, Self

from regagent.retrieval.pgvector_store import PgVectorRegulationBackend
from regagent.temporal.applicability import (
    AP_2025_NBFC_ACT_ID,
    compile_applicability_table,
    filter_eligible_act_ids_from_rows,
)
from regagent.temporal.graph import DPDP_ACT_ID, DPDP_RULES_ID, TemporalGraph


def test_compile_applicability_covers_all_53_instruments_and_dpdp_tranches() -> None:
    tg = TemporalGraph.from_yaml()
    rows = compile_applicability_table(tg, enable_ap_2025_mapping=False)
    star_rows = [r for r in rows if r.section_scope == "*"]
    assert len(star_rows) == 53
    assert {r.act_id for r in star_rows} == set(tg.instruments.keys())

    # Check DPDP staggered commencement dates explicitly present as metadata rows.
    cm_row = next(r for r in rows if r.act_id == DPDP_RULES_ID and r.section_scope == "Rule 4")
    assert cm_row.effective_from == date(2026, 11, 13)
    assert cm_row.legal_status == "not_yet_effective"  # as of snapshot 2026-08-26

    r6_row = next(r for r in rows if r.act_id == DPDP_RULES_ID and r.section_scope == "Rule 6")
    assert r6_row.effective_from == date(2027, 5, 13)
    assert r6_row.is_approximate is True

    act_s2 = next(r for r in rows if r.act_id == DPDP_ACT_ID and r.section_scope == "Section 2")
    assert act_s2.effective_from == date(2025, 11, 13)
    assert act_s2.legal_status == "in_force"


def test_e6_ap_2025_toggle_isolated_and_non_destructive() -> None:
    tg = TemporalGraph.from_yaml()
    off_rows = compile_applicability_table(tg, enable_ap_2025_mapping=False)
    on_rows = compile_applicability_table(tg, enable_ap_2025_mapping=True)

    ap_off = filter_eligible_act_ids_from_rows(off_rows, entity="authorised_persons", as_of=date(2026, 12, 12))
    ap_on = filter_eligible_act_ids_from_rows(on_rows, entity="authorised_persons", as_of=date(2026, 12, 12))
    assert AP_2025_NBFC_ACT_ID not in ap_off
    assert AP_2025_NBFC_ACT_ID in ap_on

    # Non-AP entities must be completely identical.
    cb_off = filter_eligible_act_ids_from_rows(off_rows, entity="commercial_banks", as_of=date(2026, 12, 12))
    cb_on = filter_eligible_act_ids_from_rows(on_rows, entity="commercial_banks", as_of=date(2026, 12, 12))
    assert cb_off == cb_on
    assert "REG_RBI_169md" in cb_off


def test_pgvector_eligible_act_ids_sql_and_fetch_parent_chunks_enforce_rbac() -> None:
    calls: list[tuple[str, tuple[Any, ...] | None]] = []

    class _FakeCur:
        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self._rows = rows

        def fetchall(self) -> list[dict[str, Any]]:
            return self._rows

    class _FakePool:
        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self._rows = rows

        def connection(self) -> Self:
            return self

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> _FakeCur:
            calls.append((sql, params))
            return _FakeCur(self._rows)

    p1 = _FakePool([{"act_id": "REG_RBI_169md"}])
    b1 = PgVectorRegulationBackend(pool=p1)
    acts = b1.eligible_act_ids_sql(entity="commercial_banks", as_of="2026-12-12")
    assert acts == ["REG_RBI_169md"]
    assert "regagent_applicability" in calls[-1][0]
    assert "effective_from <= %s::date" in calls[-1][0]

    p2 = _FakePool(
        [
            {"chunk_id": "par_ok", "act_id": "REG_RBI_169md", "min_role": "analyst", "body": "Public"},
            {"chunk_id": "par_secret", "act_id": "MEMO_01", "min_role": "compliance_officer", "body": "Secret"},
        ]
    )
    b2 = PgVectorRegulationBackend(pool=p2)
    parents = b2.fetch_parent_chunks(["par_ok", "par_secret"], ("analyst",))
    assert list(parents.keys()) == ["par_ok"]
