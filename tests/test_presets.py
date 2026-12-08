"""Every built-in preset cites a source page that was opened, with section and verbatim quote."""
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PRESETS = sorted((ROOT / "kinmu" / "presets").glob("*.yaml"))
REFS = ROOT / "refs"  # local copies of the opened sources (not redistributed)


def _all_rules():
    for f in PRESETS:
        d = yaml.safe_load(f.read_text(encoding="utf-8"))
        for r in d["rules"]:
            yield f.name, d["sources"], r


@pytest.mark.parametrize("fname,sources,rule", list(_all_rules()), ids=lambda x: x["id"] if isinstance(x, dict) and "id" in x else "")
def test_preset_rule_has_citation(fname, sources, rule):
    b = rule["basis"]
    assert b["kind"] in ("law", "guideline", "reimbursement")
    assert b["source"] in sources and sources[b["source"]]["url"].startswith("https://")
    assert b.get("section") and b.get("quote")


def _squash(s):
    return re.sub(r"\s+", "", s)


@pytest.mark.skipif(not REFS.exists(), reason="local reference copies not present")
@pytest.mark.parametrize("fname,sources,rule", list(_all_rules()), ids=lambda x: x["id"] if isinstance(x, dict) and "id" in x else "")
def test_preset_quote_is_verbatim_in_source(fname, sources, rule):
    b = rule["basis"]
    text = {"jna2013": "jna_raw.txt", "lsa": "lsa.txt", "hoihatsu_r8": "hoihatsu_r8.txt"}[b["source"]]
    src = _squash((REFS / text).read_text(encoding="utf-8"))
    for q in re.split(r"(?<=。)", b["quote"]):
        if q.strip():
            assert _squash(q) in src, f"quote not found verbatim: {q}"


def test_no_invented_numbers_in_facility_defaults():
    # 2交代の夜勤回数はガイドラインに数値がないので、プリセットに入れない
    d = yaml.safe_load((ROOT / "kinmu" / "presets" / "jna_2013.yaml").read_text(encoding="utf-8"))
    k3 = next(r for r in d["rules"] if r["id"] == "jna-k3-nights-3shift")
    assert "3交代" in k3["note"] and k3["max"] == 8
