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
