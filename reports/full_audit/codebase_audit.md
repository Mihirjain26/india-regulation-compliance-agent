# Phase 2 — Complete Codebase Audit

**Scope:** `src/regagent/` (`40` Python files, `11,747` lines), `src/regagent/api/static/index.html` (`2,083` lines, `111,130` bytes), `configs/`, `knowledge/`, `pyproject.toml`, `Dockerfile`, `render.yaml`, `docker-compose.yml`, `.github/workflows/ci.yml`, `scripts/`, and docs.  
**Static Verification:** `ruff check src eval tests scripts/build_golden_refs.py` → **`All checks passed!` (`EXIT=0`)**. Direct 2-node import cycles in `src/regagent/`: **`0`**. Broad `except Exception` sites: **`21`** (mostly intentional fail-closed sink/guard boundaries, plus API catch-all).

---

## 1. Repository Footprint & Hygiene

| Layer | Files / Size | Notes |
|---|---|---|
| Python backend (`src/regagent/`) | `40` files / `11,747` LOC | Clean module boundaries (`ingest`, `retrieval`, `temporal`, `guardrails`, `mcp`, `persistence`, `agent`, `api`). |
| Frontend (`index.html`) | `1` file / `2,083` LOC (`111.1 KB`) | Inline CSS + `933` lines inline `<script>`, zero build step, forces CSP `'unsafe-inline'`. |
| Configs & Knowledge | `2` YAML configs, `2` YAML graphs, `10` synthetic memos | Hand-audited `series.yaml` (51 instruments, 48 edges) + `commencement.yaml`. |
| Tests | `24` unit files (`319` tests) + `4` integration files (`8` tests) | `test_rbac_mutations.py` uses helper-invoked mutations (pytest collects `0` top-level `def test_` regex matches only because tests are wrapped/generated or check exact helper; all `319` pass). |
| Eval & Scripts | `eval/golden/`, `eval/retrieval/`, `eval/agent/`, `eval/guardrails/`, `eval/v1_1/`, `eval/v1_1_blind/`, `scripts/build_golden_refs.py` | Only 1 script exists; `.env.example:12` still cites nonexistent `scripts/index_pgvector.py`. |

---

## 2. Dead Code, Unused Dependencies & Duplicate Logic

1. **Unused runtime dependencies in `pyproject.toml:14, 23`:**
   - `huggingface-hub>=2.6.0` is imported **only** by `src/regagent/ingest/load_vaquill.py` (offline ingestion).
   - `pypdf>=7.3.1` is imported **only** by `src/regagent/ingest/dpdp_rules.py` (offline ingestion).
   - Moving both to `[project.optional-dependencies] ingest` reduces container image attack surface and size.
   - `qdrant-client>=1.17.0,<1.18.0` is required for default Compose mode, though unused when `REGAGENT_RETRIEVAL_BACKEND=pgvector`.
2. **Dormant module `src/regagent/retrieval/rerank.py`:** `flashrank` was removed in `84ce431`; calling `rerank_hits()` without a test double raises `ImportError`.
3. **Dead branch `src/regagent/retrieval/pgvector_store.py:594`:** `if mode in ("dense", "dense_qwen3")` still checks `"dense_qwen3"` even though line 565 already rejects `_UNSUPPORTED_PGVECTOR_MODES`.
4. **Unused `dense_qwen3` allocation in `src/regagent/ingest/memos.py:114`:** `ensure_collection(..., dense_size=3072, qwen3_size=None)` creates a `3072d` dense vector index inside `regagent_rbac_memos` even though memos only store sparse `bm25` vectors.
5. **Unclosed `QdrantClient` handles in ingestion scripts:** `src/regagent/ingest/index.py:106` and `src/regagent/ingest/memos.py:107` construct `QdrantClient(...)` when `client=None` without a `try/finally: close()`.
6. **Unused `Settings` / `configs/retrieval.yaml` disconnect:** `Settings` (`src/regagent/config.py`) has no `retrieval_config_path` and never reads `configs/retrieval.yaml`. `prefetch_limit=50` is hardcoded in `hybrid.py:121` and `pgvector_store.py`.
7. **Hardcoded model/date constants across modules:**
   - `src/regagent/config.py:28-29`: `snapshot_version="v2026.08"`, `default_as_of_date="2026-08-26"` (duplicates `configs/slice.yaml`).
   - `src/regagent/ingest/clean.py:6`: `YEAR_MAX = 2026` (silently drops years `>= 2027` on future re-ingestion).
   - `src/regagent/ingest/slice.py:228`: `"edition_date": "2023-08-11"` and `"status_source": "India Code (snapshot v2026.08)"`.
   - `src/regagent/agent/llm.py:271`: `DeterministicExtractiveLlmClient` still hardcodes `"2027-05-13"`.
   - `src/regagent/api/app.py:512`: `FastAPI(..., version="1.0.0")` even on `v1.1`.
8. **Silent `0`-chunk / `0`-memo divergences between backends:**
   - `InMemoryRegulationBackend.search_memos` filters by `act_id`, whereas `QdrantRegulationBackend.search_memos` (`server.py:284`) ignores `act_id`, `status`, and `exclude_statuses`. Consequently, `run_routed_retrieval()` drops **all** memos (`3 → 0`) under `InMemoryRegulationBackend` when `len(target_entities) > 1`.
   - `PgVectorRegulationBackend.search_memos` still runs `ts_rank_cd` (`_run_fts`) instead of Okapi BM25.

---

## 3. Code Quality, Validation & Maintainability Issues

- **Private framework attribute mutation (`src/regagent/api/app.py:609-640`):** Streaming body cap replaces `request._receive` (fragile across Starlette upgrades); should be a pure ASGI middleware wrapping `receive`.
- **Fragile regex index mapping (`src/regagent/agent/graph.py:539-548`):** Maps `stripped_map[str(len(stripped_map))]` assuming 1:1 sequential `<retrieved_evidence>` order instead of parsing the `idx` attribute.
- **Double retry wrapping (`src/regagent/agent/llm.py` & `src/regagent/ingest/embed.py`):** Confirmed `google.genai._api_client.BaseApiClient` includes internal retry handling (`DEFAULT_RETRY_ATTEMPTS` / `retry_options`), wrapped again by application `max_retries=2` loops checking `deadline` only *after* calls return.
- **Missing `math.isfinite()` guard (`src/regagent/retrieval/pgvector_store.py:140-142`):** `format_halfvec([nan, inf, -1])` emits `"[nan,inf,-1]"`.
- **Missing `today_ist()` consistency (`src/regagent/temporal/graph.py`):** `parse_as_of(None)` still calls `date.today()` (UTC on Render) instead of `today_ist()`, even though `check.py` switched to `today_ist()` in Wave 2.
- **Monolithic `src/regagent/api/app.py` (`1,003` LOC) & `index.html` (`2,083` LOC):** Combine middleware, rate limiting, token issuance, validation, route handlers, HTML, CSS, and JS in two large files.

---

## 4. Documentation-vs-Code Drift (Verified via Automated Scan)

| File | Verified Stale / Inaccurate Claim | Actual Reality (`2026-12-29`) |
|---|---|---|
| `README.md:6` | Says click `"Try Demo (Analyst JWT)"` | `v1.1` UI uses `"Start Demo Mode (Analyst)"` / `"Try Demo Mode (Analyst)"` (live Render still runs `v1.0.0-live`!). |
| `README.md:132` | `305 unit tests (CI)` | **`319` unit tests** (`23` files) + **`8` integration tests** (`4` files). |
| `README.md`, `DEPLOY.md`, `docs/ADR.md`, `docs/EVAL.md`, `docs/failure_modes.md`, `.env.example` | `PostgreSQL 17` / `Postgres 17` (11 total hits across 6 docs) | Local Compose is `postgres:17-alpine`, **live Neon is PostgreSQL `18.7`**. |
| `README.md`, `DEPLOY.md`, `docs/ADR.md`, `docs/EVAL.md` | `79 MB` DB size (4 hits) | Live Neon DB is now **`84 MB`** (`277` checkpoints, `100` audit rows). |
| `docs/ADR.md` | `299` tests (3×), `305` tests (1×), `gemini-2.5-flash` (3×) | `319` unit tests; active model is `gemini-3.5-flash-lite`. |
| `docs/ADR.md:280-284` | Lists `not_yet_effective` scoping & `409` failed-node checkpoints as deferred | Fixed in `v1.1` Waves 1–2. |
| `docs/failure_modes.md:227-232` | Cites `gemini-2.5-flash` (3×); lists Wave 1–2 fixes as deferred | Fixed in `v1.1` Waves 1–2. |
| `.env.example:12` | Mentions `scripts/index_pgvector.py` | Actual module: `src/regagent/ingest/index_pgvector.py` (`python -m regagent.ingest.index_pgvector`). |
| `src/regagent/temporal/check.py:222` | Docstring says `repeal_clause` excluded from `unverified_edges` | Changed in Wave 3 to include `repeal_clause`. |
| `src/regagent/api/app.py:512` | `FastAPI(version="1.0.0")` | Unbumped on `v1.1` branch. |

*Note: `docs/pii_guard_eval.md` had `0` stale hits in the scan.*
