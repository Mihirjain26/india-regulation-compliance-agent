"""Deterministic temporal supersession graph and DPDP commencement schedule."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

from regagent.config import Settings, load_slice_config
from regagent.ingest.slice import build_rbi_metadata

StatusLabel = Literal[
    "in_force",
    "consolidated",
    "expired",
    "superseded",
    "withdrawn",
    "not_yet_issued",
    "not_yet_effective",
    "partially_in_force",
    "unknown",
]

ALLOWED_EDGE_BASES = frozenset(
    {
        "cover_letter",
        "annex_named",
        "repeal_clause",
        "withdrawn_list",
        "applicability_scope",
        "series_convention",
    }
)
VERIFIED_EDGE_BASES = frozenset({"cover_letter", "annex_named"})

DEFAULT_SNAPSHOT_CUTOFF = date(2026, 8, 26)
try:
    _IST_TZ: timezone | ZoneInfo = ZoneInfo("Asia/Kolkata")
except ZoneInfoNotFoundError:
    _IST_TZ = timezone(timedelta(hours=5, minutes=30))


def today_ist() -> date:
    """Return today's calendar date in Asia/Kolkata (IST) for consistent India regulatory defaults."""
    return datetime.now(_IST_TZ).date()
DIRECTIONS_2025_EFFECTIVE = date(2025, 11, 28)
CORPUS_GAP_START = date(2016, 2, 25)
CORPUS_GAP_END = date(2025, 11, 27)
DPDP_ACT_ID = "IND_central_22037"
DPDP_RULES_ID = "IN_MEITY_DPDP_RULES_2025"
DPDP_ACTS = frozenset({DPDP_ACT_ID, DPDP_RULES_ID})

# Token-boundary extractors for exact structured circular codes (prevents prefix hits).
_CIRCULAR_NO_PAT = re.compile(
    r"(?<![A-Za-z0-9/])(?:"
    r"RBI(?:/DOR)?/\d{4}-\d{2}/\d+"
    r"|(?:DBOD|DBR|DNBS|DNBR|UBD|RPCD|DOR)\.[A-Za-z0-9.()]+/\d+\.\d+\.\d+(?:\([A-Z]\))?/\d{4}-\d{2}"
    r"|(?:DNBS|DNBR)\s*\(PD\)\s*CC\s*No\.?\s*\d+/\d+\.\d+\.\d+/\d{4}-\d{2}"
    r"|DCM\s*\(Plg\)\s*No\.?\s*\d+/\d+\.\d+\.\d+/\d{4}-\d{2}"
    r"|A\.P\.\s*\(DIR\s+Series\)\s*Circular\s*No\.?\s*\d+"
    r")(?![A-Za-z0-9/])",
    re.IGNORECASE,
)
_DIGITS_ONLY_PAT = re.compile(r"^\d+$")
_SUBSECTION_PAT = re.compile(r"(Section\s+\d+)\((\d+)\)(?:\(([a-z])\))?", re.IGNORECASE)
_SECTION_NUM_PAT = re.compile(r"\b(Section\s+\d+|Rule\s+\d+|Schedule\s+\d+)\b", re.IGNORECASE)


def parse_as_of(
    value: date | str | None,
    *,
    default: date | None = None,
) -> date:
    """Parse an ISO date or `date` instance, defaulting to `default` or today's IST date."""
    if value is None:
        return default if default is not None else today_ist()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return default if default is not None else today_ist()
    return date.fromisoformat(text[:10])


def _norm_ref(text: str) -> str:
    """Normalize RBI circular reference strings for exact whitespace-agnostic matching."""
    return re.sub(r"\s+", "", text).lower()


def _parse_optional_date(raw: str | None) -> date | None:
    if not raw or str(raw).strip().lower() in ("", "none", "null", "nan"):
        return None
    return date.fromisoformat(str(raw).strip()[:10])


def _extract_structured_refs(text: str) -> list[str]:
    return [_norm_ref(m.group(0)) for m in _CIRCULAR_NO_PAT.finditer(text)]


@dataclass(frozen=True)
class InstrumentRecord:
    """Metadata and effective dates for one regulatory instrument in the corpus."""

    act_id: str
    title: str
    family: str
    series: str
    entity_types: tuple[str, ...]
    effective_date: date
    valid_until: date | None = None
    updated_as_on: date | None = None
    rbi_ref: str | None = None
    rbi_id: int | None = None
    source_url: str | None = None
    status_source: str | None = None


@dataclass(frozen=True)
class TemporalEdge:
    """Directed temporal relation edge loaded from `knowledge/series.yaml`."""

    source: str
    target: str
    relation: str
    basis: str
    verified: bool
    evidence: str | None = None
    source_url: str | None = None
    status_source: str | None = None
    gap_note: str | None = None


@dataclass(frozen=True)
class InstrumentStatus:
    """Point-in-time legal status separating status verification from successor verification."""

    act_id: str
    as_of: date
    status: StatusLabel
    is_withdrawn: bool
    in_coverage_gap: bool
    superseded_by: tuple[str, ...] = ()
    superseded_on: date | None = None
    amended_by: tuple[str, ...] = ()
    status_verified: bool = True
    status_basis: tuple[str, ...] = ()
    successor_verified: bool = True
    verification_basis: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class CommencementTranche:
    """One statutory commencement tranche in `knowledge/commencement.yaml`."""

    act_id: str
    tranche_id: str
    effective_date: date
    notification_ref: str
    description: str
    targets: tuple[str, ...]
    approximate: bool = False


@dataclass(frozen=True)
class ProvisionCommencement:
    """Point-in-time commencement check for a specific DPDP section, rule, or schedule."""

    act_id: str
    section_key: str
    matched_target: str | None
    tranche_id: str | None
    effective_date: date
    in_force: bool
    as_of: date
    notification_ref: str
    approximate: bool = False


class TemporalGraph:
    """In-memory graph over `series.yaml`, `commencement.yaml`, and `configs/slice.yaml`."""

    def __init__(
        self,
        *,
        instruments: dict[str, InstrumentRecord],
        series_editions: dict[str, tuple[InstrumentRecord, ...]],
        edges: tuple[TemporalEdge, ...],
        tranches_by_act: dict[str, tuple[CommencementTranche, ...]],
        gap_window: tuple[date, date] = (CORPUS_GAP_START, CORPUS_GAP_END),
        snapshot_cutoff: date = DEFAULT_SNAPSHOT_CUTOFF,
    ) -> None:
        self._instruments = dict(instruments)
        self._series_editions = {k: tuple(v) for k, v in series_editions.items()}
        self._edges = tuple(edges)
        self._tranches_by_act = {k: tuple(v) for k, v in tranches_by_act.items()}
        self.gap_start, self.gap_end = gap_window
        self.snapshot_cutoff = snapshot_cutoff

        self._out_edges: dict[str, list[TemporalEdge]] = {}
        self._in_edges: dict[str, list[TemporalEdge]] = {}
        for edge in self._edges:
            self._out_edges.setdefault(edge.source, []).append(edge)
            self._in_edges.setdefault(edge.target, []).append(edge)

        self._id_index: dict[str, InstrumentRecord] = {}
        self._ref_index: dict[str, list[InstrumentRecord]] = {}
        for inst in self._instruments.values():
            if inst.rbi_id is not None:
                self._id_index[str(inst.rbi_id)] = inst
            if inst.rbi_ref:
                full_norm = _norm_ref(inst.rbi_ref)
                self._ref_index.setdefault(full_norm, []).append(inst)
                for tok in _extract_structured_refs(inst.rbi_ref):
                    bucket = self._ref_index.setdefault(tok, [])
                    if inst not in bucket:
                        bucket.append(inst)

    @classmethod
    def from_yaml(
        cls,
        series_path: Path | None = None,
        commencement_path: Path | None = None,
        slice_path: Path | None = None,
    ) -> TemporalGraph:
        """Load the canonical RBI series graph, DPDP commencement tranches, and slice gaps."""
        settings = Settings()
        s_path = series_path or settings.series_graph_path
        sl_path = slice_path or settings.slice_config_path
        c_path = commencement_path or (settings.repo_root / "knowledge" / "commencement.yaml")

        series_yaml = yaml.safe_load(s_path.read_text(encoding="utf-8"))
        slice_cfg = load_slice_config(sl_path)
        comm_yaml = yaml.safe_load(c_path.read_text(encoding="utf-8"))["commencement"]

        rbi_meta = build_rbi_metadata(series_yaml)
        instruments: dict[str, InstrumentRecord] = {}
        series_editions: dict[str, list[InstrumentRecord]] = {}
        edges: list[TemporalEdge] = []

        for series_name, series_block in series_yaml["series"].items():
            ed_list: list[InstrumentRecord] = []
            for item in series_block["editions"]:
                act_id = item["act_id"]
                m = rbi_meta[act_id]
                rec = InstrumentRecord(
                    act_id=act_id,
                    title=item["title"],
                    family=m["family"],
                    series=series_name,
                    entity_types=tuple(m["entity_type"]),
                    effective_date=parse_as_of(m["edition_date"]),
                    valid_until=_parse_optional_date(item.get("valid_until")),
                    rbi_ref=item.get("rbi_ref"),
                    rbi_id=item.get("rbi_id"),
                    source_url=item.get("source_url"),
                    status_source=m.get("status_source"),
                )
                instruments[act_id] = rec
                ed_list.append(rec)
            ed_list.sort(key=lambda r: (r.effective_date, r.rbi_id or 0))
            series_editions[series_name] = ed_list
            edges.extend(_parse_edge(raw) for raw in series_block.get("edges", []))

        for item in series_yaml["interim_circulars"]:
            act_id = item["act_id"]
            m = rbi_meta[act_id]
            instruments[act_id] = InstrumentRecord(
                act_id=act_id,
                title=item["title"],
                family=m["family"],
                series=item["series"],
                entity_types=tuple(m["entity_type"]),
                effective_date=parse_as_of(m["edition_date"]),
                valid_until=_parse_optional_date(item.get("valid_until")),
                rbi_ref=item.get("rbi_ref"),
                rbi_id=item.get("rbi_id"),
                source_url=item.get("source_url"),
                status_source=m.get("status_source"),
            )

        for item in series_yaml["directions_2025"]:
            act_id = item["act_id"]
            m = rbi_meta[act_id]
            instruments[act_id] = InstrumentRecord(
                act_id=act_id,
                title=item["title"],
                family=m["family"],
                series=m["series"],
                entity_types=tuple(m["entity_type"]),
                effective_date=parse_as_of(m["edition_date"]),
                updated_as_on=_parse_optional_date(m.get("updated_as_on")),
                rbi_ref=item.get("rbi_ref"),
                rbi_id=item.get("rbi_id"),
                source_url=item.get("source_url"),
                status_source=m.get("status_source"),
            )

        for edge_group in ("interim_edges", "consolidation_edges"):
            edges.extend(_parse_edge(raw) for raw in series_yaml.get(edge_group, []))

        tranches_by_act: dict[str, tuple[CommencementTranche, ...]] = {}
        for act_id, block in comm_yaml.items():
            pub_date = parse_as_of(block["publication_date"])
            notif = str(block["notification_ref"])
            parsed_tranches: list[CommencementTranche] = []
            for tr in block["tranches"]:
                targets = tuple(tr.get("sections") or tr.get("rules") or ())
                parsed_tranches.append(
                    CommencementTranche(
                        act_id=act_id,
                        tranche_id=tr["id"],
                        effective_date=parse_as_of(tr["effective_date"]),
                        notification_ref=notif,
                        description=tr.get("description", ""),
                        targets=targets,
                        approximate=bool(tr.get("approximate", False)),
                    )
                )
            tranches_by_act[act_id] = tuple(parsed_tranches)
            eff_date = date(2023, 8, 11) if act_id == DPDP_ACT_ID else pub_date
            instruments[act_id] = InstrumentRecord(
                act_id=act_id,
                title=block["title"],
                family="statute",
                series="dpdp",
                entity_types=("all_regulated_entities",),
                effective_date=eff_date,
                rbi_ref=notif,
                status_source=block.get("source_evidence") or notif,
            )

        gap_start, gap_end = _load_gap_window(slice_cfg)
        cutoff = parse_as_of(slice_cfg.get("snapshot", {}).get("default_as_of_date"))
        return cls(
            instruments=instruments,
            series_editions={k: tuple(v) for k, v in series_editions.items()},
            edges=tuple(edges),
            tranches_by_act=tranches_by_act,
            gap_window=(gap_start, gap_end),
            snapshot_cutoff=cutoff,
        )

    @property
    def instruments(self) -> dict[str, InstrumentRecord]:
        return dict(self._instruments)

    @property
    def edges(self) -> tuple[TemporalEdge, ...]:
        return self._edges

    @property
    def series_names(self) -> tuple[str, ...]:
        return tuple(self._series_editions.keys())

    def get_instrument(self, act_id: str) -> InstrumentRecord | None:
        """Look up metadata for an instrument by `act_id`."""
        return self._instruments.get(act_id)

    def edges_from(self, act_id: str) -> tuple[TemporalEdge, ...]:
        """Return all outgoing temporal edges originating at `act_id`."""
        return tuple(self._out_edges.get(act_id, ()))

    def edges_to(self, act_id: str) -> tuple[TemporalEdge, ...]:
        """Return all incoming temporal edges pointing to `act_id`."""
        return tuple(self._in_edges.get(act_id, ()))

    def in_coverage_gap(self, as_of: date | str | None) -> bool:
        """Return True when `as_of` falls inside the documented 2016-2025 Master Direction gap."""
        d = parse_as_of(as_of)
        return self.gap_start <= d <= self.gap_end

    def resolve_act_by_ref(self, query_or_ref: str) -> list[InstrumentRecord]:
        """Match exact `act_id`, numeric `rbi_id`, or token-bounded structured circular refs."""
        stripped = query_or_ref.strip()
        if not stripped:
            return []
        direct = self._instruments.get(stripped)
        if direct is not None:
            return [direct]

        if _DIGITS_ONLY_PAT.match(stripped) and stripped in self._id_index:
            return [self._id_index[stripped]]

        seen: dict[str, InstrumentRecord] = {}
        full_key = _norm_ref(stripped)
        for inst in self._ref_index.get(full_key, ()):
            seen[inst.act_id] = inst

        for tok in _extract_structured_refs(stripped):
            for inst in self._ref_index.get(tok, ()):
                seen[inst.act_id] = inst

        return list(seen.values())

    def current_edition(
        self,
        target: str,
        as_of: date | str | None = None,
        *,
        include_withdrawn: bool = False,
        follow_consolidation: bool = True,
    ) -> InstrumentRecord | None:
        """Return the active governing edition for a Master Circular series or entity on `as_of`."""
        d = parse_as_of(as_of)
        if target in self._series_editions:
            return self._current_for_series(
                target,
                d,
                include_withdrawn=include_withdrawn,
                follow_consolidation=follow_consolidation,
            )
        return self._current_for_entity(
            target,
            d,
            include_withdrawn=include_withdrawn,
        )

    def _current_for_series(
        self,
        series_name: str,
        as_of: date,
        *,
        include_withdrawn: bool,
        follow_consolidation: bool,
    ) -> InstrumentRecord | None:
        eligible = [ed for ed in self._series_editions[series_name] if ed.effective_date <= as_of]
        if not eligible:
            return None
        latest = eligible[-1]

        if follow_consolidation:
            _primary_entity = {
                "banks_dbod": "commercial_banks",
                "nbfc_dnbs": "nbfcs",
                "ucb_ubd": "urban_cooperative_banks",
                "rrb_rpcd": "regional_rural_banks",
            }.get(series_name)
            first_match: InstrumentRecord | None = None
            preferred_match: InstrumentRecord | None = None
            for edge in self.edges_from(latest.act_id):
                if edge.relation in ("superseded_by", "succeeded_by_consolidation"):
                    target = self._instruments.get(edge.target)
                    if target and target.effective_date <= as_of:
                        if first_match is None:
                            first_match = target
                        if _primary_entity and _primary_entity in target.entity_types:
                            preferred_match = target
                            break
            if preferred_match is not None:
                latest = preferred_match
            elif first_match is not None:
                latest = first_match

        if include_withdrawn:
            return latest
        st = self.status(latest.act_id, as_of)
        if st.status == "in_force":
            return latest
        return None

    def _current_for_entity(
        self,
        entity_type: str,
        as_of: date,
        *,
        include_withdrawn: bool,
    ) -> InstrumentRecord | None:
        if as_of >= DIRECTIONS_2025_EFFECTIVE:
            d25 = [
                inst
                for inst in self._instruments.values()
                if inst.family == "direction_2025"
                and entity_type in inst.entity_types
                and inst.effective_date <= as_of
            ]
            if d25:
                d25.sort(key=lambda r: r.effective_date)
                return d25[-1]

        editions = [
            inst
            for inst in self._instruments.values()
            if inst.family == "edition"
            and entity_type in inst.entity_types
            and inst.effective_date <= as_of
        ]
        editions.sort(key=lambda r: (r.effective_date, r.rbi_id or 0))
        if not include_withdrawn:
            editions = [ed for ed in editions if self.status(ed.act_id, as_of).status == "in_force"]
        if editions:
            return editions[-1]

        if self.in_coverage_gap(as_of) and not include_withdrawn:
            return None

        # Pre-MC or standalone-interim lines (e.g. Authorised Persons before 2015 DBR merger).
        interims = [
            inst
            for inst in self._instruments.values()
            if inst.family == "interim_circular"
            and entity_type in inst.entity_types
            and inst.effective_date <= as_of
        ]
        interims.sort(key=lambda r: (r.effective_date, r.rbi_id or 0))
        if not include_withdrawn:
            interims = [
                circ for circ in interims if self.status(circ.act_id, as_of).status == "in_force"
            ]
        return interims[-1] if interims else None

    def active_instruments(
        self,
        entity_type: str,
        as_of: date | str | None = None,
        *,
        include_interim: bool = True,
        include_dpdp: bool = False,
        include_consolidated: bool = False,
    ) -> list[InstrumentRecord]:
        """List all governing KYC/privacy instruments active for `entity_type` on `as_of`."""
        d = parse_as_of(as_of)
        allowed_statuses = {"in_force", "partially_in_force"}
        if include_consolidated:
            allowed_statuses.add("consolidated")

        out: list[InstrumentRecord] = []
        for inst in self._instruments.values():
            if inst.family == "statute" and not include_dpdp:
                continue
            if inst.family == "interim_circular" and not include_interim:
                continue
            matches_entity = (
                entity_type in inst.entity_types
                or "all_regulated_entities" in inst.entity_types
            )
            if not matches_entity:
                continue
            st = self.status(inst.act_id, d)
            if st.status in allowed_statuses:
                out.append(inst)
        out.sort(key=lambda r: (r.effective_date, r.act_id))
        return out

    def eligible_act_ids(
        self,
        entity: str | None = None,
        as_of: date | str | None = None,
        *,
        include_dpdp: bool = True,
        include_interim: bool = True,
        include_consolidated: bool = False,
    ) -> list[str]:
        """Return sorted pre-retrieval `act_id` filter set for `entity` and `as_of`."""
        d = parse_as_of(as_of)
        allowed_statuses = {"in_force"}
        if include_consolidated:
            allowed_statuses.add("consolidated")

        eligible: set[str] = set()
        for inst in self._instruments.values():
            if inst.family == "statute":
                continue
            if not include_interim and inst.family == "interim_circular":
                continue
            if (
                entity is not None
                and entity not in inst.entity_types
                and "all_regulated_entities" not in inst.entity_types
            ):
                continue
            if self.status(inst.act_id, d).status in allowed_statuses:
                eligible.add(inst.act_id)

        if include_dpdp:
            for dpdp_id in DPDP_ACTS:
                dpdp_inst = self._instruments.get(dpdp_id)
                if dpdp_inst is None or d >= dpdp_inst.effective_date:
                    eligible.add(dpdp_id)

        return sorted(eligible)

    def status(self, act_id: str, as_of: date | str | None = None) -> InstrumentStatus:
        """Compute deterministic status, supersession, and provenance of `act_id` on `as_of`."""
        d = parse_as_of(as_of)
        inst = self._instruments.get(act_id)
        if inst is None:
            return InstrumentStatus(
                act_id=act_id,
                as_of=d,
                status="unknown",
                is_withdrawn=False,
                in_coverage_gap=self.in_coverage_gap(d),
                status_verified=False,
                successor_verified=False,
                notes=("Unknown instrument identifier not in knowledge/series.yaml",),
            )

        in_gap = self.in_coverage_gap(d)
        if inst.family == "statute":
            return self._statute_status(inst, d, in_gap)

        if d < inst.effective_date:
            return InstrumentStatus(
                act_id=act_id,
                as_of=d,
                status="not_yet_issued",
                is_withdrawn=False,
                in_coverage_gap=in_gap,
                status_verified=True,
                status_basis=("issue_date",),
            )

        out_edges = self.edges_from(act_id)
        if inst.family in ("direction_2025", "amendment"):
            return self._direction_status(inst, d, in_gap, out_edges)

        return self._legacy_rbi_status(inst, d, in_gap, out_edges)

    def _statute_status(
        self,
        inst: InstrumentRecord,
        as_of: date,
        in_gap: bool,
    ) -> InstrumentStatus:
        tranches = self._tranches_by_act.get(inst.act_id, ())
        if not tranches:
            return InstrumentStatus(
                act_id=inst.act_id,
                as_of=as_of,
                status="in_force" if as_of >= inst.effective_date else "not_yet_effective",
                is_withdrawn=False,
                in_coverage_gap=in_gap,
            )

        sorted_tr = sorted(tranches, key=lambda t: t.effective_date)
        earliest = sorted_tr[0].effective_date
        latest = sorted_tr[-1].effective_date
        if as_of < earliest:
            status: StatusLabel = (
                "not_yet_issued"
                if (inst.act_id == DPDP_RULES_ID or as_of < inst.effective_date)
                else "not_yet_effective"
            )
            notes = (
                f"Substantive DPDP provisions commence in tranches ending on or about {latest.isoformat()}",
            )
        elif as_of < latest:
            status = "partially_in_force"
            notes = (
                f"Institutional rules effective {earliest.isoformat()}; substantive obligations start on or about {latest.isoformat()}",
            )
        else:
            status = "in_force"
            notes = ()

        return InstrumentStatus(
            act_id=inst.act_id,
            as_of=as_of,
            status=status,
            is_withdrawn=False,
            in_coverage_gap=in_gap,
            status_verified=True,
            status_basis=("gazette_commencement",),
            successor_verified=True,
            verification_basis=("gazette_commencement",),
            notes=notes,
        )

    def _direction_status(
        self,
        inst: InstrumentRecord,
        as_of: date,
        in_gap: bool,
        out_edges: tuple[TemporalEdge, ...],
    ) -> InstrumentStatus:
        amendments: list[str] = []
        bases: list[str] = []
        verified = True
        for edge in out_edges:
            if edge.relation == "amended_by":
                target = self._instruments.get(edge.target)
                if target and target.effective_date <= as_of:
                    amendments.append(target.act_id)
                    bases.append(edge.basis)
                    verified = verified and edge.verified
        basis_tuple = tuple(dict.fromkeys(bases))
        return InstrumentStatus(
            act_id=inst.act_id,
            as_of=as_of,
            status="in_force",
            is_withdrawn=False,
            in_coverage_gap=in_gap,
            amended_by=tuple(amendments),
            status_verified=True,
            status_basis=("direction_issue_date",),
            successor_verified=verified,
            verification_basis=basis_tuple,
        )

    def _legacy_rbi_status(
        self,
        inst: InstrumentRecord,
        as_of: date,
        in_gap: bool,
        out_edges: tuple[TemporalEdge, ...],
    ) -> InstrumentStatus:
        # Explicit expiry on self-limiting circulars (e.g. COVID 12213, SBN 10808) stays
        # `expired` even after the 2025-11-28 Directions repeal date (AUD-16).
        if inst.valid_until is not None and as_of > inst.valid_until:
            return InstrumentStatus(
                act_id=inst.act_id,
                as_of=as_of,
                status="expired",
                is_withdrawn=False,
                in_coverage_gap=in_gap,
                status_verified=True,
                status_basis=("circular_text",),
                successor_verified=False,
                notes=(f"Circular relaxation expired after {inst.valid_until.isoformat()}.",),
            )

        # From 2025-11-28 onward, 2025 Directions repealed all pre-Nov 2025 KYC instructions.
        if as_of >= DIRECTIONS_2025_EFFECTIVE:
            consol_edges = [
                e for e in out_edges if e.relation in ("succeeded_by_consolidation", "superseded_by")
            ]
            consol_targets = tuple(dict.fromkeys(e.target for e in consol_edges))
            edge_bases = tuple(dict.fromkeys(e.basis for e in consol_edges)) or ("repeal_clause",)
            succ_verified = bool(consol_edges) and all(
                e.verified and e.basis in VERIFIED_EDGE_BASES for e in consol_edges
            )
            status_bases: list[str] = []
            if inst.family == "edition":
                status_bases.append("withdrawn_list")
            status_bases.append("repeal_clause")
            notes = tuple(
                msg for e in consol_edges for msg in (e.gap_note or e.evidence,) if msg
            ) or ("Pre-November 2025 KYC instructions stand repealed by the 2025 KYC Directions.",)
            return InstrumentStatus(
                act_id=inst.act_id,
                as_of=as_of,
                status="superseded",
                is_withdrawn=True,
                in_coverage_gap=in_gap,
                superseded_by=consol_targets,
                superseded_on=DIRECTIONS_2025_EFFECTIVE,
                status_verified=True,
                status_basis=tuple(status_bases),
                successor_verified=succ_verified,
                verification_basis=edge_bases,
                notes=notes,
            )

        superseding_relations = {
            "superseded_by",
            "succeeded_by_consolidation",
            "aligned_with_dbr",
        }
        active_successors: list[tuple[date, TemporalEdge]] = []
        active_consolidations: list[tuple[date, TemporalEdge]] = []
        for edge in out_edges:
            target = self._instruments.get(edge.target)
            if not target or target.effective_date > as_of:
                continue
            if edge.relation in superseding_relations:
                active_successors.append((target.effective_date, edge))
            elif edge.relation == "consolidated_into":
                active_consolidations.append((target.effective_date, edge))

        if active_successors:
            active_successors.sort(key=lambda pair: pair[0])
            sup_on = active_successors[0][0]
            sup_ids = tuple(dict.fromkeys(edge.target for _, edge in active_successors))
            bases = tuple(dict.fromkeys(edge.basis for _, edge in active_successors))
            succ_verified = all(
                edge.verified and edge.basis in VERIFIED_EDGE_BASES for _, edge in active_successors
            )
            is_mc = inst.family == "edition"
            # Withdrawn status during the 2016-2025 gap is verified by RBI's Withdrawn portal.
            status_bases = list(bases)
            if is_mc and as_of >= self.gap_start and "withdrawn_list" not in status_bases:
                status_bases.append("withdrawn_list")
            status_verified = succ_verified or (is_mc and as_of >= self.gap_start)
            notes = tuple(
                msg
                for _, edge in active_successors
                for msg in (edge.gap_note or edge.evidence,)
                if msg
            )
            return InstrumentStatus(
                act_id=inst.act_id,
                as_of=as_of,
                status="superseded",
                is_withdrawn=is_mc,
                in_coverage_gap=in_gap,
                superseded_by=sup_ids,
                superseded_on=sup_on,
                status_verified=status_verified,
                status_basis=tuple(status_bases),
                successor_verified=succ_verified,
                verification_basis=bases,
                notes=notes,
            )

        # Pre-2016 MCs without an intra-corpus successor became withdrawn on 2016-02-25 (gap start).
        if inst.family == "edition" and as_of >= self.gap_start:
            return InstrumentStatus(
                act_id=inst.act_id,
                as_of=as_of,
                status="withdrawn",
                is_withdrawn=True,
                in_coverage_gap=in_gap,
                status_verified=True,
                status_basis=("withdrawn_list",),
                successor_verified=False,
                verification_basis=(),
                notes=(
                    "Master Circular is listed on RBI's Withdrawn portal and was replaced by the absent 2016 KYC Master Direction.",
                ),
            )

        # Explicit expiry on self-limiting circulars (e.g. COVID extension through 2022-03-31).
        if inst.valid_until is not None and as_of > inst.valid_until:
            return InstrumentStatus(
                act_id=inst.act_id,
                as_of=as_of,
                status="expired",
                is_withdrawn=False,
                in_coverage_gap=in_gap,
                status_verified=True,
                status_basis=("circular_text",),
                successor_verified=False,
                notes=(f"Circular relaxation expired after {inst.valid_until.isoformat()}.",),
            )

        if active_consolidations:
            active_consolidations.sort(key=lambda pair: pair[0])
            con_on = active_consolidations[0][0]
            con_ids = tuple(dict.fromkeys(edge.target for _, edge in active_consolidations))
            bases = tuple(dict.fromkeys(edge.basis for _, edge in active_consolidations))
            succ_verified = all(
                edge.verified and edge.basis in VERIFIED_EDGE_BASES
                for _, edge in active_consolidations
            )
            if in_gap:
                return InstrumentStatus(
                    act_id=inst.act_id,
                    as_of=as_of,
                    status="withdrawn",
                    is_withdrawn=True,
                    in_coverage_gap=True,
                    superseded_by=con_ids,
                    superseded_on=con_on,
                    status_verified=True,
                    status_basis=("withdrawn_list",),
                    successor_verified=succ_verified,
                    verification_basis=bases,
                    notes=("Consolidated into a pre-2016 Master Circular later withdrawn in 2016.",),
                )
            return InstrumentStatus(
                act_id=inst.act_id,
                as_of=as_of,
                status="consolidated",
                is_withdrawn=False,
                in_coverage_gap=False,
                superseded_by=con_ids,
                superseded_on=con_on,
                status_verified=succ_verified,
                status_basis=bases,
                successor_verified=succ_verified,
                verification_basis=bases,
                notes=("Interim circular provisions were incorporated into the Master Circular.",),
            )

        notes: tuple[str, ...] = ()
        if in_gap and inst.family == "interim_circular":
            notes = (
                "Interim circular falls during 2016-2025 where the governing 2016 Master Direction is absent.",
            )
        return InstrumentStatus(
            act_id=inst.act_id,
            as_of=as_of,
            status="in_force",
            is_withdrawn=False,
            in_coverage_gap=in_gap,
            status_verified=True,
            status_basis=("circular_text",) if inst.valid_until else ("issue_date",),
            notes=notes,
        )

    def check_dpdp_commencement(
        self,
        act_id: str,
        section_path: str | None = None,
        as_of: date | str | None = None,
    ) -> ProvisionCommencement | None:
        """Resolve exact tranche commencement date for a DPDP Act section or Rules provision."""
        tranches = self._tranches_by_act.get(act_id)
        if not tranches:
            return None
        d = parse_as_of(as_of)
        key = _extract_dpdp_section_key(section_path)

        matched_tranche: CommencementTranche | None = None
        matched_target: str | None = None

        if key:
            # 1. Exact target match (e.g. "Rule 4", "Section 44(1)", "Section 6(9)", "Section 27(1)(d)").
            for tr in tranches:
                if key in tr.targets:
                    matched_tranche = tr
                    matched_target = key
                    break

            # 2. Longest-prefix subsection match (e.g. "Section 44(1)(a)" -> "Section 44(1)",
            #    "Section 6(9)(a)" -> "Section 6(9)").
            if matched_tranche is None and "(" in key:
                best_len = -1
                for tr in tranches:
                    for tgt in tr.targets:
                        if (
                            key.startswith(tgt)
                            and (len(key) == len(tgt) or key[len(tgt)] == "(")
                            and len(tgt) > best_len
                        ):
                            best_len = len(tgt)
                            matched_tranche = tr
                            matched_target = tgt

            # 3. Base-section / range match (e.g. "Section 6(4)" -> "Section 6(1)-(8)").
            if matched_tranche is None:
                base_match = _SECTION_NUM_PAT.search(key)
                base_key = base_match.group(1).title() if base_match else key
                for tr in tranches:
                    if base_key in tr.targets:
                        matched_tranche = tr
                        matched_target = base_key
                        break
                    for tgt in tr.targets:
                        if _target_covers_section(tgt, key, base_key):
                            matched_tranche = tr
                            matched_target = tgt
                            break
                    if matched_tranche is not None:
                        break

        if matched_tranche is None:
            matched_tranche = max(tranches, key=lambda t: t.effective_date)

        return ProvisionCommencement(
            act_id=act_id,
            section_key=key or "statute",
            matched_target=matched_target,
            tranche_id=matched_tranche.tranche_id,
            effective_date=matched_tranche.effective_date,
            in_force=d >= matched_tranche.effective_date,
            as_of=d,
            notification_ref=matched_tranche.notification_ref,
            approximate=matched_tranche.approximate,
        )


def _extract_dpdp_section_key(section_path: str | None) -> str:
    if not section_path:
        return ""
    text = section_path.strip()
    if "|" in text:
        text = text.split("|")[-1].strip()
    sub = _SUBSECTION_PAT.search(text)
    if sub:
        sec_part = sub.group(1).title()
        paren = f"({sub.group(2)})"
        sub_letter = f"({sub.group(3).lower()})" if sub.group(3) else ""
        return f"{sec_part}{paren}{sub_letter}"
    sec = _SECTION_NUM_PAT.search(text)
    if sec:
        return sec.group(1).title()
    return text


def _target_covers_section(target: str, full_key: str, base_key: str) -> bool:
    """Handle range targets in `commencement.yaml` such as `Section 6(1)-(8)` or `Section 27(1)(d)`."""
    if full_key == target:
        return True
    if target.startswith(base_key) and "(" in full_key:
        if target == "Section 6(1)-(8)":
            num_m = re.search(r"Section\s+6\((\d+)\)", full_key, re.IGNORECASE)
            if num_m and 1 <= int(num_m.group(1)) <= 8:
                return True
        return target == full_key
    return bool(base_key == "Section 6" and full_key == "Section 6" and target == "Section 6(1)-(8)")


def _parse_edge(raw: dict[str, Any]) -> TemporalEdge:
    return TemporalEdge(
        source=raw["from"],
        target=raw["to"],
        relation=raw["relation"],
        basis=raw["basis"],
        verified=bool(raw["verified"]),
        evidence=raw.get("evidence"),
        source_url=raw.get("source_url"),
        status_source=raw.get("status_source"),
        gap_note=raw.get("gap_note"),
    )


def _load_gap_window(slice_cfg: dict[str, Any]) -> tuple[date, date]:
    for gap in slice_cfg.get("known_gaps", ()):
        if gap.get("id") == "rbi_kyc_2016_2025" and len(gap.get("period", ())) == 2:
            return parse_as_of(gap["period"][0]), parse_as_of(gap["period"][1])
    return CORPUS_GAP_START, CORPUS_GAP_END
