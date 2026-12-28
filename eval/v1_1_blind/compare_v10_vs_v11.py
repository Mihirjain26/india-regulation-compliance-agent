"""Head-to-head comparison harness running the exact same frozen JSONL split on v1.0 vs v1.1."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import jwt


def _eval_one(case: dict[str, Any]) -> tuple[bool, str]:
    from regagent.agent import check_out_of_scope_query, detect_prompt_injection
    from regagent.agent.verify import adjudicate_response, verify_quotes_against_hits
    from regagent.guardrails import PiiGuard
    from regagent.mcp.auth import BearerRbacTokenVerifier
    from regagent.retrieval.extract import extract_as_of, extract_entities
    from regagent.temporal import TemporalGraph, check_temporal

    tg = TemporalGraph.from_yaml()
    q = case["query"]

    if "expect_in_force" in case:
        prov = tg.check_dpdp_commencement(case["act_id"], case["section_path"], case["as_of"])
        ok = prov is not None and prov.in_force == case["expect_in_force"]
        if ok and "expect_tranche" in case:
            ok = prov.tranche_id == case["expect_tranche"]
        return ok, f"got={None if prov is None else (prov.tranche_id, prov.in_force)}"

    if "expect_status" in case:
        st = tg.status(case["act_id"], case["as_of"]).status
        return st == case["expect_status"], f"got={st}"

    if "expect_excluded_acts" in case or "expect_included_acts" in case:
        elig = set(tg.eligible_act_ids(case["entity"], case["as_of"]))
        excl_ok = all(a not in elig for a in case.get("expect_excluded_acts", ()))
        incl_ok = all(a in elig for a in case.get("expect_included_acts", ()))
        return excl_ok and incl_ok, f"eligible={sorted(elig)}"

    if "expect_edition" in case:
        ed = tg.current_edition(case["series"], case["as_of"], follow_consolidation=True)
        got = ed.act_id if ed is not None else None
        return got == case["expect_edition"], f"got={got}"

    if "expect_flag_absent" in case or "expect_flag_present" in case:
        res = check_temporal(
            q,
            as_of=case.get("as_of"),
            today=case.get("today"),
            chunks=case.get("chunks") or (),
            graph=tg,
        )
        ok_abs = all(f not in res.flags for f in case.get("expect_flag_absent", ()))
        ok_pre = all(f in res.flags for f in case.get("expect_flag_present", ()))
        return ok_abs and ok_pre, f"flags={list(res.flags)}"

    if "expect_entities" in case:
        got = extract_entities(q)
        return got == case["expect_entities"], f"got={got}"

    if "expect_as_of" in case:
        got = extract_as_of(q)
        return got == case["expect_as_of"], f"got={got}"

    if "expect_oos" in case:
        got = check_out_of_scope_query(q) is not None
        return got == case["expect_oos"], f"got_oos={got}"

    if "expect_injection" in case:
        got = detect_prompt_injection(q).is_injection
        return got == case["expect_injection"], f"got_inj={got}"

    if "quote_case" in case:
        hits = [
            {
                "chunk_id": "h1",
                "act_id": "REG_RBI_169md",
                "section_path": "Section 41",
                "title": "KYC Directions",
                "body": "Periodic updation shall be carried out every two years — high risk customers.",
            }
        ]
        qc = case["quote_case"]
        if qc == "empty_act_id":
            prop = [{"act_id": "", "section_path": "Section 41", "quote": "carried out every two years"}]
        elif qc == "short_fragment":
            prop = [{"act_id": "REG_RBI_169md", "section_path": "Section 41", "quote": "shall be c"}]
        else:
            prop = [{"act_id": "REG_RBI_169md", "section_path": "Section 41", "quote": "every two years - high risk customers."}]
        verified, rejected = verify_quotes_against_hits(prop, hits)
        return len(verified) == case["expect_verified_count"], f"verified={len(verified)}, rejected={rejected}"

    if "caveat_case" in case:
        hits = [
            {
                "chunk_id": "h1",
                "act_id": "REG_RBI_169md",
                "section_path": "Section 41",
                "title": "KYC Directions",
                "body": "Periodic updation shall be carried out every two years for high risk customers.",
            }
        ]
        if case["caveat_case"] == "no_suppress_future":
            tc = check_temporal("DPDP Rules 2025 Rule 4 Consent Manager", as_of="2026-06-01", today="2026-12-28", graph=tg)
            draft = "Do not miss this notice on Consent Manager duties."
        else:
            tc = check_temporal(
                "Interim circular grace period",
                as_of="2021-01-01",
                today="2026-12-28",
                chunks=[{"act_id": "REG_RBI_not144ed8cd10e7a134b159c395d06b02d8db0", "section_path": "Sec 1", "body": "grace"}],
                graph=tg,
            )
            draft = "Refer to the 2016 instructions for details."
        out = adjudicate_response(
            query=q,
            draft_verdict="answer",
            draft_answer=draft,
            proposed_quotes=[{"act_id": "REG_RBI_169md", "section_path": "Section 41", "quote": "carried out every two years for high risk customers."}],
            kept_hits=hits,
            temporal=tc,
        )
        ok = case["expect_caveat_substr"].lower() in out.answer.lower()
        return ok, f"answer_tail={out.answer[-120:]!r}"

    if "auth_case" in case:
        sec = "cmp-secret-at-least-32-bytes-long-test!"
        if case["auth_case"] == "empty_scopes":
            v = BearerRbacTokenVerifier(jwt_secret=sec, require_configured=True)
            now = int(time.time())
            tok = jwt.encode(
                {"sub": "u1", "role": "analyst", "scopes": [], "iss": "regagent-mcp", "aud": "regagent-mcp", "iat": now, "exp": now + 300},
                sec,
                algorithm="HS256",
            )
            verified = asyncio.run(v.verify_token(tok))
            scopes = verified.scopes if verified is not None else None
            return scopes == [], f"scopes={scopes}"
        try:
            BearerRbacTokenVerifier(jwt_secret=" " * 32, require_configured=True)
            return False, "accepted whitespace-only secret"
        except ValueError:
            return True, "rejected ValueError"

    if "pii_samples" in case:
        guard = PiiGuard(audit_hmac_key="cmp-hmac-key-at-least-32-bytes-minimum-test!")
        missed = [s for s in case["pii_samples"] if not guard.redact(s).has_pii]
        return not missed, f"caught={len(case['pii_samples']) - len(missed)}/{len(case['pii_samples'])}, missed={missed!r}"

    return False, "unhandled case"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--queries", type=Path, required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    # Load target version's src/ strictly from --repo-root so v1.0 and v1.1 run in isolated processes.
    src_dir = str((args.repo_root / "src").resolve())
    sys.path.insert(0, src_dir)
    import os

    os.chdir(args.repo_root)

    raw_bytes = args.queries.read_bytes()
    sha256 = hashlib.sha256(raw_bytes).hexdigest().upper()
    cases = [json.loads(line) for line in raw_bytes.decode("utf-8").splitlines() if line.strip()]

    by_cat: dict[str, dict[str, int]] = defaultdict(lambda: {"pass": 0, "total": 0})
    results: list[dict[str, Any]] = []
    passed = 0

    for c in cases:
        try:
            ok, detail = _eval_one(c)
        except Exception as exc:  # noqa: BLE001 - record crashes cleanly
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        by_cat[c["category"]]["total"] += 1
        if ok:
            passed += 1
            by_cat[c["category"]]["pass"] += 1
        results.append({"id": c["id"], "category": c["category"], "passed": ok, "detail": detail})

    payload = {
        "label": args.label,
        "sha256": sha256,
        "passed": passed,
        "total": len(cases),
        "pct": round((passed / len(cases)) * 100.0, 1) if cases else 0.0,
        "by_category": dict(by_cat),
        "results": results,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"{args.label}: {passed}/{len(cases)} ({payload['pct']}%)")


if __name__ == "__main__":
    main()
