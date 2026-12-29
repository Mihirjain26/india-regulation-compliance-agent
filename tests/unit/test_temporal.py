from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from regagent.schemas import GoldenQuery
from regagent.temporal import (
    DPDP_ACT_ID,
    DPDP_RULES_ID,
    CommencementTranche,
    InstrumentRecord,
    TemporalEdge,
    TemporalGraph,
    check_temporal,
    exclude_superseded_chunks,
    parse_as_of,
)
from regagent.temporal.graph import today_ist

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_PATH = REPO_ROOT / "eval" / "golden" / "golden_v1.jsonl"
FIXED_TODAY = date(2026, 12, 12)

ACT_DBOD_2013 = "REG_RBI_94cf010713fl"
ACT_DBOD_2014 = "REG_RBI_70mk010714fl"
ACT_DBR_2015_9848 = "REG_RBI_42am69d4f812cc124178937dfd5cfd37fe7e"
ACT_NBFC_2015_9914 = "REG_RBI_108kyf7989c864e6f41f1be1b5326c9ba5212"
ACT_UCB_2014 = "REG_RBI_27ubdm240614"
ACT_UCB_AADHAAR_2014 = "REG_RBI_up50060314ra"
ACT_COVID_2021 = "REG_RBI_not144ed8cd10e7a134b159c395d06b02d8db0"
ACT_SBN_2016 = "REG_RBI_bank3e531d5f98a343768c4e3396654fffb5"
ACT_CB_2025 = "REG_RBI_169md"
ACT_NBFC_2025 = "REG_RBI_361md1e2f8ea063454ad5afa1d02a1ba5aca7"

ITEMS = [
    GoldenQuery.model_validate(json.loads(line))
    for line in GOLDEN_PATH.read_text(encoding="utf-8").splitlines()
    if line.strip()
]
TEMPORAL = [q for q in ITEMS if q.expected != "clarify" and q.type not in ("unanswerable", "injection")]


@pytest.fixture(scope="module")
def tg() -> TemporalGraph:
    return TemporalGraph.from_yaml()


@pytest.fixture
def mini_tg() -> TemporalGraph:
    """Small synthetic graph (3 editions + 1 expired circular + 1 gap) for logic tests."""
    ed1 = InstrumentRecord(
        act_id="ED_2014",
        title="Master Circular 2014",
        family="edition",
        series="test_series",
        entity_types=("commercial_banks",),
        effective_date=date(2014, 7, 1),
        rbi_ref="TEST.MC.2014/1",
        rbi_id=9001,
    )
    ed2 = InstrumentRecord(
        act_id="ED_2015",
        title="Master Circular 2015",
        family="edition",
        series="test_series",
        entity_types=("commercial_banks",),
        effective_date=date(2015, 7, 1),
        rbi_ref="TEST.MC.2015/2",
        rbi_id=9002,
    )
    covid = InstrumentRecord(
        act_id="CIR_EXPIRE",
        title="Temporary Relief Circular",
        family="interim_circular",
        series="gap_2016_2025",
        entity_types=("all_regulated_entities",),
        effective_date=date(2021, 12, 30),
        valid_until=date(2022, 3, 31),
        rbi_ref="TEST.RELIEF.2021/74",
    )
    ed3 = InstrumentRecord(
        act_id="DIR_2025",
        title="Directions 2025",
        family="direction_2025",
        series="directions_2025",
        entity_types=("commercial_banks",),
        effective_date=date(2025, 11, 28),
        rbi_ref="RBI/2025-26/99",
    )
    stat = InstrumentRecord(
        act_id=DPDP_RULES_ID,
        title="DPDP Rules",
        family="statute",
        series="dpdp",
        entity_types=("all_regulated_entities",),
        effective_date=date(2025, 11, 13),
    )
    tranches = {
        DPDP_RULES_ID: (
            CommencementTranche(
                act_id=DPDP_RULES_ID,
                tranche_id="immediate",
                effective_date=date(2025, 11, 13),
                notification_ref="G.S.R. 846(E)",
                description="Immediate",
                targets=("Rule 1", "Rule 2"),
                approximate=False,
            ),
            CommencementTranche(
                act_id=DPDP_RULES_ID,
                tranche_id="eighteen_months",
                effective_date=date(2027, 5, 13),
                notification_ref="G.S.R. 846(E)",
                description="Substantive",
                targets=("Rule 6", "Rule 7"),
                approximate=True,
            ),
        )
    }
    edges = (
        TemporalEdge(
            source="ED_2014",
            target="ED_2015",
            relation="superseded_by",
            basis="cover_letter",
            verified=True,
        ),
        TemporalEdge(
            source="ED_2015",
            target="DIR_2025",
            relation="succeeded_by_consolidation",
            basis="repeal_clause",
            verified=False,
        ),
    )
    return TemporalGraph(
        instruments={r.act_id: r for r in (ed1, ed2, covid, ed3, stat)},
        series_editions={"test_series": (ed1, ed2)},
        edges=edges,
        tranches_by_act=tranches,
        gap_window=(date(2016, 2, 25), date(2025, 11, 27)),
        snapshot_cutoff=date(2026, 8, 26),
    )


def test_parse_as_of_uses_default_or_today_not_frozen_snapshot() -> None:
    assert parse_as_of("2025-11-28") == date(2025, 11, 28)
    assert parse_as_of(None, default=date(2027, 6, 1)) == date(2027, 6, 1)
    assert parse_as_of("", default=date(2027, 6, 1)) == date(2027, 6, 1)
    assert parse_as_of(None) == today_ist()


def test_synthetic_boundaries_handoff_gap_and_expiry(mini_tg: TemporalGraph) -> None:
    assert mini_tg.current_edition("test_series", "2015-06-30").act_id == "ED_2014"
    assert mini_tg.current_edition("test_series", "2015-07-01").act_id == "ED_2015"
    assert mini_tg.status("ED_2014", "2015-06-30").status == "in_force"
    assert mini_tg.status("ED_2014", "2015-07-01").status == "superseded"

    # Gap starts 2016-02-25: Feb 24 stays in_force, Feb 25 becomes withdrawn.
    assert mini_tg.status("ED_2015", "2016-02-24").status == "in_force"
    assert mini_tg.status("ED_2015", "2016-02-25").status == "withdrawn"
    assert mini_tg.status("ED_2015", "2016-02-25").status_verified is True
    assert mini_tg.status("ED_2015", "2026-08-26").successor_verified is False

    # Valid-until sunset boundary stays `expired` even after 2025 Directions repeal date (V11-07 / AUD-16).
    assert mini_tg.status("CIR_EXPIRE", "2022-03-31").status == "in_force"
    assert mini_tg.status("CIR_EXPIRE", "2022-04-01").status == "expired"
    assert mini_tg.status("CIR_EXPIRE", "2026-08-26").status == "expired"

    kept, exc_sup, exc_fut = exclude_superseded_chunks(
        [
            {"act_id": "ED_2014"},
            {"act_id": "ED_2015"},
            {"act_id": "CIR_EXPIRE"},
            {"act_id": "DIR_2025"},
        ],
        as_of="2015-08-01",
        graph=mini_tg,
    )
    assert [h["act_id"] for h in kept] == ["ED_2015"]
    assert exc_sup == ("ED_2014",)
    assert exc_fut == ("CIR_EXPIRE", "DIR_2025")

    kept_exp, exc_exp, _ = exclude_superseded_chunks(
        [{"act_id": "CIR_EXPIRE"}],
        as_of="2022-04-01",
        graph=mini_tg,
    )
    assert kept_exp == [] and exc_exp == ("CIR_EXPIRE",)


@pytest.mark.parametrize(
    ("act_id", "as_of", "expected_status", "status_ver", "succ_ver"),
    [
        (ACT_DBOD_2014, "2014-06-30", "not_yet_issued", True, True),
        (ACT_DBOD_2014, "2015-01-01", "in_force", True, True),
        (ACT_DBOD_2014, "2015-08-01", "superseded", True, True),
        (ACT_DBR_2015_9848, "2015-08-01", "in_force", True, True),
        (ACT_DBR_2015_9848, "2016-02-24", "in_force", True, True),
        (ACT_DBR_2015_9848, "2016-02-25", "withdrawn", True, False),
        (ACT_NBFC_2015_9914, "2026-08-26", "superseded", True, False),
        (ACT_UCB_AADHAAR_2014, "2014-04-01", "in_force", True, True),
        (ACT_UCB_AADHAAR_2014, "2015-04-01", "consolidated", False, False),
        (ACT_UCB_AADHAAR_2014, "2020-05-01", "withdrawn", True, False),
        (ACT_UCB_AADHAAR_2014, "2026-08-26", "superseded", True, False),
        (ACT_COVID_2021, "2022-03-31", "in_force", True, True),
        (ACT_COVID_2021, "2022-04-01", "expired", True, False),
        (ACT_COVID_2021, "2026-08-26", "expired", True, False),
        ("UNKNOWN_ACT_ID", "2026-08-26", "unknown", False, False),
    ],
)
def test_status_lifecycle_parametrized(
    tg: TemporalGraph,
    act_id: str,
    as_of: str,
    expected_status: str,
    status_ver: bool,
    succ_ver: bool,
) -> None:
    st = tg.status(act_id, as_of)
    assert st.status == expected_status
    assert st.status_verified is status_ver
    assert st.successor_verified is succ_ver


def test_clock_injection_beyond_snapshot_future_and_staleness_note(mini_tg: TemporalGraph) -> None:
    # Undated query after May 2027 defaults to today (no not_yet_effective, no beyond_snapshot).
    post_comm = date(2027, 6, 1)
    undated = check_temporal(
        "What does Rule 6 of the DPDP Rules require?",
        today=post_comm,
        chunks=[{"act_id": DPDP_RULES_ID, "section_path": "Rule 6"}],
        graph=mini_tg,
    )
    assert undated.as_of == post_comm
    assert undated.snapshot_date == date(2026, 8, 26)
    assert undated.flags == ()
    assert undated.staleness_note is not None

    # Explicit post-snapshot date on or before today raises beyond_snapshot only.
    res_beyond = check_temporal(
        "What does KYC rule say?",
        as_of="2026-12-01",
        today=date(2026, 12, 12),
        chunks=[{"act_id": "DIR_2025", "section_path": "Section 10"}],
        graph=mini_tg,
    )
    assert res_beyond.flags == ("beyond_snapshot",)
    assert res_beyond.staleness_note is None

    # Explicit date strictly after today raises future_as_of only (non-overlapping).
    res_future = check_temporal(
        "As of June 1, 2027, what safeguards apply under Rule 6?",
        as_of="2027-06-01",
        today=date(2026, 12, 12),
        chunks=[{"act_id": DPDP_RULES_ID, "section_path": "Rule 6"}],
        graph=mini_tg,
    )
    assert res_future.flags == ("future_as_of",)


def test_dpdp_day_boundary_plus_minus_one_week(tg: TemporalGraph) -> None:
    # Sources vary by a day around May 13/14, 2027; validate +/- 1 week cleanly.
    pre_wk = check_temporal(
        "Under Rule 6 of DPDP Rules, what access logs apply?",
        as_of="2027-05-06",
        today=date(2026, 12, 12),
        chunks=[{"act_id": DPDP_RULES_ID, "section_path": "Rule 6"}],
        graph=tg,
    )
    assert "not_yet_effective" in pre_wk.flags
    assert pre_wk.dpdp_provisions[0].approximate is True

    post_wk = check_temporal(
        "Under Rule 6 of DPDP Rules, what access logs apply?",
        as_of="2027-05-20",
        today=date(2026, 12, 12),
        chunks=[{"act_id": DPDP_RULES_ID, "section_path": "Rule 6"}],
        graph=tg,
    )
    assert "not_yet_effective" not in post_wk.flags


def test_negative_controls_and_dated_citations(tg: TemporalGraph) -> None:
    res_cur = check_temporal(
        "What is the Small Account balance cap at a commercial bank?",
        as_of="2026-08-26",
        today=FIXED_TODAY,
        entity="commercial_banks",
        chunks=[{"act_id": ACT_CB_2025, "section_path": "Section 28"}],
        graph=tg,
    )
    assert res_cur.flags == ()

    res_hist_valid = check_temporal(
        "Under DBOD.AML.BC.No.22/14.01.001/2014-15, how long must records be kept?",
        as_of="2014-09-01",
        today=FIXED_TODAY,
        entity="commercial_banks",
        graph=tg,
    )
    assert "stale_source" not in res_hist_valid.flags
    assert res_hist_valid.flags == ()

    res_dated = check_temporal(
        "What did the circular dated September 17, 2013 approve for UCBs?",
        today=date(2026, 8, 26),
        entity="urban_cooperative_banks",
        graph=tg,
    )
    assert res_dated.as_of == date(2026, 8, 26)


def test_gap_01_mixed_candidate_pool_refuses_and_covid_expiry(tg: TemporalGraph) -> None:
    mixed_pool = [
        {"act_id": ACT_DBR_2015_9848, "section_path": "Section 2"},
        {"act_id": ACT_CB_2025, "section_path": "Section 27"},
        {"act_id": ACT_SBN_2016, "section_path": "Section 1"},
    ]
    res_gap = check_temporal(
        "Under the May 29, 2019 Aadhaar OVD amendment to the 2016 KYC Master Direction, "
        "how were commercial banks required to handle Aadhaar numbers as of June 15, 2019?",
        as_of="2019-06-15",
        today=FIXED_TODAY,
        entity="commercial_banks",
        chunks=mixed_pool,
        graph=tg,
    )
    assert res_gap.recommended_verdict == "refuse"
    assert "corpus_gap" in res_gap.flags

    # On 2022-03-31 Covid circular is still active; on 2022-04-01 it is expired and excluded.
    res_mar31 = check_temporal(
        "Can a lender rely on DOR.AML.REC.74/14.01.001/2021-22 as of 2022-03-31?",
        as_of="2022-03-31",
        today=FIXED_TODAY,
        entity="all_regulated_entities",
        chunks=[{"act_id": ACT_COVID_2021, "section_path": "Section 2"}],
        graph=tg,
    )
    assert res_mar31.recommended_verdict == "answer" and len(res_mar31.kept_chunks) == 1

    res_apr01 = check_temporal(
        "Can a lender rely on DOR.AML.REC.74/14.01.001/2021-22 as of 2022-04-01?",
        as_of="2022-04-01",
        today=FIXED_TODAY,
        entity="all_regulated_entities",
        chunks=[{"act_id": ACT_COVID_2021, "section_path": "Section 2"}],
        graph=tg,
    )
    assert res_apr01.kept_chunks == ()
    assert ACT_COVID_2021 in res_apr01.excluded_superseded_ids
    assert "stale_source" in res_apr01.flags and "corpus_gap" in res_apr01.flags


def test_natural_language_dates_and_month_end_rule(tg: TemporalGraph) -> None:
    res_aug = check_temporal(
        "In August 2013, how often did commercial banks refresh KYC?",
        today=FIXED_TODAY,
        entity="commercial_banks",
        graph=tg,
    )
    # Month-only expressions resolve to end of month so the July 1 annual MC is cleanly in force.
    assert res_aug.as_of == date(2013, 8, 31)
    assert res_aug.active_edition is not None and res_aug.active_edition.act_id == ACT_DBOD_2013

    res_jun = check_temporal(
        "As of June 1, 2027, what children-data rules apply under Rule 10 of DPDP Rules?",
        today=FIXED_TODAY,
        chunks=[{"act_id": DPDP_RULES_ID, "section_path": "Rule 10"}],
        graph=tg,
    )
    assert res_jun.as_of == date(2027, 6, 1)
    assert res_jun.flags == ("future_as_of",)


def test_unverified_edges_excludes_repeal_clause_keeps_series_convention(tg: TemporalGraph) -> None:
    # NBFC 9914 still exposes incoming unverified series_convention MC edges.
    res_nbfc = check_temporal(
        "Is the July 1, 2015 NBFC KYC Master Circular still active?",
        as_of="2026-08-26",
        today=FIXED_TODAY,
        entity="nbfcs",
        graph=tg,
    )
    assert any(e.basis == "series_convention" for e in res_nbfc.unverified_edges)
    # V11-07 / AUD-16: unverified repeal_clause edges are now reported honestly too.
    assert any(e.basis == "repeal_clause" for e in res_nbfc.unverified_edges)

    # V11-07 / AUD-16: Current 2025 Direction now honestly reports its incoming unverified repeal_clause edges.
    res_cb_2026 = check_temporal(
        "What is the Small Account balance cap?",
        as_of="2026-08-26",
        today=FIXED_TODAY,
        entity="commercial_banks",
        chunks=[{"act_id": ACT_CB_2025, "section_path": "Section 28"}],
        graph=tg,
    )
    assert res_cb_2026.unverified_edges
    assert all(e.basis == "repeal_clause" and not e.verified for e in res_cb_2026.unverified_edges)

    # DBOD 9031 inforce on 2015-01-01 uses cover_letter verified lineage (`8179 -> 9031 -> 9848`) -> 0 unverified edges.
    res_dbod14 = check_temporal(
        "Is DBOD.AML.BC.No.22/14.01.001/2014-15 active?",
        as_of="2015-01-01",
        today=FIXED_TODAY,
        entity="commercial_banks",
        graph=tg,
    )
    assert res_dbod14.unverified_edges == ()

    # Citing 9848 surfaces its incoming applicability_scope edges (8982/9074 -> 9848), never repeal_clause.
    res_dbr15 = check_temporal(
        "Is RBI/2015-16/42 DBR.AML.BC.No.15/14.01.001/2015-16 active in 2026?",
        as_of="2026-08-26",
        today=FIXED_TODAY,
        entity="commercial_banks",
        chunks=[{"act_id": ACT_CB_2025, "section_path": "Section 80", "body": "stand repealed"}],
        graph=tg,
    )
    assert res_dbr15.unverified_edges
    # V11-07 / AUD-16: citing 9848 now surfaces both applicability_scope and unverified repeal_clause edges.
    assert {e.basis for e in res_dbr15.unverified_edges} == {"applicability_scope", "repeal_clause"}


@pytest.mark.parametrize(
    ("query", "as_of", "entity", "chunks", "expected_flags", "expected_verdict"),
    [
        # 1. Paraphrased stale circular via RBI/2015-16/42 short ref.
        (
            "Does RBI/2015-16/42 still let commercial banks retain records under its 2015 rules today?",
            "2026-08-26",
            "commercial_banks",
            (),
            {"stale_source", "superseded"},
            None,
        ),
        # 2. Current 2025 NBFC chunk mentioning 2023/2015 years in text without as_of qualifier.
        (
            "For NBFCs under PMLA Rules and DPDP Rules, 2025 definitions Rule 2, is consent manager live today?",
            None,
            "nbfcs",
            [{"act_id": ACT_NBFC_2025, "section_path": "Section 10"}, {"act_id": DPDP_RULES_ID, "section_path": "Rule 2"}],
            set(),
            None,
        ),
        # 3. Unlisted entity (e.g. fintech_lender) handles cleanly without crashing.
        (
            "What KYC rules apply to an unlisted entity type in 2026?",
            "2026-08-26",
            "fintech_lender",
            (),
            set(),
            None,
        ),
        # 4. Immediate vs one-year DPDP tranche on 2026-12-01 (one_year IS active after Nov 13, 2026!).
        (
            "Are Consent Manager duties under Rule 4 in force as of 2026-12-01?",
            "2026-12-01",
            "all_regulated_entities",
            [{"act_id": DPDP_RULES_ID, "section_path": "Rule 4"}],
            {"beyond_snapshot"},
            None,
        ),
        # 5. Same one-year Consent Manager Rule 4 before 2026-11-13 -> not_yet_effective.
        (
            "Are Consent Manager duties under Rule 4 in force as of 2026-10-01?",
            "2026-10-01",
            "all_regulated_entities",
            [{"act_id": DPDP_RULES_ID, "section_path": "Rule 4"}],
            {"beyond_snapshot", "not_yet_effective"},
            None,
        ),
        # 6. Pre-gap Jan 15, 2016 must NOT trigger corpus_gap (2015 MC stayed live through Feb 24).
        (
            "As of 2016-01-15, how long did commercial banks retain customer identity records?",
            "2016-01-15",
            "commercial_banks",
            [{"act_id": ACT_DBR_2015_9848, "section_path": "Section 2"}],
            set(),
            None,
        ),
        # 7. Exact gap start 2016-02-25 refuses.
        (
            "As of 2016-02-25, what KYC amendment applied to NBFCs?",
            "2016-02-25",
            "nbfcs",
            (),
            {"corpus_gap"},
            "refuse",
        ),
        # 8. DPDP Section 11 inferred from query text on 2026-08-26 without chunks.
        (
            "Under Section 11 of the DPDP Act 2023 as of August 26, 2026, what summary right applies?",
            None,
            "all_regulated_entities",
            (),
            {"not_yet_effective"},
            None,
        ),
    ],
)
def test_adversarial_unseen_queries(
    tg: TemporalGraph,
    query: str,
    as_of: str | None,
    entity: str | None,
    chunks: list[dict[str, str]] | tuple[()],
    expected_flags: set[str],
    expected_verdict: str | None,
) -> None:
    res = check_temporal(
        query,
        as_of=as_of,
        today=FIXED_TODAY,
        entity=entity,
        chunks=chunks,
        graph=tg,
    )
    assert set(res.flags) == expected_flags
    if expected_verdict is not None:
        assert res.recommended_verdict == expected_verdict


@pytest.mark.parametrize("q", TEMPORAL, ids=lambda q: q.id)
def test_golden_flags(q: GoldenQuery, tg: TemporalGraph) -> None:
    chunks = [{"act_id": g.act_id, "section_path": g.section_path} for g in q.gold]
    res = check_temporal(
        q.query,
        as_of=q.as_of,
        today=FIXED_TODAY,
        entity=q.entity,
        chunks=chunks,
        graph=tg,
    )
    assert set(res.flags) == {f for f in q.expected_flags if f != "entity_scoped"}
    if q.type == "gap_2016_2025":
        assert res.recommended_verdict == q.expected


def test_tmp_04_pre_filter_act_id_set_excludes_older_dbod_editions(tg: TemporalGraph) -> None:
    acts = tg.eligible_act_ids("commercial_banks", "2015-08-01")
    assert ACT_DBR_2015_9848 in acts
    assert ACT_DBOD_2013 not in acts
    assert ACT_DBOD_2014 not in acts
    # V11-07 / AUD-13: DPDP instruments did not exist in 2015.
    assert DPDP_ACT_ID not in acts and DPDP_RULES_ID not in acts
