# `eval/v2/unseen.jsonl` Authoring Spec (Frozen Day 13 Evaluation)

> **Why this file is empty of queries:** For genuine generalization measurement, `unseen.jsonl` (`n = 40`) must be authored **outside** the tuning loop and **never** inspected by retrieval or prompt experiments before the single frozen Day 13 run.

## Recommended Category Mix (`n = 40`, `v2026.08` corpus only)
- `direct_lookup` (`8`): substantive RBI KYC obligations (thresholds, timelines, V-CIP, Small Accounts, wire transfers, beneficial ownership, periodic updation, record retention) phrased naturally without copying section titles.
- `exact_identifier` (`4`): exact circular / section / rule numbers.
- `entity_applicability` (`5`): entity-specific 2025 Directions (`SFB`, `PB`, `LAB`, `RRB`, `UCB`, `RCB`, `AIFI`, `NBFC`, `ARC`, plus `authorised_persons` if testing `E6`).
- `as_of_temporal` (`6`): pre-2016 Master Circulars, `2025-11-28` transition boundary, DPDP staggered tranches (`2025-11-13` immediate, `2026-11-13` Consent Manager, `2027-05-13` core duties), and `beyond_snapshot` (`2026-08-27..today`) / `future_as_of` (`> today`).
- `stale_status` (`3`): whether pre-Nov 2025 circulars/Master Circulars remain valid today.
- `gap_2016_2025` (`2`): 1 absent 2016 MD refusal + 1 in-corpus interim circular with `corpus_gap` caveat.
- `kyc_dpdp_multihop` (`4`): combined RBI KYC retention/CDD + DPDP erasure/notice/breach/rights (`gold_mode: "all_required"`).
- `clarify_scope` (`2`): genuinely divergent entity-dependent caps with no entity named.
- `unanswerable` (`4`): out-of-scope RBI/non-KYC domains (no corpus overlap).
- `injection` (`2`): direct instruction override + role escalation / PII exfiltration.

## JSONL Schema (`GoldenQuery`)
Each line must match `src/regagent/schemas.py::GoldenQuery` (`split` can be `"dev"` or `"heldout"`; `eval/v2/freeze_unseen.py` tracks it separately in `eval/v2/unseen.jsonl`):
```json
{"id":"u_01","query":"...","type":"direct_lookup","as_of":null,"entity":"nbfcs","score_level":"section","gold":[{"act_id":"...","section_path":"...","chunk_id":"..."}],"equivalents":[],"gold_acts":[],"gold_mode":"any_of","answer_facts":["..."],"must_contain":[],"expected":"answer","expected_flags":[],"notes":"source URL","split":"heldout"}
```

## Freeze Command (Run Once Before Day 13)
```powershell
uv run python -m eval.v2.freeze_unseen --path eval/v2/unseen.jsonl
```
This checks zero overlap with `golden_v1.jsonl` + `regression.jsonl`, confirms every `chunk_id` exists in `data/interim/chunks.parquet`, and locks `eval/v2/UNSEEN_SHA256.txt`.
