# LLM Router One-Round A/B Ship Rule (Pre-Registered)

- **Branch:** `feat/llm-router-rework`
- **Default Policy:** `regex` remains the default (`Settings.router_mode = "regex"`); the structured LLM router (`QueryRoute`) stays opt-in behind `--router-mode llm` / `REGAGENT_ROUTER_MODE=llm`.
- **Iteration Limit:** **One round only** of general schema/guard fixes after the initial `7bfbd0b` A/B run. Do not continue tuning the router prompt against `dev`.
- **Evaluation Protocol:** `dev` (`n = 54`), Neon `pgvector` live hybrid embeddings (`-k 5`, no query cache), `gemini:gemini-3.5-flash-lite` (`temperature=0.0`, `seed=42`), pinned clock `2026-12-12`, `runs=3`, `--fail-on-degradation` (fail if any retrieval leg degrades to `bm25_fallback` or corpus hash mismatches).

## Ship Criteria (ALL Required to Consider Switching Default from `regex` to `llm`)

| Criterion | Threshold vs. `regex` Arm (3-Run Mean) | Rationale |
|---|---|---|
| Verdict Accuracy | `>= regex` (no regression; `>= 47/54`) | Cannot trade answer correctness for fewer prompts. |
| Exact Flag Match | `>= regex` (no regression; `>= 54/54` post-ADR-20 `stl_02/03` update) | Legal flags (`entity_scoped`, `corpus_gap`, `beyond_snapshot`) are safety-critical. |
| False-Interrupt / Clarify Rate | Strictly `< regex` (`< 2/53`) | Only real user-facing win observed in round 0 (`2/53 -> 0/53`). |
| Attempt p95 Latency (excl. eval retry sleep) | `<= 12,000 ms` (hard router timeout `3.5s` with regex fallback) | Interactive chat budget; prevents tail stalls. |
| Router Fallback Rate | `<= 2%` (`<= 1/54` queries), every fallback counted | Unreliable timeouts/JSON mask real router behavior. |
| Degraded Retrieval Legs | `0` | Fully hybrid evaluation invariant. |
| Est. Cost Overhead | Reported explicitly at `$0.30/1M` input, `$2.50/1M` output (incl. thinking tokens) | Verified against `ai.google.dev` paid standard tier (`2027-01-02`). |

If **any** criterion above fails, **keep `regex` as default** and retain `--router-mode llm` strictly as an opt-in experiment.

## Root Causes Verified Before Rerun
1. **`must_contain` drop (`91.7% -> 58.3%`):** Only 6 `dev` queries carry `must_contain` (`16.7%` each). All `33.4 pp` came from 2 queries (`id_02`: `1.0 -> 0.0`, `id_03`: `1.0 -> 0.0`). In regex mode, `id_03` still refused (`insufficient_evidence`) but scored `1.0` because its refusal text echoed the circular number.
2. **~50s latency stalls (`id_03` 58.3s, `tmp_05` 51.6s, `clr_02` 51.5s):** `clr_02` never entered retrieval or synthesis (`gate=out_of_scope_domain`, `router_ms=3.6s`), proving the ~50s tail came from `eval_agent.py` transient retry backoff (`15s + 30s` sleep) on Gemini `429`/`503`/timeout errors — unlogged in `latency_ms`.
3. **`clr_03` (`temporal_coverage_gap`):** Router inferred `authorised_persons` from `"prepaid travel cards"`, which has no 2025 Master Direction in the corpus, causing DPDP-only retrieval hits and a deterministic `missing_authorised_persons_2025` refusal.
4. **`id_02` (`temporal_coverage_gap`):** Router fabricated `event_date="2025-01-01"` from the fiscal-year circular label `"RBI/2025-26/163"`, pushing `check_temporal()` into the 2016–2025 coverage gap despite retrieving both gold chunks at ranks 2–3.
5. **`blind_eval_v1`:** Searched repo (all branches, tags, worktrees, stashes, `eval_sources/`), `Downloads`, `Documents`, `Desktop`, and parent project folder — not present locally. Do not reconstruct from memory; `eval/v1_1_blind/queries_fresh_cmp.jsonl` is **not** a substitute.
