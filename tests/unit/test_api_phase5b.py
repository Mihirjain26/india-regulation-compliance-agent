"""Offline Phase 5b FastAPI RBAC, schema hardening, HITL resume, and PII sink tests."""
from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from fastapi.testclient import TestClient

from regagent.agent import DeterministicExtractiveLlmClient
from regagent.api import create_api_app
from regagent.config import Settings
from regagent.mcp.auth import BearerRbacTokenVerifier, issue_rbac_jwt
from regagent.mcp.server import InMemoryRegulationBackend
from regagent.persistence import InMemoryLedgerSink

TEST_JWT_SECRET = "phase5b-test-hmac-secret-at-least-32-bytes-long!"
TEST_TODAY = date(2026, 12, 18)


def _api_fixtures() -> tuple[TestClient, InMemoryLedgerSink, str, str, str]:
    hits = [
        {
            "chunk_id": "rbi_169md_sec18_otp",
            "act_id": "REG_RBI_169md",
            "title": "Commercial Banks KYC Directions, 2025",
            "section_path": "Section 18",
            "edition_date": "2025-11-28",
            "status": "in_force",
            "entity_type": ["commercial_banks"],
            "min_role": "analyst",
            "ctx_line": "Commercial Banks KYC Directions 2025 | Section 18",
            "body": (
                "Aadhaar OTP-based e-KYC non-face-to-face accounts shall have an aggregate balance limit "
                "not exceeding rupees one lakh and aggregate credits not exceeding rupees two lakh in a year."
            ),
        },
        {
            "chunk_id": "rbi_169md_sec41",
            "act_id": "REG_RBI_169md",
            "title": "Commercial Banks KYC Directions, 2025",
            "section_path": "Section 41",
            "edition_date": "2025-11-28",
            "status": "in_force",
            "entity_type": ["commercial_banks"],
            "min_role": "analyst",
            "ctx_line": "Commercial Banks KYC Directions 2025 | Section 41",
            "body": "Customer shall submit updated KYC documents within 30 days of any change.",
        },
    ]
    memos = [
        {
            "chunk_id": "MEMO_SYNTH_01_000",
            "act_id": "MEMO_SYNTH_01",
            "title": "Internal Escalation Thresholds Memo",
            "section_path": "Section 1 | Escalation SLA",
            "edition_date": "2026-06-01",
            "status": "in_force",
            "entity_type": ["commercial_banks"],
            "min_role": "compliance_officer",
            "ctx_line": "MEMO_SYNTH_01 | Escalation SLA",
            "body": (
                "SYNTHETIC_OFFICER_CANARY: Escalations for periodic KYC delays exceeding 30 days "
                "must reach the Principal Officer within 24 hours."
            ),
        }
    ]
    backend = InMemoryRegulationBackend(public_hits=hits, memo_hits=memos)
    verifier = BearerRbacTokenVerifier(jwt_secret=TEST_JWT_SECRET, require_configured=True)
    ledger = InMemoryLedgerSink()
    settings = Settings(postgres_dsn="", pii_audit_hmac_key="hmac-test-key-phase5b-32-bytes-minimum")
    app = create_api_app(
        backend=backend,
        verifier=verifier,
        llm_client=DeterministicExtractiveLlmClient(),
        ledger=ledger,
        settings=settings,
        today=TEST_TODAY,
    )
    analyst_a = issue_rbac_jwt(subject="analyst_alice", role="analyst", secret=TEST_JWT_SECRET)
    analyst_b = issue_rbac_jwt(subject="analyst_bob", role="analyst", secret=TEST_JWT_SECRET)
    officer = issue_rbac_jwt(
        subject="co_charlie",
        role="compliance_officer",
        scopes=("read", "audit"),
        secret=TEST_JWT_SECRET,
    )
    client = TestClient(app, base_url="http://127.0.0.1")
    return client, ledger, analyst_a, analyst_b, officer


def test_api_auth_origin_and_spoofed_role_rejection() -> None:
    """Missing/expired bearer fails 401; untrusted Origin fails 403; spoofed role in JSON fails 422."""
    client, _ledger, analyst_tok, _analyst_b, _officer_tok = _api_fixtures()
    with client:
        home = client.get("/")
        assert home.status_code == 200
        assert "India Regulatory KYC" in home.text

        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert health.json()["postgres_configured"] is False

        # Unauthenticated calls fail 401
        assert client.post("/v1/query", json={"query": "What is KYC?"}).status_code == 401
        assert client.get("/v1/audit").status_code == 401

        # Expired token fails 401
        expired = issue_rbac_jwt(
            subject="analyst_old",
            role="analyst",
            secret=TEST_JWT_SECRET,
            expires_in_seconds=1,
            issued_at=int(datetime(2020, 1, 1, tzinfo=UTC).timestamp()),
        )
        assert (
            client.post(
                "/v1/query",
                headers={"Authorization": f"Bearer {expired}"},
                json={"query": "What is KYC?"},
            ).status_code
            == 401
        )

        # Untrusted browser Origin fails 403
        assert (
            client.post(
                "/v1/query",
                headers={
                    "Authorization": f"Bearer {analyst_tok}",
                    "Origin": "https://attacker.example",
                },
                json={"query": "What is KYC?"},
            ).status_code
            == 403
        )

        # Attempt to escalate RBAC via body field (`role` / `min_role`) rejects with HTTP 422 (`extra="forbid"`)
        spoof = client.post(
            "/v1/query",
            headers={"Authorization": f"Bearer {analyst_tok}"},
            json={"query": "What is KYC?", "role": "compliance_officer"},
        )
        assert spoof.status_code == 422


def test_api_hitl_resume_pii_scrub_and_rbac_audit_isolation() -> None:
    """HITL interrupt->resume scrubs PII, protects thread ownership, isolates memos, and restricts /v1/audit."""
    client, ledger, analyst_a, analyst_b, officer_tok = _api_fixtures()
    aadhaar = "3675 9834 6012"
    pan = "ABCDE1234F"

    with client:
        # 1. Start ambiguous query (`clr_05`) -> returns status="interrupted" + thread_id
        r1 = client.post(
            "/v1/query",
            headers={"Authorization": f"Bearer {analyst_a}"},
            json={
                "query": (
                    f"Customer Aadhaar {aadhaar}: what is the balance limit for Aadhaar OTP-based e-KYC accounts?"
                ),
            },
        )
        assert r1.status_code == 200
        d1: dict[str, Any] = r1.json()
        assert d1["status"] == "interrupted"
        assert d1["verdict"] == "clarify"
        assert d1["caller_role"] == "analyst"
        assert aadhaar not in r1.text
        thread_id = d1["thread_id"]

        # Another analyst cannot hijack paused thread
        hijack = client.post(
            "/v1/resume",
            headers={"Authorization": f"Bearer {analyst_b}"},
            json={"thread_id": thread_id, "clarification": "commercial_banks"},
        )
        assert hijack.status_code == 403

        # Missing thread returns 404
        missing = client.post(
            "/v1/resume",
            headers={"Authorization": f"Bearer {analyst_a}"},
            json={"thread_id": "nonexistent-thread", "clarification": "commercial_banks"},
        )
        assert missing.status_code == 404

        # 2. Owning analyst resumes while accidentally pasting PAN inside clarification -> scrubbed pre-checkpoint!
        r2 = client.post(
            "/v1/resume",
            headers={"Authorization": f"Bearer {analyst_a}"},
            json={"thread_id": thread_id, "clarification": f"commercial_banks (PAN {pan})"},
        )
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["status"] == "completed"
        assert d2["verdict"] == "answer"
        assert aadhaar not in r2.text and pan not in r2.text

        # 3. Analyst query cannot reach compliance_officer memo
        r_analyst = client.post(
            "/v1/query",
            headers={"Authorization": f"Bearer {analyst_a}"},
            json={"query": "What is the internal escalation SLA for KYC delays exceeding 30 days?", "entity": "commercial_banks"},
        )
        assert r_analyst.status_code == 200
        assert not any(c["act_id"] == "MEMO_SYNTH_01" for c in r_analyst.json()["citations"])

        # Compliance officer DOES reach MEMO_SYNTH_01
        r_co = client.post(
            "/v1/query",
            headers={"Authorization": f"Bearer {officer_tok}"},
            json={"query": "What is the internal escalation SLA for KYC delays exceeding 30 days?", "entity": "commercial_banks"},
        )
        assert r_co.status_code == 200
        assert any(c["act_id"] == "MEMO_SYNTH_01" for c in r_co.json()["citations"])

        # 4. /v1/audit requires compliance_officer
        assert (
            client.get("/v1/audit", headers={"Authorization": f"Bearer {analyst_a}"}).status_code
            == 403
        )
        audit_resp = client.get("/v1/audit", headers={"Authorization": f"Bearer {officer_tok}"})
        assert audit_resp.status_code == 200
        audit_data = audit_resp.json()
        assert audit_data["count"] >= 3
        raw_dump = audit_resp.text + str(ledger.rows)
        assert aadhaar not in raw_dump
        assert pan not in raw_dump
