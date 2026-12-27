"""Protect the shared time limit and the best strict candidate across search stages."""

from types import SimpleNamespace

import pytest

from kinmu import solver
from kinmu.solver import SolveResult


class SmallModel:
    def __init__(self, optimize=True):
        self.optimize = optimize
        self.hints = []

    def HasObjective(self):
        return self.optimize

    def AddHint(self, variable, value):
        self.hints.append((variable, value))


def simulate(monkeypatch, *results, limit=6, workers=8, relax=False, optimize=True):
    model = SmallModel(optimize)
    builder = SimpleNamespace(m=model, off={"A": 2}, X=lambda staff, day, code: (staff, day, code))
    monkeypatch.setattr(solver, "build", lambda cfg, relax_hard: builder)
    calls = []

    def search(b, seconds, threads, seed, *, first_only=False):
        assert b is builder
        calls.append((seconds, threads, seed, first_only))
        return results[len(calls) - 1]

    monkeypatch.setattr(solver, "_search", search)
    chosen = solver._solve_once(None, limit, workers, 17, relax)
    return chosen, calls, model.hints


@pytest.mark.parametrize(
    "status,score,expected",
    [("UNKNOWN", None, 20), ("FEASIBLE", 30, 20), ("FEASIBLE", 17, 17), ("OPTIMAL", 6, 6)],
)
def test_better_candidate_survives_optimization(monkeypatch, status, score, expected):
    first = SolveResult("FEASIBLE", {"A": ["M", "L"]}, 1.25, 20, 0.75)
    last = SolveResult(status, {"A": ["L", "M"]} if score else None, 3.5, score, 1 if score else None)
    r, calls, hints = simulate(monkeypatch, first, last)
    assert calls == [(2, 1, 17, True), (4.75, 8, 17, False)]
    assert hints == [(("A", 2, "M"), 1), (("A", 3, "L"), 1)]
    assert r.objective == expected and r.seconds == 4.75 and r.first_solution_seconds == 0.75
    assert r.roster == {"A": ["M", "L"] if expected == 20 else ["L", "M"]}
    assert r.status == ("OPTIMAL" if status == "OPTIMAL" else "FEASIBLE")
    assert not r.relaxed


def test_inconclusive_first_search_spends_only_the_remaining_time(monkeypatch):
    first = SolveResult("UNKNOWN", None, 3.1)
    last = SolveResult("FEASIBLE", {"A": ["M"]}, 5, 10, 2)
    r, calls, hints = simulate(monkeypatch, first, last, limit=12)
    assert calls == [(3, 1, 17, True), (8.9, 8, 17, False)]
    assert not hints
    assert r.first_solution_seconds == pytest.approx(5.1)
    assert r.seconds == pytest.approx(8.1)


@pytest.mark.parametrize("status", ["INFEASIBLE", "MODEL_INVALID", "OPTIMAL"])
def test_final_status_needs_no_second_pass(monkeypatch, status):
    first = SolveResult(status, {} if status == "OPTIMAL" else None, 0.1)
    r, calls, hints = simulate(monkeypatch, first)
    assert r is first and len(calls) == 1 and not hints


@pytest.mark.parametrize("options", [{"workers": 1}, {"relax": True}, {"optimize": False}])
def test_single_worker_relaxed_and_satisfaction_models_use_one_search(monkeypatch, options):
    first = SolveResult("UNKNOWN", None, 6)
    r, calls, hints = simulate(monkeypatch, first, **options)
    assert r is first and not hints
    assert calls == [(6, options.get("workers", 8), 17, False)]


def test_never_launch_with_nonpositive_remaining_time(monkeypatch):
    first = SolveResult("UNKNOWN", None, 0.02)
    r, calls, hints = simulate(monkeypatch, first, limit=0.01)
    assert r is first and len(calls) == 1 and not hints


@pytest.mark.parametrize(
    "limit,setup,first_limit",
    [(6, 0.1, 2), (60, 0.2, 3), (12, 1, 5), (8, 4, 7.2), (0.05, 1, 0.045)],
)
def test_costly_setup_keeps_time_for_a_second_pass(monkeypatch, limit, setup, first_limit):
    ticks = iter([0.0, setup])
    monkeypatch.setattr(solver, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    first = SolveResult("UNKNOWN", None, first_limit)
    second = SolveResult("UNKNOWN", None, limit - first_limit)
    result, calls, hints = simulate(monkeypatch, first, second, limit=limit)
    assert calls[0] == (pytest.approx(first_limit), 1, 17, True)
    assert calls[1] == (pytest.approx(limit - first_limit), 8, 17, False)
    assert sum(call[0] for call in calls) == pytest.approx(limit)
    assert result.seconds == pytest.approx(limit)
    assert not hints and not result.relaxed


def test_costly_setup_returns_unused_time_and_retains_candidate(monkeypatch):
    ticks = iter([40.0, 42.0])
    monkeypatch.setattr(solver, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    first = SolveResult("FEASIBLE", {"A": ["M"]}, 4.75, 19, 4.5)
    last = SolveResult("UNKNOWN", None, 3.25)
    result, calls, hints = simulate(monkeypatch, first, last, limit=8)
    assert calls == [(7.2, 1, 17, True), (3.25, 8, 17, False)]
    assert result.roster == {"A": ["M"]} and result.objective == 19
    assert result.first_solution_seconds == 4.5 and result.seconds == 8
    assert hints == [(("A", 2, "M"), 1)]
