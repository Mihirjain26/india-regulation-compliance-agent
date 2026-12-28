"""Permanent V1.1 Wave 2 regression tests (V11-02, V11-04, V11-09)."""
from __future__ import annotations

import json
import logging
import threading
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from regagent.agent import (
    CircuitOpenError,
    DeterministicExtractiveLlmClient,
    GeminiLlmClient,
    ThreadConflictError,
    build_compliance_graph,
    build_synthesis_prompt,
    resume_agent_query,
    run_agent_query,
)
from regagent.agent import graph as graph_mod
from regagent.agent import llm as llm_mod
from regagent.api import app as api_app_mod
from regagent.api import create_api_app
from regagent.config import Settings
from regagent.guardrails import PiiGuard, SafeSinkDispatcher
from regagent.ingest import embed as embed_mod
from regagent.mcp.auth import BearerRbacTokenVerifier, CallerRbacContext, issue_rbac_jwt
from regagent.mcp.server import InMemoryRegulationBackend
from regagent.persistence import InMemoryLedgerSink
from regagent.persistence import postgres as pg_mod
from regagent.retrieval import pgvector_store as pgv_mod
from regagent.temporal.graph import TemporalGraph, today_ist

TEST_SECRET = "v11-wave2-regression-secret-at-least-32-bytes-long!"
TEST_HMAC = "v11-wave2-hmac-key-at-least-32-bytes-minimum-test!"


def test_v11_02_single_shared_pool_and_timeouts(monkeypatch: pytest.MonkeyPatch) -> None:
    pool_calls: list[dict[str, Any]] = []
    configured_sql: list[str] = []

    class _FakePool:
        check_connection = object()

        def __init__(self, **kwargs: Any) -> None:
            pool_calls.append(kwargs)
            self.closed = False
            cfg_fn = kwargs.get("configure")
            if callable(cfg_fn):
                cfg_fn(SimpleNamespace(execute=configured_sql.append))

        def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(pg_mod, "ConnectionPool", _FakePool)
    pool = pg_mod.open_shared_pool(
        "postgresql://u:p@ep-pooler.neon.tech/db",
        min_size=1,
        max_size=6,
        connect_timeout=5,
        statement_timeout_ms=8000,
    )
    assert len(pool_calls) == 1
    assert pool_calls[0]["kwargs"]["prepare_threshold"] is None
    assert pool_calls[0]["kwargs"]["connect_timeout"] == 5
    assert configured_sql == ["SET statement_timeout = 8000"]

    # Verify create_api_app shares 1 pool across backend, ledger, and checkpointer
    shared_created: list[Any] = []
    used_pools: list[Any] = []

    class _SharedFakePool:
        def __init__(self) -> None:
            self.closed = False

        def close(self) -> None:
            self.closed = True

    def _fake_open_shared_pool(*_args: Any, **_kwargs: Any) -> _SharedFakePool:
        p = _SharedFakePool()
        shared_created.append(p)
        return p

    class _FakePgBackend:
        def __init__(self, *, pool: Any = None, **_kwargs: Any) -> None:
            used_pools.append(("backend", pool))

        def close(self) -> None:
            return None

    class _FakePgLedger:
        def __init__(self, *_args: Any, pool: Any = None, **_kwargs: Any) -> None:
            used_pools.append(("ledger", pool))

        def close(self) -> None:
            return None

    from contextlib import contextmanager

    @contextmanager
    def _fake_open_cp(*_args: Any, pool: Any = None, **_kwargs: Any):
        used_pools.append(("checkpointer", pool))
        yield object()

    monkeypatch.setattr(api_app_mod, "open_shared_pool", _fake_open_shared_pool)
    monkeypatch.setattr(api_app_mod, "PgVectorRegulationBackend", _FakePgBackend)
    monkeypatch.setattr(api_app_mod, "PostgresLedgerSink", _FakePgLedger)
    monkeypatch.setattr(api_app_mod, "open_checkpointer", _fake_open_cp)
    monkeypatch.setattr(api_app_mod, "build_compliance_graph", lambda **_kw: object())

    app = create_api_app(
        verifier=BearerRbacTokenVerifier(jwt_secret=TEST_SECRET, require_configured=True),
        llm_client=DeterministicExtractiveLlmClient(),
        settings=Settings(
            retrieval_backend="pgvector",
            postgres_dsn="postgresql://u:p@ep-pooler.neon.tech/db",
            mcp_jwt_secret=TEST_SECRET,
        ),
    )
    with TestClient(app, base_url="http://127.0.0.1"):
        pass

    assert len(shared_created) == 1
    assert len(used_pools) == 3
    assert all(p is shared_created[0] for _, p in used_pools)
    assert shared_created[0].closed is True
    pool.close()


def test_v11_02_embed_retry_narrowing_singleton_and_timeout_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    assert embed_mod._is_retryable_gemini_error(TimeoutError("slow")) is True
    assert embed_mod._is_retryable_gemini_error(ConnectionError("drop")) is True
    # Filesystem OSError subclasses must NOT retry blindly as network errors
    assert embed_mod._is_retryable_gemini_error(FileNotFoundError("missing")) is False

    created_clients: list[dict[str, Any]] = []

    class _FakeGenaiClient:
        def __init__(self, *, api_key: str, http_options: Any = None) -> None:
            created_clients.append({"api_key": api_key, "http_options": http_options})
            self.models = SimpleNamespace()

    monkeypatch.setattr(embed_mod.genai, "Client", _FakeGenaiClient)
    ec = embed_mod.GeminiEmbedClient("fake-key", timeout_seconds=6.0, max_retries=2)
    assert ec._max_retries == 2
    assert created_clients[0]["http_options"].timeout == 6000

    # Singleton reuse + TimeoutError BM25 fallback on PgVectorRegulationBackend
    cfg = Settings(gemini_api_key="fake-key", postgres_dsn="", embed_timeout_seconds=6.0, embed_max_retries=2)
    backend = pgv_mod.PgVectorRegulationBackend(pool=object(), settings=cfg)
    c1 = backend._get_embed_client()
    c2 = backend._get_embed_client()
    assert c1 is c2 and len(created_clients) == 2

    class _TimeoutEmbedder:
        def embed_batch(self, *_args: Any, **_kwargs: Any) -> list[list[float]]:
            raise TimeoutError("embedding timed out")

    backend._embed_client = _TimeoutEmbedder()
    bm25_called: list[str] = []

    def _fake_bm25(query: str, _filters: dict[str, Any] | None, _k: int) -> list[dict[str, Any]]:
        bm25_called.append(query)
        return [{"chunk_id": "c1", "act_id": "REG_RBI_169md", "section_path": "Sec 1", "body": "ok", "min_role": "analyst"}]

    monkeypatch.setattr(backend, "_run_bm25", _fake_bm25)
    hits = backend.search_public(
        "KYC updation",
        filters={"min_role": ["analyst"]},
        k=5,
        mode="hybrid",
        temporal_graph=None,
        entity=None,
        as_of="2026-12-28",
    )
    assert bm25_called == ["KYC updation"]
    assert len(hits) == 1 and hits[0]["retrieval_fallback"] == "bm25"


def test_v11_02_llm_circuit_breaker_usage_and_api_503(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_now = [100.0]
    monkeypatch.setattr(llm_mod.time, "monotonic", lambda: fake_now[0])

    attempts = [0]
    should_fail = [True]

    class _FakeModels:
        def generate_content(self, **_kwargs: Any) -> Any:
            attempts[0] += 1
            if should_fail[0]:
                raise TimeoutError("upstream timeout")
            return SimpleNamespace(
                text='{"verdict":"refuse","answer":"none","cited_quotes":[]}',
                usage_metadata=SimpleNamespace(
                    prompt_token_count=120,
                    candidates_token_count=30,
                    total_token_count=150,
                ),
            )

    monkeypatch.setattr(llm_mod.genai, "Client", lambda **_kw: SimpleNamespace(models=_FakeModels()))
    client = GeminiLlmClient("fake-key", max_retries=1, failure_threshold=3, recovery_seconds=30.0)

    for _ in range(3):
        with pytest.raises(TimeoutError):
            client.generate("hello")
    assert attempts[0] == 3

    # Breaker is OPEN: fails immediately without touching generate_content
    with pytest.raises(CircuitOpenError):
        client.generate("hello")
    assert attempts[0] == 3

    # After recovery window -> half-open probe succeeds and closes breaker
    fake_now[0] = 131.0
    should_fail[0] = False
    out = client.generate("hello")
    assert '"refuse"' in out
    assert attempts[0] == 4
    assert client.get_last_usage() == {"prompt_tokens": 120, "output_tokens": 30, "total_tokens": 150}

    # Verify API maps CircuitOpenError -> 503 with Retry-After: 30
    class _OpenBreakerLlm:
        def generate(self, _prompt: str, **_kwargs: Any) -> str:
            raise CircuitOpenError("open")

    app = create_api_app(
        backend=InMemoryRegulationBackend(
            public_hits=[{"chunk_id": "p1", "act_id": "REG_RBI_169md", "section_path": "Sec 41", "title": "KYC", "body": "Periodic KYC updation every 2 years for high risk.", "min_role": "analyst", "entity_type": ["commercial_banks"]}],
            memo_hits=[],
        ),
        verifier=BearerRbacTokenVerifier(jwt_secret=TEST_SECRET, require_configured=True),
        llm_client=_OpenBreakerLlm(),
        settings=Settings(postgres_dsn="", mcp_jwt_secret=TEST_SECRET),
    )
    tok = issue_rbac_jwt(subject="alice", role="analyst", secret=TEST_SECRET)
    with TestClient(app, base_url="http://127.0.0.1") as tc:
        r = tc.post(
            "/v1/query",
            headers={"Authorization": f"Bearer {tok}"},
            json={"query": "commercial bank periodic KYC updation", "mode": "bm25"},
        )
    assert r.status_code == 503, r.text
    assert r.headers.get("retry-after") == "30"


def test_v11_04_interrupt_safety_concurrency_lock_and_ist_clock() -> None:
    assert isinstance(today_ist(), date)
    caller = CallerRbacContext(subject="alice", role="analyst", allowed_roles=("analyst",), scopes=("read",))

    # 1. Failed checkpoint (non-empty next, empty interrupts) must NOT resume or claim HITL pause
    class _FailedCheckpointGraph:
        def get_state(self, _config: dict[str, Any]) -> Any:
            return SimpleNamespace(
                values={"caller_subject": "alice"},
                next=("synthesize_and_verify",),
                tasks=(SimpleNamespace(interrupts=()),),
            )

        def invoke(self, *_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("Must not invoke graph on failed checkpoint!")

    with pytest.raises(ThreadConflictError) as exc_run:
        run_agent_query(_FailedCheckpointGraph(), caller_ctx=caller, query="hello", thread_id="failed-tid-1")
    assert exc_run.value.code == "thread_failed_retryable"

    with pytest.raises(ThreadConflictError) as exc_res:
        resume_agent_query(_FailedCheckpointGraph(), caller_ctx=caller, thread_id="failed-tid-1", resume_value="commercial_banks")
    assert exc_res.value.code == "thread_failed_retryable"

    # 2. Concurrent same-thread_id race -> 1 succeeds, 1 raises ThreadConflictError(code='thread_busy')
    entered = threading.Event()
    release = threading.Event()

    class _BarrierBackend(InMemoryRegulationBackend):
        def __init__(self) -> None:
            super().__init__([], [])
            self.seen_as_of: list[str | None] = []

        def search_public(self, query: str, **kwargs: Any) -> list[dict[str, Any]]:
            self.seen_as_of.append(kwargs.get("as_of"))
            entered.set()
            release.wait(timeout=2.0)
            return super().search_public(query, **kwargs)

    backend = _BarrierBackend()
    compiled = build_compliance_graph(
        backend=backend,
        temporal_graph=TemporalGraph.from_yaml(),
        guard=PiiGuard(audit_hmac_key=TEST_HMAC),
        llm_client=DeterministicExtractiveLlmClient(),
        today="2026-12-12",
    )
    results: list[Any] = []
    errors: list[BaseException] = []

    def _worker() -> None:
        try:
            results.append(
                run_agent_query(
                    compiled,
                    caller_ctx=caller,
                    query="commercial bank KYC rules",
                    thread_id="shared-race-tid",
                    mode="bm25",
                )
            )
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    t1 = threading.Thread(target=_worker)
    t1.start()
    assert entered.wait(timeout=2.0)
    t2 = threading.Thread(target=_worker)
    t2.start()
    t2.join(timeout=2.0)
    release.set()
    t1.join(timeout=2.0)

    assert len(results) == 1
    assert len(errors) == 1
    assert isinstance(errors[0], ThreadConflictError) and errors[0].code == "thread_busy"
    assert "shared-race-tid" not in graph_mod._THREAD_LOCKS._entries
    # Unified today clock forwarded into retrieval
    assert backend.seen_as_of == ["2026-12-12"]


def test_v11_09_fast_refusal_skips_checkpoint_and_emits_telemetry(caplog: pytest.LogCaptureFixture) -> None:
    guard = PiiGuard(audit_hmac_key=TEST_HMAC)
    ledger = InMemoryLedgerSink(guard=guard)

    class _UsageLlm(DeterministicExtractiveLlmClient):
        def get_last_usage(self) -> dict[str, int]:
            return {"prompt_tokens": 1000, "output_tokens": 200, "total_tokens": 1200}

    sinks = SafeSinkDispatcher(guard=guard, llm_client=_UsageLlm(), ledger=ledger)
    cfg = Settings(
        postgres_dsn="",
        llm_input_usd_per_1m=0.5,
        llm_output_usd_per_1m=2.0,
    )
    compiled = build_compliance_graph(
        backend=InMemoryRegulationBackend(
            public_hits=[{"chunk_id": "p1", "act_id": "REG_RBI_169md", "section_path": "Sec 41", "title": "KYC", "body": "High-risk customers require KYC updation every two years.", "min_role": "analyst", "entity_type": ["commercial_banks"]}],
            memo_hits=[],
        ),
        temporal_graph=TemporalGraph.from_yaml(),
        guard=guard,
        sinks=sinks,
        llm_client=_UsageLlm(),
        settings=cfg,
        today="2026-12-28",
    )
    caller = CallerRbacContext(subject="alice", role="analyst", allowed_roles=("analyst",), scopes=("read",))

    # Fast refusal on fresh UUID skips checkpointer writes while still writing audit ledger
    orig_invoke = compiled.invoke
    invoke_calls = [0]

    def _counting_invoke(*args: Any, **kwargs: Any) -> Any:
        invoke_calls[0] += 1
        return orig_invoke(*args, **kwargs)

    compiled.invoke = _counting_invoke  # type: ignore[method-assign]
    with caplog.at_level(logging.INFO, logger="regagent.telemetry"):
        ref = run_agent_query(compiled, caller_ctx=caller, query="What is the SEBI rule on mutual funds?")
    assert ref["verdict"] == "refuse" and ref["gate_reason"] == "out_of_scope_domain"
    assert invoke_calls[0] == 0
    assert len(ledger.rows) == 1 and ledger.rows[0]["gate_reason"] == "out_of_scope_domain"

    # Full query records latency & cost telemetry JSON
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="regagent.telemetry"):
        ans = run_agent_query(
            compiled,
            caller_ctx=caller,
            query="commercial bank periodic KYC updation",
            mode="bm25",
        )
    assert ans["verdict"] == "answer"
    assert invoke_calls[0] == 1
    tel_events = [json.loads(r.getMessage()) for r in caplog.records if r.name == "regagent.telemetry"]
    assert len(tel_events) == 1
    ev = tel_events[0]
    assert ev["fast_refusal"] is False
    assert ev["token_usage"]["total_tokens"] == 1200
    assert ev["token_usage"]["est_cost_usd"] == pytest.approx(0.0009, abs=1e-7)
    assert "without mentioning internal XML tag names" in build_synthesis_prompt(
        safe_query="q",
        quarantined_xml="<x/>",
        temporal_summary={"as_of": "2026-12-28", "flags": []},
    )


def test_gemini_clients_disable_sdk_nested_retries_and_check_deadline() -> None:
    from unittest.mock import patch

    from regagent.ingest.embed import GeminiEmbedClient

    captured_opts: list[Any] = []

    class _FakeClient:
        def __init__(self, *, api_key: str, http_options: Any) -> None:
            del api_key
            captured_opts.append(http_options)

    with patch("regagent.agent.llm.genai.Client", _FakeClient):
        llm = GeminiLlmClient("fake-key", timeout_seconds=5.0, total_budget_seconds=1.0, max_retries=2)
    with patch("regagent.ingest.embed.genai.Client", _FakeClient):
        GeminiEmbedClient("fake-key", timeout_seconds=4.0, max_retries=2)

    assert len(captured_opts) == 2
    for opt in captured_opts:
        assert opt.retry_options is not None
        assert opt.retry_options.attempts == 1

    # Expired budget check fails before calling generate_content
    called = [0]

    class _Models:
        def generate_content(self, **_kw: Any) -> Any:
            called[0] += 1
            raise AssertionError("Should not invoke API after budget expired")

    llm._client = type("C", (), {"models": _Models()})()  # type: ignore[assignment]
    llm._total_budget_seconds = 0.0
    with pytest.raises(TimeoutError, match="budget exhausted"):
        llm.generate("hi")
    assert called[0] == 0
