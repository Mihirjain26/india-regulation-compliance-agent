from __future__ import annotations

from regagent.retrieval.extract import (
    extract_as_of,
    extract_entities,
    extract_query_filters,
)


def test_extract_entities_distinguishes_specific_bank_types() -> None:
    assert extract_entities("What is the Small Account cap for a commercial bank?") == ["commercial_banks"]
    assert extract_entities("What rules apply to a Payments Bank?") == ["payments_banks"]
    assert extract_entities("Do NBFCs need periodic KYC updates?") == ["nbfcs"]
    assert extract_entities("What applies to an Urban Co-op Bank (UCB)?") == ["urban_cooperative_banks"]
    assert extract_entities("Which rules cover Rural Co-operative Banks?") == ["rural_cooperative_banks"]
    assert extract_entities("What about Local Area Banks and Small Finance Banks?") == [
        "small_finance_banks",
        "local_area_banks",
    ]
    assert extract_entities("What must ARCs and AIFIs do for V-CIP?") == [
        "all_india_financial_institutions",
        "asset_reconstruction_companies",
    ]


def test_extract_entities_leaves_generic_institution_unfiltered() -> None:
    assert extract_entities("Where must a regulated lender store V-CIP recordings?") == []
    params = extract_query_filters("Where must a regulated lender store V-CIP recordings?")
    assert "entity_type" not in (params.filters or {})


def test_extract_as_of_handles_dates_and_avoids_statute_title_years() -> None:
    assert extract_as_of("Which rule applied as of August 1, 2015?") == "2015-08-01"
    assert extract_as_of("What applied on 2014-05-10?") == "2014-05-10"
    assert extract_as_of("What was required in June 2019?") == "2019-06-30"
    assert extract_as_of("What applies as of June 1, 2027 (post-May 2027 commencement)?") == "2027-06-01"
    assert extract_as_of("What applies as of 2027?", today="2026-12-12") == "2027-12-31"
    assert extract_as_of("What applies in 2027?", today="2027-01-02") == "2027-01-02"
    assert extract_as_of("What rules were in force in 2025?", today="2026-12-12") == "2025-12-31"
    # Bare title references like "DPDP Rules, 2025" or historical inception clauses ("since ...") must not override as_of.
    assert extract_as_of("Under Rule 6 of the DPDP Rules, 2025, what safeguards apply?") is None
    assert extract_as_of("Is the 2014 Master Circular still in force today?") is None
    assert extract_as_of("Since September 15, 2018, whose name appears on demand drafts?") is None


def test_extract_query_filters_combines_entity_dpdp_and_temporal() -> None:
    p_bank = extract_query_filters("For a commercial bank under Rule 7 of DPDP Rules, 2025?")
    assert p_bank.entities == ["commercial_banks"]
    assert p_bank.mentions_dpdp is True
    assert p_bank.filters == {
        "entity_type": ["commercial_banks", "all_regulated_entities"],
        "exclude_statuses": ["withdrawn"],
    }

    p_hist = extract_query_filters("For RRBs in force on July 1, 2014, what documents were needed?")
    assert p_hist.entities == ["regional_rural_banks"]
    assert p_hist.as_of == "2014-07-01"
    assert p_hist.filters == {
        "entity_type": ["regional_rural_banks", "all_regulated_entities"],
        "edition_date_lte": "2014-07-01T23:59:59Z",
    }
