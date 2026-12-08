"""Golden tests: plain-Japanese rule -> rule YAML. Each golden rule must (1) pass the strict schema and the
ward-aware validator and (2) behave as the sentence says on a bad and a good example roster."""
from pathlib import Path

import pytest
import yaml

from kinmu.checker import check
from kinmu.nl import build_prompt, parse_answer
from kinmu.schema import validate_rules

from .conftest import blank_roster, cfg_from

GOLD = yaml.safe_load((Path(__file__).parent / "golden" / "nl_rules.yaml").read_text(encoding="utf-8"))


def test_at_least_ten_golden_examples():
    assert len(GOLD) >= 10


@pytest.mark.parametrize("g", GOLD, ids=[g["rule"]["id"] for g in GOLD])
def test_golden_rule_validates(g, demo_cfg):
    assert validate_rules({"rules": [g["rule"]]}, demo_cfg) == []


def _apply(cfg, roster, case):
    st = cfg.staff_by_key(case["staff"])
    for k, c in enumerate(case["codes"]):
        roster[st.id][case["day"] - 1 + k] = c
    if "with" in case:
        o = cfg.staff_by_key(case["with"]["staff"])
        for k, c in enumerate(case["with"]["codes"]):
            roster[o.id][case["day"] - 1 + k] = c


@pytest.mark.parametrize("g", [g for g in GOLD if "bad" in g], ids=[g["rule"]["id"] for g in GOLD if "bad" in g])
def test_golden_rule_behaviour(g, demo_raw):
    cfg = cfg_from(demo_raw, coverage=[], include=[], rules=[g["rule"]])
    for s in cfg.staff:
        s.requests, s.prev_tail = [], []
    rid = g["rule"]["id"]
    bad = blank_roster(cfg)
    _apply(cfg, bad, g["bad"])
    good = blank_roster(cfg)
    _apply(cfg, good, g["good"])
    assert [v for v in check(cfg, bad) if v.rule_id == rid], f"bad case not caught: {g['text']}"
    assert not [v for v in check(cfg, good) if v.rule_id == rid], f"good case flagged: {g['text']}"


def test_golden_whole_month_rules(demo_raw):
    by = {g["rule"]["id"]: g["rule"] for g in GOLD}
    cfg = cfg_from(demo_raw, coverage=[], include=[], rules=[by["nl-leader"], by["nl-daysoff-9"], by["nl-weekend-2"]])
    for s in cfg.staff:
        s.requests, s.prev_tail = [], []
    vs = check(cfg, blank_roster(cfg))
    assert any(v.rule_id == "nl-leader" for v in vs)          # nobody on duty -> no leader
    assert any(v.rule_id == "nl-daysoff-9" for v in vs)       # 31 days off > 9
    assert not any(v.rule_id == "nl-weekend-2" for v in vs)   # all weekends off


BAD_DOCS = [
    ({"rules": [{"type": "max_nights_everyone", "max": 3}]}, "スキーマ違反"),
    ({"rules": [{"id": "x1", "type": "shift_count", "shifts": ["夜"], "max": 4}]}, "未定義の勤務記号"),
    ({"rules": [{"id": "x2", "type": "shift_count", "shifts": ["@night"], "max": 4, "applies_to": {"staff": ["山田 花子"]}}]}, "名簿にいません"),
    ({"rules": [{"id": "x3", "type": "shift_count", "shifts": ["@night"], "max": 8, "basis": {"kind": "law"}}]}, "出典なしで法的根拠"),
    ({"rules": [{"id": "x4", "type": "min_rest_hours", "hours": 11, "priority": "high"}]}, "スキーマ違反"),
    ({"rules": [{"id": "x5", "type": "shift_count", "shifts": ["@night"], "min": 6, "max": 3}]}, "より大きい"),
    ({"rules": [{"id": "x6", "type": "pair_with", "shifts": ["@night"], "if_skill": "新卒", "require_skill": "ベテラン"}]}, "資格・属性"),
]


@pytest.mark.parametrize("doc,needle", BAD_DOCS)
def test_validator_rejects_bad_llm_output(doc, needle, demo_cfg):
    errs = validate_rules(doc, demo_cfg)
    assert errs and any(needle in e for e in errs), errs


def test_prompt_contains_ward_vocabulary_and_schema(demo_cfg):
    p = build_prompt(demo_cfg, "夜勤明けは必ず休み")
    assert "加藤 陽子" in p and "深夜勤" in p and '"rules"' in p and "法律や指針の数字を推測で書かない" in p


def test_parse_answer_accepts_fenced_json():
    d = parse_answer('```json\n{"rules": [], "questions": ["Aさんは誰ですか"]}\n```')
    assert d["questions"] == ["Aさんは誰ですか"]


def test_xai_mode_needs_key(monkeypatch, demo_cfg):
    from kinmu.nl import call_xai
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        call_xai(demo_cfg, "夜勤は2連続まで")  # never reaches the network without a key
