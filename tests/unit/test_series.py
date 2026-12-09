from pathlib import Path

import yaml

SERIES_YAML = Path(__file__).resolve().parents[2] / "knowledge" / "series.yaml"


def test_series_yaml_is_consistent():
    cfg = yaml.safe_load(SERIES_YAML.read_text(encoding="utf-8"))
    seen, total = set(), 0
    for name, s in cfg["series"].items():
        ids = [e["act_id"] for e in s["editions"]]
        total += len(ids)
        assert len(ids) == len(set(ids)), f"{name}: duplicate edition"
        assert not (seen & set(ids)), f"{name}: edition appears in another series"
        seen |= set(ids)
        rbi = [e["rbi_id"] for e in s["editions"]]
        assert rbi == sorted(rbi), f"{name}: editions not in rbi_id order"
        for edge in s["edges"]:
            assert edge["from"] in ids and edge["to"] in ids, f"{name}: edge endpoint missing: {edge}"
            assert ids.index(edge["from"]) < ids.index(edge["to"]), f"{name}: edge goes backwards: {edge}"
            if edge["verified"]:
                assert edge.get("evidence") and edge.get("source_url"), f"{name}: verified edge needs evidence and source_url"
    assert total == 21