from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import yaml

from regagent.temporal import (
    ALLOWED_EDGE_BASES,
    CORPUS_GAP_END,
    CORPUS_GAP_START,
    DEFAULT_SNAPSHOT_CUTOFF,
    DPDP_ACT_ID,
    DPDP_RULES_ID,
    VERIFIED_EDGE_BASES,
    TemporalGraph,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_9848 = REPO_ROOT / "knowledge" / "evidence" / "9848.md"
COMMENCEMENT_YAML = REPO_ROOT / "knowledge" / "commencement.yaml"
SLICE_YAML = REPO_ROOT / "configs" / "slice.yaml"

ACT_DBOD_2008 = "REG_RBI_85454"
ACT_DBOD_2011 = "REG_RBI_72cy300611f"
ACT_DBOD_2012 = "REG_RBI_45ml010712fl"
ACT_DBOD_2013 = "REG_RBI_94cf010713fl"
ACT_DBOD_2014 = "REG_RBI_70mk010714fl"
ACT_DBR_2015_9848 = "REG_RBI_42am69d4f812cc124178937dfd5cfd37fe7e"
ACT_NBFC_2011 = "REG_RBI_25ky010711f"
ACT_NBFC_2015_9914 = "REG_RBI_108kyf7989c864e6f41f1be1b5326c9ba5212"
ACT_UCB_2013 = "REG_RBI_31ubm010713f"
ACT_UCB_2014 = "REG_RBI_27ubdm240614"
ACT_RRB_2014 = "REG_RBI_92my30062014fs"
ACT_AP_2014 = "REG_RBI_ap149c250614f"
ACT_UCB_AADHAAR_2014 = "REG_RBI_up50060314ra"
ACT_COVID_2021 = "REG_RBI_not144ed8cd10e7a134b159c395d06b02d8db0"
ACT_CB_2025 = "REG_RBI_169md"
ACT_SFB_2025 = "REG_RBI_200md"
ACT_PB_2025 = "REG_RBI_218md"
ACT_AIFI_2025 = "REG_RBI_335mdb36143cac69041858f40094b961ad8d1"
ACT_NBFC_2025 = "REG_RBI_361md1e2f8ea063454ad5afa1d02a1ba5aca7"
ACT_ARC_2025 = "REG_RBI_377mdc2c0b12bf5fa4716b1186cbafbaee6dc"
ACT_AIFI_AMEND_2025 = "REG_RBI_nt157bd14cba3310840b382fed88371e675ca"


@pytest.fixture(scope="module")
def tg() -> TemporalGraph:
    return TemporalGraph.from_yaml()


def test_real_graph_counts_gap_window_and_evidence_doc(tg: TemporalGraph) -> None:
    rbi_insts = [i for i in tg.instruments.values() if i.family != "statute"]
    assert len(rbi_insts) == 51
    assert len(tg.edges) == 48
    assert tg.gap_start == CORPUS_GAP_START == date(2016, 2, 25)
    assert tg.gap_end == CORPUS_GAP_END == date(2025, 11, 27)
    assert tg.snapshot_cutoff == DEFAULT_SNAPSHOT_CUTOFF == date(2026, 8, 26)
    assert set(tg.series_names) == {"banks_dbod", "nbfc_dnbs", "ucb_ubd", "rrb_rpcd"}

    sl = yaml.safe_load(SLICE_YAML.read_text(encoding="utf-8"))
    assert sl["known_gaps"][0]["period"] == ["2016-02-25", "2025-11-27"]

    assert EVIDENCE_9848.exists()
    ev_text = EVIDENCE_9848.read_text(encoding="utf-8")
    assert "9848" in ev_text and "9031" in ev_text and "8982" in ev_text and "9074" in ev_text


def test_series_edge_basis_taxonomy_and_strict_verified_rule(tg: TemporalGraph) -> None:
    for edge in tg.edges:
        assert edge.basis in ALLOWED_EDGE_BASES, f"Unknown basis {edge.basis!r} on {edge}"
        if edge.verified:
            assert edge.basis in VERIFIED_EDGE_BASES, f"Strict verified failed: {edge}"

    # 9848's cover letter names DBOD 9031 only; UCB (8982) and RPCD (9074) are applicability_scope.
    from_8982 = [e for e in tg.edges_from(ACT_UCB_2014) if e.target == ACT_DBR_2015_9848]
    from_9074 = [e for e in tg.edges_from(ACT_RRB_2014) if e.target == ACT_DBR_2015_9848]
    from_9031 = [e for e in tg.edges_from(ACT_DBOD_2014) if e.target == ACT_DBR_2015_9848]
    assert len(from_8982) == 1 and from_8982[0].verified is False and from_8982[0].basis == "applicability_scope"
    assert len(from_9074) == 1 and from_9074[0].verified is False and from_9074[0].basis == "applicability_scope"
    assert len(from_9031) == 1 and from_9031[0].verified is True and from_9031[0].basis == "cover_letter"

    # 2015 -> 2025 Direction edges use repeal_clause instead of series_convention.
    d25_consol = [
        e for e in tg.edges if e.relation == "succeeded_by_consolidation" and e.source in (ACT_DBR_2015_9848, ACT_NBFC_2015_9914)
    ]
    assert len(d25_consol) == 10
    assert all(e.basis == "repeal_clause" and e.verified is False for e in d25_consol)


def test_all_51_rbi_refs_resolve_cleanly_without_prefix_leakage(tg: TemporalGraph) -> None:
    for act_id, inst in tg.instruments.items():
        if inst.family == "statute" or not inst.rbi_ref:
            continue
        matched = {r.act_id for r in tg.resolve_act_by_ref(inst.rbi_ref)}
        assert act_id in matched, f"{act_id} missed ref {inst.rbi_ref!r}"

    # Exact prefix boundary check: RBI/2025-26/16 must not match RBI/2025-26/163.
    assert tg.resolve_act_by_ref("RBI/2025-26/16") == []
    ids_no2 = {r.act_id for r in tg.resolve_act_by_ref("DBOD.AML.BC.No.2/14.01.001/2011-12")}
    assert ACT_DBOD_2011 in ids_no2 and ACT_DBOD_2014 not in ids_no2


def test_page_date_beats_act_id_hint_and_real_handoffs(tg: TemporalGraph) -> None:
    # act_id embeds 010712 (July 1), whereas RBI page cover date is July 2, 2012.
    assert tg.current_edition("banks_dbod", "2012-07-01").act_id == ACT_DBOD_2011
    assert tg.current_edition("banks_dbod", "2012-07-02").act_id == ACT_DBOD_2012

    assert tg.status(ACT_DBOD_2014, "2015-06-30").status == "in_force"
    assert tg.status(ACT_DBOD_2014, "2015-07-01").status == "superseded"
    assert tg.status(ACT_DBR_2015_9848, "2016-02-24").status == "in_force"
    assert tg.status(ACT_DBR_2015_9848, "2016-02-25").status == "withdrawn"

    assert tg.status(ACT_COVID_2021, "2022-03-31").status == "in_force"
    assert tg.status(ACT_COVID_2021, "2022-04-01").status == "expired"


def test_historical_series_and_scope_based_2015_ucb_coverage(tg: TemporalGraph) -> None:
    assert tg.current_edition("banks_dbod", "2008-10-01").act_id == ACT_DBOD_2008
    assert tg.current_edition("banks_dbod", "2013-08-10").act_id == ACT_DBOD_2013
    assert tg.current_edition("banks_dbod", "2015-08-01").act_id == ACT_DBR_2015_9848
    assert tg.current_edition("nbfc_dnbs", "2011-10-01").act_id == ACT_NBFC_2011
    assert tg.current_edition("rrb_rpcd", "2014-09-15").act_id == ACT_RRB_2014

    assert tg.current_edition("authorised_persons", "2014-08-01").act_id == ACT_AP_2014
    assert tg.current_edition("small_finance_banks", "2026-08-26").act_id == ACT_SFB_2025
    assert tg.current_edition("payments_banks", "2026-08-26").act_id == ACT_PB_2025
    assert tg.current_edition("nbfcs", "2026-08-26").act_id == ACT_NBFC_2025
    assert tg.current_edition("asset_reconstruction_companies", "2026-08-26").act_id == ACT_ARC_2025

    # Scope-based applicability: 9848's addressees, Application paragraph, and Annex III cover
    # UCBs from 2015-07-01 even though the legacy edge 8982 -> 9848 is verified: false.
    ucb_2015 = tg.current_edition("urban_cooperative_banks", "2015-08-01")
    assert ucb_2015 is not None and ucb_2015.act_id == ACT_DBR_2015_9848


def test_9914_separates_status_verified_from_successor_verified(tg: TemporalGraph) -> None:
    st_2026 = tg.status(ACT_NBFC_2015_9914, "2026-08-26")
    assert st_2026.status == "superseded"
    assert st_2026.is_withdrawn is True
    assert st_2026.status_verified is True
    assert "withdrawn_list" in st_2026.status_basis
    assert "repeal_clause" in st_2026.status_basis
    assert st_2026.successor_verified is False
    assert "repeal_clause" in st_2026.verification_basis


def test_dpdp_commencement_yaml_has_approximate_flag_on_eighteen_months(tg: TemporalGraph) -> None:
    comm = yaml.safe_load(COMMENCEMENT_YAML.read_text(encoding="utf-8"))["commencement"]
    for act_id in (DPDP_ACT_ID, DPDP_RULES_ID):
        tr18 = next(t for t in comm[act_id]["tranches"] if t["id"] == "eighteen_months")
        assert tr18.get("approximate") is True

    prov = tg.check_dpdp_commencement(DPDP_RULES_ID, "Rule 6", "2026-08-26")
    assert prov is not None and prov.approximate is True and prov.in_force is False


def test_eligible_act_ids_pre_retrieval_sets(tg: TemporalGraph) -> None:
    assert tg.eligible_act_ids("commercial_banks", "2015-08-01") == [
        DPDP_ACT_ID,
        DPDP_RULES_ID,
        ACT_DBR_2015_9848,
    ]
    assert tg.eligible_act_ids("all_india_financial_institutions", "2026-01-15") == [
        DPDP_ACT_ID,
        DPDP_RULES_ID,
        ACT_AIFI_2025,
        ACT_AIFI_AMEND_2025,
    ]
    assert tg.eligible_act_ids("nbfcs", "2020-05-01") == [DPDP_ACT_ID, DPDP_RULES_ID]
    assert tg.eligible_act_ids("all_regulated_entities", "2022-01-15") == [
        DPDP_ACT_ID,
        DPDP_RULES_ID,
        ACT_COVID_2021,
    ]
    ucb_apr15 = tg.eligible_act_ids("urban_cooperative_banks", "2015-04-01", include_consolidated=True)
    assert ACT_UCB_2014 in ucb_apr15 and ACT_UCB_AADHAAR_2014 in ucb_apr15
    assert ACT_UCB_2013 not in ucb_apr15 and ACT_DBR_2015_9848 not in ucb_apr15
