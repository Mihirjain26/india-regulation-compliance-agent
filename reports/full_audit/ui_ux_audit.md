# Phase 3 — UI/UX Enterprise RegTech Design Audit

**Subject:** `v1.1` Redesigned UI (`src/regagent/api/static/index.html`) vs. Live `v1.0.0-live` (`https://india-regulation-compliance-agent.onrender.com/`)  
**Visual Inspection Status:** Static CSS/layout/copy review completed. **Live rendered screenshot & WCAG contrast sampling BLOCKED** (no `chrome_devtools` MCP server available).

---

## 1. Visual Architecture Review (`v1.1` Redesign vs. `v1.0.0-live`)

The `v1.1` redesign (`345b85a`) is a major leap over the live `v1.0.0-live` developer dashboard:
- **Positioning & Hierarchy:** Strong enterprise RegTech visual language — Deep Navy/Slate (`#080d16` / `#0f172a`), Electric Blue (`#3b82f6`), Teal (`#14b8a6`), light/dark toggle (`data-theme`), and hero headline *"Regulatory Intelligence, Backed by Evidence."*
- **Domain Differentiation:** Verdict left-border color-coding (`answer`=green, `clarify`=amber, `refuse`=red), explicit callout banners (`Not Yet Effective`, `Superseded / Stale Source`, `Corpus Gap 2016–2025`), temporal metadata ribbon, verbatim serif quote cards, and slide-over **Evidence Inspector** drawer communicate the engineering moat immediately.
- **Dedicated Navigation:** Splitting **Compliance Chat**, **Audit Ledger** (KPIs + verdict filters + CSV export), and **System Status** (3 independent API / Vector DB / PostgreSQL cards) fixes discoverability completely.
- **Important Deploy Gap:** Recruiters opening `https://india-regulation-compliance-agent.onrender.com/` today still see the **old `v1.0.0-live` UI**, not this redesign.

---

## 2. UX Gaps & Polish Opportunities

1. **Cold-Start Experience (High Impact on Recruiters):** Render Free sleeps after 15 min idle (`~60–90 s` wake-up). Adding an honest *"Waking free-tier server… (~60s on first load)"* progress state after `4 s` on `/health` prevents visitors from assuming the site is broken.
2. **Evidence Inspector Full Passage for Citations (High Value):** Clicking a **Retrieved Citation** chip currently shows *"Full chunk body is not returned on the public API payload for retrieved-only references."* Adding a lightweight authenticated `GET /v1/chunks/{chunk_id}` (RBAC-enforced!) turns the Evidence Inspector into a true source-document reader.
3. **Markdown Formatting for Multi-Point Regulatory Answers:** Gemini responses frequently contain bullet lists, numbered rules, and sub-headings; rendering `<ul>`, `<ol>`, and `<h4>` safely (escaped first) makes long V-CIP/DPDP answers vastly more scannable.
4. **Sidebar Density on Laptop Screens (`1366×768`):** The rail (`264px`) holds Brand + New Conversation + 4 Nav items + Auth Card + Recent Queries + **expanded** Query Parameters (`open` by default, `L852`). Collapsing Query Parameters by default on heights `< 820px` keeps Recent Queries and Auth comfortable without scrolling.
5. **Audit Ledger Accuracy:** Rename `"Total Requests"` → `"Loaded Requests"` (or return `total_count` from `/v1/audit`) and add server-side cursor pagination beyond `limit=200`.
6. **External Asset Hygiene (CSP):** Move CSS and JS into `/static/app.css` and `/static/app.js` served via FastAPI `StaticFiles` so CSP can drop `'unsafe-inline'`.
7. **Live Contrast Verification:** Token `--muted: #8494aa` on `--surface: #0f172a` yields solid approximate readability (needs browser-verified luminance check against WCAG AA `4.5:1`, especially at `0.63rem`–`0.69rem` badge/label sizes — consider bumping tiny `0.60–0.65rem` labels to `0.68rem–0.72rem` minimum).
8. **Micro-copy Consistency:** Remove literal backticks at `L1073`, match `README.md` demo button label to `"Start Demo Mode (Analyst)"`, and hide `/docs` nav link when backend reports `expose_docs: false`.
9. **Smooth Conversation Continuity:** Auto-clear `entitySelect` when clicking a starter card lacking `data-entity`, and allow saving `data.safe_query` (redacted!) in Recent History instead of silently dropping PII queries.
10. **First-Time Portfolio Demo Flow:** Offer a single `"Run Sample Query"` hint after clicking `Start Demo Mode (Analyst)` so recruiters complete a full cited query in 2 clicks.
