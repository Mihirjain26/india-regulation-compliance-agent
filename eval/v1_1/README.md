# RegAgent V1.1 Deterministic Regression & Evaluation Suite (`eval/v1_1/`)

- **File:** `eval/v1_1/queries_v1_1.jsonl` (`40` cases across 15 categories)
- **SHA-256:** `4E0C99BED7F23AE8B94C67E258DF1AA185FCF5FE9300F2985A60AA5DC26644CD`
- **CI Gate:** Executed automatically on every push/PR via [tests/unit/test_v11_eval_gate.py](../../tests/unit/test_v11_eval_gate.py) (zero network, zero LLM API calls, `< 2s`).

> **Honesty / Timing Disclosure:** These 40 cases were authored **after** V1.1 Waves 1–3 code fixes as a permanent deterministic regression suite covering every reproduced `AUD-*` finding (`DPDP` tranches `immediate` / `one_year` / `eighteen_months` / pre-assent, `T03`, `T05`, `12213`/`10808` expiry, `corpus_gap`, `banks_dbod` consolidation chain, `repeal_clause` transparency, `A04` jailbreaks, hybrid vs pure out-of-scope, Hindi & acronym extraction, title-date stripping, and PII bypasses). They are **not** a blind pre-registered held-out benchmark for live Gemini answer accuracy; a blind human-labeled split and `39/39` `judge_calibration_dev.csv` labels remain required before reporting new V1.1 live-LLM accuracy claims.
