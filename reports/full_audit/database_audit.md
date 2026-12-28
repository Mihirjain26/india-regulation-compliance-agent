# Phase 9 — Database & Audit Ledger Audit

**Live Read-Only Inspection (`2026-12-29`):** Neon PostgreSQL (`ap-southeast-1`, pooled DSN, `prepare_threshold=None`, `statement_timeout=8000ms`). **Zero mutations or deletes executed.**  
**Local Docker Services:** `regagent-qdrant` (`qdrant/qdrant:v1.17.1`, healthy, `205.4 MiB` idle) and `regagent-postgres` (`postgres:17-alpine`, healthy, `8.883 MiB` idle).

---

## 1. Live Neon PostgreSQL State (Exact Measurements)

| Metric / Table | Observed Value | Notes |
|---|---|---|
| **Server Version** | **`PostgreSQL 18.7`** (`aarch64-unknown-linux-gnu`) | **Doc drift:** all docs say `PostgreSQL 17` / `Postgres 17`. |
| **Extensions** | `vector 0.8.7` | `pg_trgm` not installed; `pg_search` rejected as deprecated on Neon. |
| **Total DB Size** | **`84 MB`** (of `512 MB` Free limit) | Up from `79 MB` documented in `README.md` / `DEPLOY.md`. |
| `regagent_chunks` | **`71 MB`**, `3,574` rows, `0` null embeddings | `halfvec(3072)` HNSW (`idx_regagent_chunks_hnsw`) + 6 B-tree/GIN indexes + PK. |
| `regagent_rbac_memos` | `192 kB`, `10` rows | Separate table; GIN `tsv`, GIN `entity_type`, B-tree `min_role`, PK. |
| `regagent_bm25_meta` | `24 kB`, `(id=1, n_docs=3574, avg_dl=106.16)` | Used by pure-SQL Okapi BM25. |
| `regagent_lexeme_df` | `424 kB` | Document-frequency lookup table. |
| `checkpoint_writes` | **`2,416 kB`** | **Largest operational growth table!** |
| `checkpoint_blobs` | **`1,280 kB`** | Together with `checkpoints` (`872 kB`, `277` rows) = **`4.57 MB` for `277` checkpoints (`~16.9 KB`/row)!** |
| `checkpoints` | `872 kB`, `277` rows | `checkpoint_migrations` = `24 kB`. |
| `regagent_audit_ledger` | `240 kB`, `100` rows | Append-only by app code; no DB trigger or retention policy. |

---

## 2. Confirmed Database & Persistence Defects

| ID | Component | Severity | Finding | Evidence |
|---|---|---|---|---|
| **DB-01** | Live Neon `regagent_chunks.tsv` & `regagent_rbac_memos.tsv` | **High (`P1`)** | **Wave 3 schema migration never applied to live Neon!** Both tables still define `tsv` as `to_tsvector('english', COALESCE(ctx_line,'') \|\| ' ' \|\| COALESCE(body,''))` — **omitting `title` and `section_path`!** | `CREATE TABLE IF NOT EXISTS` in `pgvector_store.py:44, 84` is a no-op on existing tables. Confirmed via `information_schema.columns` on live Neon. |
| **DB-02** | `pgvector_store.py:150-169` + Live Neon | **High (`P1`)** | **Compact reference tokens match zero rows on Neon:** `_extract_ref_tokens()` emits `'rbi20252616'`, `'section411a'`, which `to_tsvector('english', ...)` never indexes. | Confirmed live: `0` rows in `regagent_lexeme_df` for `rbi20252616`/`section411a`/`section41`/`rule4`, and `tsv @@ to_tsquery(...)` returned `false, false, false` on `REG_RBI_169md Section 41`. |
| **DB-03** | `checkpoint_*` & `regagent_audit_ledger` | **Medium (`P2`)** | **Zero retention / TTL pruning on Neon Free (`512 MB`):** At `~16.9 KB`/checkpoint row, `~25,000` checkpoints (`~12k–20k` full queries) will exhaust Neon Free storage (~`428 MB` free remaining). No DB trigger blocks `UPDATE`/`DELETE` on `regagent_audit_ledger` either. | Live table sizes measured (`4.57 MB` across `277` checkpoints). |
| **DB-04** | `pgvector_store.py:140-142` | **Medium (`P2`)** | `format_halfvec()` lacks `math.isfinite()` validation — emits `"[nan,inf,-1]"`. | Dynamically reproduced. |
| **DB-05** | `pgvector_store.py` (`search_memos`) | **Low (`P3`)** | `search_memos()` still ranks with `ts_rank_cd` rather than Okapi BM25. | Code inspection. |
| **DB-06** | `ingest/memos.py:114` & `ingest/index.py:106` | **Low (`P3`)** | Qdrant `regagent_rbac_memos` allocates an unused `3072d` dense vector index; both `index.py` and `memos.py` omit closing `QdrantClient` when `client=None`. | Code inspection. |
| **DB-07** | `api/app.py:883-945` | **Medium (`P2`)** | `/v1/resume` fails to persist HITL `clarification` PII detection counts into `regagent_audit_ledger` (see `SEC-06`). | Dynamically reproduced. |

---

## 3. Verified Resilience Controls
- **Pool timeout fails fast (`v1.1`):** Verified live in sandbox — an unresolvable Postgres DNS raised `psycopg_pool.PoolTimeout` in **`5.00 s`** (no infinite hang).
- **Shared pool (`v1.1`):** `open_shared_pool()` sets `prepare_threshold=None`, `connect_timeout=5`, `statement_timeout=8000` and shares 1 pool across `PgVectorRegulationBackend`, `PostgresLedgerSink`, and `PostgresSaver`. *(Note: live Render `09462e5` still opens 3 separate pools without timeouts!)*
- **Zero-PII SQL invariant:** Verified via `test_phase5b_live.py` / `DEPLOY.md` and `full_audit_probes.py` (`raw_aadhaar_in_ledger: false`).
- **Missing migration framework:** No Alembic/versioned SQL migrations exist; `setup_pgvector_schema()` uses `CREATE TABLE IF NOT EXISTS` only, which caused `DB-01`.
- **Blocked tests in this audit:** Destructive failover/connection-drop testing against production Neon was intentionally skipped per safety rules; local `test_phase5b_live.py` and `test_mcp_rbac_qdrant.py` were not re-run (requires explicit test run against Docker Qdrant/Postgres; note `regagent-qdrant`/`regagent-postgres` are up and healthy).
