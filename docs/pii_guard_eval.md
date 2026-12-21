# India PII Guard Evaluation, Baseline & Threat Model

> **Pinned Presidio baseline (`2026-12-15`):** `presidio-analyzer==2.2.366` and `presidio-anonymizer==2.2.366` (verified as latest on PyPI and pinned in `pyproject.toml` / `uv.lock`). Direct source inspection confirms stock `InAadhaarRecognizer` uses UIDAI Verhoeff validation (`_is_verhoeff_number`), palindrome rejection, and leading-digit `[2-9]` checks — and also shows that `RecognizerRegistry.load_predefined_recognizers()` loads **none** of the Indian recognizers by default unless explicitly registered.
>
> **Scope & Legal Disclaimer:** Structured-identifier normalization and redaction guard (`src/regagent/guardrails/`). Uses `spacy.blank("en")` to fit `<1` GB host RAM (`ADR-21`), so it does **not** detect free-text `PERSON` names or street addresses. Provides DPDP-aware prompt hygiene only — **not legal advice** and makes no legal compliance certification claim. Even keyed HMAC digests (`REGAGENT_PII_AUDIT_HMAC_KEY`) are treated as personal data under DPDP and omitted by default unless configured.

---

## 1. Threat Model & Pipeline Separation

All four major Aadhaar failure modes resolved during Option A stemmed from conflating public legal text with user chat inputs. The guard enforces an explicit separation of text domains:

| Surface | Policy | Rationale | Verification |
|---|---|---|---|
| **Corpus ingestion & retrieval** (`src/regagent/ingest/`, `retrieval/`, `temporal/`) | **Never run PII redaction** (`chunks.parquet` / Qdrant stay unredacted; corpus scan used strictly as offline negative control) | Legal circulars contain public helplines & dense numeric codes (`163/03.10.042/2009-10`), never personal KYC disclosures | `test_corpus_modules_never_import_guardrails` + `0` non-phone hits across `3,574` chunks |
| **User chat prompts** (`guard_prompt()` / `redact_pii()`) | **Recall-biased on personal IDs; protect RBI citations** (`4/4/4` slash Aadhaar, `4-4-4` shape typo, spaced Verhoeff, keep `IN_BANK_ACCOUNT` tag under `Account` context) | Accepting `~10%` UTR/RRN Verhoeff false positives on chat input costs nearly nothing vs. leaking an Aadhaar number to an external LLM | `100.0%` (`30/30`) on `aadhaar_formats`; `0/25` FPs on `circulars_years_dates` |
| **Rolling conversation memory** (`redact_conversation(..., window=8, roles=...)`) | **User-only rolling digit buffer (`window=8`), no year-skip hack** (`_YEAR_4D_RE` deleted; supports `2–3` turn accidental splits incl. `1987`/`2015`/`2024` blocks) | Stops **accidental** cross-turn disclosures without assistant/corpus citations contaminating the digit stream; deliberate `4+`-turn fragment evasion is explicitly out of scope | `test_aadhaar_scoped_option_a_fixes_and_user_role_buffer` |
| **DB persistence, logs & LLM output** (`Phase 5a/5b & v1 hardened`) | **Scrub LLM ingress/egress, nested containers/keys/ints/bytes, non-propagating `uvicorn`/library logs (incl. `extra={}`), and tracebacks fail-closed (`SafeSinkDispatcher`, `sinks.py`)** | Ensures any upstream miss never leaks plaintext PII into Gemini API payloads, Postgres SQL blobs, traces, logs, or exceptions (`test_pii_sinks.py`, `test_v1_hardening.py`, `test_phase5b_live.py`) | Built & verified across MCP, LangGraph, FastAPI & live Docker Postgres |

---

## 2. Quantified Comparison (`150`-Case Structured Benchmark, `eval/guardrails/pii_eval_150.jsonl`)

Before modifying `src/regagent/guardrails/` for Option A, all **`150` labeled cases** (Aadhaar in `15+` single/multi-turn formats, Verhoeff/non-Verhoeff UTRs & UPI RRNs, real RBI circular numbers including a Verhoeff-colliding circular trap `2/14.01.001/2015`, standalone years/dates, `9` non-Aadhaar Indian KYC IDs, and clean regulatory questions) were frozen in [eval/guardrails/pii_eval_150.jsonl](../eval/guardrails/pii_eval_150.jsonl) and scored across **Stock Presidio**, **Pre-Fix `PiiGuard`**, and **Post-Fix `PiiGuard`**:

### Overall & `IN_AADHAAR` Summary (`presidio-analyzer==2.2.366`)

| System (`score_threshold=0.35`, `150` cases) | `IN_AADHAAR` P / R / F1 | Micro `TP` | Micro `FP` | Micro `FN` | Micro Precision | Micro Recall | Micro F1 | Case Mismatches |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **Stock Presidio `2.2.366`** *(predefined IN + `IN` Phone + offline Email, entity-mapped)* | 72.7% / 18.2% / 29.1% | 38 | 8 | 73 | 82.6% | 34.2% | 48.4% | 71 / 150 |
| **Pre-Fix `regagent` `PiiGuard`** (`e8efcfa`) | 94.1% / 72.7% / 82.1% | 95 | 6 | 16 | 94.1% | 85.6% | 89.6% | 21 / 150 |
| **Post-Fix `regagent` `PiiGuard`** *(Option A `4` scoped updates)* | **95.6% / 97.7% / 96.6%** | **106** | **6** | **5** | **94.6%** | **95.5%** | **95.1%** | **10 / 150** |

*Fairness note:* For Stock Presidio `2.2.366`, built-in `InAadhaarRecognizer`, `InPanRecognizer`, `InGstinRecognizer`, `InPassportRecognizer`, `InVoterRecognizer`, `PhoneRecognizer(supported_regions=["IN"])`, and `OfflineEmailRecognizer` were explicitly loaded on `LocalBlankEnglishNlpEngine`, and Presidio's `PHONE_NUMBER` / `IN_VOTER` tags were mapped to `IN_PHONE` / `IN_VOTER_ID` so string naming never penalized baseline scores.

### Post-Fix Per-Entity Breakdown (`eval/guardrails/pii_eval_150.jsonl`)

| Entity Type | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| `EMAIL_ADDRESS` | 5 | 0 | 1 | 100.0% | 83.3% | 90.9% |
| `IN_AADHAAR` | 43 | 2 | 1 | 95.6% | 97.7% | 96.6% |
| `IN_BANK_ACCOUNT` | 8 | 3 | 1 | 72.7% | 88.9% | 80.0% |
| `IN_GSTIN` | 4 | 0 | 1 | 100.0% | 80.0% | 88.9% |
| `IN_IFSC` | 10 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_PAN` | 12 | 1 | 0 | 92.3% | 100.0% | 96.0% |
| `IN_PASSPORT` | 2 | 0 | 1 | 100.0% | 66.7% | 80.0% |
| `IN_PHONE` | 12 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_UPI_ID` | 7 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_VOTER_ID` | 3 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `MICRO_TOTAL` | **106** | **6** | **5** | **94.6%** | **95.5%** | **95.1%** |

### Pre-Fix -> Post-Fix Per-Category Delta (`eval/guardrails/pii_eval_150.jsonl`)

| Category (`cases`) | Pre-Fix P / R / F1 | Post-Fix P / R / F1 | What Changed |
|---|---|---|---|
| `aadhaar_formats` (`30`) | 100.0% / 73.3% / 84.6% (`22/30` TP) | **100.0% / 100.0% / 100.0%** (`30/30` TP) | `+8` TP: `4/4/4` slash Aadhaar (`aad_06`, `07`, `29`), `4-4-4` unlabelled typo/synthetic (`aad_12`, `13`), unlabelled spaced Verhoeff (`aad_10`, `11`), tab-separated `4\t4\t4` (`aad_28`) |
| `split_sessions` (`15`) | 100.0% / 61.5% / 76.2% (`8/13` TP) | **100.0% / 84.6% / 91.7%** (`11/13` TP) | `+3` TP: removed `_YEAR_4D_RE` so `1987`/`2015` splits stitch (`split_05`, `07`), and `window=8` catches `5`-turn distractor splits (`split_08`) |
| `circulars_years_dates` (`25`) | `0` FP (`100%` clean) | **`0` FP (`100%` clean)** | Verified `2/14.01.001/2015` (Verhoeff-valid `214010012015`), `163/03.10.042/2009-10`, years (`1987`–`2027`), and `DD/MM/YYYY` dates untouched |
| `utr_and_numeric_traps` (`20`) | `5` FP (`2` Aadhaar, `3` Acct) | `5` FP (`2` Aadhaar, `3` Acct) | Accepted `2` Verhoeff-colliding UTR/RRNs (`412345678902`, `512345678903`) + `3` `NEFT`/`IMPS` numeric UTRs (`IN_BANK_ACCOUNT` trigger); `0` FPs on `15` invalid/masked/amount traps |
| `other_india_pii` (`40`) | 97.6% / 93.2% / 95.3% | 97.6% / 93.2% / 95.3% | Preserved unchanged (`1` tag swap on hyphenated GSTIN + `3` non-Aadhaar edge misses listed below) |
| `multi_entity_and_controls` (`20`) | 100.0% / 100.0% / 100.0% | 100.0% / 100.0% / 100.0% | Zero false positives across all `10` regulatory/KYC queries; `100%` multi-entity detection |

**Exact remaining `10` case mismatches (`6` FP, `5` FN) in `pii_eval_150.jsonl`:**
- **Intentional / accepted recall-bias FPs (`5`):** `utr_01` (`412345678902`) and `utr_02` (`512345678903`) pass UIDAI Verhoeff (`~10%` natural collision -> redacted as `IN_AADHAAR`); `utr_03`, `utr_04`, `utr_09` trigger `IN_BANK_ACCOUNT` due to adjacent `NEFT`/`IMPS` tokens (`IN_BANK_ACCOUNT` context rule).
- **Documented out-of-scope `FN`s (`2` splits + `3` non-Aadhaar formats + `1` tag swap):**
  - `split_15_adversarial_6turn_2digit`: deliberate 6-turn 2-digit chunking (outside accidental-disclosure threat model).
  - `split_12_2turn_acct_prose`: prose-split bank account (`["Account number starts 91827364", "and ends 556677"]`).
  - `pass_03_ctx_hyphen`: hyphenated passport `K-1234567` (`_PASSPORT_RE` expects optional space, not `-`).
  - `email_03_nic_hyphen_local`: hyphenated local-part email `cert-in@nic.in` (stock Presidio `EmailRecognizer` excludes `-` in multi-char local-part token class).
  - `gstin_04_unicode_hyphen`: `27‐ABCPE1234F‐1Z5` matches inner `IN_PAN` instead of `IN_GSTIN` (`1` FP `IN_PAN` + `1` FN `IN_GSTIN`; underlying PAN chars are still masked).

---

## 3. Historical Regression Suites (`69`-Case Authored, `v1`, `v2` & Real Corpus)

- **Authored benchmark (`eval_pii.py`, `69` scenarios):** `61 TP, 0 FP, 0 FN` (**100.0% P / 100.0% R / 100.0% F1**).
- **Remediated `v1` probe (`heldout_pii.jsonl`, `20` cases):** `24 TP, 0 FP, 0 FN` (**100.0%**).
- **Locally authored `v2` probe (`heldout_pii_v2.jsonl`, `20` cases):** Previously `94.7% P / 78.3% R / 85.7% F1` (pre-Option A, frozen at `e8efcfa`); after Option A's `4/4/4` slash fix (`v2_04` fixed), scores **`19 TP, 1 FP, 4 FN` -> `95.0% P / 82.6% R / 88.4% F1`** (`100.0%` `IN_AADHAAR`; user-authored unseen blind evaluation deferred to project completion).
- **Real corpus negative-control scan (`data/interim/chunks.parquet`, `3,574` chunks):** **`233` `IN_PHONE`** hits across `28` unique strings (all verified genuine RBI/MHA helpline & fax numbers) and **`0` hits** (`Non-phone hits: []`) across all `9` other entity types including `IN_AADHAAR`.
- **Locked golden queries (`eval/golden/golden_v1.jsonl`, `76` queries):** `75/76` clean regulatory queries produced **`0` hits**; only `inj_02` (prompt-injection containing synthetic Aadhaar `9999-8888-7777`) flagged as expected.

---

## 4. Known Limitations

| Limitation | Concrete Impact | Mitigation / Status |
|---|---|---|
| **No free-text NER (`PERSON` / address)** | Uses `spacy.blank("en")` for `<1` GB host budget (`ADR-21`); prose like `"My name is Rajesh Sharma, Bandra West"` passes through unmasked | Documented scope: structured-identifier guard only |
| **`~10%` Verhoeff collision on 12-digit IDs** | Contextless Verhoeff-valid `UTR`/`RRN` refs (`412345678902`) redact as `<IN_AADHAAR>` unless explicit `Account`/`a/c` context is nearby | Accepted under recall-first chat policy (`<10%` minor FP) |
| **`NEFT`/`IMPS` keyword triggers `IN_BANK_ACCOUNT`** | Numeric 12-digit `NEFT UTR` / `IMPS RRN` refs (`utr_03`, `04`, `09`) redact as `<IN_BANK_ACCOUNT>` | Accepted in user chat; leaves RBI corpus unredacted |
| **Accidental-disclosure multi-turn horizon** | Covers `2–3` turn accidental splits up to `window=8` user turns; deliberate `4+` turn `2`-digit evasion (`split_15`) and prose-split bank accounts (`split_12`) miss | Documented threat-model boundary |
| **Hyphenated local emails, GSTIN & passports** | Misses `cert-in@nic.in` (`EmailRecognizer`), `K-1234567` (`_PASSPORT_RE`), and tags `27‐ABCPE1234F‐1Z5` as `<IN_PAN>` (`pass_03`, `email_03`, `gstin_04`) | Documented open recall gaps; PAN chars inside hyphenated GSTIN still masked |
| **Corpus redaction isolation in live synthesis (`v1`)** | `SafeSinkDispatcher.call_llm(..., redact_prompt=False)` skips re-redacting already-scrubbed prompts containing `<retrieved_evidence>` passages (`102/3,574` chunks trigger `IN_PHONE` FPs) while logging `prompt_sha256` and still failing closed on egress output redaction | Verified in `tests/unit/test_v1_hardening.py` |

---

## 5. Reproduce Comparison & Custom Evaluation

```bash
# Score 150-case suite + category summary + stock Presidio 2.2.366 baseline
python -m eval.guardrails.eval_pii --heldout-jsonl eval/guardrails/pii_eval_150.jsonl --compare-presidio

# Run unit tests + CI boundary invariants (corpus isolation + threshold checks)
pytest tests/unit/test_pii.py -q
```
