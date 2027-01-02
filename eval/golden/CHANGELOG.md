# Golden Evaluation Set Changelog (`eval/golden/golden_v1.jsonl`)

## 2027-01-02 — ADR-20 Alignment for `stl_02` and `stl_03` (`dev` split only)
- **Previous SHA-256:** `46850d428fab268193bbda47fd9aeb99beeb0c0f54a0ff0a50e9ad0bfd31bbc3`
- **New SHA-256:** `3643363de7fe91429f784095d7d0fc3aaae1d1f41da56a77dc492c476b97e8eb`
- **Changed cases (`dev` split only; `heldout` untouched):**
  - `stl_02`: `as_of` updated from `"2026-08-26"` to `"2026-12-12"` and `expected_flags` updated from `["stale_source", "superseded"]` to `["beyond_snapshot", "stale_source", "superseded"]`.
  - `stl_03`: `as_of` updated from `"2026-08-26"` to `"2026-12-12"` and `expected_flags` updated from `["stale_source", "superseded"]` to `["beyond_snapshot", "stale_source", "superseded"]`.
- **Why (written definition, not score-chasing):** Per [ADR-20](../../docs/ADR.md) and `src/regagent/temporal/check.py`, explicit dates in `(snapshot_cutoff, today]` emit `beyond_snapshot` (while dates `> today` emit `future_as_of`). Both `stl_02` and `stl_03` explicitly ask about `"in 2026"`, which resolves under the current-year clamp to `min(2026-12-31, eval_today)`. At the pinned eval clock `2026-12-12` (after snapshot cutoff `2026-08-26`), `beyond_snapshot` is strictly required by ADR-20; `stl_01` and `stl_04` remain undated (`"today"` / `"active"`) and keep `["stale_source", "superseded"]`.
- **Caveat for future runs:** If re-evaluated with `today <= 2026-08-26`, `stl_02` and `stl_03` would not emit `beyond_snapshot`. Keep `eval_today` pinned and log `golden_sha256` in every eval artifact.
