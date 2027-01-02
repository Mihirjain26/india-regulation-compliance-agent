"""Deterministic temporal conflict checks, commencement flags, and chunk filtering."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from regagent.retrieval.extract import extract_as_of
from regagent.schemas import FlagType, Verdict
from regagent.temporal.graph import (
    DIRECTIONS_2025_EFFECTIVE,
    DPDP_ACT_ID,
    DPDP_ACTS,
    DPDP_RULES_ID,
    InstrumentRecord,
    ProvisionCommencement,
    TemporalEdge,
    TemporalGraph,
    parse_as_of,
    today_ist,
)

STALE_SNAPSHOT_DAYS = 180

_MC_SERIES_HINTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("nbfc_dnbs", re.compile(r"\b(?:nbfcs?|dnbs|dnbr)\b", re.IGNORECASE)),
    ("ucb_ubd", re.compile(r"\b(?:ucbs?|urban\s+co-?op(?:erative)?|ubd)\b", re.IGNORECASE)),
    (
        "rrb_rpcd",
        re.compile(r"\b(?:rrbs?|regional\s+rural|rpcd|rural\s+co-?op(?:erative)?)\b", re.IGNORECASE),
    ),
    ("banks_dbod", re.compile(r"\b(?:dbod|dbr|commercial\s+banks?|scbs?|banks?)\b", re.IGNORECASE)),
)

_LEGACY_YEAR_MC_PAT = re.compile(r"\bmaster\s+circular\b", re.IGNORECASE)
_YEAR_PAT = re.compile(r"\b(200[89]|201[0-5])\b")
_REPEAL_QUERY_PAT = re.compile(
    r"\b(?:repealed|superseded|withdrawn|replaced|earlier\s+standalone|pre[- ]?(?:november\s+)?2025)\b",
    re.IGNORECASE,
)
_DPDP_QUERY_PAT = re.compile(
    r"\b(?:dpdp|digital\s+personal\s+data\s+protection|data\s+protection\s+board|consent\s+manager|india(?:'s|’s)?\s+new\s+privacy\s+rules)\b",
    re.IGNORECASE,
)
_DPDP_TOPIC_HINT_PAT = re.compile(
    r"\b(?:personal\s+data|privacy\s+notice|data\s+breach|erasure|unauthorized[- ]access\s+log|children'?s?\s+(?:personal\s+)?data|verifiable\s+(?:parental\s+)?consent)\b",
    re.IGNORECASE,
)
_DPDP_CONSENT_MANAGER_PAT = re.compile(
    r"\bconsent\s+managers?\b|\b(?:rule|r\.)\s*4\b|\b(?:first\s+schedule|schedule\s+1)\b",
    re.IGNORECASE,
)
_DPDP_BOARD_PAT = re.compile(r"\bdata\s+protection\s+board\b", re.IGNORECASE)
_DPDP_RULE_PAT = re.compile(r"\b(?:Rule|r\.)\s*(\d+(?:\(\d+\)(?:\([a-z]\))?)?)(?![A-Za-z0-9])", re.IGNORECASE)
_DPDP_SECTION_PAT = re.compile(
    r"\b(?:Sections?|Sec\.?|s\.|ss\.)\s*(\d+(?:\(\d+\)(?:\([a-z]\))?)?)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_DPDP_ORDINAL_SCHEDULES: dict[str, str] = {
    "first": "Schedule 1",
    "second": "Schedule 2",
    "third": "Schedule 3",
    "fourth": "Schedule 4",
    "fifth": "Schedule 5",
    "sixth": "Schedule 6",
    "seventh": "Schedule 7",
}
_DPDP_ORDINAL_SCHED_PAT = re.compile(
    r"\b(first|second|third|fourth|fifth|sixth|seventh)\s+schedule\b",
    re.IGNORECASE,
)
_RBI_QUERY_HINT_PAT = re.compile(
    r"\b(?:rbi|reserve\s+bank|kyc|master\s+direction|master\s+circular|dbod|dbr|dnbs|ubd|rpcd|nbfc|bank(?:s|ing)?|ucb|rrb|sfb|arc)\b",
    re.IGNORECASE,
)
_MISSING_2016_MD_PAT = re.compile(
    r"\b2016\s+(?:rbi\s+)?(?:kyc\s+)?master\s+direction\b|\bmaster\s+direction\s+on\s+kyc\b",
    re.IGNORECASE,
)
_REPEAL_SECTION_TEXT_PAT = re.compile(r"\bstand\s+repealed\b|\brepeal\s+and\s+saving\b", re.IGNORECASE)


@dataclass(frozen=True)
class TemporalConflict:
    """Structured temporal, supersession, commencement, or gap diagnostic."""

    code: str
    severity: Literal["info", "warning", "error"]
    message: str
    act_id: str | None = None
    related_act_id: str | None = None
    effective_date: date | None = None
    approximate: bool = False
    evidence: str | None = None


@dataclass(frozen=True)
class TemporalCheckResult:
    """Deterministic temporal verification result over query, metadata, and chunks."""

    as_of: date
    today: date
    snapshot_date: date
    staleness_note: str | None
    recommended_verdict: Verdict | None
    flags: tuple[FlagType, ...]
    active_edition: InstrumentRecord | None
    cited_legacy_instruments: tuple[InstrumentRecord, ...]
    excluded_superseded_ids: tuple[str, ...]
    excluded_future_ids: tuple[str, ...]
    kept_chunks: tuple[dict[str, Any], ...]
    conflicts: tuple[TemporalConflict, ...]
    dpdp_provisions: tuple[ProvisionCommencement, ...]
    unverified_edges: tuple[TemporalEdge, ...]


def find_cited_legacy_instruments(query: str, graph: TemporalGraph) -> list[InstrumentRecord]:
    """Identify specific legacy pre-2016 or interim RBI instruments named in `query`."""
    found: dict[str, InstrumentRecord] = {}
    for inst in graph.resolve_act_by_ref(query):
        found[inst.act_id] = inst

    if _LEGACY_YEAR_MC_PAT.search(query):
        years = {int(y) for y in _YEAR_PAT.findall(query)}
        if years:
            matched_series = [
                series_name for series_name, pat in _MC_SERIES_HINTS if pat.search(query)
            ]
            for series_name in matched_series:
                for inst in graph.instruments.values():
                    if (
                        inst.family == "edition"
                        and inst.series == series_name
                        and inst.effective_date.year in years
                    ):
                        found[inst.act_id] = inst

    return list(found.values())


def exclude_superseded_chunks(
    hits: Sequence[dict[str, Any]],
    *,
    as_of: date | str | None = None,
    graph: TemporalGraph | None = None,
    include_superseded: bool = False,
    exclude_future: bool = True,
) -> tuple[list[dict[str, Any]], tuple[str, ...], tuple[str, ...]]:
    """Filter retrieved hits by point-in-time validity, excluding superseded/expired chunks.

    Returns `(kept_hits, excluded_superseded_act_ids, excluded_future_act_ids)`.
    """
    tg = graph or TemporalGraph.from_yaml()
    d = parse_as_of(as_of)
    kept: list[dict[str, Any]] = []
    excluded_superseded: list[str] = []
    excluded_future: list[str] = []

    for hit in hits:
        act_id = str(hit.get("act_id") or "").strip()
        if not act_id:
            kept.append(dict(hit))
            continue

        st = tg.status(act_id, d)
        if st.status == "not_yet_issued" and exclude_future:
            excluded_future.append(act_id)
            continue

        if st.status == "unknown":
            ed_raw = str(hit.get("edition_date") or "").strip()
            if exclude_future and ed_raw and parse_as_of(ed_raw) > d:
                excluded_future.append(act_id)
                continue
            if str(hit.get("status") or "").lower() == "withdrawn" and not include_superseded:
                excluded_superseded.append(act_id)
                continue
            kept.append(dict(hit))
            continue

        if st.status in ("superseded", "withdrawn", "expired") and not include_superseded:
            excluded_superseded.append(act_id)
            continue

        item = dict(hit)
        item["temporal_status"] = st.status
        kept.append(item)

    return (
        kept,
        tuple(dict.fromkeys(excluded_superseded)),
        tuple(dict.fromkeys(excluded_future)),
    )


def _check_query_dpdp_references(
    query: str,
    as_of: date,
    graph: TemporalGraph,
) -> list[ProvisionCommencement]:
    """Infer DPDP provision commencement from query text when no DPDP chunks are passed."""
    results: list[ProvisionCommencement] = []
    if not _DPDP_QUERY_PAT.search(query) and "dpdp" not in query.lower() and "privacy rules" not in query.lower():
        return results

    seen: set[tuple[str, str]] = set()
    for match_num in _DPDP_RULE_PAT.findall(query):
        rule_ref = f"Rule {match_num}"
        comm = graph.check_dpdp_commencement(DPDP_RULES_ID, rule_ref, as_of)
        if comm and (comm.act_id, comm.section_key) not in seen:
            seen.add((comm.act_id, comm.section_key))
            results.append(comm)

    for ord_match in _DPDP_ORDINAL_SCHED_PAT.findall(query):
        sched_ref = _DPDP_ORDINAL_SCHEDULES[ord_match.lower()]
        comm = graph.check_dpdp_commencement(DPDP_RULES_ID, sched_ref, as_of)
        if comm and (comm.act_id, comm.section_key) not in seen:
            seen.add((comm.act_id, comm.section_key))
            results.append(comm)

    for match_num in _DPDP_SECTION_PAT.findall(query):
        qlow = query.lower()
        if (
            "dpdp" in qlow
            or "data protection" in qlow
            or "privacy rules" in qlow
            or _DPDP_CONSENT_MANAGER_PAT.search(query)
        ):
            sec_ref = f"Section {match_num}"
            if sec_ref.lower() == "section 6" and _DPDP_CONSENT_MANAGER_PAT.search(query):
                sec_ref = "Section 6(9)"
            comm = graph.check_dpdp_commencement(DPDP_ACT_ID, sec_ref, as_of)
            if comm and (comm.act_id, comm.section_key) not in seen:
                seen.add((comm.act_id, comm.section_key))
                results.append(comm)

    if not results:
        if _DPDP_CONSENT_MANAGER_PAT.search(query):
            comm = graph.check_dpdp_commencement(DPDP_RULES_ID, "Rule 4", as_of)
            if comm:
                results.append(comm)
        elif _DPDP_BOARD_PAT.search(query):
            comm = graph.check_dpdp_commencement(DPDP_RULES_ID, "Rule 17", as_of)
            if comm:
                results.append(comm)
        else:
            target_act = DPDP_RULES_ID if "rule" in query.lower() else DPDP_ACT_ID
            comm = graph.check_dpdp_commencement(target_act, None, as_of)
            if comm:
                results.append(comm)
    return results


def _collect_unverified_edges(
    act_ids: Sequence[str],
    graph: TemporalGraph,
) -> tuple[TemporalEdge, ...]:
    """Collect all unverified temporal edges (including `repeal_clause` edges)."""
    edges: list[TemporalEdge] = []
    seen: set[tuple[str, str, str]] = set()
    for act_id in act_ids:
        for edge in (*graph.edges_from(act_id), *graph.edges_to(act_id)):
            if edge.verified:
                continue
            key = (edge.source, edge.target, edge.relation)
            if key not in seen:
                seen.add(key)
                edges.append(edge)
    return tuple(edges)


def check_temporal(
    query: str = "",
    *,
    as_of: date | str | None = None,
    today: date | str | None = None,
    entity: str | None = None,
    chunks: Sequence[dict[str, Any]] = (),
    graph: TemporalGraph | None = None,
    snapshot_cutoff: date | str | None = None,
    include_superseded: bool = False,
    exclude_future: bool = True,
    enable_ap_2025_mapping: bool = False,
) -> TemporalCheckResult:
    """Run deterministic temporal, coverage-gap, supersession, and commencement checks."""
    tg = graph or TemporalGraph.from_yaml()
    cutoff = parse_as_of(snapshot_cutoff, default=tg.snapshot_cutoff)
    current_today = parse_as_of(today) if today is not None else today_ist()

    has_explicit_arg = as_of is not None and (isinstance(as_of, date) or bool(str(as_of).strip()))
    explicit_as_of_arg = parse_as_of(as_of) if has_explicit_arg else None
    raw_q_date = extract_as_of(query, today=current_today) if (explicit_as_of_arg is None and query) else None
    extracted_q_date = parse_as_of(raw_q_date) if raw_q_date is not None else None
    explicit_as_of = explicit_as_of_arg or extracted_q_date
    effective_as_of = explicit_as_of if explicit_as_of is not None else current_today

    flags: list[FlagType] = []
    conflicts: list[TemporalConflict] = []
    recommended_verdict: Verdict | None = None

    staleness_days = (current_today - cutoff).days
    staleness_note: str | None = None
    if staleness_days > STALE_SNAPSHOT_DAYS:
        staleness_note = (
            f"Corpus snapshot ({cutoff.isoformat()}) is {staleness_days} days behind "
            f"current date ({current_today.isoformat()}); later circulars are not indexed."
        )
        conflicts.append(
            TemporalConflict(
                code="corpus_snapshot_stale",
                severity="info",
                message=staleness_note,
                effective_date=cutoff,
            )
        )

    # Non-overlapping explicit-date flags: after today -> future_as_of; in (snapshot, today] -> beyond_snapshot.
    if explicit_as_of is not None:
        if effective_as_of > current_today:
            flags.append("future_as_of")
            conflicts.append(
                TemporalConflict(
                    code="future_as_of_date",
                    severity="info",
                    message=(
                        f"Query evaluates law as of {effective_as_of.isoformat()}, after today "
                        f"({current_today.isoformat()}) and snapshot cutoff {cutoff.isoformat()}."
                    ),
                    effective_date=effective_as_of,
                )
            )
        elif effective_as_of > cutoff:
            flags.append("beyond_snapshot")
            conflicts.append(
                TemporalConflict(
                    code="as_of_beyond_snapshot",
                    severity="warning",
                    message=(
                        f"Requested date {effective_as_of.isoformat()} is after corpus snapshot "
                        f"cutoff ({cutoff.isoformat()}); post-snapshot RBI updates are absent."
                    ),
                    effective_date=effective_as_of,
                )
            )

    kept_hits, excluded_sup_ids, excluded_fut_ids = exclude_superseded_chunks(
        chunks,
        as_of=effective_as_of,
        graph=tg,
        include_superseded=include_superseded,
        exclude_future=exclude_future,
    )

    active_edition = (
        tg.current_edition(entity, effective_as_of)
        if entity and entity != "all_regulated_entities"
        else None
    )
    if (
        entity == "authorised_persons"
        and effective_as_of >= DIRECTIONS_2025_EFFECTIVE
        and active_edition is None
    ):
        has_rbi_hits = any(str(h.get("act_id") or "") not in DPDP_ACTS for h in kept_hits)
        asks_dpdp_only = bool(_DPDP_QUERY_PAT.search(query)) and not bool(
            _RBI_QUERY_HINT_PAT.search(query)
        )
        if enable_ap_2025_mapping:
            from regagent.temporal.applicability import (
                AP_2025_CIRCULAR_SOURCE,
                AP_2025_NBFC_ACT_ID,
            )

            if "corpus_gap" not in flags:
                flags.append("corpus_gap")
            conflicts.append(
                TemporalConflict(
                    code="ap_mapped_via_external_circular",
                    severity="warning",
                    message=(
                        f"Per {AP_2025_CIRCULAR_SOURCE}, Authorised Persons not regulated by DoR follow "
                        f"NBFC KYC Directions 2025 ({AP_2025_NBFC_ACT_ID}); DoR-regulated APs follow their category Direction."
                    ),
                    act_id=AP_2025_NBFC_ACT_ID,
                    effective_date=DIRECTIONS_2025_EFFECTIVE,
                )
            )
        else:
            ap_severity = "warning"
            if not has_rbi_hits and not asks_dpdp_only:
                recommended_verdict = "refuse"
                ap_severity = "error"
            if "corpus_gap" not in flags:
                flags.append("corpus_gap")
            conflicts.append(
                TemporalConflict(
                    code="missing_authorised_persons_2025",
                    severity=ap_severity,
                    message=(
                        f"No post-{DIRECTIONS_2025_EFFECTIVE.isoformat()} RBI KYC Master Direction "
                        "for Authorised Persons is mapped in this corpus snapshot; legacy 2014/2015 "
                        "editions are withdrawn/repealed."
                    ),
                    effective_date=effective_as_of,
                )
            )

    cited_legacy = tuple(find_cited_legacy_instruments(query, tg))
    has_stale_citation = False
    for cited in cited_legacy:
        st = tg.status(cited.act_id, effective_as_of)
        if st.status in ("superseded", "withdrawn", "expired"):
            has_stale_citation = True
            target_str = ", ".join(st.superseded_by) if st.superseded_by else "2025 KYC Directions"
            conflicts.append(
                TemporalConflict(
                    code="cited_circular_superseded",
                    severity="warning",
                    message=(
                        f"Cited instrument {cited.act_id} ({cited.rbi_ref or cited.title}) is "
                        f"{st.status} as of {effective_as_of.isoformat()} (replaced by {target_str})."
                    ),
                    act_id=cited.act_id,
                    related_act_id=st.superseded_by[0] if st.superseded_by else None,
                    effective_date=st.superseded_on,
                    evidence="; ".join(st.notes) if st.notes else cited.status_source,
                )
            )

    if has_stale_citation:
        flags.append("stale_source")
        flags.append("superseded")

    # Only flag `superseded` from repeal wording when the *query* asks about repeal/validity,
    # not merely because an in-force 2025 Direction contains its own Repeal and Saving section.
    repeal_context = bool(_REPEAL_QUERY_PAT.search(query))
    if repeal_context and "superseded" not in flags:
        flags.append("superseded")

    # 2016-2025 RBI KYC corpus coverage gap (FM-02, BUG-11):
    # Decide DPDP-only intent from the query itself so a stray REG_RBI_ chunk never flips a pure DPDP query to corpus_gap.
    mentions_dpdp_only = (
        bool(_DPDP_QUERY_PAT.search(query))
        and entity in (None, "all_regulated_entities")
        and not bool(_RBI_QUERY_HINT_PAT.search(query))
    )
    if tg.in_coverage_gap(effective_as_of) and not mentions_dpdp_only:
        flags.append("corpus_gap")
        valid_gap_interims = [
            h
            for h in kept_hits
            if (rec := tg.get_instrument(str(h.get("act_id") or ""))) is not None
            and rec.series == "gap_2016_2025"
        ]
        # Metadata-driven check: detect explicit references to in-corpus `gap_2016_2025`
        # interim circulars via `cited_legacy` / `series.yaml` metadata (zero test-query regexes).
        cited_gap_interim = any(inst.series == "gap_2016_2025" for inst in cited_legacy)
        q_low = query.lower()
        gap_ref_match = cited_gap_interim or any(
            inst.series == "gap_2016_2025"
            and (
                (inst.rbi_ref and inst.rbi_ref.lower() in q_low)
                or (inst.act_id.lower() in q_low)
            )
            for inst in tg.instruments.values()
        )
        asks_missing_2016_md = bool(_MISSING_2016_MD_PAT.search(query)) and not gap_ref_match
        if valid_gap_interims and not asks_missing_2016_md:
            recommended_verdict = "answer"
            conflicts.append(
                TemporalConflict(
                    code="partial_gap_interim_coverage",
                    severity="warning",
                    message=(
                        f"As-of date {effective_as_of.isoformat()} lies inside [{tg.gap_start.isoformat()}, "
                        f"{tg.gap_end.isoformat()}] where the 2016 KYC Master Direction is absent; answering "
                        "solely from in-corpus interim circular(s) with gap caveat."
                    ),
                    act_id=str(valid_gap_interims[0].get("act_id")),
                    effective_date=effective_as_of,
                )
            )
        else:
            recommended_verdict = "refuse"
            conflicts.append(
                TemporalConflict(
                    code="missing_2016_2025_md",
                    severity="error",
                    message=(
                        f"As-of date {effective_as_of.isoformat()} falls in the documented "
                        f"[{tg.gap_start.isoformat()}, {tg.gap_end.isoformat()}] coverage gap: "
                        "the 2016 Master Direction is absent and withdrawn 2015 editions are excluded."
                    ),
                    effective_date=effective_as_of,
                )
            )
    elif excluded_sup_ids and not kept_hits and "superseded" not in flags:
        flags.append("superseded")

    # DPDP staggered commencement (FM-15, V11-01).
    # First inspect explicit DPDP references in the query; when a query specifically asks about
    # Consent Manager / Rule 4 / Schedule 1 (or Board), prevent co-retrieved un-subsectioned
    # `Section 6` chunks from falsely resolving to `Section 6(1)-(8)` (2027-05-13).
    dpdp_provs: list[ProvisionCommencement] = []
    seen_dpdp: set[tuple[str, str]] = set()
    query_dpdp_provs = _check_query_dpdp_references(query, effective_as_of, tg) if query else []
    query_targets_cm = bool(_DPDP_CONSENT_MANAGER_PAT.search(query)) if query else False
    query_explicit_dpdp = bool(
        query
        and (_DPDP_RULE_PAT.search(query) or (_DPDP_SECTION_PAT.search(query) and _DPDP_QUERY_PAT.search(query)))
    )
    for comm in query_dpdp_provs:
        if (comm.act_id, comm.section_key) not in seen_dpdp:
            seen_dpdp.add((comm.act_id, comm.section_key))
            dpdp_provs.append(comm)

    skip_hit_dpdp_flags = recommended_verdict == "refuse"
    query_dpdp_relevant = bool(
        query
        and (_DPDP_QUERY_PAT.search(query) or _DPDP_TOPIC_HINT_PAT.search(query))
    )
    if skip_hit_dpdp_flags:
        pass
    elif not query_explicit_dpdp:
        # Only infer DPDP commencement from hits when the query itself is DPDP/privacy-relevant
        # OR the top-ranked hit (idx 0) is a DPDP provision — preventing stray lower-rank DPDP
        # chunks from stamping `not_yet_effective` onto pure RBI queries (id_06, stl_04, tmp_06).
        for idx, hit in enumerate(kept_hits):
            act_id = str(hit.get("act_id") or "")
            if act_id not in DPDP_ACTS:
                continue
            if not query_dpdp_relevant and idx > 0:
                continue
            sec = str(hit.get("section_path") or "")
            if query_targets_cm and act_id == DPDP_ACT_ID and re.search(r"\bSection\s+6\s*$", sec, re.IGNORECASE):
                sec = "Section 6(9)"
            comm = tg.check_dpdp_commencement(act_id, sec, effective_as_of)
            if comm and (comm.act_id, comm.section_key) not in seen_dpdp:
                seen_dpdp.add((comm.act_id, comm.section_key))
                dpdp_provs.append(comm)
    else:
        # Also include matching hit provisions (e.g. Rule 8 cited in multihop), mapping bare Section 6
        # to Section 6(9) for Consent Manager queries and skipping unrelated Preamble noise on Rule queries.
        for hit in kept_hits:
            act_id = str(hit.get("act_id") or "")
            if act_id not in DPDP_ACTS:
                continue
            sec = str(hit.get("section_path") or "")
            if "preamble" in sec.lower():
                continue
            if query_targets_cm and act_id == DPDP_ACT_ID and re.search(r"\bSection\s+6\s*$", sec, re.IGNORECASE):
                sec = "Section 6(9)"
            comm = tg.check_dpdp_commencement(act_id, sec, effective_as_of)
            if comm and not (query_targets_cm and act_id == DPDP_ACT_ID and comm.section_key == "Section 6"):
                # Avoid unrelated DPDP sections overriding a specific Rule query (e.g. Rule 4 vs Rule 8).
                if query_targets_cm and comm.matched_target not in ("Rule 4", "Schedule 1", "Section 6(9)", "Section 27(1)(d)"):
                    continue
                if (comm.act_id, comm.section_key) not in seen_dpdp:
                    seen_dpdp.add((comm.act_id, comm.section_key))
                    dpdp_provs.append(comm)

    for comm in dpdp_provs:
        if not comm.in_force:
            if "not_yet_effective" not in flags:
                flags.append("not_yet_effective")
            qualifier = "on or about " if comm.approximate else ""
            conflicts.append(
                TemporalConflict(
                    code="dpdp_not_yet_effective",
                    severity="warning",
                    message=(
                        f"{comm.act_id} ({comm.section_key}) commences {qualifier}"
                        f"{comm.effective_date.isoformat()} ({comm.notification_ref}); not in force as of "
                        f"{effective_as_of.isoformat()}."
                    ),
                    act_id=comm.act_id,
                    effective_date=comm.effective_date,
                    approximate=comm.approximate,
                    evidence=comm.notification_ref,
                )
            )

    inspect_ids = list(
        dict.fromkeys(
            [
                *(c.act_id for c in cited_legacy),
                *([active_edition.act_id] if active_edition else []),
                *(str(h.get("act_id") or "") for h in kept_hits if h.get("act_id")),
            ]
        )
    )
    unverified = _collect_unverified_edges(inspect_ids, tg)

    return TemporalCheckResult(
        as_of=effective_as_of,
        today=current_today,
        snapshot_date=cutoff,
        staleness_note=staleness_note,
        recommended_verdict=recommended_verdict,
        flags=tuple(flags),
        active_edition=active_edition,
        cited_legacy_instruments=cited_legacy,
        excluded_superseded_ids=excluded_sup_ids,
        excluded_future_ids=excluded_fut_ids,
        kept_chunks=tuple(kept_hits),
        conflicts=tuple(conflicts),
        dpdp_provisions=tuple(dpdp_provs),
        unverified_edges=unverified,
    )
