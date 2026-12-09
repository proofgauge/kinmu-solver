"""examples/grok_trial: the answers a Grok Bot wrote for plain-Japanese requests (following skills/kinmu-rules/SKILL.md)
are checked by the real validator, and the finished trial rosters really reflect them."""
from pathlib import Path

import pytest
import yaml

from kinmu.checker import check
from kinmu.model import load_config
from kinmu.schema import validate_rules

ROOT = Path(__file__).resolve().parents[1]
TRIAL = ROOT / "examples" / "grok_trial"
CASES = yaml.safe_load((TRIAL / "cases.yaml").read_text(encoding="utf-8"))
WARDS = {"demo": ROOT / "examples" / "demo_ward" / "ward.yaml", "care": ROOT / "examples" / "care_2shift" / "ward.yaml",
         "demo+": TRIAL / "ward_demo_with_rules.yaml"}


@pytest.mark.parametrize("c", CASES, ids=[c["id"] for c in CASES])
def test_trial_answer_against_validator(c):
    doc = yaml.safe_load((TRIAL / c["file"]).read_text(encoding="utf-8"))
    errs = validate_rules(doc, load_config(WARDS[c["ward"]]))
    if c["valid"]:
        assert errs == [], errs
        assert len(doc.get("rules") or []) == c["rules"]
        assert len(doc.get("questions") or []) == c["questions"]
    else:
        assert errs and any(c["needle"] in e for e in errs), errs


def test_trial_wards_load_and_have_no_duplicate_ids():
    for k in ("demo+",):
        cfg = load_config(WARDS[k])
        ids = [r["id"] for r in cfg.rules]
        assert len(ids) == len(set(ids))
        assert {"nl-jun-no-nikkin", "nl-kato-max3", "nl-suzuki-wed-off", "nl-night-vet-2"} <= set(ids)
    assert load_config(TRIAL / "ward_care_with_rules.yaml")


def test_finished_trial_roster_reflects_requests():
    import sys
    sys.path.insert(0, str(TRIAL))
    import verify_trial as v
    out = v.verify_demo(TRIAL / "result_demo" / "roster.csv")
    assert out["k01 準→日の並び"] == 0
    assert out["k02 加藤の夜勤回数"] <= 3
    assert out["必須設定の違反"] == 0
    care = v.verify_care()
    assert list(care.values()) == [1, 0]   # 既定では夜明夜明夜は違反、adjacent_nights に上書きすると違反でない
