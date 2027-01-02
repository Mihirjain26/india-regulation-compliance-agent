"""Compile flat, queryable temporal & entity applicability rows from YAML truth sources.

Replaces scattered runtime regex date/status heuristics with explicit SQL-indexable
rows stored in `regagent_applicability` (`effective_from`, `effective_to`, `entity_types`,
`legal_status`, `is_approximate`, `superseded_by`, `status_source`, `source_url`).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from regagent.temporal.graph import (
    DIRECTIONS_2025_EFFECTIVE,
    DPDP_ACT_ID,
    DPDP_RULES_ID,
    TemporalGraph,
)

# Official RBI circular mapping Authorised Persons post-2025-11-28 (used ONLY when E6 toggle=True).
AP_2025_NBFC_ACT_ID = "REG_RBI_361md1e2f8ea063454ad5afa1d02a1ba5aca7"
AP_2025_CIRCULAR_SOURCE = (
    "RBI/2025-26/99 A.P. (DIR Series) Circular No. 16 (2025-11-28); "
    "circular text external to frozen v2026.08 corpus"
)
_DPDP_SOURCE_URLS = {
    DPDP_ACT_ID: "https://www.indiacode.nic.in/handle/123456789/22037",
    DPDP_RULES_ID: (
        "https://www.meity.gov.in/documents/act-and-policies/"
        "digital-personal-data-protection-rules-2025-gDOxUjMtQWa"
    ),
}
_SUPERSEDING_RELS = frozenset(
    {"superseded_by", "succeeded_by_consolidation", "aligned_with_dbr", "consolidated_into"}
)


@dataclass(frozen=True)
class ApplicabilityRow:
    """One row destined for PostgreSQL `regagent_applicability`."""

    act_id: str
    section_scope: str
    entity_types: tuple[str, ...]
    effective_from: date
    effective_to: date | None
    legal_status: str
    is_approximate: bool
    superseded_by: tuple[str, ...]
    status_source: str
    source_url: str

    def to_sql_tuple(self) -> tuple[Any, ...]:
        return (
            self.act_id,
            self.section_scope,
            list(self.entity_types),
            self.effective_from.isoformat(),
            self.effective_to.isoformat() if self.effective_to is not None else None,
            self.legal_status,
            self.is_approximate,
            list(self.superseded_by),
            self.status_source,
            self.source_url,
        )


def _derive_rbi_effective_to(inst_id: str, inst: Any, graph: TemporalGraph) -> date | None:
    if inst.family in ("direction_2025", "amendment"):
        return None
    if inst.valid_until is not None:
        return inst.valid_until

    successor_dates: list[date] = []
    for edge in graph.edges_from(inst_id):
        if edge.relation not in _SUPERSEDING_RELS:
            continue
        tgt = graph.get_instrument(edge.target)
        if tgt is not None:
            successor_dates.append(tgt.effective_date)
    if successor_dates:
        earliest_next = min(successor_dates)
        return min(earliest_next - timedelta(days=1), DIRECTIONS_2025_EFFECTIVE - timedelta(days=1))
    if inst.family == "edition" and inst.effective_date < graph.gap_start:
        return graph.gap_start - timedelta(days=1)
    return DIRECTIONS_2025_EFFECTIVE - timedelta(days=1)


def compile_applicability_table(
    graph: TemporalGraph | None = None,
    *,
    as_of: date | None = None,
    enable_ap_2025_mapping: bool = False,
) -> list[ApplicabilityRow]:
    """Compile explicit `(act_id, section_scope)` applicability rows for all 53 instruments."""
    tg = graph or TemporalGraph.from_yaml()
    eval_date = as_of or tg.snapshot_cutoff
    rows: list[ApplicabilityRow] = []

    for act_id in sorted(tg.instruments):
        inst = tg.instruments[act_id]
        st = tg.status(act_id, eval_date)
        src_url = inst.source_url or _DPDP_SOURCE_URLS.get(act_id) or "https://rbi.org.in"
        status_src = inst.status_source or "v2026.08 snapshot"

        if inst.family == "statute":
            rows.append(
                ApplicabilityRow(
                    act_id=act_id,
                    section_scope="*",
                    entity_types=tuple(inst.entity_types),
                    effective_from=inst.effective_date,
                    effective_to=None,
                    legal_status=st.status,
                    is_approximate=False,
                    superseded_by=(),
                    status_source=status_src,
                    source_url=src_url,
                )
            )
            tranches = tg._tranches_by_act.get(act_id, ())
            for tr in tranches:
                tr_status = "in_force" if eval_date >= tr.effective_date else "not_yet_effective"
                for target in tr.targets:
                    rows.append(
                        ApplicabilityRow(
                            act_id=act_id,
                            section_scope=target,
                            entity_types=tuple(inst.entity_types),
                            effective_from=tr.effective_date,
                            effective_to=None,
                            legal_status=tr_status,
                            is_approximate=tr.approximate,
                            superseded_by=(),
                            status_source=tr.notification_ref,
                            source_url=src_url,
                        )
                    )
            continue

        entity_types = list(inst.entity_types)
        if enable_ap_2025_mapping and act_id == AP_2025_NBFC_ACT_ID and "authorised_persons" not in entity_types:
            entity_types.append("authorised_persons")
            status_src = f"{status_src}; {AP_2025_CIRCULAR_SOURCE}"

        eff_to = _derive_rbi_effective_to(act_id, inst, tg)
        rows.append(
            ApplicabilityRow(
                act_id=act_id,
                section_scope="*",
                entity_types=tuple(entity_types),
                effective_from=inst.effective_date,
                effective_to=eff_to,
                legal_status=st.status,
                is_approximate=False,
                superseded_by=tuple(st.superseded_by),
                status_source=status_src,
                source_url=src_url,
            )
        )

    return rows


def filter_eligible_act_ids_from_rows(
    rows: list[ApplicabilityRow],
    *,
    entity: str | None = None,
    as_of: date,
    include_dpdp: bool = True,
) -> list[str]:
    """Evaluate point-in-time eligible `act_id`s purely from compiled applicability intervals."""
    out: set[str] = set()
    for r in rows:
        if r.section_scope != "*":
            continue
        if not include_dpdp and r.act_id in (DPDP_ACT_ID, DPDP_RULES_ID):
            continue
        if r.effective_from > as_of:
            continue
        if r.effective_to is not None and r.effective_to < as_of:
            continue
        if (
            entity is not None
            and entity != "all_regulated_entities"
            and entity not in r.entity_types
            and "all_regulated_entities" not in r.entity_types
        ):
            continue
        out.add(r.act_id)
    return sorted(out)


__all__ = [
    "AP_2025_CIRCULAR_SOURCE",
    "AP_2025_NBFC_ACT_ID",
    "ApplicabilityRow",
    "compile_applicability_table",
    "filter_eligible_act_ids_from_rows",
]
