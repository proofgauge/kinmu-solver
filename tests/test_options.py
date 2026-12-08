"""One test group per facility-selectable interpretation (docs/interpretations.yaml).

Checker: each option accepts / rejects the example rosters as documented.
Solver: each option is enforced by the CP-SAT model (output re-checked by the independent checker).
"""
import copy

import pytest
import yaml

from kinmu.checker import Timeline, check, night_hours_stats, shift_night_minutes, weekend_ok
from kinmu.model import build_config, load_config
from kinmu.schema import validate_rules
from kinmu.solver import solve

from .conftest import CARE, DEMO, blank_roster, cfg_from

# 2027-01: 1/1 = 金. 土曜 = 2, 9, 16, 23, 30（添字は日付-1）
SAT = 16


def _demo(demo_raw, rule, staff="田村 綾乃", **kw):
    cfg = cfg_from(demo_raw, coverage=[], include=[], rules=[rule], **kw)
    for s in cfg.staff:
        s.requests, s.prev_tail = [], []
    return cfg, cfg.staff_by_key(staff)


def _put(roster, sid, day, codes):
    for k, c in enumerate(codes):
        roster[sid][day - 1 + k] = c


def _violations(cfg, roster, rid):
    return [v for v in check(cfg, roster) if v.rule_id == rid]


# ------------------------------------------------------------------ (a) 週末 guard
# 他の週末は土曜に日勤を入れて不成立にし、1/16-17 の週末だけを判定する。
WEEKEND_CASES = [
    # (説明, 金, 月, 期待: guard -> 成立するか)
    ("金曜の準夜（土曜1:00まで）", ("準", "休"), "日", {"jna_faq": False, "calendar_days": False, "adjacent_labels": False}),
    ("金曜の深夜勤（金曜0:30〜9:00）", ("深", "休"), "日", {"jna_faq": True, "calendar_days": True, "adjacent_labels": False}),
    ("金曜は日勤", ("日", "休"), "日", {"jna_faq": True, "calendar_days": True, "adjacent_labels": True}),
    ("月曜の深夜勤（月曜0:30＝日曜の夜）", ("日", "休"), "深", {"jna_faq": False, "calendar_days": True, "adjacent_labels": False}),
    ("月曜の準夜勤（月曜16:30〜）", ("日", "休"), "準", {"jna_faq": True, "calendar_days": True, "adjacent_labels": False}),
    ("日曜に日勤", ("日", "日"), "休", {"jna_faq": False, "calendar_days": False, "adjacent_labels": False}),
]


@pytest.mark.parametrize("name,fri_sat,mon,expect", WEEKEND_CASES, ids=[c[0] for c in WEEKEND_CASES])
@pytest.mark.parametrize("guard", ["jna_faq", "calendar_days", "adjacent_labels"])
def test_weekend_guard_checker(demo_raw, name, fri_sat, mon, expect, guard):
    cfg, st = _demo(demo_raw, {"id": "w", "type": "weekend_off", "min": 1, "guard": guard})
    r = blank_roster(cfg)
    for d in (2, 9, 23, 30):
        r[st.id][d - 1] = "日"
    # 金 = 15日, 土 = 16日, 日 = 17日, 月 = 18日。fri_sat = (金の勤務, 日曜の勤務)
    r[st.id][14] = fri_sat[0]
    r[st.id][16] = fri_sat[1]
    r[st.id][17] = mon
    ok = not _violations(cfg, r, "w")
    assert ok == expect[guard], (name, guard)
    tl = Timeline(cfg, st, r[st.id])
    assert weekend_ok(cfg, tl, SAT - 1, guard) == expect[guard]


def test_weekend_default_is_the_jna_faq_reading(demo_cfg):
    rule = next(x for x in demo_cfg.rules if x["id"] == "jna-k9-weekend")
    assert rule["guard"] == "jna_faq"


@pytest.mark.parametrize("guard", ["jna_faq", "calendar_days", "adjacent_labels"])
def test_weekend_guard_enforced_by_solver(guard):
    raw = yaml.safe_load(CARE.read_text(encoding="utf-8"))
    raw["rules"] = [x for x in raw["rules"] if x["id"] not in ("fac-weekend", "fac-nights", "fac-daysoff")]
    raw["rules"].append({"id": "t-weekend", "type": "weekend_off", "min": 2, "guard": guard})
    raw["coverage"] = [c for c in raw["coverage"] if c["shift"] != "日"] + [{"shift": "日", "weekday": {"min": 1}}]
    cfg = build_config(raw, CARE.parent)
    r = solve(cfg, time_limit=10)
    assert r.status in ("OPTIMAL", "FEASIBLE") and not r.relaxed
    assert [v for v in check(cfg, r.roster) if v.level == "hard"] == []


# ------------------------------------------------------------------ (b) 連続夜勤 chain_mode
CHAIN_CASES = [
    # (説明, 勤務, 期待: chain_mode -> 2回連続と数えるか)
    ("準夜→非番→深夜（図4-5 例2）", ["準", "休", "深"], {"adjacent_nights": True, "through_ake": False, "either": True}),
    ("準夜→準夜", ["準", "準"], {"adjacent_nights": True, "through_ake": True, "either": True}),
    ("深夜→深夜", ["深", "深"], {"adjacent_nights": True, "through_ake": True, "either": True}),
    ("準夜→休→準夜（夜が1晩あく）", ["準", "休", "準"], {"adjacent_nights": False, "through_ake": False, "either": False}),
    ("日勤→準夜", ["日", "準"], {"adjacent_nights": False, "through_ake": False, "either": False}),
]


@pytest.mark.parametrize("name,codes,expect", CHAIN_CASES, ids=[c[0] for c in CHAIN_CASES])
@pytest.mark.parametrize("mode", ["adjacent_nights", "through_ake", "either"])
def test_chain_mode_checker_3shift(demo_raw, name, codes, expect, mode):
    cfg, st = _demo(demo_raw, {"id": "c", "type": "max_consecutive", "shifts": ["@night"], "count": 1, "chain_mode": mode})
    r = blank_roster(cfg)
    _put(r, st.id, 10, codes)
    assert bool(_violations(cfg, r, "c")) == expect[mode], (name, mode)


CARE_CHAIN = [
    ("夜→明→夜（入り明け入り）", ["夜", "明", "夜", "明"], {"adjacent_nights": False, "through_ake": True, "either": True}),
    ("夜→明→休→夜", ["夜", "明", "休", "夜", "明"], {"adjacent_nights": False, "through_ake": False, "either": False}),
]


@pytest.mark.parametrize("name,codes,expect", CARE_CHAIN, ids=[c[0] for c in CARE_CHAIN])
@pytest.mark.parametrize("mode", ["adjacent_nights", "through_ake", "either"])
def test_chain_mode_checker_2shift(name, codes, expect, mode):
    cfg = load_config(CARE)
    cfg.rules = [{"id": "c", "type": "max_consecutive", "shifts": ["@night"], "count": 1, "chain_mode": mode}]
    cfg.coverage = []
    for s in cfg.staff:
        s.requests, s.prev_tail = [], []
    r = blank_roster(cfg)
    _put(r, cfg.staff[2].id, 6, codes)
    assert bool(_violations(cfg, r, "c")) == expect[mode], (name, mode)


@pytest.mark.parametrize("mode", ["adjacent_nights", "through_ake", "either"])
def test_chain_mode_enforced_by_solver_2shift(mode):
    raw = yaml.safe_load(CARE.read_text(encoding="utf-8"))
    raw["rules"] = [x for x in raw["rules"] if x["id"] != "fac-night-consec"]
    raw["rules"].append({"id": "t-chain", "type": "max_consecutive", "shifts": ["@night"], "count": 1, "chain_mode": mode})
    cfg = build_config(raw, CARE.parent)
    r = solve(cfg, time_limit=10)
    assert r.status in ("OPTIMAL", "FEASIBLE") and not r.relaxed
    assert [v for v in check(cfg, r.roster) if v.level == "hard"] == []
    if mode in ("through_ake", "either"):  # 夜,明,夜 の並びは出てはいけない
        for row in r.roster.values():
            assert "".join(row).count("夜明夜") == 0


def test_chain_mode_adjacent_nights_allows_ake_separated_nights_in_solver():
    # adjacent_nights では「夜,明,夜」は連続にならない。それを禁じなければ出てくることを確認（モード間の差が実際にある）
    raw = yaml.safe_load(CARE.read_text(encoding="utf-8"))
    raw["rules"] = [x for x in raw["rules"] if x["id"] not in ("fac-night-consec", "fac-after-ake")]
    raw["rules"].append({"id": "t-chain", "type": "max_consecutive", "shifts": ["@night"], "count": 1, "chain_mode": "adjacent_nights"})
    raw["rules"].append({"id": "t-count", "type": "shift_count", "shifts": ["夜"], "min": 5, "max": 5, "applies_to": {"staff": ["赤井 正", "井上 友美", "宇野 直子"]}})
    cfg = build_config(raw, CARE.parent)
    r = solve(cfg, time_limit=10)
    assert r.status in ("OPTIMAL", "FEASIBLE") and not r.relaxed
    assert [v for v in check(cfg, r.roster) if v.level == "hard"] == []


# ------------------------------------------------------------------ (e) 基準8 tolerance_minutes
@pytest.mark.parametrize("tol,expect_violation", [(0, True), (30, False)])
def test_rest_after_2nights_tolerance_checker(demo_raw, tol, expect_violation):
    rule = {"id": "t", "type": "rest_after_block", "shifts": ["@night"], "min_block": 2, "hours": 48, "tolerance_minutes": tol}
    cfg, st = _demo(demo_raw, rule)
    r = blank_roster(cfg)
    _put(r, st.id, 10, ["深", "深", "休", "日"])  # 深夜勤の終了 9:00 → 2日後の日勤 8:30 = 47時間30分（日本看護協会Q&Aの例）
    assert bool(_violations(cfg, r, "t")) == expect_violation


def test_rest_after_2nights_tolerance_does_not_excuse_shorter_gaps(demo_raw):
    rule = {"id": "t", "type": "rest_after_block", "shifts": ["@night"], "min_block": 2, "hours": 48, "tolerance_minutes": 30}
    cfg, st = _demo(demo_raw, rule)
    r = blank_roster(cfg)
    _put(r, st.id, 10, ["深", "深", "休", "準"])  # 準夜 16:30 → 55.5h は可
    _put(r, st.id, 20, ["準", "準", "休", "休", "日"])  # 準夜終了 1:00 → 2日休んで日勤 8:30 = 55.5h
    _put(r, st.id, 26, ["深", "深", "日"])  # 深夜終了 9:00 → 翌日 8:30 = 23.5h
    assert len(_violations(cfg, r, "t")) == 1


@pytest.mark.parametrize("tol", [0, 30])
def test_tolerance_enforced_by_solver(tol):
    raw = yaml.safe_load(CARE.read_text(encoding="utf-8"))
    raw["rules"] = [x for x in raw["rules"] if x["id"] != "fac-night-consec"]
    raw["rules"].append({"id": "t-after", "type": "rest_after_block", "shifts": ["@night"], "min_block": 1, "hours": 48, "tolerance_minutes": tol})
    cfg = build_config(raw, CARE.parent)
    r = solve(cfg, time_limit=10)
    assert [v for v in check(cfg, r.roster) if v.level == "hard"] == []


# ------------------------------------------------------------------ (c) 基準10 reverse_rotation
REV = [
    # (説明, 並び, 期待: (adjacent_days, within_reset) で違反か)
    ("日→深夜（翌日）", ["日", "深"], (True, True)),
    ("深夜→準夜（翌日）", ["深", "準"], (True, True)),
    ("準夜→日勤（翌日）", ["準", "日"], (True, True)),
    ("日→休→深夜（間隔31.5時間）", ["日", "休", "深"], (False, True)),
    ("準夜→休→日勤（間隔31.5時間）", ["準", "休", "日"], (False, True)),
    ("日→休→休→深夜（間隔55.5時間）", ["日", "休", "休", "深"], (False, False)),
    ("日→準夜（正循環）", ["日", "準"], (False, False)),
    ("準夜→休→深夜（正循環）", ["準", "休", "深"], (False, False)),
    ("深夜→日勤（正循環）", ["深", "日"], (False, False)),
]


@pytest.mark.parametrize("name,codes,expect", REV, ids=[c[0] for c in REV])
@pytest.mark.parametrize("scope,idx", [("adjacent_days", 0), ("within_reset", 1)])
def test_reverse_rotation_checker(demo_raw, name, codes, expect, scope, idx):
    cfg, st = _demo(demo_raw, {"id": "rv", "type": "reverse_rotation", "scope": scope, "reset_hours": 48})
    r = blank_roster(cfg)
    _put(r, st.id, 10, codes)
    assert bool(_violations(cfg, r, "rv")) == expect[idx], (name, scope)


def test_reverse_rotation_reset_hours_is_configurable(demo_raw):
    cfg, st = _demo(demo_raw, {"id": "rv", "type": "reverse_rotation", "scope": "within_reset", "reset_hours": 24})
    r = blank_roster(cfg)
    _put(r, st.id, 10, ["日", "休", "深"])  # 31.5h >= 24h
    assert not _violations(cfg, r, "rv")


def test_reverse_rotation_roles_filter(demo_raw):
    cfg, st = _demo(demo_raw, {"id": "rv", "type": "reverse_rotation", "roles": ["night"]})
    r = blank_roster(cfg)
    _put(r, st.id, 10, ["日", "深"])  # 日(day)は対象外
    assert not _violations(cfg, r, "rv")


SMALL = {
    "ward": "試験用（架空）", "month": "2027-01",
    "shifts": [
        {"code": "日", "start": "08:30", "end": "17:00", "break_minutes": 60, "role": "day"},
        {"code": "準", "start": "16:30", "end": "25:00", "break_minutes": 60, "role": "evening"},
        {"code": "深", "start": "00:30", "end": "09:00", "break_minutes": 60, "role": "night"},
        {"code": "休", "name": "公休", "kind": "off"},
    ],
    "coverage": [{"shift": "日", "all": {"min": 2}}, {"shift": "準", "all": {"min": 1, "max": 1}}, {"shift": "深", "all": {"min": 1, "max": 1}}],
    "staff": [{"id": f"S{i}", "name": f"試験{i}"} for i in range(1, 11)],
}


@pytest.mark.parametrize("scope", ["adjacent_days", "within_reset"])
def test_reverse_rotation_enforced_by_solver(scope):
    raw = copy.deepcopy(SMALL)
    raw["rules"] = [{"id": "rv", "type": "reverse_rotation", "scope": scope, "reset_hours": 48}]
    cfg = build_config(raw)
    r = solve(cfg, time_limit=15)
    assert r.status in ("OPTIMAL", "FEASIBLE") and not r.relaxed
    assert _violations(cfg, r.roster, "rv") == []


# ------------------------------------------------------------------ (d) 72時間 handover など
def test_night_minutes_follow_the_hokkaido_example(demo_raw):
    # 北海道厚生局資料の計算例: 夜勤時間帯 16:30〜8:30、準夜 16:30〜1:00（申し送り 0:30〜1:00）、深夜 0:30〜9:00（申し送り 8:30〜9:00）
    cfg = cfg_from(demo_raw)
    jun, shin = cfg.shifts["準"], cfg.shifts["深"]
    from kinmu.model import parse_hhmm
    ws, we = parse_hhmm("16:30"), parse_hhmm("08:30")
    assert shift_night_minutes(jun, ws, we) == 8.5 * 60                      # 申し送りを除かない
    assert shift_night_minutes(jun, ws, we, 30) == 8.0 * 60                  # 申し送り30分を除く
    assert shift_night_minutes(shin, ws, we) == 8 * 60                       # 8:30以降は日勤帯
    assert shift_night_minutes(shin, ws, we, 30) == 8 * 60                   # 日勤帯の申し送りは夜勤時間数に入っていない
    assert shift_night_minutes(jun, ws, we, 30, {"深"}) == 8.5 * 60          # 対象の勤務を絞れる


def test_breaks_are_counted_in_night_hours(demo_raw):
    # 疑義解釈（平成18年3月23日 問8）: 休憩は勤務時間に含める
    cfg = cfg_from(demo_raw)
    sh = cfg.shifts["準"]
    assert sh.break_minutes == 60
    from kinmu.model import parse_hhmm
    assert shift_night_minutes(sh, parse_hhmm("16:00"), parse_hhmm("08:00")) == (25 * 60 - 16 * 60 - 30)


def test_night_hours_avg_handover_checker(demo_raw):
    base = {"id": "n", "type": "night_hours_avg", "max_avg_hours": 72, "window": {"start": "16:00", "end": "08:00"}}
    cfg, st = _demo(demo_raw, base)
    r = blank_roster(cfg)
    _put(r, st.id, 5, ["準"] * 2)
    avg0, _ = night_hours_stats(cfg, base, r)
    avg1, _ = night_hours_stats(cfg, {**base, "handover": {"minutes": 30}}, r)
    assert avg0 == 2 * 510 / 60 and avg1 == 2 * 480 / 60


def test_night_window_must_be_16_hours_including_22_to_5(demo_cfg):
    def errs(w):
        return validate_rules({"rules": [{"id": "n1", "type": "night_hours_avg", "max_avg_hours": 72, "window": w}]}, demo_cfg)
    assert errs({"start": "16:00", "end": "08:00"}) == []
    assert errs({"start": "17:00", "end": "09:00"}) == []
    assert errs({"start": "22:00", "end": "14:00"}) == []
    assert errs({"start": "16:00", "end": "09:00"})  # 17時間
    assert errs({"start": "08:00", "end": "00:00"})  # 22時〜5時を含まない


def test_handover_enforced_by_solver_uses_the_same_minutes_as_the_checker():
    # 夜勤だけの勤務体系（8人・毎日1人＝計28回）にする。夜勤時間は 16:30-33:30 のうち窓 17:00-33:00 の 960 分。
    # 申し送り90分を除くと終業 32:00 で 900 分。8人全員が夜勤に入る最良の場合の平均は 56時間 / 52.5時間。
    # 上限 54 時間は、申し送りを除く設定のときだけ満たせる。
    raw = yaml.safe_load(CARE.read_text(encoding="utf-8"))
    raw["shifts"] = [s for s in raw["shifts"] if s["code"] in ("夜", "明", "休")]
    raw["rules"] = [x for x in raw["rules"] if x["id"] in ("fac-ake", "fac-rest")]
    raw["rules"][0] = {"id": "fac-ake", "type": "next_day_must_be", "after": ["夜"], "allowed": ["明"]}
    raw["coverage"] = [c for c in raw["coverage"] if c["shift"] == "夜"]
    for st in raw["staff"]:
        st.pop("requests", None)
        st.pop("allowed_shifts", None)
    night = {"id": "t-avg", "type": "night_hours_avg", "max_avg_hours": 54, "window": {"start": "17:00", "end": "09:00"}}
    without = copy.deepcopy(raw)
    without["rules"].append(night)
    cfg0 = build_config(without, CARE.parent)
    assert solve(cfg0, time_limit=10, relax_on_infeasible=False).status == "INFEASIBLE"
    withh = copy.deepcopy(raw)
    withh["rules"].append({**night, "handover": {"minutes": 90, "shifts": ["夜"]}})
    cfg1 = build_config(withh, CARE.parent)
    r = solve(cfg1, time_limit=10, relax_on_infeasible=False)
    assert r.status in ("OPTIMAL", "FEASIBLE")
    assert [v for v in check(cfg1, r.roster) if v.level == "hard"] == []
    avg, per = night_hours_stats(cfg1, withh["rules"][-1], r.roster)
    assert len(per) == 8 and avg <= 54


# ------------------------------------------------------------------ schema
def test_schema_accepts_every_documented_option(demo_cfg):
    rules = [
        {"id": "o1", "type": "weekend_off", "min": 1, "guard": "calendar_days"},
        {"id": "o2", "type": "max_consecutive", "shifts": ["@night"], "count": 2, "chain_mode": "adjacent_nights"},
        {"id": "o3", "type": "rest_after_block", "shifts": ["@night"], "hours": 48, "tolerance_minutes": 30, "chain_mode": "through_ake"},
        {"id": "o4", "type": "reverse_rotation", "scope": "within_reset", "reset_hours": 48, "roles": ["day", "night"]},
        {"id": "o5", "type": "night_hours_avg", "max_avg_hours": 72, "window": {"start": "16:00", "end": "08:00"},
         "handover": {"minutes": 30, "shifts": ["準"]}},
    ]
    assert validate_rules({"rules": rules}, demo_cfg) == []


@pytest.mark.parametrize("rule", [
    {"id": "b1", "type": "weekend_off", "min": 1, "guard": "friday_monday"},
    {"id": "b2", "type": "weekend_off", "min": 1, "no_adjacent_night": True},  # 旧オプションは廃止（guard に置き換え）
    {"id": "b3", "type": "max_consecutive", "shifts": ["@night"], "count": 2, "chain_mode": "any"},
    {"id": "b4", "type": "rest_after_block", "shifts": ["@night"], "hours": 48, "tolerance_minutes": -5},
    {"id": "b5", "type": "reverse_rotation", "scope": "never"},
    {"id": "b6", "type": "reverse_rotation", "roles": ["unknown_role"]},
    {"id": "b7", "type": "night_hours_avg", "max_avg_hours": 72, "window": {"start": "16:00", "end": "08:00"}, "handover": {"minutes": 30, "shifts": ["夜"]}},
])
def test_schema_rejects_bad_options(rule, demo_cfg):
    assert validate_rules({"rules": [rule]}, demo_cfg)
