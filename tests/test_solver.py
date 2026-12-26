"""Solver feasibility, and every hard rule enforced (solver output re-checked by the independent checker)."""
import copy
import time

import pytest
import yaml

from kinmu.checker import check
from kinmu.model import build_config, load_config
from kinmu.solver import solve

from .conftest import CARE, DEMO


@pytest.fixture(scope="module")
def demo_solution():
    cfg = load_config(DEMO)
    t0 = time.time()
    r = solve(cfg, time_limit=8, workers=8, seed=1)
    return cfg, r, time.time() - t0


def test_demo_month_is_feasible_with_zero_hard_violations(demo_solution):
    cfg, r, secs = demo_solution
    assert r.status in ("OPTIMAL", "FEASIBLE")
    assert not r.relaxed
    assert r.first_solution_seconds is not None and r.first_solution_seconds < 8
    hard = [v for v in check(cfg, r.roster) if v.level == "hard"]
    assert hard == [], [v.message for v in hard[:5]]


def test_demo_every_hard_rule_type_present_and_clean(demo_solution):
    cfg, r, _ = demo_solution
    vs = check(cfg, r.roster)
    hard_ids = {x.get("id") for x in cfg.rules if x.get("level", "hard") == "hard"}
    assert {"jna-k1-rest-11h", "jna-k3-nights-3shift", "jna-k4-consec-nights", "jna-k5-consec-work",
            "jna-k8-rest-after-2nights", "jna-k9-weekend", "jna-k10-forward-rotation", "lsa-35-holidays",
            "lsa-32-2-monthly-hours", "lsa-66-3-no-night", "hoshu-72h"} <= hard_ids
    assert not [v for v in vs if v.rule_id in hard_ids and v.level == "hard"]


def test_demo_requests_and_staff_limits(demo_solution):
    cfg, r, _ = demo_solution
    fujii = cfg.staff_by_key("藤井 京子")
    assert not any(cfg.shifts[c].night for c in r.roster[fujii.id])  # 労基法66条3項
    kato = cfg.staff_by_key("加藤 陽子")
    assert sum(cfg.shifts[c].night for c in r.roster[kato.id]) <= 4
    for st in cfg.staff:
        for rq in st.requests:
            if rq["level"] == "hard":
                d = int(rq["date"][8:]) - 1
                assert r.roster[st.id][d] == rq["code"]


def test_care_home_two_shift_pattern():
    cfg = load_config(CARE)
    r = solve(cfg, time_limit=8)
    assert r.status in ("OPTIMAL", "FEASIBLE") and not r.relaxed
    assert [v for v in check(cfg, r.roster) if v.level == "hard"] == []
    for st in cfg.staff:
        row = r.roster[st.id]
        for d in range(len(row) - 1):
            if row[d] == "夜":
                assert row[d + 1] == "明"


RULES_2SHIFT = [
    {"id": "t-rest", "type": "min_rest_hours", "hours": 12},
    {"id": "t-consec", "type": "max_consecutive_work_days", "days": 3},
    {"id": "t-chain", "type": "max_consecutive", "shifts": ["@night"], "count": 1},
    {"id": "t-count", "type": "shift_count", "shifts": ["夜"], "min": 3, "max": 5, "applies_to": {"skills_none": ["新人"], "employment": ["常勤"]}},
    {"id": "t-after", "type": "rest_after_block", "shifts": ["@night"], "min_block": 1, "hours": 48},
    {"id": "t-weekend", "type": "weekend_off", "min": 2, "guard": "adjacent_labels"},
    {"id": "t-legal", "type": "legal_holidays", "mode": "weekly", "min": 1, "week_start": "monday"},
    {"id": "t-seq", "type": "forbidden_sequence", "sequence": ["遅", "早"]},
    {"id": "t-pair", "type": "pair_with", "shifts": ["早", "遅"], "if_skill": "新人", "require_skill": "リーダー", "min": 1},
    {"id": "t-skill", "type": "skill_min", "shifts": ["日"], "skill": "介護福祉士", "min": 1},
    {"id": "t-apart", "type": "not_together", "staff": ["赤井 正", "井上 友美"], "shifts": ["@work"]},
    {"id": "t-hours", "type": "max_work_hours", "hours": 150},
    {"id": "t-off", "type": "days_off", "codes": ["休"], "min": 9, "max": 10, "applies_to": {"employment": ["常勤"]}},
    {"id": "t-unav", "type": "unavailable", "shifts": ["早"], "weekdays": [0, 1, 2], "applies_to": {"staff": ["宇野 直子"]}},
    {"id": "t-nightavg", "type": "night_hours_avg", "max_avg_hours": 80, "window": {"start": "17:00", "end": "09:00"}, "exclude_below_hours": 16},
]


@pytest.mark.parametrize("rule", RULES_2SHIFT, ids=[r["id"] for r in RULES_2SHIFT])
def test_each_hard_rule_is_enforced_by_solver(rule):
    raw = yaml.safe_load(CARE.read_text(encoding="utf-8"))
    raw["rules"] = [x for x in raw["rules"] if x["id"] not in ("fac-nights", "fac-daysoff", "fac-consec", "fac-weekend")] + [rule]
    raw["coverage"] = [c for c in raw["coverage"] if c["shift"] != "日"] + [{"shift": "日", "weekday": {"min": 1}}]
    cfg = build_config(raw, CARE.parent)
    r = solve(cfg, time_limit=10)
    assert r.status in ("OPTIMAL", "FEASIBLE"), r.status
    assert not r.relaxed, [v.message for v in check(cfg, r.roster) if v.level == "hard"][:5]
    bad = [v for v in check(cfg, r.roster) if v.level == "hard"]
    assert bad == [], [v.message for v in bad[:5]]


def test_infeasible_month_is_reported_with_minimum_violations():
    raw = yaml.safe_load(CARE.read_text(encoding="utf-8"))
    for x in raw["rules"]:
        if x["id"] == "fac-nights":
            x["max"] = 3  # 6 people x 3 nights < 28 nights needed
    cfg = build_config(raw, CARE.parent)
    r = solve(cfg, time_limit=5)
    assert r.relaxed and r.roster is not None and r.notes
    hard = [v for v in check(cfg, r.roster) if v.level == "hard"]
    assert hard, "relaxed plan must show what had to break"


def test_previous_month_tail_is_respected(demo_solution):
    # 石川さんは前月末が「日・準・準」。1/1 に日勤・深夜は勤務間隔/夜勤後休息で不可。
    demo_cfg, r, _ = demo_solution
    st = demo_cfg.staff_by_key("石川 由紀")
    assert r.roster[st.id][0] not in ("日", "深")


def test_chain_reuse_respects_person_mode_and_cap(demo_cfg):
    from kinmu.solver import _Builder

    builder = _Builder(demo_cfg)
    sid, other = (st.id for st in demo_cfg.staff[:2])
    codes = demo_cfg.expand("@night")
    cap = builder.T[sid]
    chain = builder.chain_len(sid, codes, cap, "either")
    assert builder.chain_len(sid, list(codes), cap, "either") is chain
    assert builder.chain_len(sid, codes, cap, "through_ake") is not chain
    assert builder.chain_len(sid, codes, cap + 1, "either") is not chain
    assert builder.chain_len(other, codes, cap, "either") is not chain
    assert builder.chain_len(sid, codes[:1], cap, "either") is not chain
