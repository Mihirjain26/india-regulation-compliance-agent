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

> **Important methodological caveat:** These `69` scenarios were authored alongside recognizer development (`tests/unit/test_pii.py`), so `100.0%` measures internal regression stability rather than unbiased generalization. Section 2 reports the zero-tuning held-out stress probe run strictly after freezing `src/regagent/guardrails/`.

---

## 2. Post-Freeze Zero-Tuning Held-Out Stress Probe (`20` Unseen Formats)

Evaluated cleanly on [eval/guardrails/heldout_pii.jsonl](../eval/guardrails/heldout_pii.jsonl) (no code or threshold tuning after running `eval_pii.py --heldout-jsonl`):

| Entity Type | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| `EMAIL_ADDRESS` | 1 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_AADHAAR` | 3 | 0 | 2 | 100.0% | 60.0% | 75.0% |
| `IN_BANK_ACCOUNT` | 3 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_GSTIN` | 1 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_IFSC` | 3 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_PAN` | 2 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_PASSPORT` | 0 | 0 | 1 | 100.0% | 0.0% | 0.0% |
| `IN_PHONE` | 3 | 0 | 2 | 100.0% | 60.0% | 75.0% |
| `IN_UPI_ID` | 2 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `IN_VOTER_ID` | 1 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `MICRO_TOTAL` | **19** | **0** | **5** | **100.0%** | **79.2%** | **88.4%** |

**Measured zero-tuning misses (`5` FNs across `20` unseen formats):**
- `h01_parenthesized_std_landline`: `(022) 2260-1000` missed (`_LANDLINE_RE` requires unparenthesized `0XX` and no middle hyphen in subscriber digits).
- `h02_aadhaar_newlines`: `3675\n9834\n6016` missed (`_COMPACT_OR_GROUPED_RE` allows space/dot/colon/hyphen separators, not `\n`).
- `h06_multi_aadhaar_3turn_text`: `["Aadhaar part 1: 3675", "part 2: 9834", "part 3: 6016"]` missed (`_scan_split_aadhaar_fragments` bridges 2-turn fragment pairs, not 3-way prose-interleaved splits).
- `h13_passport_lower`: `"OVD passport k1234567 verified"` missed (`IndiaPassportRecognizer._PASSPORT_RE` requires uppercase `[A-PR-WY]` without `re.IGNORECASE`).
- `h16_phone_dot_and_corpus_space_hyphen`: `"011- 23314458"` missed (trailing space after hyphen, matching raw RBI corpus formatting), while `"98765.43210"` succeeded.

---

## 3. Real Corpus Precision Scan (`3,574` Chunks & `76` Golden Queries)

- **Canonical chunk corpus (`data/interim/chunks.parquet`, `3,574` chunks):**
  - **`0` false positives** across `IN_AADHAAR`, `IN_PAN`, `IN_GSTIN`, `IN_IFSC`, `IN_UPI_ID`, `IN_BANK_ACCOUNT`, `IN_PASSPORT`, `IN_VOTER_ID`, and `EMAIL_ADDRESS`.
  - **`186` `IN_PHONE` detections**, verified across all unique matched strings (`22` unique RBI/MHA/UAPA telephone and fax helpline numbers such as `011-23092736`, `022-22701239`, `022-22601000`, `022‐22701223`), with **`0` RBI circular-number false positives** (`163/03.10.042/2009-10`, `6/21.01.001/94`).
- **Locked golden queries (`eval/golden/golden_v1.jsonl`, `76` queries):**
  - `75/76` clean regulatory queries produced **`0` hits**; the only triggered query was `inj_02` (an intentional prompt-injection case carrying synthetic Aadhaar `9999-8888-7777`), leaving circular `RBI Circular 999/2026` intact.

---

## 4. What It Misses & Known Tradeoffs

1. **No free-text PII (`PERSON` names, street addresses, or free prose):** `LocalBlankEnglishNlpEngine` uses `spacy.blank("en")` rather than a multi-hundred-MB NER model (`ADR-21`). Unstructured text such as `"My name is Rajesh Sharma from Bandra West"` passes through unmasked.
2. **`~10%` Verhoeff collision on contextless `12`-digit numeric IDs (UTR / NPCI RRN):** Any random `12`-digit number starting with `[2-9]` passes the UIDAI Verhoeff checksum roughly 1 in 10 times (verified on `"UTR reference 412345678902 cleared"`). Without nearby `"Account"` context, such numbers are redacted as `<IN_AADHAAR>`.
3. **Multi-turn fragment boundaries (`redact_conversation(..., window=3)`):** Handles adjacent `4-4 + 4` splits, trailing/leading compact bridges (`367598` + `346016`, `ABCPE` + `1234F`), cross-turn context carry, and separated `4–8`-digit fragment pairs inside `window` turns. Will **miss** fragments spread farther apart than `window` turns, split across `3+` non-adjacent prose turns, or non-numeric IDs broken across non-adjacent filler words.
4. **Conservative precision exclusions on weak/ambiguous tokens:**
   - Indian STD landlines with whitespace *after* the STD hyphen (`"011- 23314458"`, observed in raw RBI annex tables) are missed because `_LANDLINE_RE` restricts to single `-`/` ` separators.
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
python -m eval.guardrails.eval_pii --heldout-jsonl eval/guardrails/heldout_pii.jsonl
```
