# India PII Guard Evaluation & Known Limitations

> **Scope:** Structured-identifier normalization and redaction guard (`src/regagent/guardrails/`). Uses `spacy.blank("en")` to fit the `<1` GB host RAM limit (`ADR-21`), so it does **not** detect free-text `PERSON` names, physical street addresses, or unlabelled prose attributes. Provides DPDP-aware prompt hygiene only — **not legal advice** and makes no claim of legal compliance certification. Even keyed HMAC digests are treated as personal data under DPDP and omitted from audit logs unless `REGAGENT_PII_AUDIT_HMAC_KEY` is explicitly configured.

---

## 1. Per-Entity Precision & Recall (`eval/guardrails/eval_pii.py`)

Measured across **`69` authored evaluation scenarios** (`60` single-turn benchmark cases in `tests/unit/test_pii.py`, `5` Hinglish/Hindi/Verhoeff-RRN edge cases, and `4` positive multi-turn sliding-window split cases):

| Entity Type | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| `EMAIL_ADDRESS` | 2 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_AADHAAR` | 22 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_BANK_ACCOUNT` | 4 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_GSTIN` | 3 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_IFSC` | 4 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_PAN` | 12 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_PASSPORT` | 1 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_PHONE` | 8 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_UPI_ID` | 4 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_VOTER_ID` | 1 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `MICRO_TOTAL` | **61** | **0** | **0** | **100.0%** | **100.0%** | **100.0%** |

> **Important methodological caveat:** These `69` scenarios (plus the `5` remediated cases in `tests/unit/test_pii.py`) were authored or fixed with visibility into recognizer rules, so `100.0%` measures internal regression coverage. Section 2 reports the fresh post-fix blind stress probe run strictly after freezing `src/regagent/guardrails/`.

---

## 2. Post-Fix Zero-Tuning Blind Probe (`heldout_pii_v2.jsonl`, `20` New Formats)

After fixing all `5` misses from the earlier `heldout_pii.jsonl` probe (`(022)` parens, `011- ` space-hyphen, newline Aadhaar, lowercase passport, and 3-turn prose split — all verified at `24/24` `100.0%` regression), `src/regagent/guardrails/` was frozen (`e8efcfa`) and scored **without any further tuning** on a brand-new locally authored blind format suite ([eval/guardrails/heldout_pii_v2.jsonl](../eval/guardrails/heldout_pii_v2.jsonl); an independent user-authored blind suite is deferred to project completion):

| Entity Type | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| `EMAIL_ADDRESS` | 2 | 0 | 1 | 100.0% | 66.7% | 80.0% |
| `IN_AADHAAR` | 3 | 0 | 1 | 100.0% | 75.0% | 85.7% |
| `IN_BANK_ACCOUNT` | 1 | 0 | 1 | 100.0% | 50.0% | 66.7% |
| `IN_GSTIN` | 0 | 0 | 1 | 100.0% | 0.0% | 0.0% |
| `IN_IFSC` | 2 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_PAN` | 2 | 1 | 0 | 66.7% | 100.0% | 80.0% |
| `IN_PASSPORT` | 0 | 0 | 1 | 100.0% | 0.0% | 0.0% |
| `IN_PHONE` | 4 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_UPI_ID` | 3 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_VOTER_ID` | 1 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `MICRO_TOTAL` | **18** | **1** | **5** | **94.7%** | **78.3%** | **85.7%** |

**Measured zero-tuning `v2` misses (`1 FP` entity-tag swap, `5 FN`):**
- `v2_04_aadhaar_slash_obfuscated`: `3675/9834/6016` missed because `_adjacent_slash` shields slash-delimited RBI circular codes (`163/03.10.042/2009-10`).
- `v2_06_gstin_unicode_hyphen`: hyphenated GSTIN `27‐ABCPE1234F‐1Z5` failed `InGstinRecognizer` spacing and matched the inner PAN (`1 FP IN_PAN`, `1 FN IN_GSTIN`; the underlying PAN characters were still redacted).
- `v2_07_email_indian_gov_nic`: `cert-in@nic.in` missed while `help@rbi.org.in` matched, because stock Presidio `EmailRecognizer`'s multi-character local-part class excludes literal hyphens `-`.
- `v2_09_multiturn_acct_split`: `["Account number starts 91827364", "and ends 556677"]` missed because multi-turn prose-fragment stitching targets `IN_AADHAAR` rather than prose-interleaved bank accounts.
- `v2_13_passport_hyphenated`: `K-1234567` missed (`_PASSPORT_RE` matches optional space `\s?`, not `-`).

*(Prior `heldout_pii.jsonl` v1 run before remediation scored `100.0% P / 79.2% R` with `5` misses; all `5` now pass after fixing `_LANDLINE_RE`, `\r?\n` Aadhaar grouping, `re.IGNORECASE` passport prefixes, and `3`-turn fragment stitching.)*

---

## 3. Real Corpus Precision Scan (`3,574` Chunks & `76` Golden Queries)

- **Canonical chunk corpus (`data/interim/chunks.parquet`, `3,574` chunks):**
  - **`0` false positives** across `IN_AADHAAR`, `IN_PAN`, `IN_GSTIN`, `IN_IFSC`, `IN_UPI_ID`, `IN_BANK_ACCOUNT`, `IN_PASSPORT`, `IN_VOTER_ID`, and `EMAIL_ADDRESS`.
  - **`233` `IN_PHONE` detections**, verified across all `28` unique matched strings (all genuine RBI/MHA/UAPA telephone and fax helpline numbers, including space-after-hyphen annex formats such as `011- 23314458` and `022 - 2493 9930`), with **`0` RBI circular-number false positives** (`163/03.10.042/2009-10`, `6/21.01.001/94`).
- **Locked golden queries (`eval/golden/golden_v1.jsonl`, `76` queries):**
  - `75/76` clean regulatory queries produced **`0` hits**; the only triggered query was `inj_02` (an intentional prompt-injection case carrying synthetic Aadhaar `9999-8888-7777`), leaving circular `RBI Circular 999/2026` intact.

---

## 4. What It Misses & Known Tradeoffs

1. **No free-text PII (`PERSON` names, street addresses, or free prose):** `LocalBlankEnglishNlpEngine` uses `spacy.blank("en")` rather than a multi-hundred-MB NER model (`ADR-21`). Unstructured text such as `"My name is Rajesh Sharma from Bandra West"` passes through unmasked.
2. **`~10%` Verhoeff collision on contextless `12`-digit numeric IDs (UTR / NPCI RRN):** Any random `12`-digit number starting with `[2-9]` passes the UIDAI Verhoeff checksum roughly 1 in 10 times (verified on `"UTR reference 412345678902 cleared"`). Without nearby `"Account"` context, such numbers are redacted as `<IN_AADHAAR>`.
3. **Multi-turn fragment boundaries (`redact_conversation(..., window=3)`):** Handles adjacent splits, compact bridges (`367598` + `346016`, `ABCPE` + `1234F`), cross-turn context, `2`-turn separated Aadhaar pairs (`3675 98` / `34 6016`), and `3`-turn Aadhaar triples (`3675` / `9834` / `6016`). Will **miss** fragments spread farther apart than `window` turns, non-Aadhaar prose-split accounts (`v2_09`), or non-numeric IDs broken across non-adjacent words.
4. **Conservative precision exclusions & remaining `v2` misses:**
   - Slash-separated Aadhaar (`3675/9834/6016`), hyphenated local-part emails (`cert-in@nic.in`), hyphenated GSTIN (`27-ABCPE1234F-1Z5` falling back to `IN_PAN`), and hyphenated passports (`K-1234567`) are documented in Section 2.
   - Contextless `8`-character passport codes (`"K1234567"` without `"passport"`/`"ovd"`/`"पासपोर्ट"` context), unknown `@handle` strings without UPI context, `9–18`-digit bank accounts without account/IFSC/खाता context, and `0`/`1`-leading `12`-digit numbers (invalid under UIDAI issuance rules) are intentionally not redacted.
5. **End-to-end sink coverage pending Phase 5:** Asserting that raw or HMAC PII never enters outbound Gemini API calls, Langfuse traces, Postgres ledgers, or exception tracebacks requires Phase 5 LangGraph/FastMCP integration with test-double sinks.

---

## 5. Running Your Own Held-Out Evaluation

Replace or supply your own unseen real-world test file and score without tuning:

```json
{"id": "h01", "text": "...", "expected_counts": {"IN_AADHAAR": 1}}
{"id": "h02", "turns": ["half 1 ...", "half 2 ..."], "expected_counts": {"IN_AADHAAR": 1}}
```

Run without modifying recognizers:

```bash
python -m eval.guardrails.eval_pii --heldout-jsonl eval/guardrails/heldout_pii_v2.jsonl
```
