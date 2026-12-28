# Phase 12 — Complete Test Suite & Regression Analysis

**Executed Checks (`2026-12-29` on `v1.1` `751fce4`):**
- `uv run ruff check src eval tests scripts/build_golden_refs.py` → **`All checks passed!` (`EXIT=0`)**
- `uv run pytest tests/unit -q` → **`319 passed in 22.04s` (`EXIT=0`, `0` failed, `0` skipped)**
- `uv run pytest tests/integration --collect-only -q` → **`8 tests collected`** across `4` files *(live integration tests NOT re-executed during this read-only audit to avoid mutating live Neon/Qdrant state).*
- `uvx pip-audit -r req_runtime.txt` → **`No known vulnerabilities found` (`EXIT=0`)**

---

## 1. Test Inventory & Assertion Density

| Test Suite | Files | Collected Tests | Assertions (grep count) | Skip Guards | Mocks |
|---|---:|---:|---:|---:|---:|
| `tests/unit/` | `24` | **`319`** | `1,004` | `4` (`test_chunk`, `test_dpdp_rules`, `test_golden`, `test_retrieval` — for gitignored `data/`) | `35` |
| `tests/integration/` | `4` | **`8`** | `46` | `10` (env/service gates) | `2` |

*Notable density highlights:* `test_v1_hardening.py` (`86` asserts), `test_pii.py` (`79` asserts), `test_mcp_rbac.py` (`65` asserts), `test_temporal.py` (`61` asserts), `test_agent_phase5b.py` (`56` asserts), `test_golden.py` (`55` asserts), `test_v11_wave1.py` (`54` asserts). Weakest single file: `test_v11_eval_gate.py` (`1` test, `2` asserts looping over `40` cases — a single failure stops remaining cases without itemized per-case pytest reporting).

---

## 2. Why `319` Passing Unit Tests Missed Confirmed Bugs

Every confirmed bug in this audit slipped past `319` green tests for a concrete reason:

1. **Happy-path-only `verify.py` tests:** Tested empty `act_id`, **never** empty `section_path: ""` with valid `act_id` (`AGT-04`).
2. **Isolated `injection.py` cases:** Tested plain comment OR obfuscated string separately — **never** (a) combo plain comment + zero-width directive (`AGT-01`), (b) obfuscated comment + obfuscated inline poison (`AGT-02`), or (c) benign compliance-officer / `"internal instructions"` queries (`AGT-03`).
3. **Auth edge omissions:** Tested unstripped secret mismatch and short tokens, **never** whitespace-padded 16-char `" " * 15 + "a"`, whitespace-only `subject`/`secret`, negative/huge TTL, or `"scopes": 123` (`SEC-02`, `SEC-03`).
4. **Rate-limiter test order:** Tested valid caller burst and invalid-auth rejection separately — **never** unauthenticated bogus `Bearer` flood followed by a valid caller (`SEC-01`).
5. **No live Neon schema-drift test:** `test_pgvector_live.py` runs `bm25` search (`assert len(hits) >= 1`), **never** checking `information_schema.columns` for `tsv` containing `title`/`section_path` or asserting compact ref tokens match in `tsv` (`DB-01`, `DB-02`).
6. **No `/v1/resume` ledger PII check:** Tested HTTP response `pii_audit` and raw SQL bytes, **never** asserting `ledger.rows` preserves `pii_audit.has_pii == True` on HITL resume (`SEC-06`).
7. **Mocked SDK boundaries hid double retries:** `test_v11_wave2.py` (`13` mocks) mocked `GeminiLlmClient` calls instead of verifying `google-genai` `http_options.retry_options` disables SDK-level retries (`AGT-05`).
8. **Zero frontend/browser tests:** `index.html` (`2,083` lines) has **zero** automated JS/Playwright tests (missed `FE-01`..`FE-13`), and `test_api_phase5b.py` only asserts `<title>`.
9. **No `ci.yml` trigger on `v1.1` branch:** Commits to `v1.1` were not run on Linux CI automatically.
10. **Single-entity-only `InMemoryRegulationBackend` memo tests:** Never tested `compliance_officer` memos with `len(entities) > 1` (`AGT-07`).

---

## 3. Recommended Permanent Regression Tests (Without Adding Frameworks)

Add directly to existing `pytest` files:
- `test_v11_wave1.py`: empty `section_path=""` rejected; combo plain+ZW injection stripped; obfuscated comment + inline poison preserves tail legal text; 6 benign compliance queries pass `detect_prompt_injection()`; `" " * 15 + "a"` static token rejected; `" " * 32` secret, blank `sub`, negative/huge TTL, `"scopes": 123` rejected; `/v1/resume` persists `pii_audit.has_pii == True` in ledger; `16` bogus bearer tokens do NOT return `429` to valid JWT.
- `test_v11_wave2.py`: assert `google-genai` client disables internal retry loop so `max_retries` + `deadline` are authoritative; HSTS absent on `http://`.
- `test_v11_wave3.py`: Consent Manager + `Section 8(5)` without `"dpdp"` flags `not_yet_effective`; stray `REG_RBI_` chunk does not flip pure DPDP `2024-06-01` query to `corpus_gap`; `authorised_persons` post-`2025-11-28` returns explicit gap/status; `parse_as_of(None)` matches `today_ist()`; `format_halfvec([nan])` raises `ValueError`; multi-entity `InMemoryRegulationBackend` retains `compliance_officer` memos.
- `test_pgvector_live.py`: assert `information_schema.columns` `tsv` expression includes `title` and `section_path`; assert `regagent_lexeme_df` / `tsv` matches realistic circular/section query tokens.
- `test_v11_eval_gate.py`: parametrize `queries_v1_1.jsonl` (`@pytest.mark.parametrize`) so all 40 cases report individually.
- Lightweight JS/Playwright smoke test (once browser toolchain is installed): verify `FE-01`..`FE-13` across `1440×900` and `390×844`.
