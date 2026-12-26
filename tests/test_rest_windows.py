"""Pin complete synthetic months and cross-check the solver against the independent checker."""

import pytest
from ortools.sat.python import cp_model

from kinmu.checker import check
from kinmu.model import Config, Shift, Staff
from kinmu.solver import build


def fixed_month(row, rules, *, tail="", relax=False):
    shifts = {
        "M": Shift("M", "Morning", "work", 480, 960, role="day"),
        "L": Shift("L", "Late", "work", 960, 1440, role="evening", night=True),
        "N": Shift("N", "Overnight", "work", 1320, 2040, role="night", night=True),
        "B": Shift("B", "Midnight", "work", 0, 480, role="night", night=True),
        "X": Shift("X", "Other", "work", 600, 840),
        "-": Shift("-", "Off", "off", role="off"),
    }
    cfg = Config(
        "Test", 2026, 2, shifts, [Staff("s", "Test", prev_tail=list(tail))], [], rules, set(), {}, {}
    )
    assert len(row) <= cfg.ndays
    month = list(row.ljust(cfg.ndays, "-"))
    violations = check(cfg, {"s": month})
    model = build(cfg, relax_hard=relax)
    for day, code in enumerate(month, start=len(tail)):
        model.m.Add(model.X("s", day, code) == 1)
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1
    status = solver.Solve(model.m)
    assert status in (cp_model.OPTIMAL, cp_model.INFEASIBLE)
    penalty = solver.ObjectiveValue() if status == cp_model.OPTIMAL else None
    return [v.rule_id for v in violations], penalty


@pytest.mark.parametrize("kind", ["min_rest_hours", "rest_after_block"])
def test_overnight_end_extends_the_window_past_seventeen_days(kind):
    # Day 18 at midnight minus day 0 at 34:00 is 398 hours.
    rule = {"id": "long", "type": kind, "level": "hard", "hours": 400}
    if kind == "rest_after_block":
        rule["shifts"] = ["N"]
    assert fixed_month("N" + "-" * 17 + "B", [rule]) == (["long"], None)
    assert fixed_month("N" + "-" * 18 + "B", [rule]) == ([], 0)


@pytest.mark.parametrize(
    "kind,days",
    [
        ("min_rest_hours", 5),
        ("min_rest_hours", 17),
        ("rest_after_block", 6),
        ("rest_after_block", 17),
        ("reverse_rotation", 5),
        ("reverse_rotation", 7),
    ],
)
@pytest.mark.parametrize("across_month", [False, True])
def test_long_gap_exact_endpoint_and_one_minute_short(kind, days, across_month):
    # L ends at midnight. M begins at 08:00 on the day marked by days.
    hours = 24 * days - 16
    seq = "L" + "-" * (days - 1) + "M"
    split = days if across_month else 0
    tail, row = seq[:split], seq[split:]
    rule = {"id": "test", "type": kind, "level": "hard"}
    field = "hours"
    if kind == "rest_after_block":
        rule["shifts"] = ["L"]
    if kind == "reverse_rotation":
        rule["scope"] = "within_reset"
        field = "reset_hours"
    rule[field] = hours
    assert fixed_month(row, [rule], tail=tail) == ([], 0)
    rule[field] = hours + 1 / 60
    assert fixed_month(row, [rule], tail=tail) == (["test"], None)


@pytest.mark.parametrize("kind", ["min_rest_hours", "rest_after_block", "reverse_rotation"])
def test_long_gap_penalty_is_neither_lost_nor_duplicated(kind):
    rule = {"id": "late", "type": kind, "weight": 17, "level": "soft"}
    if kind == "reverse_rotation":
        rule.update(scope="within_reset", reset_hours=168)
    else:
        rule["hours"] = 153
    if kind == "rest_after_block":
        rule.update(shifts=["L"], tolerance_minutes=59)
    row = "L------M"
    assert fixed_month(row, [rule]) == (["late"], 17)
    rule["level"] = "hard"
    assert fixed_month(row, [rule], relax=True) == (["late"], 1000)


def test_intervening_shift_and_adjacent_scope_stop_the_reverse_check():
    rule = {"id": "rotation", "type": "reverse_rotation", "level": "hard", "reset_hours": 168}
    assert fixed_month("L-----M", [rule]) == ([], 0)
    rule["scope"] = "within_reset"
    assert fixed_month("L--X--M", [rule]) == ([], 0)
    assert fixed_month("L-----M", [rule]) == (["rotation"], None)


@pytest.mark.parametrize("length", [1, 2, 3, 4])
@pytest.mark.parametrize("across_month", [False, True])
def test_adjacent_block_bands_share_a_boundary_but_keep_distinct_costs(length, across_month):
    base = {"type": "rest_after_block", "level": "soft", "shifts": ["L"], "hours": 129}
    bands = [
        dict(base, id="single", weight=3, max_block=1),
        dict(base, id="double", weight=5, min_block=2, max_block=2),
        dict(base, id="long", weight=7, min_block=3),
    ]
    band = bands[min(length, 3) - 1]
    seq = "L" * length + "-----M"
    split = 1 if across_month else 0
    assert fixed_month(seq[split:], bands, tail=seq[:split]) == ([band["id"]], band["weight"])


def test_tolerance_can_make_an_otherwise_short_interval_exact():
    rule = {
        "id": "tolerated",
        "type": "rest_after_block",
        "shifts": ["L"],
        "hours": 129,
        "tolerance_minutes": 60,
        "level": "hard",
    }
    assert fixed_month("L-----M", [rule]) == ([], 0)
