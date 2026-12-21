"""Live Docker integration tests (Qdrant + PostgreSQL) for Phase 5b agent and FastAPI RBAC."""
from __future__ import annotations

import uuid
from datetime import date

import psycopg
import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from regagent.agent import (
    DeterministicExtractiveLlmClient,
    build_compliance_graph,
    resume_agent_query,
    run_agent_query,
)
from regagent.api import create_api_app
from regagent.config import Settings
from regagent.guardrails import PiiGuard, SafeSinkDispatcher
from regagent.mcp.auth import BearerRbacTokenVerifier, CallerRbacContext, issue_rbac_jwt
from regagent.mcp.server import QdrantRegulationBackend
from regagent.persistence import PostgresLedgerSink, open_checkpointer

TEST_TODAY = date(2026, 12, 18)
LIVE_TEST_JWT_SECRET = "phase5b-live-integration-secret-32-bytes-minimum!"
DEFAULT_TEST_PG_DSN = "postgresql://regagent:regagent@127.0.0.1:5432/regagent"


def _resolve_live_prereqs() -> tuple[Settings, str]:
    cfg = Settings()
    try:
        qc = QdrantClient(url=cfg.qdrant_url, timeout=2.5)
        cols = {c.name for c in qc.get_collections().collections}
    except Exception as exc:  # noqa: BLE001 - skip gracefully if Docker Qdrant is down
        pytest.skip(f"Docker Qdrant unavailable at {cfg.qdrant_url}: {exc}")

    if "regagent_kyc_v1_ctx_body" not in cols:
        pytest.skip("Required collection regagent_kyc_v1_ctx_body not indexed in Qdrant.")

    pg_dsn = cfg.postgres_dsn.strip() or DEFAULT_TEST_PG_DSN
    try:
        with psycopg.connect(pg_dsn, connect_timeout=2) as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception as exc:  # noqa: BLE001 - skip gracefully if Docker Postgres is down
        pytest.skip(f"Docker PostgreSQL unavailable at loopback port 5432: {exc}")

    live_cfg = cfg.model_copy(
        update={
            "postgres_dsn": pg_dsn,
            "pii_audit_hmac_key": cfg.pii_audit_hmac_key or "phase5b-live-hmac-key-32-bytes-min!",
        }
    )
    return live_cfg, pg_dsn


@pytest.mark.integration
def test_live_postgres_hitl_checkpoint_resume_across_graph_restarts() -> None:
    """Pause HITL checkpoint in PostgresSaver, tear down graph/pool, and resume on a fresh instance."""
    live_cfg, pg_dsn = _resolve_live_prereqs()
    thread_id = f"live-hitl-{uuid.uuid4()}"
    guard = PiiGuard(audit_hmac_key=live_cfg.pii_audit_hmac_key)
    backend = QdrantRegulationBackend(settings=live_cfg)
    analyst_ctx = CallerRbacContext(
        subject="live_analyst_1",
        role="analyst",
        allowed_roles=("analyst",),
        scopes=("read",),
    )

    try:
        # Graph instance 1 pauses on clr_05 ambiguity
        with open_checkpointer(pg_dsn) as saver1:
            ledger1 = PostgresLedgerSink(pg_dsn, guard=guard, setup_schema=True)
            try:
                sinks1 = SafeSinkDispatcher(
                    guard=guard,
                    llm_client=DeterministicExtractiveLlmClient(),
                    ledger=ledger1,
                )
                graph1 = build_compliance_graph(
                    backend=backend,
                    guard=guard,
                    sinks=sinks1,
                    llm_client=DeterministicExtractiveLlmClient(),
                    checkpointer=saver1,
                    settings=live_cfg,
                    today=TEST_TODAY,
                )
                paused = run_agent_query(
                    graph1,
                    caller_ctx=analyst_ctx,
                    query="What is the maximum balance and aggregate credit limit for Aadhaar OTP-based e-KYC accounts?",
                    thread_id=thread_id,
                    mode="hybrid",
                    k=5,
                )
                assert paused.get("__interrupt__")
            finally:
                ledger1.close()

        # Graph instance 2 loads the saved checkpoint solely from PostgreSQL and finishes
        with open_checkpointer(pg_dsn) as saver2:
            ledger2 = PostgresLedgerSink(pg_dsn, guard=guard, setup_schema=True)
            try:
                sinks2 = SafeSinkDispatcher(
                    guard=guard,
                    llm_client=DeterministicExtractiveLlmClient(),
                    ledger=ledger2,
                )
                graph2 = build_compliance_graph(
                    backend=backend,
                    guard=guard,
                    sinks=sinks2,
                    llm_client=DeterministicExtractiveLlmClient(),
                    checkpointer=saver2,
                    settings=live_cfg,
                    today=TEST_TODAY,
                )
                resumed = resume_agent_query(
                    graph2,
                    caller_ctx=analyst_ctx,
                    thread_id=thread_id,
                    resume_value="payments_banks",
                )
                assert "__interrupt__" not in resumed or not resumed["__interrupt__"]
                assert resumed["verdict"] == "answer"
                assert any(c["act_id"] == "REG_RBI_218md" for c in resumed["citations"])
                entries = ledger2.query_entries(thread_id=thread_id, limit=5)
                assert entries and entries[0]["verdict"] == "answer"
            finally:
                ledger2.close()
    finally:
        with psycopg.connect(pg_dsn) as conn:
            conn.execute("DELETE FROM regagent_audit_ledger WHERE thread_id = %s", (thread_id,))


@pytest.mark.integration
def test_live_qdrant_fixes_kd06_and_stl02_open_retrieval_failures() -> None:
    """Phase 5b router resolves FM-19 (`kd_06`) and FM-18 (`stl_02`) against real Qdrant index."""
    live_cfg, _pg_dsn = _resolve_live_prereqs()
    backend = QdrantRegulationBackend(settings=live_cfg)
    graph = build_compliance_graph(
        backend=backend,
        llm_client=DeterministicExtractiveLlmClient(),
        settings=live_cfg,
        today=TEST_TODAY,
    )
    analyst_ctx = CallerRbacContext(
        subject="live_eval_analyst",
        role="analyst",
        allowed_roles=("analyst",),
        scopes=("read",),
    )

    # 1. FM-19 (`kd_06`): multi-hop split pulls BOTH RBI KYC Sec 41 & DPDP Act Sec 12 into k=5
    kd06 = run_agent_query(
        graph,
        caller_ctx=analyst_ctx,
        query=(
            "Within how many days must a bank customer submit updated KYC documents after a change, "
            "and how does DPDP guarantee their right to update personal records?"
        ),
        entity="commercial_banks",
        mode="hybrid",
        k=5,
        clarify_bare_bank=False,
    )
    assert kd06["verdict"] == "answer"
    assert kd06["retrieval_strategy"] == "multihop_kyc_dpdp"
    kd06_act_sec = {(c["act_id"], c["section_path"]) for c in kd06["citations"]}
    assert any(aid == "REG_RBI_169md" and "Section 41" in sec for aid, sec in kd06_act_sec)
    assert any(aid == "IND_central_22037" and "Section 12" in sec for aid, sec in kd06_act_sec)

    # 2. FM-18 (`stl_02`): repeal boost places ARC KYC Direction repeal clause into k=5
    stl02 = run_agent_query(
        graph,
        caller_ctx=analyst_ctx,
        query=(
            "Are the earlier standalone KYC circulars issued to Asset Reconstruction Companies "
            "still valid after the 2025 KYC Directions?"
        ),
        mode="hybrid",
        k=5,
    )
    assert stl02["verdict"] == "answer"
    assert stl02["retrieval_strategy"] == "repeal_boost"
    stl02_act_sec = {(c["act_id"], c["section_path"]) for c in stl02["citations"]}
    assert any(
        aid == "REG_RBI_377mdc2c0b12bf5fa4716b1186cbafbaee6dc"
        and ("repeal" in sec.lower() or "73" in sec or "74" in sec or "72" in sec or "saving" in sec.lower())
        for aid, sec in stl02_act_sec
    ) or any(
        "stand repealed" in str(q.get("quote") or "").lower() for q in stl02["verified_quotes"]
    )


@pytest.mark.integration
def test_live_fastapi_postgres_rbac_and_zero_pii_in_sql_tables() -> None:
    """FastAPI + Qdrant + PostgresSaver + PostgresLedgerSink keeps memos RBAC-isolated & SQL PII-free."""
    live_cfg, pg_dsn = _resolve_live_prereqs()
    thread_id = f"live-api-{uuid.uuid4()}"
    aadhaar = "3675 9834 6012"
    pan = "ABCDE1234F"
    phone = "9876543210"

    verifier = BearerRbacTokenVerifier(jwt_secret=LIVE_TEST_JWT_SECRET, require_configured=True)
    analyst_tok = issue_rbac_jwt(subject="live_api_analyst", role="analyst", secret=LIVE_TEST_JWT_SECRET)
    officer_tok = issue_rbac_jwt(
        subject="live_api_officer",
        role="compliance_officer",
        scopes=("read", "audit"),
        secret=LIVE_TEST_JWT_SECRET,
    )
    app = create_api_app(
        verifier=verifier,
        llm_client=DeterministicExtractiveLlmClient(),
        settings=live_cfg,
        today=TEST_TODAY,
    )

    try:
        with TestClient(app, base_url="http://127.0.0.1") as client:
            health = client.get("/health").json()
            assert health["postgres_configured"] is True

            # Analyst submits PII + ambiguous OTP query -> interrupted cleanly
            r1 = client.post(
                "/v1/query",
                headers={"Authorization": f"Bearer {analyst_tok}"},
                json={
                    "thread_id": thread_id,
                    "query": (
                        f"Aadhaar {aadhaar}, PAN {pan}, mobile {phone}: "
                        "what is the balance limit for Aadhaar OTP-based e-KYC accounts?"
                    ),
                },
            )
            assert r1.status_code == 200
            assert r1.json()["status"] == "interrupted"

            # Analyst resumes while leaking PAN in clarification -> scrubbed prior to PostgresSaver
            r2 = client.post(
                "/v1/resume",
                headers={"Authorization": f"Bearer {analyst_tok}"},
                json={"thread_id": thread_id, "clarification": f"commercial_banks PAN {pan}"},
            )
            assert r2.status_code == 200
            assert r2.json()["status"] == "completed"
            assert r2.json()["verdict"] == "answer"
            assert aadhaar not in r2.text and pan not in r2.text and phone not in r2.text

            # RBAC audit endpoint restricted to compliance_officer
            assert (
                client.get("/v1/audit", headers={"Authorization": f"Bearer {analyst_tok}"}).status_code
                == 403
            )
            audit_r = client.get(
                "/v1/audit",
                headers={"Authorization": f"Bearer {officer_tok}"},
                params={"thread_id": thread_id},
            )
            assert audit_r.status_code == 200
            assert audit_r.json()["count"] >= 1
            assert aadhaar not in audit_r.text and pan not in audit_r.text and phone not in audit_r.text

        # Direct SQL inspection of BOTH audit ledger AND checkpoint bytes for that thread_id
        with psycopg.connect(pg_dsn) as conn:
            ledger_rows = conn.execute(
                "SELECT safe_query, payload::text FROM regagent_audit_ledger WHERE thread_id = %s",
                (thread_id,),
            ).fetchall()
            assert ledger_rows
            cp_rows = conn.execute(
                "SELECT checkpoint::text FROM checkpoints WHERE thread_id = %s",
                (thread_id,),
            ).fetchall()
            blob_rows = conn.execute(
                "SELECT encode(blob, 'escape') FROM checkpoint_blobs WHERE thread_id = %s",
                (thread_id,),
            ).fetchall()
            write_rows = conn.execute(
                "SELECT encode(blob, 'escape') FROM checkpoint_writes WHERE thread_id = %s",
                (thread_id,),
            ).fetchall()

        full_sql_dump = str(ledger_rows) + str(cp_rows) + str(blob_rows) + str(write_rows)
        for secret in (aadhaar, "367598346012", pan, phone):
            assert secret not in full_sql_dump
    finally:
        with psycopg.connect(pg_dsn) as conn:
            conn.execute("DELETE FROM regagent_audit_ledger WHERE thread_id = %s", (thread_id,))
