from pathlib import Path

import yaml

SERIES_YAML = Path(__file__).resolve().parents[2] / "knowledge" / "series.yaml"
SLICE_YAML = Path(__file__).resolve().parents[2] / "configs" / "slice.yaml"


def test_series_yaml_is_consistent():
    cfg = yaml.safe_load(SERIES_YAML.read_text(encoding="utf-8"))
    mc_seen, mc_total = set(), 0
    for name, s in cfg["series"].items():
        ids = [e["act_id"] for e in s["editions"]]
        mc_total += len(ids)
        assert len(ids) == len(set(ids)), f"{name}: duplicate edition"
        assert not (mc_seen & set(ids)), f"{name}: edition appears in another series"
        mc_seen |= set(ids)
        rbi = [e["rbi_id"] for e in s["editions"]]
        assert rbi == sorted(rbi), f"{name}: editions not in rbi_id order"
        for edge in s["edges"]:
            assert edge["from"] in ids and edge["to"] in ids, f"{name}: edge endpoint missing: {edge}"
            assert ids.index(edge["from"]) < ids.index(edge["to"]), f"{name}: edge goes backwards: {edge}"
            if edge["verified"]:
                assert edge.get("evidence") and edge.get("source_url"), f"{name}: verified edge needs evidence and source_url"
    assert mc_total == 21

    interim_ids = [x["act_id"] for x in cfg["interim_circulars"]]
    d25_ids = [x["act_id"] for x in cfg["directions_2025"]]
    assert len(interim_ids) == 18 and len(set(interim_ids)) == 18
    assert len(d25_ids) == 12 and len(set(d25_ids)) == 12

    all_ids = mc_seen | set(interim_ids) | set(d25_ids)
    assert len(all_ids) == 51, f"expected 51 unique KYC instruments, got {len(all_ids)}"

    for group_name in ("interim_edges", "consolidation_edges"):
        for edge in cfg[group_name]:
            assert edge["from"] in all_ids and edge["to"] in all_ids, f"{group_name}: unknown endpoint: {edge}"
            assert edge["from"] != edge["to"], f"{group_name}: self-loop: {edge}"
            if edge["verified"]:
                assert edge.get("evidence") and edge.get("source_url"), f"{group_name}: verified edge needs evidence and source_url"


def test_slice_yaml_is_valid():
    sl = yaml.safe_load(SLICE_YAML.read_text(encoding="utf-8"))
    assert sl["sources"]["rbi_kyc"]["expected_instruments"] == 51
    assert sl["sources"]["dpdp_act"]["act_ids"] == ["IND_central_22037"]
    assert "entity_types" in sl and len(sl["entity_types"]) == 12
