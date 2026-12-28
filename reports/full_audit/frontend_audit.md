# Phase 3 — Complete Frontend Audit

**Target File (`v1.1`):** `src/regagent/api/static/index.html` (`2,083` lines, `111,130` bytes, `933` lines inline JS)  
**Live Deployment (`09462e5`, `v1.0.0-live`):** `https://india-regulation-compliance-agent.onrender.com/` (`60,761` bytes — **older UI**, lacks `ver-pill`, Evidence Inspector, and `"Start Demo Mode"` redesign)

> **Honesty / Blocked Execution Note:** Automated headless browser / responsive visual testing (`1920×1080` through `360×800`, live click interactions, computed CSS contrast, JS console errors, and screenshots) is **BLOCKED** in this environment because the `chrome_devtools` MCP server is unavailable and `node` is not installed locally (so `node --check` could not run either). See [screenshots/README.md](screenshots/README.md). Every finding below is verified via static HTML/CSS/JS parsing and live HTTP `GET /` inspection.

---

## 1. Structural Verification (`v1.1` `index.html`)

| Check | Result | Status |
|---|---|---|
| Unique DOM `id` attributes | `94` unique IDs | PASS |
| Duplicate DOM `id` attributes | `0` duplicates | PASS |
| Missing `$("...")` JS ID references | `0` missing | PASS |
| `target="_blank"` without `noopener` | `0` | PASS |
| `aria-label=` attributes present | `11` | PASS (partial; icon/drawer triggers covered, table rows lack `role`/`tabindex`) |
| `innerHTML` assignments | `17` | Review (XSS mitigated by `escapeHtml()` first, though DOM APIs are safer) |
| Live deployment matches `v1.1` UI? | **`NO`** (`GET /` returned `60,761` B `v1.0.0-live` UI vs `111,130` B `v1.1`) | **FAIL (Drift)** |

---

## 2. Confirmed Frontend Bugs (`v1.1` `src/regagent/api/static/index.html`)

| ID | Line(s) | Severity | Bug Description | Evidence |
|---|---|---|---|---|
| **FE-01** | `1073` | Low | **Literal markdown backticks rendered in HTML:** `` (`audit` scope) `` prints literal `` ` `` characters instead of `<code>audit</code>`. | Static scan (`literal_backticks_outside_script: [1073]`). |
| **FE-02** | `1158`, `1568-1569`, `2069` | Medium | **`#heroDemoBtn` disappears permanently after `New Conversation` / `Clear`:** `WELCOME_HTML` is captured at line `1158` *before* `loadHealth()` removes `.hidden` from `#heroDemoBtn`. Calling `startNewThread()` restores the stale hidden copy without re-applying `demo_token_enabled`. | `welcome_captured_before_loadHealth: true`. |
| **FE-03** | `1728`, `1264` | Medium | **Hardcoded `min_role: "analyst"` in Evidence Inspector for verified quotes:** Verified quote cards from `compliance_officer`-only memos display an `analyst` role badge in the Evidence Inspector. Also `effective_date` shows `—` whenever `q.act_id !== activeEd.act_id` (e.g., DPDP Act/Rules, interim circulars, amendments, memos). | `hardcoded_min_role_analyst_in_verified_quote: true`. |
| **FE-04** | `1717` | Medium | **HITL prompt ignores backend `interrupt_payload.question`:** Renders a hardcoded string (`"Clarification Required — Choose regulated entity category to resume:"`) even for numeric-divergence or scope clarifications. | `ignores_interrupt_payload_question: true`. |
| **FE-05** | `1528-1531`, `1593` | Medium | **Three `fetch()` calls lack timeouts / `AbortController`:** `/health`, `/ready`, and `/v1/demo-token` call raw `fetch(...)` instead of `fetchWithTimeout(...)`. On a sleeping or hung Render service, the UI stays stuck on `"Connecting…"`. | `has_fetch_without_timeout: ["/health", "/ready", "/v1/demo-token"]`. |
| **FE-06** | `1402-1410` | Medium | **Sign Out leaks previous user's chat feed & query history:** Clicking `Sign Out` clears `sessionStorage["regagent_jwt"]` and `auditEntries`, but leaves `sessionHistory`, `sessionStorage["regagent_history"]`, `lastQueryPayload`, and rendered `feed` messages visible on a shared workstation. | `signout_clears_history: false`, `signout_clears_feed: false`. |
| **FE-07** | `1986` | Low–Medium | **Audit KPI labeled `"Total Requests"` counts only fetched page:** Sums `auditEntries.length` capped by `limit=50/100/200`, misleading officers into thinking the database holds at most `50` requests when more exist. | Static code inspection (`kpiTotal`). |
| **FE-08** | `1509-1514` | Low | **Starter cards don't reset `entitySelect` or `followUpToggle`:** Clicking the Commercial Banks starter card after previously selecting `NBFCs` keeps `entity=nbfcs` active and sends a mismatched request. | Static code inspection (`bindWelcomeActions`). |
| **FE-09** | `1871` | Low | **`/v1/query` client timeout (`60s`) shorter than Render Free cold start (`60–90s`):** Early submit while Render wakes up aborts client-side before the backend responds. | Static code inspection (`timeoutMs = 60000`). |
| **FE-10** | `1883` | Low | **Queries containing PII dropped from Recent History instead of storing `safe_query`:** Safe (no leak), but UX loses the redacted query summary even though the backend already returns `data.safe_query`. | Static code inspection (`pushHistory`). |
| **FE-11** | `1188-1198` | Low | **Minimal Markdown rendering:** `formatRegulatoryText()` converts `**bold**`, inline `` `code` ``, and regulatory refs, but ignores Markdown bullet lists (`- `), numbered lists, and headings (`###`). Also misses plural `Rules 4` / `Sections 18` highlights. | Static code inspection. |
| **FE-12** | `1543-1560` | Low | **System Status detail suppressed:** When `/ready` returns `503 degraded`, `svcVecState` shows generic `"Unavailable"` without naming the failing probe reason; `pgPill` says `"Qdrant + PG17"` regardless of actual Postgres version (`18.7` on Neon). | Static code inspection. |
| **FE-13** | `2005` | Low (A11y) | **Clickable `tr.audit-row` elements lack keyboard focus/semantics:** Mouse-clickable rows have no `tabindex="0"`, `role="button"`, or `Enter`/`Space` handler. | Static code inspection. |

---

## 3. Security & XSS Assessment (`index.html`)

- **XSS Defense:** `escapeHtml()` runs first inside `formatRegulatoryText()` (`L1190`) and on all API-rendered values (`title`, `act_id`, `section_path`, `quote`, `safe_query`, `caller_subject`, JSON preview). No unescaped HTML sink was found.
- **CSV Formula Injection Defense (`L1956-1960`):** Prefixes cells matching `/^[=+\-@\t]/` with `'` and strips CR/LF — solid.
- **CSP Limitation:** Because `2,083` lines live in a single inline file, `GET /` serves `script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'`, weakening XSS defense-in-depth for the bearer JWT stored in `sessionStorage`.
- **Token Storage Trade-off:** `sessionStorage["regagent_jwt"]` clears on tab close (better than `localStorage`), though vulnerable to any XSS if introduced later. HttpOnly cookie auth would require CSRF tokens; acceptable for an API-first demo if inline scripts are extracted.
- **Client-side JWT decoding (`L1359-1369`):** Decodes UTF-8 properly via `TextDecoder` (fixing `atob()` UTF-8 bug from `v1.0`). Display-only — never trusted by the server.

---

## 4. Live `v1.0.0-live` vs. `v1.1` Frontend Feature Gap

All 13 `AUD-20` items noted on `v1.0.0-live` (`/health` green-dot lie, HITL lock on `401/403/429`, draft wipe, `New Thread` race, duplicate citation chips, silent demo-token overwrite, missing `followUp` `thread_id`, `k` max `15`, dead `modeSelect` chip, `atob()` UTF-8 bug) are **fixed in `v1.1` source**, though **NOT yet deployed** to Render (`main` remains on `09462e5`). Note: `/docs` sidebar link (`L785`) still shows even if `REGAGENT_EXPOSE_DOCS=false`.

---

## 5. Responsive Testing Status (`1920×1080` → `360×800`)

| Viewport | CSS Breakpoint Rule Verified | Runtime Browser Test |
|---|---|---|
| `1920 × 1080`, `1440 × 900`, `1366 × 768`, `1024 × 768` | Grid `264px + minmax(0,1fr)`, `.feed-inner max-width: 960px`, `.page-inner max-width: 1120px` | **BLOCKED** (no `chrome_devtools` MCP) |
| `768 × 1024` | `@media (max-width: 980px)`: fixed slide-over rail, 1-col status/info grids, 2-col KPI/temporal grids | **BLOCKED** |
| `390 × 844`, `360 × 800` | `@media (max-width: 640px)`: 1-col starter cards, `90%` user bubble, hidden keyboard hints & status label | **BLOCKED** |
