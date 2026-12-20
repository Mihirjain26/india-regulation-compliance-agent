"""FastAPI HTTP interface for the stateful Phase 5b LangGraph compliance agent.

Security & persistence invariants:
- Caller identity and role come strictly from `Authorization: Bearer <token>` via
  `BearerRbacTokenVerifier` + `resolve_caller_rbac`. Request schemas set `extra="forbid"` so
  any caller-supplied `role` or `min_role` field is rejected with HTTP 422.
- All user inputs (including HITL `clarification` strings prior to `Command(resume=...)`),
  ledger writes, LLM payloads, exception messages, and logs fail closed through `PiiGuard`
  and `SafeSinkDispatcher`.
- When `REGAGENT_POSTGRES_DSN` is configured and dependencies are not explicitly injected,
  the FastAPI lifespan initializes `PostgresLedgerSink` and `PostgresSaver` checkpointing
  and closes pools cleanly on shutdown.
"""
import logging
import uuid
from contextlib import asynccontextmanager, nullcontext
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import BaseModel, ConfigDict, Field

from regagent.agent import (
    DeterministicExtractiveLlmClient,
    GeminiLlmClient,
    build_compliance_graph,
    resume_agent_query,
    run_agent_query,
)
from regagent.config import Settings
from regagent.guardrails import (
    LlmClient,
    PiiGuard,
    SafeSinkDispatcher,
    SanitizedSinkError,
    install_handler_log_redaction,
    sanitize_error_message,
)
from regagent.mcp.auth import (
    BearerRbacTokenVerifier,
    CallerRbacContext,
    Role,
    resolve_caller_rbac,
)
from regagent.mcp.server import QdrantRegulationBackend, RegulationBackend
from regagent.persistence import (
    InMemoryLedgerSink,
    PostgresLedgerSink,
    open_checkpointer,
)
from regagent.retrieval.hybrid import SearchMode
from regagent.schemas import FlagType, Verdict
from regagent.temporal.graph import TemporalGraph

logger = logging.getLogger(__name__)
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_STATIC_INDEX_PATH = Path(__file__).resolve().parent / "static" / "index.html"
_bearer_scheme = HTTPBearer(auto_error=False)


class QueryRequest(BaseModel):
    """Strict query payload (`extra='forbid'` rejects spoofed `role` or `min_role` fields)."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, max_length=4000)
    entity: str | None = Field(default=None, max_length=80)
    as_of: str | None = Field(default=None, max_length=32)
    thread_id: str | None = Field(default=None, max_length=128)
    mode: SearchMode = "hybrid"
    k: int = Field(default=10, ge=1, le=25)
    clarify_bare_bank: bool = True


class ResumeRequest(BaseModel):
    """Strict HITL clarification resume payload."""

    model_config = ConfigDict(extra="forbid")

    thread_id: str = Field(..., min_length=1, max_length=128)
    clarification: str = Field(..., min_length=1, max_length=256)


class HealthResponse(BaseModel):
    """Service readiness metadata (never exposes secrets or DSN credentials)."""

    status: str
    snapshot_version: str
    default_as_of_date: str
    postgres_configured: bool
    auth_configured: bool


class AgentQueryResponse(BaseModel):
    """Structured response from `/v1/query` or `/v1/resume`."""

    status: Literal["completed", "interrupted"]
    thread_id: str
    caller_subject: str
    caller_role: Role
    verdict: Verdict
    flags: list[FlagType]
    answer: str
    citations: list[dict[str, Any]] = Field(default_factory=list)
    verified_quotes: list[dict[str, str]] = Field(default_factory=list)
    rejected_quotes: list[dict[str, str]] = Field(default_factory=list)
    retrieval_strategy: str | None = None
    temporal_summary: dict[str, Any] = Field(default_factory=dict)
    interrupt_payload: dict[str, Any] | None = None
    gate_reason: str | None = None
    pii_audit: dict[str, Any] = Field(default_factory=dict)


class AuditQueryResponse(BaseModel):
    """Structured audit ledger view restricted to `compliance_officer`."""

    caller_subject: str
    caller_role: Role
    count: int
    entries: list[dict[str, Any]]


def _is_loopback_origin(origin: str) -> bool:
    parsed = urlsplit(origin.strip())
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    return host in _LOOPBACK_HOSTS


def _extract_bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization Bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    parts = authorization.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization header must use Bearer scheme.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return parts[1].strip()


async def require_caller(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)] = None,
) -> CallerRbacContext:
    """Verify server-side Bearer JWT/token from `app.state.verifier` on every HTTP call."""
    verifier: BearerRbacTokenVerifier = request.app.state.verifier
    auth_header = (
        f"{credentials.scheme} {credentials.credentials}"
        if credentials is not None
        else None
    )
    raw_token = _extract_bearer_token(auth_header)
    verified = await verifier.verify_token(raw_token)
    if verified is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return resolve_caller_rbac(verified)


CallerDep = Annotated[CallerRbacContext, Depends(require_caller)]


def _format_graph_response(
    result: dict[str, Any],
    *,
    thread_id: str,
    caller_ctx: CallerRbacContext,
) -> AgentQueryResponse:
    interrupts = result.get("__interrupt__") or []
    if interrupts:
        raw_int = interrupts[0]
        payload = getattr(raw_int, "value", raw_int)
        payload_dict = dict(payload) if isinstance(payload, dict) else {"value": str(payload)}
        question = str(
            payload_dict.get("question")
            or "Please specify the RBI regulated entity category for your question."
        )
        return AgentQueryResponse(
            status="interrupted",
            thread_id=str(result.get("thread_id") or thread_id),
            caller_subject=caller_ctx.subject,
            caller_role=caller_ctx.role,
            verdict="clarify",
            flags=list(result.get("flags") or []),
            answer=question,
            citations=[],
            verified_quotes=[],
            rejected_quotes=[],
            retrieval_strategy=result.get("retrieval_strategy"),
            temporal_summary=dict(result.get("temporal_summary") or {}),
            interrupt_payload=payload_dict,
            gate_reason="hitl_clarification_pending",
            pii_audit=dict(result.get("pii_audit") or {}),
        )

    return AgentQueryResponse(
        status="completed",
        thread_id=str(result.get("thread_id") or thread_id),
        caller_subject=caller_ctx.subject,
        caller_role=caller_ctx.role,
        verdict=result.get("verdict") or "refuse",
        flags=list(result.get("flags") or []),
        answer=str(result.get("answer") or ""),
        citations=list(result.get("citations") or []),
        verified_quotes=list(result.get("verified_quotes") or []),
        rejected_quotes=list(result.get("rejected_quotes") or []),
        retrieval_strategy=result.get("retrieval_strategy"),
        temporal_summary=dict(result.get("temporal_summary") or {}),
        interrupt_payload=None,
        gate_reason=result.get("gate_reason"),
        pii_audit=dict(result.get("pii_audit") or {}),
    )


def create_api_app(
    *,
    backend: RegulationBackend | None = None,
    temporal_graph: TemporalGraph | None = None,
    verifier: BearerRbacTokenVerifier | None = None,
    guard: PiiGuard | None = None,
    llm_client: LlmClient | None = None,
    ledger: InMemoryLedgerSink | PostgresLedgerSink | None = None,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
    settings: Settings | None = None,
    today: date | str | None = None,
) -> FastAPI:
    """Create the Phase 5b FastAPI app enforcing server-side bearer RBAC and fail-closed PII sinks."""
    cfg = settings or Settings()
    active_guard = guard or PiiGuard(audit_hmac_key=cfg.pii_audit_hmac_key or None)
    active_verifier = verifier or BearerRbacTokenVerifier.from_settings(
        cfg,
        require_configured=True,
    )

    install_handler_log_redaction(
        logging.getLogger("regagent"),
        guard=active_guard,
        include_root_handlers=True,
    )
    install_handler_log_redaction(
        logging.getLogger("uvicorn"),
        guard=active_guard,
        include_root_handlers=True,
    )

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        tg = temporal_graph or TemporalGraph.from_yaml(
            series_path=cfg.series_graph_path,
            slice_path=cfg.slice_config_path,
        )
        active_backend = backend or QdrantRegulationBackend(settings=cfg)
        if llm_client is not None:
            active_llm = llm_client
        elif backend is None and cfg.gemini_api_key:
            active_llm = GeminiLlmClient.from_settings(settings=cfg)
        else:
            active_llm = DeterministicExtractiveLlmClient()

        owns_ledger = False
        if ledger is not None:
            active_ledger: InMemoryLedgerSink | PostgresLedgerSink = ledger
        elif cfg.postgres_dsn.strip():
            active_ledger = PostgresLedgerSink(
                cfg.postgres_dsn.strip(),
                guard=active_guard,
                setup_schema=True,
            )
            owns_ledger = True
        else:
            active_ledger = InMemoryLedgerSink(guard=active_guard)

        active_sinks = SafeSinkDispatcher(
            guard=active_guard,
            llm_client=active_llm,
            ledger=active_ledger,
            logger=logger,
        )

        saver_cm = (
            nullcontext(checkpointer)
            if checkpointer is not None
            else open_checkpointer(cfg.postgres_dsn)
        )
        with saver_cm as active_saver:
            compiled = build_compliance_graph(
                backend=active_backend,
                temporal_graph=tg,
                guard=active_guard,
                sinks=active_sinks,
                llm_client=active_llm,
                checkpointer=active_saver,
                settings=cfg,
                today=today,
            )
            app_instance.state.cfg = cfg
            app_instance.state.guard = active_guard
            app_instance.state.verifier = active_verifier
            app_instance.state.ledger = active_ledger
            app_instance.state.graph = compiled
            try:
                yield
            finally:
                if owns_ledger and isinstance(active_ledger, PostgresLedgerSink):
                    active_ledger.close()

    app = FastAPI(
        title="India Regulatory Temporal & Entity-Aware KYC Agent",
        version="0.5.0",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def check_loopback_origin(request: Request, call_next: Any):
        origin = request.headers.get("origin")
        if origin and cfg.api_host.strip().lower() in _LOOPBACK_HOSTS and not _is_loopback_origin(origin):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Cross-origin browser requests are forbidden on loopback server."},
            )
        return await call_next(request)

    @app.exception_handler(Exception)
    async def handle_unhandled_exception(request: Request, exc: Exception):
        safe_detail = sanitize_error_message(exc, guard=active_guard, include_traceback=False)
        logger.error("Unhandled API exception on %s: %s", request.url.path, safe_detail)
        if isinstance(exc, SanitizedSinkError):
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"detail": "Safety guard blocked downstream sink; try again without raw identifiers."},
            )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": f"Internal error: {safe_detail}"},
        )

    @app.get("/", include_in_schema=False)
    def ui_home() -> FileResponse:
        return FileResponse(_STATIC_INDEX_PATH, media_type="text/html")

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            snapshot_version=cfg.snapshot_version,
            default_as_of_date=cfg.default_as_of_date,
            postgres_configured=bool(cfg.postgres_dsn.strip()),
            auth_configured=active_verifier.has_auth_configured,
        )

    @app.post("/v1/query", response_model=AgentQueryResponse)
    def query_endpoint(
        payload: QueryRequest,
        request: Request,
        caller_ctx: CallerDep,
    ) -> AgentQueryResponse:
        tid = (payload.thread_id or "").strip() or str(uuid.uuid4())
        compiled = request.app.state.graph
        try:
            result = run_agent_query(
                compiled,
                caller_ctx=caller_ctx,
                query=payload.query,
                entity=payload.entity,
                as_of=payload.as_of,
                thread_id=tid,
                mode=payload.mode,
                k=payload.k,
                clarify_bare_bank=payload.clarify_bare_bank,
            )
        except SanitizedSinkError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Safety guard failed closed; downstream execution blocked.",
            ) from None
        return _format_graph_response(result, thread_id=tid, caller_ctx=caller_ctx)

    @app.post("/v1/resume", response_model=AgentQueryResponse)
    def resume_endpoint(
        payload: ResumeRequest,
        request: Request,
        caller_ctx: CallerDep,
    ) -> AgentQueryResponse:
        compiled = request.app.state.graph
        try:
            # Scrub HITL clarification before Command(resume=...) writes to PostgresSaver checkpoints.
            safe_clarification = active_guard.redact(payload.clarification).redacted_text
        except Exception:  # noqa: BLE001 - fail closed if guard throws
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Safety guard failed closed during HITL resume.",
            ) from None

        try:
            result = resume_agent_query(
                compiled,
                caller_ctx=caller_ctx,
                thread_id=payload.thread_id.strip(),
                resume_value=safe_clarification,
            )
        except KeyError:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Unknown or uninitialized thread_id.",
            ) from None
        except PermissionError:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Caller lacks permission to resume this thread.",
            ) from None
        except SanitizedSinkError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Safety guard failed closed; downstream execution blocked.",
            ) from None

        return _format_graph_response(
            result,
            thread_id=payload.thread_id.strip(),
            caller_ctx=caller_ctx,
        )

    @app.get("/v1/audit", response_model=AuditQueryResponse)
    def audit_endpoint(
        request: Request,
        caller_ctx: CallerDep,
        thread_id: Annotated[str | None, Query(max_length=128)] = None,
        caller_subject: Annotated[str | None, Query(max_length=128)] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> AuditQueryResponse:
        if caller_ctx.role != "compliance_officer":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Audit ledger access requires compliance_officer clearance.",
            )
        active_ledger = request.app.state.ledger
        entries = active_ledger.query_entries(
            thread_id=thread_id,
            caller_subject=caller_subject,
            limit=limit,
        )
        return AuditQueryResponse(
            caller_subject=caller_ctx.subject,
            caller_role=caller_ctx.role,
            count=len(entries),
            entries=entries,
        )

    return app


def create_live_app() -> FastAPI:
    """Factory entrypoint for `uvicorn --factory regagent.api.app:create_live_app`."""
    return create_api_app()


def main() -> None:
    """Run the Phase 5b FastAPI service on loopback host with preserved root redaction logging."""
    cfg = Settings()
    uvicorn.run(
        create_api_app(settings=cfg),
        host=cfg.api_host,
        port=cfg.api_port,
        log_config=None,
    )


if __name__ == "__main__":
    main()
