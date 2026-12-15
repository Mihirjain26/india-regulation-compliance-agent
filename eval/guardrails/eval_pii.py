"""Compute per-entity Precision, Recall, and F1 for the India PII guardrail.

Supports evaluating the repository's authored unit suite or an independent
held-out JSONL file (zero-tuning evaluation of user-provided real-world samples).

Held-out JSONL schema (one JSON object per line):
  {"id": "h1", "text": "...", "expected_counts": {"IN_AADHAAR": 1}}
or multi-turn:
  {"id": "h2", "turns": ["...", "..."], "expected_counts": {"IN_AADHAAR": 1}}
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from regagent.guardrails import (
    ALL_INDIA_PII_ENTITIES,
    redact_conversation,
    redact_pii,
)
from regagent.guardrails.pii import resolve_overlaps
from regagent.guardrails.recognizers import (
    LocalBlankEnglishNlpEngine,
    OfflineEmailRecognizer,
)


@dataclass(frozen=True)
class EntityEvalRow:
    entity_type: str
    tp: int
    fp: int
    fn: int
    precision: float
    recall: float
    f1: float


def score_count_pairs(
    records: list[tuple[str, dict[str, int], dict[str, int]]],
    entity_universe: tuple[str, ...] = ALL_INDIA_PII_ENTITIES,
) -> tuple[list[EntityEvalRow], list[dict[str, Any]]]:
    """Score per-entity TP/FP/FN over count dictionaries (`expected_counts` vs `pred_counts`)."""
    tp_c: Counter[str] = Counter()
    fp_c: Counter[str] = Counter()
    fn_c: Counter[str] = Counter()
    mismatches: list[dict[str, Any]] = []

    seen_entities: set[str] = set(entity_universe)
    for case_id, expected, predicted in records:
        seen_entities.update(expected.keys())
        seen_entities.update(predicted.keys())
        if expected != predicted:
            mismatches.append(
                {"id": case_id, "expected": dict(expected), "predicted": dict(predicted)}
            )
        for ent in set(expected) | set(predicted):
            exp_n = int(expected.get(ent, 0))
            pred_n = int(predicted.get(ent, 0))
            matched = min(exp_n, pred_n)
            tp_c[ent] += matched
            fp_c[ent] += max(0, pred_n - matched)
            fn_c[ent] += max(0, exp_n - matched)

    rows: list[EntityEvalRow] = []
    for ent in sorted(seen_entities):
        tp, fp, fn = tp_c[ent], fp_c[ent], fn_c[ent]
        if tp == fp == fn == 0:
            continue
        prec = tp / (tp + fp) if (tp + fp) else 1.0
        rec = tp / (tp + fn) if (tp + fn) else 1.0
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
        rows.append(EntityEvalRow(ent, tp, fp, fn, prec, rec, f1))

    tot_tp, tot_fp, tot_fn = sum(tp_c.values()), sum(fp_c.values()), sum(fn_c.values())
    tot_p = tot_tp / (tot_tp + tot_fp) if (tot_tp + tot_fp) else 1.0
    tot_r = tot_tp / (tot_tp + tot_fn) if (tot_tp + tot_fn) else 1.0
    tot_f1 = (2 * tot_p * tot_r / (tot_p + tot_r)) if (tot_p + tot_r) else 0.0
    rows.append(EntityEvalRow("MICRO_TOTAL", tot_tp, tot_fp, tot_fn, tot_p, tot_r, tot_f1))
    return rows, mismatches


def evaluate_jsonl(
    path: Path,
) -> tuple[list[EntityEvalRow], list[dict[str, Any]], dict[str, list[EntityEvalRow]]]:
    """Run PiiGuard without tuning on a JSONL file of single-turn or multi-turn cases."""
    records: list[tuple[str, dict[str, int], dict[str, int]]] = []
    by_cat: dict[str, list[tuple[str, dict[str, int], dict[str, int]]]] = {}
    for idx, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        obj = json.loads(line)
        cid = str(obj.get("id") or f"case_{idx:02d}")
        cat = str(obj.get("category") or "")
        expected = {str(k): int(v) for k, v in (obj.get("expected_counts") or {}).items()}
        if "turns" in obj:
            pred = redact_conversation([str(t) for t in obj["turns"]]).counts_by_entity
        else:
            pred = redact_pii(str(obj["text"])).counts_by_entity
        rec = (cid, expected, pred)
        records.append(rec)
        if cat:
            by_cat.setdefault(cat, []).append(rec)
    rows, mismatches = score_count_pairs(records)
    cat_rows = {cat: score_count_pairs(recs)[0] for cat, recs in sorted(by_cat.items())}
    return rows, mismatches, cat_rows


def evaluate_stock_presidio_jsonl(
    path: Path,
    *,
    score_threshold: float = 0.35,
) -> tuple[list[EntityEvalRow], list[dict[str, Any]], str]:
    """Benchmark stock `presidio-analyzer` built-in India recognizers on a JSONL file."""
    import importlib.metadata as md

    from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
    from presidio_analyzer.predefined_recognizers import (
        InAadhaarRecognizer,
        InGstinRecognizer,
        InPanRecognizer,
        InPassportRecognizer,
        InVoterRecognizer,
        PhoneRecognizer,
    )

    nlp = LocalBlankEnglishNlpEngine()
    nlp.load()
    reg = RecognizerRegistry(
        recognizers=[
            InAadhaarRecognizer(),
            InPanRecognizer(),
            InGstinRecognizer(),
            InPassportRecognizer(),
            InVoterRecognizer(),
            PhoneRecognizer(supported_regions=["IN"]),
            OfflineEmailRecognizer(),
        ]
    )
    engine = AnalyzerEngine(
        nlp_engine=nlp,
        registry=reg,
        supported_languages=["en"],
        default_score_threshold=score_threshold,
    )
    entity_map = {"PHONE_NUMBER": "IN_PHONE", "IN_VOTER": "IN_VOTER_ID"}

    records: list[tuple[str, dict[str, int], dict[str, int]]] = []
    for idx, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        obj = json.loads(line)
        cid = str(obj.get("id") or f"case_{idx:02d}")
        expected = {str(k): int(v) for k, v in (obj.get("expected_counts") or {}).items()}
        items = [str(t) for t in obj["turns"]] if "turns" in obj else [str(obj["text"])]
        counts: dict[str, int] = {}
        for item in items:
            hits = resolve_overlaps(
                engine.analyze(text=item, language="en", score_threshold=score_threshold)
            )
            for hit in hits:
                ent = entity_map.get(hit.entity_type, hit.entity_type)
                counts[ent] = counts.get(ent, 0) + 1
        records.append((cid, expected, counts))

    rows, mismatches = score_count_pairs(records)
    return rows, mismatches, md.version("presidio-analyzer")


def evaluate_authored_suite() -> tuple[list[EntityEvalRow], list[dict[str, Any]]]:
    """Score the 60-case authored suite plus Hinglish/Hindi/multi-turn cases."""
    from tests.unit.test_pii import PII_BENCHMARK_CASES

    records: list[tuple[str, dict[str, int], dict[str, int]]] = [
        (c.case_id, c.expected_counts, redact_pii(c.text).counts_by_entity)
        for c in PII_BENCHMARK_CASES
    ]
    extra: list[tuple[str, dict[str, int], dict[str, int]]] = [
        (
            "hinglish_aadhaar",
            {"IN_AADHAAR": 1},
            redact_pii("mera Aadhaar number 2345 6789 0123 hai").counts_by_entity,
        ),
        (
            "hindi_aadhaar_devanagari",
            {"IN_AADHAAR": 1},
            redact_pii("\u092e\u0947\u0930\u093e \u0906\u0927\u093e\u0930 \u0928\u0902\u092c\u0930 \u0968\u0969\u096a\u096b \u096c\u096d\u096e\u096f \u0966\u0967\u0968\u0969 \u0939\u0948").counts_by_entity,
        ),
        (
            "hindi_bank_account",
            {"IN_BANK_ACCOUNT": 1},
            redact_pii("\u092e\u0947\u0930\u093e \u0916\u093e\u0924\u093e \u0938\u0902\u0916\u094d\u092f\u093e 123456789012 \u0939\u0948").counts_by_entity,
        ),
        (
            "hinglish_pan",
            {"IN_PAN": 1},
            redact_pii("mera pan number abcde1234f hai").counts_by_entity,
        ),
        (
            "verhoeff_valid_contextless_rrn",
            {"IN_AADHAAR": 1},
            redact_pii("UTR reference 412345678902 cleared").counts_by_entity,
        ),
        (
            "multi_turn_split_444",
            {"IN_AADHAAR": 1},
            redact_conversation(["My Aadhaar starts 3675 9834", "6016"]).counts_by_entity,
        ),
        (
            "multi_turn_split_compact_66",
            {"IN_AADHAAR": 1},
            redact_conversation(["First half 367598", "346016 submitted"]).counts_by_entity,
        ),
        (
            "multi_turn_split_separated_frags",
            {"IN_AADHAAR": 1},
            redact_conversation(
                ["Half 1 of my Aadhaar is 3675 98", "the second half is 34 6016"]
            ).counts_by_entity,
        ),
        (
            "multi_turn_cross_context_pan",
            {"IN_PAN": 1},
            redact_conversation(["My PAN card number is", "ABCDE1234F"]).counts_by_entity,
        ),
    ]
    records.extend(extra)
    return score_count_pairs(records)


def format_markdown_table(rows: list[EntityEvalRow]) -> str:
    lines = [
        "| Entity Type | TP | FP | FN | Precision | Recall | F1 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        lines.append(
            f"| `{r.entity_type}` | {r.tp} | {r.fp} | {r.fn} "
            f"| {r.precision:.1%} | {r.recall:.1%} | {r.f1:.1%} |"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate Presidio India PII guard precision & recall.")
    parser.add_argument(
        "--heldout-jsonl",
        type=Path,
        default=None,
        help="Optional user-authored unseen held-out JSONL benchmark file.",
    )
    parser.add_argument(
        "--compare-presidio",
        action="store_true",
        help="Also benchmark stock presidio-analyzer predefined India recognizers on the JSONL file.",
    )
    args = parser.parse_args()

    if args.heldout_jsonl is not None:
        rows, mismatches, cat_rows = evaluate_jsonl(args.heldout_jsonl)
        print(f"## Held-Out PII Evaluation ({args.heldout_jsonl})\n")
    else:
        rows, mismatches = evaluate_authored_suite()
        cat_rows = {}
        print("## Authored India PII Benchmark Evaluation\n")
    print(format_markdown_table(rows))
    if cat_rows:
        print("\n### By Category (MICRO_TOTAL)\n")
        print("| Category | TP | FP | FN | Precision | Recall | F1 |")
        print("|---|---:|---:|---:|---:|---:|---:|")
        for cat, c_rows in cat_rows.items():
            tot = c_rows[-1]
            print(
                f"| `{cat}` | {tot.tp} | {tot.fp} | {tot.fn} "
                f"| {tot.precision:.1%} | {tot.recall:.1%} | {tot.f1:.1%} |"
            )
    if args.compare_presidio and args.heldout_jsonl is not None:
        p_rows, p_mis, p_ver = evaluate_stock_presidio_jsonl(args.heldout_jsonl)
        print(f"\n### Stock Presidio Baseline (`presidio-analyzer=={p_ver}`, {len(p_mis)} case mismatches)\n")
        print(format_markdown_table(p_rows))
    if mismatches:
        print("\n### Mismatches")
        for m in mismatches:
            print(f"- `{m['id']}`: expected={m['expected']}, predicted={m['predicted']}")


if __name__ == "__main__":
    main()
