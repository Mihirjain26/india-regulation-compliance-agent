# Phase 8 — Security & Privacy Audit

**Scope:** Authentication (`mcp/auth.py`), Authorization/RBAC (`mcp/`, `api/`, `agent/`), PII Guard & Sinks (`guardrails/`), HTTP/AppSec (`api/app.py`, `index.html`), Infrastructure/Dependencies (`Dockerfile`, `ci.yml`, `pip-audit`). All tests used synthetic identifiers only; zero secrets read or printed.

---

## 1. Confirmed Security & Privacy Vulnerabilities

| ID | Component | Severity | Finding | Reproduction / Proof |
|---|---|---|---|---|
| **SEC-01** | `src/regagent/api/app.py:595-606` | **High (`P1`)** | **Unauthenticated Global Rate-Limit DoS & Bucket Eviction:** `limiter` and `global_v1_limiter` run *before* bearer JWT verification. An unauthenticated attacker sending random fake `Bearer` strings exhausts `global_v1_limiter` (`rate_limit_rpm * 3`) and evicts legitimate callers (`max_keys=2048`), locking out all valid users with `HTTP 429`. | Dynamically reproduced: 16 fake bearer requests (`401×15, 429×1`) → valid user got **`HTTP 429`**. |
| **SEC-02** | `src/regagent/mcp/auth.py:116, 165` | **High (`P1`)** | **1-byte Static Token Bypass + Whitespace Subject:** `parse_static_tokens_json()` checks `len(token_val.encode()) < 16` *before* `.strip()`, while `BearerRbacTokenVerifier.__init__` strips keys. `" " * 15 + "a"` registers **`"a"`** as a valid `compliance_officer` token with `subject=null`! | Dynamically reproduced: `verify_token("a")` → `role="compliance_officer", sub=None`. |
| **SEC-03** | `src/regagent/mcp/auth.py` | **High (`P1`)** | **Weak JWT Issuance & Scope Coercion:** `issue_rbac_jwt()` accepts a 32-space whitespace secret (`" " * 32`), blank subject (`"   "`), negative TTL (`-60`), 31-year TTL (`10^9`), and omits `jti`. `_verify_jwt()` accepts non-list non-string `"scopes": 123` → `["123"]`. | Dynamically reproduced all 5 cases. |
| **SEC-04** | Live Render `09462e5` (`api/app.py`) | **High (`P1`, LIVE)** | **Live `422` Echoes Raw PII:** Sending `{"query":"test","extra_bad":"3675 9834 6012"}` to live Render echoed `3675 9834 6012` verbatim in the HTTP `422` body. *(Fixed in `v1.1` branch, **NOT yet deployed**.)* | Live HTTPS probe (`v1_query_extra_echoes_pii: true`). |
| **SEC-05** | `src/regagent/agent/injection.py:172, 191` | **High (`P1`)** | **Indirect Prompt-Injection Quarantine Bypass:** Combo plain-comment + zero-width payload skips obfuscation pass; obfuscated comment + inline poison corrupts text offsets and leaves comment intact. | Dynamically reproduced (see `agent_llm_audit.md` `AGT-01`, `AGT-02`). |
| **SEC-06** | `src/regagent/api/app.py:883-945` | **Medium (`P2`)** | **`/v1/resume` Audit Ledger PII Count Loss:** Raw Aadhaar in HITL `clarification` IS scrubbed (`raw_aadhaar_in_ledger: false`), but persisted audit row records `has_pii: false, total_detections: 0` (response shows `1× IN_AADHAAR`). | Dynamically reproduced. |
| **SEC-07** | `src/regagent/api/app.py` | **Medium (`P2`)** | **Demo-Token Abuse & Proxy IP Spoofing:** `/v1/demo-token` trusts `request.client.host` without trusted proxy CIDR config (same issue as `AUD-02`). In-memory `demo_daily_token_limit=200` resets on every Render sleep/restart. No global daily Gemini spend cap. | Code inspection (`config.py`, `app.py`). |
| **SEC-08** | `src/regagent/api/static/index.html:1402-1410` | **Medium (`P2`)** | **Sign Out Retains Previous Session Chat & History:** Shared-browser users still see prior caller's rendered messages and `sessionStorage["regagent_history"]` after clicking Sign Out. | Static audit (`signout_clears_history: false, signout_clears_feed: false`). |
| **SEC-09** | `src/regagent/api/app.py` (CSP & HSTS) | **Low–Medium (`P2`)** | **CSP `'unsafe-inline'` on `/` + Unconditional HSTS on plain `http://`:** Single-file `index.html` forces `script-src 'self' 'unsafe-inline'`, weakening protection for JWT in `sessionStorage`. HSTS emitted on `http://127.0.0.1:8000`. Live Render (`09462e5`) also lacks HSTS, `Permissions-Policy`, `COOP`, `CORP`. | Live probe + dynamic HTTP probe. |
| **SEC-10** | `src/regagent/mcp/server.py` | **Low (`P3`)** | **Standalone FastMCP Server Input & Scope Asymmetry:** Unbounded string lengths, unvalidated `entity`, and `list_compliance_memos` checks role only (not `audit` scope). Currently **not** deployed publicly (good; CC BY 4.0 / OILDL license guardrail). | Code inspection. |

---

## 2. Verified Strong Security Controls
- **Dependency CVEs (`uvx pip-audit` on locked runtime deps, `2026-12-29`):** **`No known vulnerabilities found` (`EXIT=0`)**.
- **Pre-checkpoint PII Scrubbing & Fail-Closed Sinks:** `SafeSinkDispatcher`, `RedactingLoggingFilter`, `sanitize_payload()` (UTF-16 bytes, 10+ digit ints, cycles, raising `__repr__`, dict keys), and binary-safe SQL checks confirm zero raw PII bytes in Postgres checkpoints/ledger.
- **RBAC Isolation:** `analyst` JWT strictly rejected (`403`) on `/v1/audit` live on Render; `regagent_rbac_memos` isolated in separate collection/table; `7/7` security mutation tests pass; `QueryRequest`/`ResumeRequest` enforce `extra="forbid"`.
- **SQL Injection Defense:** All `pgvector_store.py` / `postgres.py` queries use parameterized `%s` bindings (`psycopg3`).
- **XSS & CSV Injection Defense:** `escapeHtml()` runs before formatting in `index.html`; CSV export neutralizes leading `= + - @ \t`; `target="_blank"` uses `noopener`.
- **CORS & Host Protection:** Live `OPTIONS /v1/query` with evil `Origin` returned `403`; spoofed `Host` rejected `403` by Cloudflare.
- **Dockerfile Hardening (`v1.1`):** Base images pinned by SHA-256 digest, non-root `appuser`, read-only `/app` (`chmod -R go-w /app`). *(Not yet deployed to Render `09462e5`.)*
- **Secret Hygiene:** `.env` gitignored and never printed; `HMAC` digests stripped from `/v1/audit`.

---

## 3. Out-of-Scope PII Risk (Disclosed Honestly)
`PiiGuard` is a **structured-identifier** guard (`spacy.blank("en")`, `94.6% P / 95.5% R / 95.1% F1` on `pii_eval_150.jsonl`, `0/25` circular FPs). It does **not** detect free-text names (`PERSON`), street addresses, or 4+ turn deliberate evasion; invalid PAN 4th-letter synthetic strings without context (like `b_36` `'V'`) are intentionally skipped.
