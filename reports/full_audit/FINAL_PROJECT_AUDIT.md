# Phase 14 — Final Project Health Audit (`regagent`)

**Project:** India Regulatory Temporal & Entity-Aware KYC Agent (`regagent`)  
**Audit Date:** `2026-12-29` | **Code Audited:** `039903d` → `v1.1` (`751fce4`, `127` commits) + Live Render `v1.0.0-live` (`09462e5`)  
**Method:** Read-only code inspection, Git history review, live non-destructive Render + Neon checks, dynamic Python reproductions, `ruff`, `pytest tests/unit` (`319` passed), `pip-audit` (`0` CVEs), and controlled local concurrency profiling.

---

## 1. Executive Summary

`regagent` has **genuinely strong core AI-engineering bones**: a bounded LangGraph workflow (avoiding brittle ReAct loops), deterministic temporal law verification outside the LLM (exposing upstream `vaquill/open-india-law` tagging all 21 withdrawn Master Circulars as `in_force`), fail-closed pre-checkpoint PII scrubbing with real SQL byte verification, FastMCP server-side RBAC backed by hand-written security mutants, zero-CVE locked dependencies, and honest negative-result reporting (disabled FlashRank MiniLM reranker, burned `n=22` held-out disclosure, `0/39` judge calibration transparency).

However, **neither the live Render deployment (`09462e5`) nor the latest `v1.1` branch (`751fce4`) is ready for real production traffic today.** Live Render is still running `v1.0.0-live` — actively leaking PII in `422` bodies, taking `1.15 s` per `/ready` call, and exposing the old UI. Meanwhile, `v1.1` Waves 1–4 resolved many serious `v1.0` flaws (`35/36` vs `5/36` on targeted unseen cases), **yet introduced or left open several High-severity security, injection-quarantine, temporal, quote-gate, and live-Neon schema-migration bugs** that slipped past `319` green unit tests.

---

## 2. Project Evolution Summary
- **Days 0–6:** Built curated 51-instrument / 48-edge RBI KYC + DPDP Act/Rules slice (`3,574` deduped chunks), locked 76-query golden set (`54 dev / 22 heldout`), ran 16-variant retrieval ablation (`87.8%` R@5 extracted / `96.7%` oracle+temporal), disabled FlashRank MiniLM (`FM-20`).
- **Phases 4–6:** Added deterministic temporal engine, Presidio `2.2.366` India PII guard (`95.1%` F1), fail-closed sinks, FastMCP RBAC, LangGraph agent + HITL + PostgresSaver, and froze `pre-heldout` (`18/22 = 81.8%` live Gemini, `20/22 = 90.9%` flags).
- **`v1.0.0` → `v1.0.0-live`:** Hardened Docker API, removed `flashrank`/moved `pandas`+`pyarrow` to `ingest`, pivoted zero-card to Neon `pgvector` `halfvec(3072)` + pure-SQL Okapi BM25, deployed Render Free (`09462e5`).
- **`v1.1` Waves 1–4 (`e9566fd` → `751fce4`):** Audited `v1.0.0-live` (`AUD-01..34`), hardened security/pool/timeouts/telemetry/UI/CI eval gate, ran 36-case targeted comparison (`5/36 → 35/36`). **Not yet merged to `main` or deployed to Render.**

---

## 3. Complete Bug Statistics (`MASTER_BUG_REGISTER.md`)

| Category | Count |
|---|---:|
| **Confirmed Open Bugs (`BUG-01`..`BUG-32`)** | **`32`** (`2` live-only `09462e5`, `30` in `v1.1` / shared) |
| — Critical (`P0`) | **`0`** |
| — High (`P1`) | **`14`** (`BUG-01`..`BUG-14` — incl. `1` live-only `422` PII echo) |
| — Medium (`P2`) | **`14`** (`BUG-15`..`BUG-28` — incl. `1` live-only `09462e5` drift) |
| — Low (`P3`) | **`4`** (`BUG-29`..`BUG-32`) |
| **Potential Operational Risks** | **`1`** (`BUG-33`: unbounded Neon checkpoint/ledger growth) |
| **Historical Bugs Fixed (`FM-01..22` + `AUD-*` subset)** | **`~35`** (verified closed in `v1.1` `751fce4`) |
| **Blocked Checks** | Browser/responsive visual screenshots (`1920×1080`–`360×800`), `node --check`, live Neon destructive failover, heavy Render stress, local integration suite re-run |

---

## 4. Component-Wise Scores (0–10, Honest Engineering Scale)

| Component | Score | Justification |
|---|---:|---|
| **Frontend** | **6.5 / 10** | Big `v1.1` leap (Inspector, KPIs, 3 health cards), but un-deployed, inline CSP `'unsafe-inline'`, `FE-01..13` bugs, zero browser tests. |
| **Backend** | **6.5 / 10** | Clean modular architecture, shared pool & circuit breaker in `v1.1`; penalized for unauthenticated rate-limit DoS, `_receive` mutation, double retries, `version="1.0.0"`. |
| **API** | **6.5 / 10** | Strict `extra="forbid"`, `422` scrub in `v1.1`, clean HTTP semantics; penalized for live `09462e5` `422` PII echo & `dense_qwen3=200`, proxy IP trust, missing `/v1/audit` total count. |
| **RAG** | **7.5 / 10** | Strong grounded architecture, intra-act dedupe, explicit cross-entity separation, honest negative results; missing claim-level entailment & plain-RAG baseline run. |
| **Retrieval** | **7.0 / 10** | `87.8%` R@5 extracted / `96.7%` temporal oracle on Qdrant, `0.00 pp` dense parity on Neon; penalized for unmigrated live Neon `tsv` (`DB-01`) and broken ref tokens (`DB-02`). |
| **Temporal Engine** | **7.5 / 10** | Standout feature solving real upstream corpus defects (`FM-01`/`FM-02`/`FM-15`); penalized for `TMP-01` (Consent Mgr + S8(5)), `TMP-02` (stray chunk gap flip), `TMP-03` (`authorised_persons`), `TMP-04` (UTC default). |
| **LLM & Agent Workflow** | **6.5 / 10** | Bounded LangGraph + HITL + substring gate are excellent design choices; penalized for `injection.py` combo/offset/FP bugs (`AGT-01..03`), `section_path=""` wildcard (`AGT-04`), double retries (`AGT-05`), `temp=0` flips (`4/22`). |
| **Security** | **5.5 / 10** | Strong RBAC mutants, SQL parameterization, `0` CVEs; **pulled down** by `BUG-02` (unauth global DoS), `BUG-03/04` (1-byte static token, blank secret, scope coercion), `BUG-05/06` (injection bypass), live `BUG-01` (`422` PII echo). |
| **Privacy** | **8.0 / 10** | Best-in-class structured-identifier PII guard (`95.1%` F1, `0/25` circular FPs), fail-closed sinks/logs, zero SQL PII bytes; penalized for live `09462e5` `422` echo & `/v1/resume` ledger count drop (`BUG-15`). |
| **Database** | **6.5 / 10** | Clean Neon `halfvec(3072)` + pure-SQL Okapi BM25 (`84 MB`), fast `5s` fail timeout in `v1.1`; penalized for unmigrated live `tsv` (`DB-01`), broken ref tokens (`DB-02`), no Alembic migrations, no retention pruning (`BUG-33`). |
| **Performance** | **5.0 / 10** | Local `InMemory` caps at `~28.5–36 req/s` (`27.5 ms` linear CPU serialization); live Render `09462e5` takes `1.15 s` `/ready` and `6.5–8.4 s` median queries (`60–90 s` cold start). Adequate for demo, weak for production load. |
| **Deployment** | **5.5 / 10** | Pinned digests + read-only `/app` + `region: singapore` exist in `v1.1`, **but prod `main` is stuck on `09462e5`**, CI ignores `v1.1`, zero staging/rollback automation, single free worker. |
| **Testing** | **7.5 / 10** | `319` passing unit tests + `7` security mutants + CI `pip-audit` + honest eval hygiene; penalized for missing edge-case/negative assertions (`BUG-02..14` slipped through), zero frontend tests, unexecuted baseline & `0/39` judge labels. |
| **Documentation** | **7.5 / 10** | Unusually thorough and intellectually honest (`ADR.md`, `failure_modes.md`, `EVAL.md`, `DEPLOY.md`); penalized for systematic drift (`PostgreSQL 17` vs `18.7`, `79 MB` vs `84 MB`, `299`/`305` vs `319`, `gemini-2.5-flash`). |

---

## 5. Five Biggest Engineering Weaknesses

1. **Production-vs-Branch Split + Unmigrated Live Neon Schema (`BUG-01`, `BUG-13`, `BUG-14`, `BUG-22`):** Live Render still serves vulnerable `09462e5` (echoing raw PII on `422`, `1.15 s` `/ready`), while Wave 3's `tsv` fix (`title`/`section_path` + ref tokens) never actually took effect on live Neon because there is no migration tool.
2. **Pre-Auth Rate Limiting & Auth Validation Gaps (`BUG-02`, `BUG-03`, `BUG-04`):** Any unauthenticated caller can DoS every legitimate user via rotating fake `Bearer` tokens, and edge-case inputs allow 1-byte static tokens, whitespace secrets, extreme TTLs, and coerced integer scopes.
3. **Broken Injection Quarantine & Benign Query False Positives (`BUG-05`, `BUG-06`, `BUG-07`):** Combo/obfuscated indirect injections both bypass stripping AND corrupt legal text via shifted offsets, while legitimate compliance questions (`"set up a compliance officer role"`, `"summarize internal instructions"`) are blocked outright.
4. **Incomplete Quote Verification & Substring-vs-Entailment Gap (`BUG-08` + `judge_calibration_dev.csv 0/39`):** Empty `section_path: ""` remains a wildcard; verbatim substring matching cannot detect unsupported synthesis claims or paraphrased legal advice.
5. **Single-Worker Sync CPU/Network Bottlenecks + Double SDK Retries (`BUG-09` + Performance):** Linear `~30 req/s` CPU cap even in memory, nested `google-genai` retries risking `>25 s` stalls on `503`s, and cross-region Render→Neon latency on Free tier.

---

## 6. Production Readiness Verdict

> **Verdict: Suitable for a *Controlled Portfolio Demonstration* (once `BUG-01`..`BUG-14` are fixed and `v1.1` is deployed to Render Singapore) — NOT ready for real enterprise/production compliance use.**

For a **fresher/early-career AI Engineering portfolio**, the architecture, evaluation rigor, failure honesty, and security/privacy engineering stand **well above typical RAG demos**. It cannot be labeled production-ready for real regulated institutions until: (1) all `14` High-severity bugs are patched and covered by regression tests, (2) live Neon `tsv` is migrated properly, (3) `v1.1` is deployed and verified end-to-end in a real browser across viewports, and (4) claim-level entailment + human-calibrated evals + distributed concurrency/SLA infra are in place.

---

## 7. Prioritized Improvement Roadmap

- **P0 (Immediate — Before Merging `v1.1` to `main` & Deploying):**
  1. Fix pre-auth rate-limiter ordering (`BUG-02`: IP limiter pre-auth, `sub`/global limiter post-auth).
  2. Fix `mcp/auth.py` `.strip()`-before-length, blank `sub`/secret, TTL bounds, `jti`, strict `list[str]` scopes (`BUG-03`, `BUG-04`).
  3. Fix `injection.py` combo bypass, shifted-offset text deletion, and benign compliance-officer FPs (`BUG-05`, `BUG-06`, `BUG-07`).
  4. Require non-empty `section_path` in `verify.py` (`BUG-08`).
  5. Disable `google-genai` internal retry loops in `llm.py`/`embed.py` (`BUG-09`).
  6. Merge & deploy patched `v1.1` to Render **Singapore** (closes live `BUG-01` `422` PII echo & `BUG-22`!).
- **P1 (Core Correctness & Data Integrity):**
  7. Fix `check.py` Consent Manager + `Section 8(5)` (`BUG-10`), stray-chunk `corpus_gap` flip (`BUG-11`), `authorised_persons` post-`2025-11-28` (`BUG-12`).
  8. Write & run idempotent Neon migration script to rebuild `tsv` with `title`/`section_path` and fix `_extract_ref_tokens` (`BUG-13`, `BUG-14`).
  9. Persist `/v1/resume` PII counts in `regagent_audit_ledger` (`BUG-15`), switch `parse_as_of()` to `today_ist()` (`BUG-16`), fix `InMemory` multi-entity memo drop (`BUG-17`), reject `NaN`/`Inf` in `format_halfvec` (`BUG-18`).
  10. Add `v1.1` branch trigger to `.github/workflows/ci.yml` and add regression tests for all `BUG-02..18`.
- **P2 (Reliability, UX, Architecture & Eval Maturity):**
  11. Fix `index.html` bugs (`FE-01`..`FE-13`, incl. `WELCOME_HTML`, hardcoded `min_role`, `interrupt_payload.question`, fetch timeouts, Sign Out clear).
  12. Move body-cap to pure ASGI middleware (`BUG-19`), parse trusted proxy CIDRs + persist demo quota (`BUG-20`), gate HSTS to HTTPS (`BUG-21`), add Neon checkpoint retention + append-only trigger (`BUG-33`).
  13. Complete `39/39` human labels on `judge_calibration_dev.csv`, compute Cohen's κ, run `run_e2e_baseline.py` against live Gemini, and run a Playwright/browser multi-viewport screenshot pass.
  14. Add Alembic migrations, Postgres advisory locks (if scaling `>1` worker), and extract CSS/JS out of `index.html` to drop `'unsafe-inline'` CSP.
- **P3 (Cleanup & Docs):**
  15. Move `huggingface-hub` & `pypdf` into `ingest` extra; remove dead `rerank.py` / `qwen3` branches; close `QdrantClient` in `index.py`/`memos.py`; fix `YEAR_MAX=2026`, `version="1.1.0"`, and sync all docs (`PostgreSQL 18.7`, `84 MB`, `319` tests, `gemini-3.5-flash-lite`, demo button name).
