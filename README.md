# India Regulatory Temporal & Entity-Aware KYC Agent

[![CI](https://github.com/Mihirjain26/india-regulation-compliance-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Mihirjain26/india-regulation-compliance-agent/actions/workflows/ci.yml)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-Render%20%2B%20Neon%20pgvector-2ea44f)](https://india-regulation-compliance-agent.onrender.com)

> **Live Demo:** **[india-regulation-compliance-agent.onrender.com](https://india-regulation-compliance-agent.onrender.com)** ([Swagger `/docs`](https://india-regulation-compliance-agent.onrender.com/docs)) — click **`Start Demo Mode (Analyst)`** (on `v1.1`; currently `v1.0.0-live` shows `Try Demo (Analyst JWT)` until promoted) to get a 15-minute read-only token and test live Hybrid RRF, temporal warnings, HITL clarification, and injection refusal. *(Hosted on Render Free + Neon Free: expect a ~60–90 s cold start after 15 min idle. Verified live `2026-12-28`: `200` on `/ready`, `1/0` verified/rejected quotes on lookup, `['stale_source', 'superseded']` on 2014 MC, `refuse` on injection, and HITL pause/resume.)*

**Answers:** *"Which RBI KYC instruction applies to my entity type, and which edition was in force on date D?"*  
**Stack:** Python 3.12 · LangGraph · FastMCP · FastAPI · Qdrant · PostgreSQL 17 · Presidio · Gemini · `uv`  
**Data:** 51 RBI KYC instruments + DPDP Act 2023 & Rules 2025 (3,574 chunks), built from `vaquill/open-india-law` (CC BY 4.0, gated on Hugging Face) and MeitY Gazette PDF `G.S.R. 846(E)`. Informational research tool only — **not legal advice**.

### Headline Results

**V2 (`v2` branch, `pgvector` hybrid, `dev` `n = 54` / `45` — full caveats in [docs/EVAL_V2.md](docs/EVAL_V2.md)):**

| Measure | Config | n | Result |
|---|---|---:|---|
| Verdict accuracy (`answer` / `clarify` / `refuse`) | `k=10 + expand`, `rerank=none` (default, `runs=1`) | 54 | **52/54 (96.3%)**, 95% CI 87.5%–99.0% (v1 regex: 47/54) |
| Exact temporal/entity flags | `k=10 + expand`, `rerank=none` | 54 | **54/54 (100.0%)** *(incl. +2 golden `beyond_snapshot` delta vs v1)* |
| False-refusal rate / `answer_facts` | `k=10 + expand`, `rerank=none` | 45 | **2/45 (4.4%)** / **93.3%** (v1 regex: 7/45 / 81.8%) |
| Retrieval `cid R@10` / `cid MRR` (extracted) | `E1b` (`k=10+exp`) vs `E4-lite` (`220c / 4.5s`) | 45 | 90.0% / 0.691 → **93.3% / 0.864** *(reranker opt-in: 11.1% fail-open)* |
| Opt-in reranker E2E (`k=5 + gemini 220c/4.5s`) | `runs=1`, synthesis-only p95 & multihop | 54 | 51/54 (94.4%), `kyc_dpdp_multihop` **4/4**, p95 **5.95 s** (vs 9.70 s) |

**V1 baseline ([docs/EVAL.md](docs/EVAL.md)):**

| Measure | Split | n | Result |
|---|---|---:|---|
| Recall@5, extracted entity/date filters | dev | 45 | 87.8% (oracle entity/date: 92.2% R@5; + temporal pre-filter: 96.7% R@5) |
| Wrong-entity result at rank 1 | dev | 35 | 8.6% filtered vs. 40.0% unfiltered dense |
| Verdict accuracy (`answer` / `clarify` / `refuse`), live Gemini | held-out | 22 | 18/22 (81.8%) on pre-registered run 1; variance runs 2–3: 17–19/22 |
| Temporal flag accuracy (rule-based code) | held-out | 22 | 20/22 (90.9%); `not_yet_effective`: 66.7% P / 100.0% R |
| Quote gate (live Gemini) | held-out | 22 | 3 of 17 proposed quotes rejected (17.6%, not verbatim); 2 answers became refusals |
| MiniLM reranker (`ms-marco-MiniLM-L-12-v2`) | dev | 45 | −11.1 pp Recall@5 (Gemini hybrid); disabled |

*`blind_eval_v1` (n=100) does not exist in this repo. V1 held-out (n=22) is burned and merged with `v1_1_blind` (n=36) into [eval/v2/regression.jsonl](eval/v2/regression.jsonl) (n=58); fresh `eval/v2/unseen.jsonl` (n=40) is pending independent authoring and one-shot Day 13 evaluation. Verbatim substring checks prove a quote exists in the corpus — they do **not** verify legal entailment of the claim.*

---

## Architecture

```mermaid
flowchart TD
    UI["Web UI (GET /) & API (/v1/*)"] --> AUTH["Bearer JWT RBAC + extra='forbid'"]
    AUTH --> PII["Presidio PII Guard (pre-checkpoint scrub)"]
    PII --> RT["LangGraph Router & HITL interrupt()"]
    RT --> QD["Hybrid RRF (Qdrant or Neon pgvector) + eligible_act_ids()"]
    QD --> GATE["Deterministic Temporal & Flag Gate"]
    GATE --> GEN["Gemini 3.5 Flash-Lite + Substring Quote Verifier"]
    GEN --> PG["PostgresSaver Checkpoints & Audit Ledger"]
    GEN --> OUT["answer | clarify | refuse + verified quotes + flags"]
```

### Design Decisions
- **Evaluation discipline:** Frozen 76-query golden set (54 dev / 22 held-out, SHA-256 recorded), `pre-heldout` git tag (`f3e4762`), pre-registered blind run 1 (plus 2 LLM-variance runs), Wilson CIs, and a 23-item failure log ([docs/failure_modes.md](docs/failure_modes.md)).
- **Deterministic temporal truth outside the LLM:** Upstream `vaquill/open-india-law` tags all 2,640 RBI instruments `in_force` — including all 21 withdrawn pre-2016 Master Circulars. Hand-audited `knowledge/series.yaml` (48 edges) + `commencement.yaml` (`on or about 2027-05-13`) keeps legal flags deterministic even when `temperature=0.0` flips LLM verdicts.
- **Error analysis & negative results:** Fixing one spurious `superseded` flag on in-force 2025 `Repeal and Saving` sections resolved 11 of 22 dev mismatches; `not_yet_effective` false positives (FP = 2) and the dropped FlashRank MiniLM reranker (`FM-20`) are logged directly.
- **Safety and reliability measures:** FastMCP HTTP RBAC (verified with 7 hand-written mutations of the auth and filter code), pre-checkpoint PII scrubbing (verified zero raw PII in Postgres SQL tables/blobs; `95.1%` micro F1 on `pii_eval_150.jsonl`), fail-closed sink/log redaction, XML-escaped prompt-injection quarantine, `TrustedHostMiddleware`/Origin/rate/body limits (pure ASGI 64 KB cap, PII-scrubbed `422`), post-auth rate limiting, LLM circuit breaker, per-`thread_id` concurrency lock, and **`400` unit tests + `pip-audit` in GitHub Actions CI**.

---

## Build the Index & Run Locally

### 1. Start Services & Install Dependencies
```bash
docker compose up -d
uv sync --extra ingest   # add --extra ingest for corpus building & tests (API-only image skips pandas/pyarrow)
```
Configure `.env` with `GEMINI_API_KEY` and `REGAGENT_MCP_JWT_SECRET` (≥32 bytes; optional `REGAGENT_POSTGRES_DSN` for Postgres persistence instead of in-memory storage).

### 2. Build the Index (Requires Gated Dataset Access)
Request access to `vaquill/open-india-law` on Hugging Face (`huggingface-cli login`), place `dpdp_rules_2025.pdf` in `data/raw/`, then:
```bash
# Parse, dedupe (-405 parser clones), and chunk into data/interim/chunks.parquet
uv run python -m regagent.ingest.chunk

# Key-free offline BM25 index (no API keys needed)
uv run python -m regagent.ingest.index --bm25-only

# OR full hybrid index (requires GEMINI_API_KEY; Qwen3 1024d vectors are optional/Colab cache only)
uv run python -m regagent.ingest.index
```

### 3. Launch FastAPI & Single-Page Web UI (Local or Docker)
```bash
# Option A: Local uvicorn
uv run uvicorn --factory regagent.api.app:create_live_app --host 127.0.0.1 --port 8000 --no-access-log

# Option B: Dockerized API on the Compose network (keep .env values unquoted for --env-file)
docker build -t regagent:v1 .
docker run -d --name regagent-api --network india-regulation-compliance-agent_default \
  -p 127.0.0.1:8000:8000 --env-file .env \
  -e REGAGENT_QDRANT_URL=http://qdrant:6333 \
  -e REGAGENT_POSTGRES_DSN=postgresql://regagent:regagent@postgres:5432/regagent \
  -e REGAGENT_API_HOST=0.0.0.0 \
  -e REGAGENT_ALLOWED_ORIGINS=http://127.0.0.1:8000,http://localhost:8000 \
  -e REGAGENT_REQUIRE_LIVE_LLM=true regagent:v1
```
- **Web UI:** `http://127.0.0.1:8000` (starter prompts, inline retrieval method selector beside **Ask Agent**, PII mask counts, clickable HITL buttons, serif verbatim quotes + rejected-quote/citation/temporal drawers, `compliance_officer` Audit Ledger tab with `audit` scope)
- **Health & Swagger UI:** `/healthz`, `/readyz`, `/ready`, `/health`, and `http://127.0.0.1:8000/docs` (`HTTPBearer` Authorize lock button)
- **Generate a local JWT (1 hr):**
  ```bash
  uv run python -c "from regagent.config import Settings; from regagent.mcp.auth import issue_rbac_jwt; print(issue_rbac_jwt(subject='demo', role='analyst', secret=Settings().mcp_jwt_secret))"
  ```
- **Checks (CI runs unit tests only; Docker tests run locally):**
  ```bash
  uv run ruff check src eval tests scripts/build_golden_refs.py
  uv run pytest tests/unit -q   # 400 unit tests (runs in CI)
  uv run pytest -q              # adds live Docker Qdrant/Postgres & Neon pgvector tests (local)
  ```

> **Zero-cost cloud deployment:** Set `REGAGENT_RETRIEVAL_BACKEND=pgvector` to run on **Neon Free (PostgreSQL `18.7`, `pgvector 0.8.7` `halfvec(3072)` + portable pure-SQL Okapi BM25, `98 MB` DB incl. `618` `embedding=NULL` parent nodes & `132` `regagent_applicability` rows across `53` instruments) + Render Free (`512 MiB`, `205.1 MiB` peak)** — see [DEPLOY.md](DEPLOY.md) and `ADR-26`. Optional v2 flags: `REGAGENT_RERANK_MODE=gemini_listwise` (with `REGAGENT_RERANK_SNIPPET_CHARS=220`, `REGAGENT_RERANK_TIMEOUT_SECONDS=4.5`; default `none`) and `REGAGENT_ENABLE_AP_2025_MAPPING=false`. Raw `vaquill/open-india-law` corpus files are **not** committed to Git; `v2026.08` carries CC BY 4.0 attribution.

> **DPDP Data-Use & Post-`v2026.08` Legal Disclosures:** Per [Gemini API pricing docs](https://ai.google.dev/gemini-api/docs/pricing), **`$0` Free Tier prompts may be used by Google to improve products** — use this demo for public regulations and synthetic/redacted IDs only, **not** real customer PII or free-text names/addresses. Corpus `v2026.08` intentionally excludes post-snapshot amendments (`G.S.R. 892(E)`, Dec 2025 CKYCR clarification, Sep 2026 FPI `RBI/2026-27/257`, Nov 2026 Money Mule eff. `2027-07-01`) and `RBI/2025-26/99` (`A.P. (DIR) Circular No. 16`); see [docs/EVAL_V2.md](docs/EVAL_V2.md#5-legal-dates--post-v202608-disclosures-verified-2027-01-02) for verified official links and DPDP commencement phases (`2025-11-13` / `2026-11-13` in force; `2027-05-13` not yet effective).

---

## Known Limitations & Remaining V1.1 Release Gates
- **No UI screenshot embedded yet**, and **no external OTel / Langfuse collector wired yet** (structured single-line JSON `regagent.telemetry` logs with latency & token/cost counts are active in `v1.1`).
- **Live plain-RAG E2E baseline runner is ready** ([eval/agent/run_e2e_baseline.py](eval/agent/run_e2e_baseline.py)) but not yet executed against live Gemini API quota.
- **Evaluation gaps:** `v1.0` held-out is n = 22 (single annotator, burned); `eval/v1_1/queries_v1_1.jsonl` (40 deterministic cases) is a **post-fix regression suite**, not a blind pre-registered live-LLM split; `eval/results/judge_calibration_dev.csv` (39 rows, gitignored) has `0/39` human labels so Cohen's kappa is still pending.
- **Single-worker lock scope:** per-`thread_id` locking is in-process (`--workers 1`); horizontal scaling needs a DB lease table.
- **See full status & gates:** [docs/v1.1/V1.1_RELEASE_CRITERIA.md](docs/v1.1/V1.1_RELEASE_CRITERIA.md).

---

## Documentation & Layout

- **[docs/EVAL_V2.md](docs/EVAL_V2.md)** — V2 retrieval/reranker ablations, live `dev` E2E comparison, post-`v2026.08` legal disclosures & Free-Tier DPDP notice
- **[docs/EVAL.md](docs/EVAL.md)** — V1 16-variant retrieval ablation, temporal pre-filter table, PII benchmark, and frozen held-out report
- **[docs/ADR.md](docs/ADR.md)** — 26 Architecture Decision Records (`ADR-01`..`ADR-26`)
- **[DEPLOY.md](DEPLOY.md)** — Zero-cost Render Free + Neon `pgvector` deployment runbook & parity table
- **[docs/failure_modes.md](docs/failure_modes.md)** — Observed failure log (`FM-01`..`FM-23`)
- **[docs/pii_guard_eval.md](docs/pii_guard_eval.md)** — Presidio 2.2.366 threat model & per-entity P/R
- **[NOTES.md](NOTES.md)** · **[knowledge/withdrawn_evidence.md](knowledge/withdrawn_evidence.md)** · **[knowledge/series.yaml](knowledge/series.yaml)**

```text
src/regagent/
  ingest/        # Corpus slicing, DPDP Rules PDF parser, dedupe, Gemini/Qwen3 embedders, Qdrant index
  retrieval/     # Hybrid RRF (Qdrant or Neon pgvector + SQL Okapi BM25), extractor, disabled MiniLM reranker
  temporal/      # Deterministic TemporalGraph & check_temporal() gate
  guardrails/    # Offline Presidio India PII guard & fail-closed zero-leak sink/log scrubbers
  mcp/           # FastMCP 4.2.10 Streamable HTTP RBAC server (JWT + Qdrant Prefetch isolation)
  persistence/   # PostgresSaver checkpoints & append-only PostgresLedgerSink
  agent/         # LangGraph router, injection quarantine, multi-hop/repeal tools, HITL & quote verifier
  api/           # FastAPI endpoints (/, /healthz, /readyz, /ready, /health, /v1/*) + static/index.html
eval/            # Locked golden set, 16-variant ablation, E2E agent evaluator & blind judge calibration
migrations/      # Versioned additive SQL migrations (001_v2_schema.sql)
tests/           # 400 unit tests (CI) + live Docker Qdrant/Postgres & Neon pgvector tests (local)
```
