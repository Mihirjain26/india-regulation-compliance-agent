# Phase 6 — Temporal Engine Audit

**Components Audited:** `knowledge/series.yaml` (51 instruments, 48 edges), `knowledge/commencement.yaml`, `src/regagent/temporal/graph.py` (`1,017` lines), `src/regagent/temporal/check.py` (`499` lines).

---

## 1. Confirmed Strengths
- Correctly ignores upstream `vaquill/open-india-law` `act_status: in_force` (false across all 21 withdrawn pre-2016 Master Circulars).
- Splits `status_verified` (`withdrawn_list`, `repeal_clause`) from `successor_verified` (`cover_letter`, `annex_named` only).
- Handles `2016-02-25` to `2025-11-27` RBI KYC Master Direction corpus gap deterministically (`corpus_gap` refusal vs interim circulars).
- Wave 1 + Wave 3 fixed major `v1.0.0-live` bugs: `Rule 4` / `Schedule 1` / `Section 6(9)(a)` (`2026-11-13`), `Schedule 5/6` (`2025-11-13`), `7367` typo, `10808` `valid_until: 2017-06-30`, `12213`/`10808` preserving `expired` status, DPDP `eligible_act_ids()` gated by `effective_date`, `follow_consolidation` preferring canonical entity, `unverified_edges` including `repeal_clause`.
- Dynamic verification of DPDP `Section 27` prefix resolution (`as_of=2026-12-28`):
  - `Section 27` → `2027-05-13` (`in_force: false`) — **PASS**
  - `Section 27(1)(d)` → `2026-11-13` (`in_force: true`) — **PASS**
  - `Section 27(1)(a)` → `2027-05-13` (`in_force: false`) — **PASS**
- Dynamic verification of `Rule 4` + `Rule 6` combined query (`as_of=2026-12-28`): returned **both** `Rule 4` (`in_force: true`, `2026-11-13`) and `Rule 6` (`in_force: false`, `2027-05-13`), `flags=["beyond_snapshot", "not_yet_effective"]` — **PASS** *(earlier hypothesis disproved)*.
- Dynamic verification of 2014 DBOD MC (`2026-08-26`): `flags=["stale_source", "superseded"]` — **PASS**.

---

## 2. Confirmed Temporal Bugs Still Open in `v1.1` (`751fce4`)

| ID | Component | Severity | Scenario & Actual Behavior | Root Cause |
|---|---|---|---|---|
| **TMP-01** | `src/regagent/temporal/check.py:192` | **High (`P1`)** | `"As of 2026-12-28, is Section 8(5) applicable to a Consent Manager?"` → returns **ONLY `Rule 4` (`in_force: true`, `2026-11-13`)**; **silently drops `Section 8(5)` (`2027-05-13`, `not_yet_effective`)!** | Line 192 skips `Section \d+` matching on Consent Manager queries that omit literal `"dpdp"` / `"data protection"` / `"privacy rules"`. Legally dangerous: implies Section 8(5) is in force. |
| **TMP-02** | `src/regagent/temporal/check.py:354` | **High (`P1`)** | `"As of 2024-06-01, is DPDP Act 2023 Section 18 in force?"` with `chunks=[IND_central_22037 S18, REG_RBI_stray]` → returns **`flags=["corpus_gap", "not_yet_effective"]`, `verdict="refuse"`!** | A single stray `REG_RBI_` chunk flips `mentions_dpdp_only` to `False` during `2016–2025`, falsely refusing a pure DPDP query. |
| **TMP-03** | `src/regagent/temporal/graph.py` & `knowledge/series.yaml` | **High (`P1`)** | `eligible_act_ids("authorised_persons", "2026-08-26")` returns **`["IND_central_22037", "IN_MEITY_DPDP_RULES_2025"]`** (zero RBI acts!); `current_edition("authorised_persons", "2026-08-26")` returns **`None`**. | `9848` was repealed on `2025-11-28`, and no 2025 Direction in `series.yaml` maps `authorised_persons` (no explicit gap note/refusal returned either). |
| **TMP-04** | `src/regagent/temporal/graph.py` (`parse_as_of`) | **Medium (`P2`)** | `parse_as_of(None)` calls `date.today()` (UTC on Render/Linux) instead of `today_ist()`. | Wave 2 updated `check.py` to `today_ist()` but missed `parse_as_of()` — creates a `5.5 h` IST/UTC midnight split-brain on commencement boundaries (`2026-11-13`, `2027-05-13`). |
| **TMP-05** | `src/regagent/agent/llm.py:271` | **Low (`P3`)** | `DeterministicExtractiveLlmClient` still hardcodes `"2027-05-13"` for `not_yet_effective` messages. | Leftover from pre-Wave 1 fix. |
| **TMP-06** | `src/regagent/temporal/check.py:222` | **Low (`P3`)** | Docstring says `repeal_clause` is excluded from `unverified_edges`, contradicting Wave 3 behavior. | Stale docstring. |

---

## 3. Legal & Corpus Coverage Limits (Non-Bug Data Boundaries)
- **2016–2025 Master Direction Gap:** Only 2 interim circulars exist between `2016-02-25` and `2025-11-27`; historical compliance answers in that window cannot be synthesized reliably.
- **18-month DPDP tranche approximate date:** `commencement.yaml` flags `2027-05-13` as `approximate: true` (`May 13 or 14, 2027` depending on statutory day-counting — properly disclosed).
- **Pre-`2025-11-13` Rules / Pre-`2023-08-11` Act:** Gated correctly in `v1.1` (`345b85a`).
- **Live Render (`09462e5`) status:** Still lacks ALL Wave 1–3 temporal fixes (`AUD-01`, `AUD-13`, `AUD-16`, `AUD-31` remain live in production).
