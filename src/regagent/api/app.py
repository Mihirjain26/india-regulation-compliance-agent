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
import re
import threading
import time
import uuid
from collections import defaultdict, deque
from contextlib import ExitStack, asynccontextmanager, nullcontext
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from regagent.agent import (
    DeterministicExtractiveLlmClient,
    GeminiLlmClient,
    ThreadConflictError,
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
    issue_rbac_jwt,
    resolve_caller_rbac,
)
from regagent.mcp.server import QdrantRegulationBackend, RegulationBackend
from regagent.persistence import (
    InMemoryLedgerSink,
    PostgresLedgerSink,
    open_checkpointer,
)
from regagent.retrieval.hybrid import SearchMode
from regagent.retrieval.pgvector_store import PgVectorRegulationBackend
from regagent.schemas import FlagType, Verdict
from regagent.temporal.graph import TemporalGraph

logger = logging.getLogger(__name__)
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_STATIC_INDEX_PATH = Path(__file__).resolve().parent / "static" / "index.html"
_SAFE_THREAD_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MAX_REQUEST_BODY_BYTES = 65_536
_bearer_scheme = HTTPBearer(auto_error=False)

EntityOption = Literal[
    "commercial_banks",
    "small_finance_banks",
    "payments_banks",
    "local_area_banks",
    "regional_rural_banks",
    "urban_cooperative_banks",
    "rural_cooperative_banks",
    "all_india_financial_institutions",
    "nbfcs",
    "asset_reconstruction_companies",
    "authorised_persons",
    "all_regulated_entities",
]


def _parse_csv_set(raw: str) -> set[str]:
    return {item.strip() for item in (raw or "").split(",") if item.strip()}


def _strip_value_hmacs(entry: dict[str, Any]) -> dict[str, Any]:
    """Omit keyed PII HMAC fingerprints from `/v1/audit` HTTP responses by default."""
    out: dict[str, Any] = {}
    for k, v in entry.items():
        if k in ("value_hmac", "value_hmacs"):
            continue
        if isinstance(v, dict):
            out[k] = _strip_value_hmacs(v)
        else:
            out[k] = v
    return out


class _SlidingWindowRateLimiter:
    """Thread-safe in-memory per-client sliding-window limiter (single-worker MVP)."""

    def __init__(self, max_per_minute: int) -> None:
        self._limit = max(0, int(max_per_minute))
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        if self._limit <= 0:
            return True
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            dq = self._buckets[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= self._limit:
                return False
            dq.append(now)
            return True


class QueryRequest(BaseModel):
    """Strict query payload (`extra='forbid'` rejects spoofed `role` or `min_role` fields)."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, max_length=4000)
    entity: EntityOption | None = None
    as_of: str | None = Field(default=None, max_length=10)
    thread_id: str | None = Field(default=None, max_length=128)
    mode: SearchMode = "hybrid"
    k: int = Field(default=10, ge=1, le=25)
    clarify_bare_bank: bool = True

    @field_validator("query")
    @classmethod
    def _non_blank_query(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("query must not be blank.")
        return cleaned

    @field_validator("as_of")
    @classmethod
    def _strict_iso_date(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not _ISO_DATE_RE.match(cleaned):
            raise ValueError("as_of must be YYYY-MM-DD.")
        date.fromisoformat(cleaned)
        return cleaned

    @field_validator("thread_id")
    @classmethod
    def _safe_thread_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not _SAFE_THREAD_ID_RE.match(cleaned):
            raise ValueError("thread_id must match ^[A-Za-z0-9._-]{1,128}$.")
        return cleaned


class ResumeRequest(BaseModel):
    """Strict HITL clarification resume payload."""

    model_config = ConfigDict(extra="forbid")

    thread_id: str = Field(..., min_length=1, max_length=128)
    clarification: str = Field(..., min_length=1, max_length=256)

    @field_validator("thread_id")
    @classmethod
    def _safe_thread_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not _SAFE_THREAD_ID_RE.match(cleaned):
            raise ValueError("thread_id must match ^[A-Za-z0-9._-]{1,128}$.")
        return cleaned

    @field_validator("clarification")
    @classmethod
    def _non_blank_clarification(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("clarification must not be blank.")
        return cleaned


class HealthResponse(BaseModel):
    """Service readiness metadata (never exposes secrets or DSN credentials)."""

    status: str
    snapshot_version: str
    default_as_of_date: str
    postgres_configured: bool
    auth_configured: bool
    retrieval_backend: str = "qdrant"
    demo_token_enabled: bool = False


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


def _is_allowed_origin(origin: str, *, allow_loopback: bool, explicit_origins: set[str]) -> bool:
    cleaned = origin.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if parsed.scheme not in ("http", "https"):
        return False
    if cleaned in explicit_origins:
        return True
    host = (parsed.hostname or "").lower()
    return allow_loopback and host in _LOOPBACK_HOSTS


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
    if credentials is None:
        raw_auth = request.headers.get("authorization")
        raw_token = _extract_bearer_token(raw_auth)
    else:
        raw_token = _extract_bearer_token(f"{credentials.scheme} {credentials.credentials}")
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
        with ExitStack() as stack:
            if backend is not None:
                active_backend = backend
            elif cfg.retrieval_backend == "pgvector":
                active_backend = PgVectorRegulationBackend(
                    dsn=cfg.postgres_dsn.strip(),
                    settings=cfg,
                    min_size=cfg.postgres_pool_min,
                    max_size=max(2, cfg.postgres_pool_max // 2),
                )
            else:
                active_backend = QdrantRegulationBackend(settings=cfg)
            if backend is None and hasattr(active_backend, "close"):
                stack.callback(active_backend.close)

            if llm_client is not None:
                active_llm = llm_client
            elif backend is None and cfg.gemini_api_key:
                active_llm = GeminiLlmClient.from_settings(settings=cfg)
            else:
                if cfg.require_live_llm:
                    raise RuntimeError(
                        "REGAGENT_REQUIRE_LIVE_LLM=true but GEMINI_API_KEY is missing or no LLM client was provided."
                    )
                logger.warning(
                    "Falling back to DeterministicExtractiveLlmClient (no live Gemini key configured)."
                )
                active_llm = DeterministicExtractiveLlmClient()

            if ledger is not None:
                active_ledger: InMemoryLedgerSink | PostgresLedgerSink = ledger
            elif cfg.postgres_dsn.strip():
                active_ledger = PostgresLedgerSink(
                    cfg.postgres_dsn.strip(),
                    guard=active_guard,
                    min_size=cfg.postgres_pool_min,
                    max_size=max(1, cfg.postgres_pool_max // 2),
                    setup_schema=True,
                )
                stack.callback(active_ledger.close)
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
                else open_checkpointer(
                    cfg.postgres_dsn,
                    min_size=cfg.postgres_pool_min,
                    max_size=max(1, cfg.postgres_pool_max // 2),
                )
            )
            active_saver = stack.enter_context(saver_cm)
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
            app_instance.state.backend = active_backend
            app_instance.state.graph = compiled
            yield

    app = FastAPI(
        title="India Regulatory Temporal & Entity-Aware KYC Agent",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if cfg.expose_docs else None,
        redoc_url="/redoc" if cfg.expose_docs else None,
        openapi_url="/openapi.json" if cfg.expose_docs else None,
    )

    allowed_hosts = sorted(_parse_csv_set(cfg.allowed_hosts))
    if allowed_hosts:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)

    explicit_origins = {o.rstrip("/") for o in _parse_csv_set(cfg.allowed_origins)}
    allow_loopback_origins = cfg.api_host.strip().lower() in _LOOPBACK_HOSTS
    limiter = _SlidingWindowRateLimiter(cfg.rate_limit_rpm)
    demo_limiter = _SlidingWindowRateLimiter(10)
    diag_logger = logging.getLogger("uvicorn.error")
    diag_logger.info(
        "API host policy: allowed_hosts=%s allowed_origins=%s",
        allowed_hosts,
        sorted(explicit_origins),
    )
    probe_logged: set[tuple[str, str, int]] = set()

    @app.middleware("http")
    async def security_and_origin_middleware(request: Request, call_next: Any):
        req_host = (request.headers.get("host") or "").strip()
        origin = request.headers.get("origin")
        if origin and not _is_allowed_origin(
            origin,
            allow_loopback=allow_loopback_origins,
            explicit_origins=explicit_origins,
        ):
            diag_logger.warning(
                "Blocked Origin on %s %s host=%r", request.method, request.url.path, req_host
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Cross-origin browser requests are forbidden."},
            )

        content_len = request.headers.get("content-length")
        if content_len:
            try:
                if int(content_len) > _MAX_REQUEST_BODY_BYTES:
                    return JSONResponse(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        content={"detail": "Request payload exceeds maximum allowed size."},
                    )
            except ValueError:
                return JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content={"detail": "Invalid Content-Length header."},
                )

        if request.url.path.startswith("/v1/"):
            client_key = request.client.host if request.client else "unknown"
            if not limiter.allow(client_key):
                return JSONResponse(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    content={"detail": "Rate limit exceeded; retry shortly."},
                )

        response = await call_next(request)
        if response.status_code >= 400:
            key = (request.method, request.url.path, response.status_code)
            if key not in probe_logged or request.url.path in ("/", "/healthz"):
                probe_logged.add(key)
                diag_logger.warning(
                    "HTTP %d on %s %s host=%r",
                    response.status_code,
                    request.method,
                    request.url.path,
                    req_host,
                )
        elif request.url.path in ("/", "/healthz"):
            key = (request.method, request.url.path, response.status_code)
            if key not in probe_logged:
                probe_logged.add(key)
                diag_logger.info(
                    "Probe OK %d on %s %s host=%r",
                    response.status_code,
                    request.method,
                    request.url.path,
                    req_host,
                )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/v1/"):
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path == "/":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline'; object-src 'none'; "
                "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
            )
        return response

    @app.exception_handler(Exception)
    async def handle_unhandled_exception(request: Request, exc: Exception):
        req_id = str(uuid.uuid4())
        safe_detail = sanitize_error_message(exc, guard=active_guard, include_traceback=False)
        logger.error("Unhandled API exception req_id=%s path=%s: %s", req_id, request.url.path, safe_detail)
        if isinstance(exc, SanitizedSinkError):
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "detail": "Safety guard blocked downstream sink; try again without raw identifiers.",
                    "request_id": req_id,
                },
            )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error.", "request_id": req_id},
        )

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    def ui_home() -> FileResponse:
        if not _STATIC_INDEX_PATH.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Web UI asset not found.",
            )
        return FileResponse(_STATIC_INDEX_PATH, media_type="text/html")

    @app.api_route("/healthz", methods=["GET", "HEAD"], include_in_schema=False)
    def liveness() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", include_in_schema=False)
    @app.get("/readyz", include_in_schema=False)
    def readiness(request: Request) -> JSONResponse:
        checks: dict[str, str] = {}
        ok = True
        active_backend = request.app.state.backend
        if hasattr(active_backend, "ping"):
            try:
                active_backend.ping()
                checks["retrieval"] = "ok"
            except Exception:  # noqa: BLE001 - report dependency outage cleanly
                checks["retrieval"] = "unavailable"
                ok = False
        else:
            checks["retrieval"] = "in_memory"

        active_ledger = request.app.state.ledger
        if isinstance(active_ledger, PostgresLedgerSink):
            try:
                active_ledger.ping()
                checks["postgres"] = "ok"
            except Exception:  # noqa: BLE001 - report dependency outage cleanly
                checks["postgres"] = "unavailable"
                ok = False
        else:
            checks["postgres"] = "in_memory"

        return JSONResponse(
            status_code=status.HTTP_200_OK if ok else status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "ready" if ok else "degraded", "checks": checks},
        )

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            snapshot_version=cfg.snapshot_version,
            default_as_of_date=cfg.default_as_of_date,
            postgres_configured=bool(cfg.postgres_dsn.strip()),
            auth_configured=active_verifier.has_auth_configured,
            retrieval_backend=cfg.retrieval_backend,
            demo_token_enabled=bool(cfg.enable_demo_token),
        )

    @app.post("/v1/demo-token")
    def demo_token_endpoint(request: Request) -> dict[str, Any]:
        """Issue a short-lived analyst-only JWT when `REGAGENT_ENABLE_DEMO_TOKEN=true`."""
        if not cfg.enable_demo_token:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Demo token endpoint is disabled.",
            )
        client_key = request.client.host if request.client else "unknown"
        if not demo_limiter.allow(client_key):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Demo token rate limit exceeded; retry shortly.",
            )
        secret = cfg.mcp_jwt_secret.strip()
        if len(secret.encode("utf-8")) < 32:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Demo token signing is not configured.",
            )
        ttl = max(60, min(int(cfg.demo_token_ttl_seconds), 3600))
        subject = f"demo_{uuid.uuid4().hex[:8]}"
        token = issue_rbac_jwt(
            subject=subject,
            role="analyst",
            scopes=("read",),
            secret=secret,
            issuer=cfg.mcp_jwt_issuer,
            audience=cfg.mcp_jwt_audience,
            expires_in_seconds=ttl,
        )
        return {
            "token": token,
            "subject": subject,
            "role": "analyst",
            "expires_in_seconds": ttl,
        }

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
        except PermissionError:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Caller lacks permission to access this thread_id.",
            ) from None
        except ThreadConflictError:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Thread is paused awaiting clarification; use POST /v1/resume.",
            ) from None
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from None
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
        except ThreadConflictError:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Thread is not paused awaiting clarification.",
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
        if caller_ctx.role != "compliance_officer" or "audit" not in caller_ctx.scopes:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Audit ledger access requires compliance_officer role and 'audit' scope.",
            )
        active_ledger = request.app.state.ledger
        raw_entries = active_ledger.query_entries(
            thread_id=thread_id,
            caller_subject=caller_subject,
            limit=limit,
        )
        entries = [_strip_value_hmacs(e) for e in raw_entries]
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
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    cfg = Settings()
    uvicorn.run(
        create_api_app(settings=cfg),
        host=cfg.api_host,
        port=cfg.api_port,
        log_config=None,
    )


if __name__ == "__main__":
    main()
