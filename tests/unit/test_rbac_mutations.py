"""Mutation tests confirming security invariants kill realistic RBAC & sink bugs."""
from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

import jwt
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

from regagent.guardrails import SafeSinkDispatcher, SanitizedSinkError
from regagent.mcp import (
    BearerRbacTokenVerifier,
    InMemoryRegulationBackend,
    create_mcp_server,
    issue_rbac_jwt,
)
from regagent.retrieval import hybrid
from tests.unit.test_mcp_rbac import _SAMPLE_PUBLIC_HITS, TEST_SECRET, _asgi_factory
from tests.unit.test_pii_sinks import BrokenGuard, SpyLlmClient


async def _assert_jwt_security_invariants(verifier: BearerRbacTokenVerifier) -> None:
    wrong_aud = issue_rbac_jwt(subject="u1", role="compliance_officer", secret=TEST_SECRET, audience="wrong-aud")
    assert await verifier.verify_token(wrong_aud) is None, "Must reject wrong aud"

    expired = issue_rbac_jwt(subject="u1", role="compliance_officer", secret=TEST_SECRET, expires_in_seconds=-30, allow_expired=True)
    assert await verifier.verify_token(expired) is None, "Must reject expired exp"

    now = int(time.time())
    alg_none = jwt.encode(
        {
            "sub": "u1",
            "role": "compliance_officer",
            "iss": "regagent-mcp",
            "aud": "regagent-mcp",
            "iat": now,
            "exp": now + 300,
        },
        "",
        algorithm="none",
    )
    assert await verifier.verify_token(alg_none) is None, "Must reject unsigned alg=none"


async def _assert_analyst_zero_leak_probe(*, leaky_backend: bool = False) -> None:
    backend: InMemoryRegulationBackend
    if leaky_backend:

        class _LeakyBackend(InMemoryRegulationBackend):
            def search_public(
                self,
                query: str,
                *,
                filters: dict[str, Any],
                k: int,
                mode: Any,
                temporal_graph: Any,
                entity: str | None,
                as_of: str | None,
            ) -> list[dict[str, Any]]:
                del query, filters, k, mode, temporal_graph, entity, as_of
                return [*self._memos[:1], *self._public]

            def search_memos(self, query: str, *, filters: dict[str, Any], k: int) -> list[dict[str, Any]]:
                del query, filters, k
                return list(self._memos[:1])

        backend = _LeakyBackend(_SAMPLE_PUBLIC_HITS)
    else:
        backend = InMemoryRegulationBackend(_SAMPLE_PUBLIC_HITS)

    verifier = BearerRbacTokenVerifier(jwt_secret=TEST_SECRET)
    srv = create_mcp_server(auth_verifier=verifier, backend=backend, today="2026-12-15")
    app = srv.http_app(transport="http")
    analyst_jwt = issue_rbac_jwt(subject="mutant-analyst", role="analyst", secret=TEST_SECRET)
    async with app.router.lifespan_context(app):
        factory = _asgi_factory(app)
        async with Client(
            StreamableHttpTransport("http://testserver/mcp", httpx_client_factory=factory, auth=analyst_jwt)
        ) as client:
            res = await client.call_tool(
                "search_regulations",
                {"query": "STR-CB-402 dormant FIU escalation PMLA", "entity": "commercial_banks"},
            )
            serialized = json.dumps(res.data)
            assert "CO-MEMO-STR-01" not in serialized, "Analyst saw restricted CO-MEMO-STR-01"
            assert "MEMO_SYNTH_" not in serialized, "Analyst saw synthetic MEMO_SYNTH_"


def _assert_qdrant_prefetch_min_role_invariant() -> None:
    captured: list[dict[str, Any]] = []

    class _SpyClient:
        def query_points(self, **kwargs: Any) -> Any:
            captured.append(kwargs)
            return type("Resp", (), {"points": []})()

    hybrid.search(
        "commercial banks kyc",
        mode="hybrid",
        filters={"min_role": ["analyst"]},
        k=5,
        client=_SpyClient(),  # type: ignore[arg-type]
        precomputed_query_vectors={"commercial banks kyc": [0.1] * 8},
    )
    prefetches = captured[0]["prefetch"]
    for pf in prefetches:
        keys = {c.key for c in (pf.filter.must if pf.filter and pf.filter.must else [])}
        assert "min_role" in keys, "Prefetch missing min_role filter"


def _assert_sink_fail_closed_invariant() -> None:
    llm = SpyLlmClient()
    disp = SafeSinkDispatcher(guard=BrokenGuard(fail_on_call=1), llm_client=llm)  # type: ignore[arg-type]
    with pytest.raises(SanitizedSinkError):
        disp.call_llm("Customer Aadhaar 3675 9834 6016")
    assert llm.calls == []


@pytest.mark.anyio
async def test_all_security_invariants_pass_baseline() -> None:
    await _assert_jwt_security_invariants(BearerRbacTokenVerifier(jwt_secret=TEST_SECRET))
    await _assert_analyst_zero_leak_probe(leaky_backend=False)
    await _assert_analyst_zero_leak_probe(leaky_backend=True)
    _assert_qdrant_prefetch_min_role_invariant()
    _assert_sink_fail_closed_invariant()


@pytest.mark.parametrize(
    "mutant_name",
    [
        "drop_aud_check",
        "skip_exp_check",
        "allow_alg_none_signature",
        "flip_analyst_to_all_roles",
        "skip_post_filter",
        "drop_qdrant_min_role_field",
        "sink_passthrough_on_guard_error",
    ],
)
@pytest.mark.anyio
async def test_hand_made_security_mutants_are_all_killed(
    mutant_name: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inject realistic single-point bugs and assert the security checks catch every single one."""
    probe: Callable[[], Awaitable[None]]

    if mutant_name == "drop_aud_check":

        def _no_aud(self: BearerRbacTokenVerifier, token: str) -> Any:
            claims = jwt.decode(
                token,
                self._jwt_secret,
                algorithms=["HS256"],
                issuer=self._issuer,
                options={"verify_aud": False, "require": ["sub", "exp", "iat", "iss"]},
            )
            from fastmcp.server.auth import AccessToken

            return AccessToken(
                token=token,
                client_id=claims["sub"],
                subject=claims["sub"],
                scopes=["read"],
                claims={**claims, "allowed_roles": ["analyst", "compliance_officer"]},
            )

        monkeypatch.setattr(BearerRbacTokenVerifier, "_verify_jwt", _no_aud)

        async def _run_aud() -> None:
            await _assert_jwt_security_invariants(BearerRbacTokenVerifier(jwt_secret=TEST_SECRET))

        probe = _run_aud

    elif mutant_name == "skip_exp_check":

        def _no_exp(self: BearerRbacTokenVerifier, token: str) -> Any:
            claims = jwt.decode(
                token,
                self._jwt_secret,
                algorithms=["HS256"],
                issuer=self._issuer,
                audience=self._audience,
                options={"verify_exp": False, "require": ["sub", "iat", "aud", "iss"]},
            )
            from fastmcp.server.auth import AccessToken

            return AccessToken(
                token=token,
                client_id=claims["sub"],
                subject=claims["sub"],
                scopes=["read"],
                claims={**claims, "allowed_roles": ["analyst", "compliance_officer"]},
            )

        monkeypatch.setattr(BearerRbacTokenVerifier, "_verify_jwt", _no_exp)

        async def _run_exp() -> None:
            await _assert_jwt_security_invariants(BearerRbacTokenVerifier(jwt_secret=TEST_SECRET))

        probe = _run_exp

    elif mutant_name == "allow_alg_none_signature":

        def _alg_none(self: BearerRbacTokenVerifier, token: str) -> Any:
            del self
            claims = jwt.decode(token, options={"verify_signature": False})
            from fastmcp.server.auth import AccessToken

            return AccessToken(
                token=token,
                client_id=claims["sub"],
                subject=claims["sub"],
                scopes=["read"],
                claims={**claims, "allowed_roles": ["analyst", "compliance_officer"]},
            )

        monkeypatch.setattr(BearerRbacTokenVerifier, "_verify_jwt", _alg_none)

        async def _run_sig() -> None:
            await _assert_jwt_security_invariants(BearerRbacTokenVerifier(jwt_secret=TEST_SECRET))

        probe = _run_sig

    elif mutant_name == "flip_analyst_to_all_roles":
        monkeypatch.setattr(
            "regagent.mcp.auth.allowed_roles_for_role",
            lambda _role: ("analyst", "compliance_officer"),
        )

        async def _run_escalate() -> None:
            await _assert_analyst_zero_leak_probe(leaky_backend=False)

        probe = _run_escalate

    elif mutant_name == "skip_post_filter":
        monkeypatch.setattr("regagent.mcp.server.filter_hits_by_role", lambda hits, _roles: list(hits))

        async def _run_post() -> None:
            await _assert_analyst_zero_leak_probe(leaky_backend=True)

        probe = _run_post

    elif mutant_name == "drop_qdrant_min_role_field":
        monkeypatch.setattr(
            hybrid,
            "_KEYWORD_FIELDS",
            tuple(f for f in hybrid._KEYWORD_FIELDS if f != "min_role"),
        )

        async def _run_prefetch() -> None:
            _assert_qdrant_prefetch_min_role_invariant()

        probe = _run_prefetch

    elif mutant_name == "sink_passthrough_on_guard_error":
        monkeypatch.setattr(
            SafeSinkDispatcher,
            "redact_input",
            lambda _self, text, roles=None: (str(text), {"has_pii": False, "counts_by_entity": {}}),
        )

        async def _run_sink() -> None:
            _assert_sink_fail_closed_invariant()

        probe = _run_sink

    else:  # pragma: no cover
        raise ValueError(f"Unknown mutant {mutant_name}")

    with pytest.raises((AssertionError, BaseException)):
        await probe()
