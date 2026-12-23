"""Slice the raw Vaquill parquets and DPDP Rules into the canonical KYC + DPDP corpus."""
from __future__ import annotations

import math
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from regagent.config import Settings, load_slice_config

if TYPE_CHECKING:
    import pandas as pd

_MC_COVERAGE_CUTOFFS = {
    4354: "2008-06-30",
    5134: "2009-06-30",
    5783: "2010-06-30",
    7361: "2012-06-30",
    9074: "2014-06-30",
}

_SERIES_ENTITY_TYPES = {
    "banks_dbod": [
        "commercial_banks",
        "all_india_financial_institutions",
        "local_area_banks",
    ],
    "nbfc_dnbs": ["nbfcs"],
    "ucb_ubd": ["urban_cooperative_banks"],
    "rrb_rpcd": ["regional_rural_banks", "rural_cooperative_banks"],
}

# 2015 DBR Master Circular (9848) absorbed DBOD, RPCD, and UBD lines and applies mutatis mutandis
# to Authorised Persons per A.P. (DIR Series) Circular No. 87.
_MC_2015_ENTITY_TYPES = [
    "commercial_banks",
    "all_india_financial_institutions",
    "local_area_banks",
    "regional_rural_banks",
    "urban_cooperative_banks",
    "rural_cooperative_banks",
    "authorised_persons",
]

_WITHDRAWN_PAGE = "https://rbi.org.in/scripts/NotificationUserWithdrawnCircular.aspx"


def resolve_edition_date(
    page_date: str | None,
    id_date: str | None = None,
    year_field: float | None = None,
) -> str | None:
    """Resolve edition date in trust order: page_date -> act_id date hint -> year fallback."""
    for candidate in (page_date, id_date):
        if candidate and str(candidate).strip() and str(candidate).lower() != "none":
            return str(candidate).strip()
    if year_field is not None:
        try:
            year_val = float(year_field)
            if not math.isnan(year_val):
                return f"{int(year_val):04d}-01-01"
        except (TypeError, ValueError):
            pass
    return None


def build_rbi_metadata(series_yaml: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Build per-instrument metadata lookup for all 51 RBI KYC instruments."""
    meta: dict[str, dict[str, Any]] = {}

    for series_name, series_data in series_yaml["series"].items():
        for ed in series_data["editions"]:
            act_id = ed["act_id"]
            entity_types = (
                list(_MC_2015_ENTITY_TYPES)
                if ed.get("rbi_id") == 9848
                else list(_SERIES_ENTITY_TYPES[series_name])
            )
            meta[act_id] = {
                "family": "edition",
                "series": series_name,
                "entity_type": entity_types,
                "edition_date": resolve_edition_date(
                    ed.get("page_date"), ed.get("id_date"), ed.get("year_field")
                ),
                "updated_as_on": None,
                "coverage_cutoff": _MC_COVERAGE_CUTOFFS.get(ed.get("rbi_id")),
                "status_source": _WITHDRAWN_PAGE,
                "source_url": ed["source_url"],
            }

    interim_status_by_id = {
        edge["from"]: edge.get("status_source")
        for edge in series_yaml.get("interim_edges", [])
        if edge.get("status_source")
    }
    for item in series_yaml["interim_circulars"]:
        act_id = item["act_id"]
        meta[act_id] = {
            "family": "interim_circular",
            "series": item["series"],
            "entity_type": list(item["entity_types"]),
            "edition_date": resolve_edition_date(item.get("page_date")),
            "updated_as_on": None,
            "coverage_cutoff": None,
            "status_source": interim_status_by_id.get(act_id) or "RBI Circulars (snapshot v2026.08)",
            "source_url": item["source_url"],
        }

    for item in series_yaml["directions_2025"]:
        act_id = item["act_id"]
        is_amend = item["kind"] == "amendment_direction"
        meta[act_id] = {
            "family": "amendment" if is_amend else "direction_2025",
            "series": "directions_2025",
            "entity_type": [item["entity_type"]],
            "edition_date": resolve_edition_date(item.get("issue_date")),
            "updated_as_on": item.get("updated_as_on"),
            "coverage_cutoff": None,
            "status_source": "RBI Master Directions (snapshot v2026.08)",
            "source_url": item["source_url"],
        }

    return meta


def _rbi_section_path(row: pd.Series) -> str:
    sec = str(row.get("section_number") or "").strip()
    if sec:
        return f"Section {sec}"
    ctx = str(row.get("ctx_line") or "").strip()
    if ctx and ctx != "(1)":
        return ctx[:120]
    return "Preamble"


def slice_rbi_kyc(
    slice_cfg: dict[str, Any],
    series_yaml: dict[str, Any],
    repo_root: Path,
) -> pd.DataFrame:
    """Load, clean, and filter the 51 RBI KYC instruments without cross-entity deduplication."""
    import pandas as pd

    from regagent.ingest.clean import clean_regulator

    rbi_cfg = slice_cfg["sources"]["rbi_kyc"]
    raw_path = repo_root / rbi_cfg["path"]
    raw_df = pd.read_parquet(raw_path)
    clean_df, _ = clean_regulator(raw_df)

    kyc_df = clean_df[clean_df["title"].str.contains(rbi_cfg["title_regex"], regex=True)].copy()
    n_inst = int(kyc_df["act_id"].nunique())
    n_chunks = len(kyc_df)
    if n_inst != rbi_cfg["expected_instruments"] or n_chunks != rbi_cfg["expected_chunks"]:
        raise AssertionError(
            f"Expected {rbi_cfg['expected_instruments']} instruments / {rbi_cfg['expected_chunks']} "
            f"chunks, got {n_inst} / {n_chunks}"
        )

    meta = build_rbi_metadata(series_yaml)
    missing = set(kyc_df["act_id"].unique()) - set(meta.keys())
    if missing:
        raise AssertionError(f"Unmapped RBI KYC instruments in slice: {sorted(missing)}")

    kyc_df["source_chunk_id"] = kyc_df["chunk_id"]
    kyc_df["section_path"] = kyc_df.apply(_rbi_section_path, axis=1)
    kyc_df["family"] = kyc_df["act_id"].map(lambda x: meta[x]["family"])
    kyc_df["series"] = kyc_df["act_id"].map(lambda x: meta[x]["series"])
    kyc_df["entity_type"] = kyc_df["act_id"].map(lambda x: list(meta[x]["entity_type"]))
    kyc_df["edition_date"] = kyc_df["act_id"].map(lambda x: meta[x]["edition_date"])
    kyc_df["updated_as_on"] = kyc_df["act_id"].map(lambda x: meta[x]["updated_as_on"])
    kyc_df["coverage_cutoff"] = kyc_df["act_id"].map(lambda x: meta[x]["coverage_cutoff"])
    kyc_df["status_source"] = kyc_df["act_id"].map(lambda x: meta[x]["status_source"])
    kyc_df["source_url"] = kyc_df["act_id"].map(lambda x: meta[x]["source_url"])
    kyc_df["min_role"] = "analyst"
    kyc_df["source_group"] = "rbi_kyc"

    return kyc_df[
        [
            "source_group",
            "source_chunk_id",
            "act_id",
            "family",
            "series",
            "entity_type",
            "title",
            "section_path",
            "ctx_line",
            "body",
            "edition_date",
            "updated_as_on",
            "coverage_cutoff",
            "status_source",
            "source_url",
            "min_role",
        ]
    ].reset_index(drop=True)


def slice_dpdp_act(slice_cfg: dict[str, Any], repo_root: Path) -> pd.DataFrame:
    """Load and clean the DPDP Act 2023 satellite from central legislation."""
    import pandas as pd

    from regagent.ingest.clean import clean_body, clean_ctx_line, split_header_body

    cfg = slice_cfg["sources"]["dpdp_act"]
    leg_df = pd.read_parquet(repo_root / cfg["path"])
    dp = leg_df[leg_df["act_id"].isin(cfg["act_ids"])].copy()
    if dp["act_id"].nunique() != cfg["expected_instruments"] or len(dp) != cfg["expected_chunks"]:
        raise AssertionError(
            f"Expected {cfg['expected_instruments']} DPDP Act / {cfg['expected_chunks']} chunks, "
            f"got {dp['act_id'].nunique()} / {len(dp)}"
        )

    parts = [split_header_body(t) for t in dp["text"]]
    dp["ctx_line"] = [clean_ctx_line(ctx) for _, ctx, _ in parts]
    dp["body"] = [clean_body(body) for _, _, body in parts]
    dp["source_chunk_id"] = dp["chunk_id"]
    dp["section_path"] = [
        f"Chapter {ch} | Section {sec}" if sec else "Preamble"
        for ch, sec in zip(dp["chapter"].fillna(""), dp["section_number"].fillna(""), strict=True)
    ]
    dp["family"] = "statute"
    dp["series"] = "dpdp"
    dp["entity_type"] = [["all_regulated_entities"] for _ in range(len(dp))]
    dp["edition_date"] = "2023-08-11"
    dp["updated_as_on"] = None
    dp["coverage_cutoff"] = None
    dp["status_source"] = "India Code (snapshot v2026.08)"
    dp["min_role"] = "analyst"
    dp["source_group"] = "dpdp_act"

    return dp[
        [
            "source_group",
            "source_chunk_id",
            "act_id",
            "family",
            "series",
            "entity_type",
            "title",
            "section_path",
            "ctx_line",
            "body",
            "edition_date",
            "updated_as_on",
            "coverage_cutoff",
            "status_source",
            "source_url",
            "min_role",
        ]
    ].reset_index(drop=True)


def slice_dpdp_rules(slice_cfg: dict[str, Any], repo_root: Path) -> pd.DataFrame:
    """Load pre-cleaned DPDP Rules 2025 sections (or extract from PDF if interim file missing)."""
    import pandas as pd

    from regagent.ingest.dpdp_rules import extract_dpdp_rules_df

    cfg = slice_cfg["sources"]["dpdp_rules"]
    interim_path = repo_root / cfg["interim_path"]
    if interim_path.exists():
        df = pd.read_parquet(interim_path)
    else:
        df = extract_dpdp_rules_df(repo_root / cfg["raw_pdf"])

    if len(df) != cfg["expected_sections"]:
        raise AssertionError(f"Expected {cfg['expected_sections']} DPDP Rules sections, got {len(df)}")

    out = df.copy()
    out["source_chunk_id"] = out["chunk_id"]
    out["section_path"] = [
        f"Rule {sec}" if str(sec).isdigit() else str(sec) for sec in out["section_number"]
    ]
    out["entity_type"] = [[str(et)] for et in out["entity_type"]]
    out["updated_as_on"] = None
    out["source_group"] = "dpdp_rules"

    return out[
        [
            "source_group",
            "source_chunk_id",
            "act_id",
            "family",
            "series",
            "entity_type",
            "title",
            "section_path",
            "ctx_line",
            "body",
            "edition_date",
            "updated_as_on",
            "coverage_cutoff",
            "status_source",
            "source_url",
            "min_role",
        ]
    ].reset_index(drop=True)


def build_corpus_slice(settings: Settings | None = None) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Build the unified pre-split corpus slice (RBI KYC + DPDP Act + DPDP Rules)."""
    import pandas as pd

    cfg_settings = settings or Settings()
    slice_cfg = load_slice_config(cfg_settings.slice_config_path)
    series_yaml = yaml.safe_load(cfg_settings.series_graph_path.read_text(encoding="utf-8"))
    repo_root = cfg_settings.repo_root

    rbi_df = slice_rbi_kyc(slice_cfg, series_yaml, repo_root)
    dpdp_act_df = slice_dpdp_act(slice_cfg, repo_root)
    dpdp_rules_df = slice_dpdp_rules(slice_cfg, repo_root)

    combined = pd.concat([rbi_df, dpdp_act_df, dpdp_rules_df], ignore_index=True)
    report = {
        "rbi_kyc_instruments": int(rbi_df["act_id"].nunique()),
        "rbi_kyc_chunks": len(rbi_df),
        "dpdp_act_chunks": len(dpdp_act_df),
        "dpdp_rules_sections": len(dpdp_rules_df),
        "total_instruments": int(combined["act_id"].nunique()),
        "total_pre_split_rows": len(combined),
    }
    return combined, report
