"""Unit tests for RBAC-safe, natural-order short-clause parent expansion."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from regagent.retrieval.parent_expand import expand_short_section_chunks


def _sec28_siblings() -> list[dict[str, Any]]:
    # Intentionally scrambled like parquet row order.
    return [
        {"chunk_id": "c4", "source_chunk_id": "REG_RBI_169md_s028_4", "act_id": "REG_RBI_169md", "section_path": "Section 28", "min_role": "analyst", "body": "(4) Further conditions apply."},
        {"chunk_id": "c3", "source_chunk_id": "REG_RBI_169md_s028_3", "act_id": "REG_RBI_169md", "section_path": "Section 28", "min_role": "analyst", "body": "(3) Balance shall not exceed Rs 50,000."},
        {"chunk_id": "c1", "source_chunk_id": "REG_RBI_169md_s028_1", "act_id": "REG_RBI_169md", "section_path": "Section 28", "min_role": "analyst", "body": "(1) Credits in a financial year do not exceed Rupees One Lakh;"},
        {"chunk_id": "cp0", "source_chunk_id": "REG_RBI_169md_s028_p0", "act_id": "REG_RBI_169md", "section_path": "Section 28", "min_role": "analyst", "body": "28. Small Account opening conditions:"},
        {"chunk_id": "c2", "source_chunk_id": "REG_RBI_169md_s028_2", "act_id": "REG_RBI_169md", "section_path": "Section 28", "min_role": "analyst", "body": "(2) Withdrawals in a month do not exceed Rs 10,000;"},
    ]


def test_short_clause_expands_in_natural_order_and_deduplicates_siblings() -> None:
    sibs = _sec28_siblings()
    hits = [sibs[2], sibs[1], {"chunk_id": "other", "source_chunk_id": "X_1", "act_id": "REG_RBI_169md", "section_path": "Section 5", "min_role": "analyst", "body": "A" * 500}]
    orig_body = hits[0]["body"]

    def _fetch(act_id: str, sec: str, roles: Sequence[str]) -> list[dict[str, Any]]:
        assert (act_id, sec) == ("REG_RBI_169md", "Section 28")
        assert "analyst" in roles
        return sibs

    expanded = expand_short_section_chunks(hits, allowed_roles=("analyst",), fetch_siblings=_fetch)
    assert len(expanded) == 2  # c3 deduplicated because folded into c1 expansion
    assert hits[0]["body"] == orig_body  # input not mutated
    merged = expanded[0]["body"]
    assert merged.index("28. Small Account") < merged.index("(1) Credits") < merged.index("(2) Withdrawals") < merged.index("(3) Balance") < merged.index("(4) Further")
    assert set(expanded[0]["expanded_chunk_ids"]) == {"cp0", "c1", "c2", "c3", "c4"}


def test_large_section_expansion_respects_max_chars_and_rbac_and_skips_memos() -> None:
    big_sibs = [
        {"chunk_id": f"b{i}", "source_chunk_id": f"ACT_s002_{i}", "act_id": "ACT", "section_path": "Section 2", "min_role": "analyst", "body": f"Clause {i}: " + ("x" * 180)}
        for i in range(25)
    ]
    big_sibs.append({"chunk_id": "secret", "source_chunk_id": "ACT_s002_25", "act_id": "ACT", "section_path": "Section 2", "min_role": "compliance_officer", "body": "RESTRICTED"})
    hits = [
        big_sibs[10],
        {"chunk_id": "m1", "source_chunk_id": "MEMO_1", "act_id": "MEMO_INTERNAL", "section_path": "Note 1", "min_role": "compliance_officer", "body": "Short memo"},
    ]
    called_memo = [False]

    def _fetch(act_id: str, sec: str, roles: Sequence[str]) -> list[dict[str, Any]]:
        del sec, roles
        if act_id.startswith("MEMO_"):
            called_memo[0] = True
        return big_sibs

    out = expand_short_section_chunks(hits, allowed_roles=("analyst",), fetch_siblings=_fetch, max_section_chars=900)
    assert called_memo[0] is False
    assert len(out[0]["body"]) <= 950  # <= 900 content + "\n\n" separators
    assert "RESTRICTED" not in out[0]["body"]
    assert "b10" in out[0]["expanded_chunk_ids"]
    assert len(out[0]["expanded_chunk_ids"]) < 10
