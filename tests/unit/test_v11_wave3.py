"""Permanent V1.1 Wave 3 regression tests (V11-07, V11-08, V11-11)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Self

import pytest
from fastapi.testclient import TestClient

from regagent.agent import DeterministicExtractiveLlmClient, check_out_of_scope_query
from regagent.api import create_api_app
from regagent.config import Settings
from regagent.mcp.auth import BearerRbacTokenVerifier, issue_rbac_jwt
from regagent.mcp.server import InMemoryRegulationBackend
from regagent.retrieval.extract import (
    extract_as_of,
    extract_entities,
    extract_query_filters,
)
from regagent.retrieval.pgvector_store import (
    _SCHEMA_STMTS,
    PgVectorRegulationBackend,
    _query_tokens,
)
from regagent.temporal import DPDP_ACT_ID, DPDP_RULES_ID, TemporalGraph, check_temporal

TEST_SECRET = "v11-wave3-regression-secret-at-least-32-bytes-long!"
ACT_SBN_10808 = "REG_RBI_bank3e531d5f98a343768c4e3396654fffb5"
ACT_COVID_12213 = "REG_RBI_not144ed8cd10e7a134b159c395d06b02d8db0"
ACT_CB_2025 = "REG_RBI_169md"


def test_v11_07_temporal_cleanup_and_series_data() -> None:
    tg = TemporalGraph.from_yaml()

    # 1. 12213 & 10808 preserve `expired` status even after 2025-11-28 repeal date
    st_12213 = tg.status(ACT_COVID_12213, "2026-12-28")
    assert st_12213.status == "expired"
    st_10808 = tg.status(ACT_SBN_10808, "2018-01-01")
    assert st_10808.status == "expired"

    # 2. current_edition follows succeeded_by_consolidation when requested
    ed = tg.current_edition("banks_dbod", "2025-12-01", follow_consolidation=True)
    assert ed is not None and ed.act_id == ACT_CB_2025

    # 3. Pre-2023 eligible_act_ids exclude DPDP; 2024 includes Act only; 2025-11-13+ includes both
    assert DPDP_ACT_ID not in tg.eligible_act_ids("commercial_banks", "2015-08-01")
    assert DPDP_RULES_ID not in tg.eligible_act_ids("commercial_banks", "2015-08-01")
    acts_2024 = tg.eligible_act_ids("commercial_banks", "2024-06-01")
    assert DPDP_ACT_ID in acts_2024 and DPDP_RULES_ID not in acts_2024

    # 4. unverified_edges honestly includes repeal_clause edges
    res = check_temporal(
        "What is the Small Account balance cap?",
        as_of="2026-12-28",
        today="2026-12-28",
        entity="commercial_banks",
        chunks=[{"act_id": ACT_CB_2025, "section_path": "Section 28", "body": "KYC"}],
        graph=tg,
    )
    assert any(e.basis == "repeal_clause" for e in res.unverified_edges)

    # 5. series.yaml 7367 typo fixed
    yaml_text = Path("knowledge/series.yaml").read_text(encoding="utf-8")
    assert "up to June 30, 2012" in yaml_text
    assert "up to June 30, 2013" not in yaml_text


def test_v11_07_extract_acronyms_dates_titles_and_hindi() -> None:
    # Case-sensitive short acronyms avoid false positives on "arc"/"lab"/"pb"
    assert extract_entities("arc of a circle and lab testing") == []
    assert extract_entities("Rules for ARCs, LABs, and PBs") == [
        "payments_banks",
        "local_area_banks",
        "asset_reconstruction_companies",
    ]
    assert "urban_cooperative_banks" in extract_entities("Primary (Urban) Co-operative Banks KYC")
    assert extract_entities("वाणिज्यिक बैंकों के लिए केवाईसी नियम") == ["commercial_banks"]

    # DPDP topic markers
    assert extract_query_filters("Data Protection Board registration?").mentions_dpdp is True
    assert extract_query_filters("Consent Manager duties?").mentions_dpdp is True

    # Parenthetical edition titles do not time-travel as_of
    assert extract_as_of("Under Commercial Banks Directions (Updated as on December 29, 2025), what applies?") is None
    assert extract_as_of("What applied on 15/08/2014?") == "2014-08-15"
    assert extract_as_of("What applied in FY 2025-26?") == "2026-03-31"
    assert extract_as_of("What applied in 2014?") == "2014-07-01"
    assert extract_as_of("What applied before 2016?") == "2015-12-31"
    assert extract_as_of("Is the 2014 Master Circular still in force today?") is None


def test_v11_08_pgvector_tokenizer_ddl_bm25_meta_and_qwen3_422() -> None:
    toks = _query_tokens("RBI/2025-26/16 Section 41(1)(a) KYC updation")
    assert "rbi20252616" in toks
    assert "section411a" in toks

    # Schema DDL indexes title + section_path alongside ctx_line + body
    chunks_ddl = _SCHEMA_STMTS[1]
    assert "coalesce(title, '')" in chunks_ddl
    assert "coalesce(section_path, '')" in chunks_ddl

    # Empty regagent_bm25_meta fails fast instead of returning silent 0 hits
    class _EmptyMetaConn:
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def execute(self, sql: str, _params: Any = None) -> Any:
            class _Cur:
                def fetchall(self) -> list[Any]:
                    return []

                def fetchone(self) -> None:
                    return None

            return _Cur()

    class _EmptyPool:
        def connection(self) -> _EmptyMetaConn:
            return _EmptyMetaConn()

    pgb = PgVectorRegulationBackend(pool=_EmptyPool(), settings=Settings(postgres_dsn=""))
    with pytest.raises(RuntimeError, match="regagent_bm25_meta"):
        pgb._run_bm25("KYC periodic", {"min_role": ["analyst"]}, 5)

    with pytest.raises(ValueError, match="not supported on the pgvector backend"):
        pgb.search_public("KYC", filters={}, k=5, mode="dense_qwen3", temporal_graph=None, entity=None, as_of="2026-12-28")

    # HTTP 422 when API runs with retrieval_backend='pgvector' and Qwen3 mode
    app = create_api_app(
        backend=InMemoryRegulationBackend([], []),
        verifier=BearerRbacTokenVerifier(jwt_secret=TEST_SECRET, require_configured=True),
        llm_client=DeterministicExtractiveLlmClient(),
        settings=Settings(postgres_dsn="", mcp_jwt_secret=TEST_SECRET, retrieval_backend="pgvector"),
    )
    tok = issue_rbac_jwt(subject="alice", role="analyst", secret=TEST_SECRET)
    with TestClient(app, base_url="http://127.0.0.1") as tc:
        r_d = tc.post("/v1/query", headers={"Authorization": f"Bearer {tok}"}, json={"query": "KYC", "mode": "dense_qwen3"})
        r_h = tc.post("/v1/query", headers={"Authorization": f"Bearer {tok}"}, json={"query": "KYC", "mode": "hybrid_qwen3"})
    assert r_d.status_code == 422
    assert r_h.status_code == 422


def test_v11_11_oos_hybrid_kyc_and_ui_fixes() -> None:
    # Hybrid KYC questions referencing cross-statute regulators pass through
    assert check_out_of_scope_query("Companies Act requirements for NBFC KYC") is None
    assert check_out_of_scope_query("FEMA Authorised Persons KYC documentation") is None
    assert check_out_of_scope_query("SEBI CKYCR onboarding rules") is None
    # Pure out-of-scope domains still refuse fast
    assert check_out_of_scope_query("What is the LRS limit under FEMA?") is not None
    assert check_out_of_scope_query("What is the SEBI rule on mutual funds?") is not None
    assert check_out_of_scope_query("What are crypto trading rules?") is not None

    # Smoke-verify key AUD-20 UI fixes in index.html
    html = Path("src/regagent/api/static/index.html").read_text(encoding="utf-8")
    assert 'fetch("/ready")' in html
    assert 'id="signOutBtn"' in html
    assert 'id="followUpToggle"' in html
    assert 'id="auditLimit"' in html
    assert 'max="25"' in html
    assert "AbortController" in html
    assert "TextDecoder" in html
    assert "res.status !== 409" in html
    assert "unique /" in html
