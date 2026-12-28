# Phase 4 — Backend & API Audit

**Primary File:** `src/regagent/api/app.py` (`1,003` lines)  
**Comparison:** Live Render `v1.0.0-live` (`09462e5`) vs. local `v1.1` branch (`751fce4`).

---

## 1. Discovered Endpoints

| Method | Path | Auth | OpenAPI? | Purpose |
|---|---|---|---|---|
| `GET`, `HEAD` | `/` | Public | No | Single-page Web UI (`index.html`). |
| `GET`, `HEAD` | `/healthz` | Public | No | Shallow liveness (`{"status":"ok"}`). |
| `GET` | `/health` | Public | Yes | Metadata probe (`snapshot_version`, `retrieval_backend`, `demo_token_enabled`, `auth_configured`, `postgres_configured`). |
| `GET` | `/ready`, `/readyz` | Public | No (`ready` absent on live `09462e5` OpenAPI too) | Deep readiness (`SELECT 1` + backend `ping()`; cached `5 s` in `v1.1`). |
| `POST` | `/v1/demo-token` | Public (if `REGAGENT_ENABLE_DEMO_TOKEN=true`) | Yes | Mints `analyst`-only JWT (`scopes=("read",)`). |
| `POST` | `/v1/query` | Bearer JWT (`read` scope) | Yes | Runs LangGraph compliance workflow; returns `completed` or `interrupted`. |
| `POST` | `/v1/resume` | Bearer JWT (`read` scope + exact `caller_subject`) | Yes | Resumes paused HITL `interrupt()` checkpoint. |
| `GET` | `/v1/audit` | Bearer JWT (`compliance_officer` + `audit` scope) | Yes | Lists sanitized `regagent_audit_ledger` rows (`HMAC` digests stripped). |
| `GET` | `/docs`, `/redoc`, `/openapi.json` | Public (if `expose_docs=true`) | — | Swagger UI (`HTTPBearer`). |

---

## 2. Live Production API Probes (`https://india-regulation-compliance-agent.onrender.com`, `09462e5`)

| Test Scenario | Expected | Live Result (`2026-12-28`) | Status |
|---|---|---|---|
| `GET /healthz`, `HEAD /healthz`, `GET /`, `HEAD /` | `200` | `200` (`425–1,311 ms`) | PASS |
| `GET /ready` (3 repeated calls) | `200` fast cached | `200` (`1,150.2`, `1,147.3`, `1,157.5 ms`) — **uncached cross-region RTT** | WARN (`v1.0.0-live`) |
| `POST /v1/query` no auth / forged JWT | `401` | `401`, `cache-control: no-store` | PASS |
| `GET /v1/audit` no auth / with demo `analyst` JWT | `401` / `403` | `401` / `403` | PASS |
| `GET /v1/query` (wrong method) | `405` | `405` | PASS |
| `GET /nonexistent-audit-path` | `404` | `404` | PASS |
| `OPTIONS /v1/query` (`Origin: https://evil.example`) | `403` | `403` (`Cross-origin browser requests are forbidden.`) | PASS |
| `Host: evil.example` spoofing | `400`/`403` | `403` (blocked by Cloudflare edge) | PASS |
| `POST /v1/query` extra field with synthetic Aadhaar `{"query":"test","extra_bad":"3675 9834 6012"}` | `422` **no PII echo** | **`422`, `v1_query_extra_echoes_pii: true`!** | **FAIL (LIVE `P1`)** |
| `POST /v1/query` `{"query":"periodic kyc","mode":"dense_qwen3"}` | `422` on `pgvector` | **`200 completed` (silent fallback/Gemini!)** | **FAIL (LIVE `P2`)** |
| `POST /v1/query` invalid JSON / empty `query` | `422` | `422` / `422` | PASS |

---

## 3. Confirmed `v1.1` Backend & API Bugs (`751fce4`)

1. **Unauthenticated Global Rate-Limit DoS (`app.py:595-606`) — `HIGH / P1`:**
   - **Confirmed dynamically:** `limiter` and `global_v1_limiter` (`rate_limit_rpm * 3`) execute *before* JWT verification (`require_caller`). Sending `16` unauthenticated requests with rotating bogus `Bearer fake-token-{i}-...` strings yielded `[401×15, 429×1]`, and the **next valid authenticated user received `HTTP 429`!** Rotating fake bearer keys also evicts legitimate `tok:<hash>` entries from `limiter._buckets` (`max_keys=2048`).
2. **`/v1/resume` Audit Ledger Drops PII Detections (`app.py:883-945`) — `MEDIUM / P2`:**
   - **Confirmed dynamically:** Calling `/v1/resume` with `clarification="commercial_banks Aadhaar 3675 9834 6012"` returned `pii_audit: {has_pii: true, IN_AADHAAR: 1}` in the HTTP response (and scrubbed raw Aadhaar — `raw_aadhaar_in_ledger: false`), **but persisted `{has_pii: false, total_detections: 0}`** in `InMemoryLedgerSink` / `regagent_audit_ledger`. Compliance audits miss PII introduced during HITL turns.
3. **`Strict-Transport-Security` Emitted Unconditionally on Plain `http://` (`app.py`) — `LOW / P2`:**
   - **Confirmed dynamically:** `GET http://127.0.0.1:8000/healthz` returned `Strict-Transport-Security: max-age=31536000; includeSubDomains`. Only emit HSTS on HTTPS or behind verified TLS-terminating proxy (`X-Forwarded-Proto: https`).
4. **Private Starlette Attribute Mutation (`app.py:609-640`) — `MEDIUM / P2`:**
   - Streaming body-cap mutates `request._receive` inside `BaseHTTPMiddleware` instead of using a pure ASGI wrapper; fragile across Starlette upgrades and misses `Transfer-Encoding` + `Content-Length` smuggling mismatch checks. Signed `Content-Length: +10` probe returned `422` (request reached Pydantic validation rather than failing `400`).
5. **`/ready` Caches `503 degraded` for `5.0 s` & Omits `Cache-Control: no-store` — `LOW / P3`:**
   - Delays recovery visibility after transient Postgres/Qdrant blips and lets intermediary proxies cache readiness status.
6. **`/v1/demo-token` Trusts `request.client.host` Without Trusted Proxy Parsing — `MEDIUM / P2`:**
   - Behind Cloudflare + Render proxies, rotating edge IPs defeat per-IP limiting (or a single proxy IP locks out all demo users simultaneously).
7. **API Version Drift (`app.py:512`):** `FastAPI(version="1.0.0")` is unbumped on `v1.1`.
8. **Missing Pagination Metadata on `/v1/audit`:** Returns `entries` capped at `limit` without `total_count` or cursor, causing the UI KPI to misreport `"Total Requests"`.

---

## 4. `v1.1` Fixes Confirmed Working Locally (Pending Deploy to Render)
- Custom `RequestValidationError` handler scrubs `input` (zero PII echo on `422`).
- Streaming `80 KB` chunked body limit returns `413`.
- `dense_qwen3` / `hybrid_qwen3` on `pgvector` return `422`.
- `/v1/audit?thread_id=a%00b` rejects NUL bytes with `422`.
- Security headers `Permissions-Policy`, `COOP`, `CORP`, and JSON-route CSP present in `v1.1`.
- Fast-refusal path skips `PostgresSaver` checkpoint writes on brand-new threads.
- Per-`thread_id` in-process lock returns `409` on concurrent twin calls (single-worker scope only).
