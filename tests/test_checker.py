"""Rule checker (A2): catches every seeded mistake in a hand-made roster, and time-model edge cases."""
import csv

from kinmu.checker import check
from kinmu.io_excel import read_roster, write_csv, write_xlsx
from kinmu.model import load_config

from .conftest import DEMO, blank_roster, cfg_from

HERE = DEMO.parent


def test_handmade_roster_seeded_mistakes_are_all_caught(demo_cfg):
    roster, warns = read_roster(demo_cfg, HERE / "handmade_roster.xlsx")
    assert len(roster) == len(demo_cfg.staff), warns
    vs = check(demo_cfg, roster)
    seeded = list(csv.DictReader(open(HERE / "handmade_seeded.csv", encoding="utf-8")))
    assert len(seeded) >= 10
    for s in seeded:
        hits = [v for v in vs if v.rule_id == s["rule_id"] and v.level == "hard"
                and (not s["staff"] or v.staff == s["staff"] or s["staff"] in v.message)]
        assert hits, f"missed seeded mistake {s}"


def test_base_roster_is_clean(demo_cfg):
    roster, _ = read_roster(demo_cfg, HERE / "base_roster.csv")
    assert [v for v in check(demo_cfg, roster) if v.level == "hard"] == []


def test_reader_handles_aliases_and_layout(demo_cfg):
    roster, _ = read_roster(demo_cfg, HERE / "handmade_roster.xlsx")
    assert all(c in demo_cfg.shifts for row in roster.values() for c in row)  # '公' -> '休'


def test_xlsx_csv_roundtrip(tmp_path, demo_cfg):
    roster, _ = read_roster(demo_cfg, HERE / "base_roster.csv")
    write_xlsx(demo_cfg, roster, tmp_path / "r.xlsx")
    write_csv(demo_cfg, roster, tmp_path / "r.csv")
    assert read_roster(demo_cfg, tmp_path / "r.xlsx")[0] == roster
    assert read_roster(demo_cfg, tmp_path / "r.csv")[0] == roster


def test_day_after_evening_shift_is_not_a_calendar_holiday(demo_raw):
    # 準夜(16:30-翌1:00)の翌日の「休」は暦日の休日に数えない（労基法35条・暦日原則）
    cfg = cfg_from(demo_raw, coverage=[], include=["lsa.yaml"], rules=[])
    r = blank_roster(cfg)
    sid = cfg.staff[5].id
    r[sid][:28] = ["準", "休"] * 14
    vs = [v for v in check(cfg, r) if v.rule_id == "lsa-35-holidays"]
    assert vs and vs[0].staff == cfg.staff[5].name


def test_unknown_code_is_reported(demo_cfg):
    r = blank_roster(demo_cfg)
    r[demo_cfg.staff[0].id][3] = "夜"
    vs = check(demo_cfg, r)
    assert vs[0].rule_id == "structure"


def test_shift_definition_checks_flag_16h_night(demo_raw):
    raw = dict(demo_raw)
    raw["shifts"] = [{"code": "日", "start": "08:30", "end": "17:00", "break_minutes": 60, "role": "day"},
                     {"code": "夜", "start": "16:30", "end": "09:00", "break_minutes": 30, "role": "long_night"},
                     {"code": "早", "start": "06:30", "end": "15:00", "break_minutes": 45, "role": "early"},
                     {"code": "休", "kind": "off"}]
    cfg = cfg_from(raw, coverage=[], rules=[], include=["jna_2013.yaml", "lsa.yaml"])
    for s in cfg.staff:
        s.requests = []
        s.allowed = None
    vs = check(cfg, blank_roster(cfg))
    ids = {v.rule_id for v in vs}
    assert "jna-k2-span-13h" in ids        # 16.5h 拘束
    assert "jna-k6-night-break" in ids     # 夜勤の休憩30分 < 60分
    assert "lsa-34-break" in ids           # 労働16時間に休憩30分
    assert "jna-k11-early-start" in ids    # 6:30 始業


def test_boundary_with_previous_month(demo_raw):
    cfg = cfg_from(demo_raw, coverage=[], rules=[], include=["jna_2013.yaml"])
    r = blank_roster(cfg)
    st = cfg.staff_by_key("石川 由紀")  # tail 日 準 準
    r[st.id][0] = "準"
    vs = [v for v in check(cfg, r) if v.rule_id == "jna-k4-consec-nights" and v.staff == st.name]
    assert vs, "3連続（前月2回+当月1回）を検出すること"
