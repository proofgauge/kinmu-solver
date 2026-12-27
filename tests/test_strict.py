"""Keep strict output, elapsed time, and download identity consistent."""

import base64
import json
import threading
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from kinmu import solver
from kinmu.cli import main
from kinmu.model import load_config
from kinmu.solver import SolveResult
from kinmu.web import make_server

from .conftest import CARE, DEMO, blank_roster


@pytest.mark.parametrize("time_limit", [0, -1, float("inf"), float("nan")])
def test_invalid_budget(time_limit):
    with pytest.raises(ValueError, match="探索時間"):
        solver.solve(None, time_limit=time_limit)


@pytest.mark.parametrize("kwargs", [{"seed": 2**31}, {"seed": -(2**31)-1}, {"workers": -1}, {"workers": 2**31}])
def test_invalid_solver_arguments(kwargs):
    with pytest.raises(ValueError):
        solver.solve(None, **kwargs)


def test_searches_share_budget_only_after_infeasibility(monkeypatch):
    calls = []

    def attempt(cfg, limit, workers, seed, relax):
        calls.append((limit, relax))
        if relax:
            return SolveResult("FEASIBLE", {}, 1, first_solution_seconds=0.25)
        return SolveResult("INFEASIBLE", None, 2)

    monkeypatch.setattr(solver, "_solve_once", attempt)
    times = iter([1.0, 5.0])
    monkeypatch.setattr(solver, "time", type("Clock", (), {"monotonic": lambda: next(times)}))
    result = solver.solve(None, time_limit=5)
    assert calls == [(5, False), (3, True)]
    assert result.first_solution_seconds == 2.25
    assert result.seconds == 4
    assert result.relaxed and "参考案" in result.notes[0]


@pytest.mark.parametrize("status,seconds,strict", [
    ("INFEASIBLE", 5, False), ("INFEASIBLE", 1, True), ("UNKNOWN", 1, False), ("MODEL_INVALID", 1, False),
])
def test_no_fallback_on_timeout_invalid_or_strict(monkeypatch, status, seconds, strict):
    def attempt(*args, relax):
        assert not relax
        return SolveResult(status, None, seconds)

    monkeypatch.setattr(solver, "_solve_once", attempt)
    result = solver.solve(None, time_limit=5, relax_on_infeasible=not strict)
    assert result.status == status and not result.relaxed and result.roster is None
    if status == "UNKNOWN":
        assert "未確定" in result.notes[0]


@pytest.mark.parametrize("status,code", [("UNKNOWN", 2), ("FEASIBLE", 1)])
def test_strict_never_replaces_previous_reports_on_failure(tmp_path, monkeypatch, status, code):
    def solve(cfg, **kwargs):
        assert kwargs["relax_on_infeasible"] is False
        return SolveResult(status, blank_roster(cfg) if code == 1 else None, 1)

    monkeypatch.setattr(solver, "solve", solve)
    out = tmp_path / "result.json"
    out.write_bytes(b"previous")
    assert main(["solve", str(DEMO), "--strict", "-o", str(tmp_path)]) == code
    assert list(tmp_path.iterdir()) == [out]
    assert out.read_bytes() == b"previous"


def test_relaxation_label_survives_cli_export(tmp_path, monkeypatch):
    def solve(cfg, **kwargs):
        return SolveResult("FEASIBLE", blank_roster(cfg), 1, relaxed=True, notes=["参考案"])

    monkeypatch.setattr(solver, "solve", solve)
    assert main(["solve", str(DEMO), "-o", str(tmp_path)]) == 1
    assert (tmp_path / "report.txt").read_text(encoding="utf-8").startswith("注意: 参考案")
    meta = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))
    assert meta["relaxed"] and not meta["strict"] and meta["notes"] == ["参考案"]


@pytest.fixture
def server():
    with make_server(DEMO, 0) as srv:
        thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{srv.server_port}"
        finally:
            srv.shutdown()
            thread.join(timeout=2)


def test_download_belongs_to_one_result_and_server(server):
    data = base64.b64encode((DEMO.parent / "handmade_roster.xlsx").read_bytes()).decode()
    body = json.dumps({"name": "example.xlsx", "data": data}).encode()
    with urlopen(server + "/check", data=body, timeout=5) as response:
        assert response.headers["Cache-Control"] == "no-store"
        link = json.load(response)["download"]
    with make_server(CARE, 0), urlopen(server + "/info", timeout=5) as response:
        assert json.load(response)["staff"] == 22
    with urlopen(server + link, timeout=5) as response:
        assert response.read(2) == b"PK"
    with urlopen(server + "/check", data=body, timeout=5) as response:
        assert json.load(response)["download"] != link
    with pytest.raises(HTTPError) as error:
        urlopen(server + link, timeout=5)
    assert error.value.code == 410


def test_web_strict_timeout_is_actionable(server, monkeypatch):
    def solve(cfg, **kwargs):
        assert kwargs["relax_on_infeasible"] is False
        return SolveResult("UNKNOWN", None, 15, notes=["時間を延ばす"])

    monkeypatch.setattr(solver, "solve", solve)
    with urlopen(server + "/solve", data=b'{"strict":true}', timeout=5) as reply:
        result = json.load(reply)
    assert "時間を延ばす" in result["error"] and "download" not in result


@pytest.mark.parametrize("body", [b"{", b"[]", b"{}", b'{"name":"input.csv","data":"!"}'])
def test_web_input_errors_are_readable(server, body):
    with pytest.raises(HTTPError) as error:
        urlopen(server + "/check", data=body, timeout=5)
    assert error.value.code == 400 and json.load(error.value)["error"]


def test_required_coverage_exceeds_personal_caps():
    cfg = load_config(CARE)
    cap = next(rule for rule in cfg.rules if rule["id"] == "fac-nights")
    cap["max"] = 3
    result = solver.solve(cfg, time_limit=2, relax_on_infeasible=False)
    assert result.status == "INFEASIBLE" and result.roster is None
    assert "延べ28人" in result.notes[0] and "延べ18人" in result.notes[0]
    assert not solver.build(cfg, relax_hard=True).shortages
    cap["level"] = "soft"
    assert not solver.build(cfg).shortages


def test_partial_caps_do_not_prove_a_shortage():
    cfg = load_config(CARE)
    cap = next(rule for rule in cfg.rules if rule["id"] == "fac-nights")
    cap["max"] = 1
    builder = solver._Builder(cfg)
    assert builder.capacity(cfg.staff, ["夜", "日"]) >= cfg.ndays * 6
    night = next(row for row in cfg.coverage if row["shift"] == "夜")
    night["level"] = "soft"
    assert not solver.build(cfg).shortages


def test_only_hard_unavailable_dates_reduce_the_bound():
    cfg = load_config(CARE)
    block = next(rule for rule in cfg.rules if rule["id"] == "fac-newbie")
    block["dates"] = ["2027-02-03"]
    cap = next(rule for rule in cfg.rules if rule["id"] == "fac-nights")
    cap["level"] = "soft"
    builder = solver._Builder(cfg)
    assert builder.capacity(cfg.staff, ["夜"]) == 7 * cfg.ndays - 1
    block["level"] = "soft"
    assert builder.capacity(cfg.staff, ["夜"]) == 7 * cfg.ndays
