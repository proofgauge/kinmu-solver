"""docs/interpretations.yaml: every quoted evidence is verbatim in the opened source, and every
documented default really is the default of the preset / the code."""
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
DOC = yaml.safe_load((ROOT / "docs" / "interpretations.yaml").read_text(encoding="utf-8"))
REFS = ROOT / "refs"


def _sq(s):
    return re.sub(r"\s+", "", s)


def _evidence():
    for it in DOC["interpretations"]:
        for e in it["evidence"]:
            yield it["id"], e


@pytest.mark.skipif(not REFS.exists(), reason="local reference copies not present")
@pytest.mark.parametrize("iid,ev", list(_evidence()), ids=lambda x: x if isinstance(x, str) else x["quote"][:18])
def test_evidence_quote_is_verbatim_in_opened_source(iid, ev):
    ref = DOC["refs"][ev.get("ref", ev["source"])]
    text = (REFS / ref).read_text(encoding="utf-8", errors="ignore")
    assert _sq(ev["quote"]) in _sq(text), f"{iid}: quote not found: {ev['quote']}"


def test_every_evidence_has_url_section_and_status_is_valid():
    for it in DOC["interpretations"]:
        assert it["status"] in ("verbatim", "confirmed", "changed", "configurable")
        assert it["evidence"], it["id"]
        for e in it["evidence"]:
            assert DOC["urls"][e["source"]].startswith("https://") and e["section"] and e["quote"]


def _preset(name):
    d = yaml.safe_load((ROOT / "kinmu" / "presets" / name).read_text(encoding="utf-8"))
    return {r["id"]: r for r in d["rules"]}


def test_documented_defaults_match_presets():
    jna = _preset("jna_2013.yaml")
    assert jna["jna-k9-weekend"]["guard"] == "jna_faq"
    assert jna["jna-k4-consec-nights"]["chain_mode"] == "either"
    assert jna["jna-k8-rest-after-2nights"]["chain_mode"] == "either"
    assert jna["jna-k10-forward-rotation"]["scope"] == "adjacent_days" and jna["jna-k10-forward-rotation"]["reset_hours"] == 48
    assert jna["jna-k8-rest-after-2nights"]["tolerance_minutes"] == 30
    assert "tolerance_minutes" not in jna["jna-k8-rest-after-1night"]  # 24時間側は根拠がないので許容なし
    hoshu = _preset("shinryo_hoshu.yaml")["hoshu-72h"]
    assert "handover" not in hoshu


def test_options_listed_in_doc_exist_in_schema():
    from kinmu.schema import TYPES
    assert {"guard"} <= set(TYPES["weekend_off"][0])
    assert {"chain_mode", "tolerance_minutes"} <= set(TYPES["rest_after_block"][0])
    assert {"chain_mode"} <= set(TYPES["max_consecutive"][0])
    assert {"scope", "reset_hours", "roles"} <= set(TYPES["reverse_rotation"][0])
    assert {"handover"} <= set(TYPES["night_hours_avg"][0])
