"""Validate reports before publishing, including errors during the last rename."""

import csv
from pathlib import Path

import pytest
from openpyxl import load_workbook

from kinmu.cli import main
from kinmu.delivery import staged_reports
from kinmu.io_excel import read_roster, write_xlsx
from kinmu.web import _payload

from .conftest import DEMO

BASE = DEMO.parent / "base_roster.csv"


@pytest.mark.parametrize("bad", ["", "未登録"])
def test_invalid_code_does_not_generate_totals(tmp_path, capsys, demo_cfg, bad):
    path = tmp_path / "input.csv"
    with BASE.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.reader(source))
    rows[1][2] = bad
    with path.open("w", encoding="utf-8-sig", newline="") as output:
        csv.writer(output).writerows(rows)
    out = tmp_path / "out.xlsx"
    out.write_bytes(b"previous")
    assert main(["check", str(DEMO), str(path), "-o", str(out)]) == 2
    assert "未定義" in capsys.readouterr().err
    assert out.read_bytes() == b"previous"
    with pytest.raises(ValueError, match="勤務記号"):
        _payload(demo_cfg, read_roster(demo_cfg, path)[0])


@pytest.mark.parametrize("alias", ["input", "hardlink", "duplicate"])
def test_aliases_rejected_before_writing(tmp_path, alias):
    src = tmp_path / "input.csv"
    src.write_bytes(BASE.read_bytes())
    out = tmp_path / "result.xlsx"
    if alias == "hardlink":
        try:
            out.hardlink_to(src)
        except OSError:
            pytest.skip("Hard links unavailable")
    if alias == "input":
        out = src
    result = out if alias == "duplicate" else tmp_path / "results.json"
    assert main(["check", str(DEMO), str(src), "-o", str(out), "--json", str(result)]) == 2
    assert src.read_bytes() == BASE.read_bytes()
    assert not result.exists()


def test_rollback_after_one_new_and_one_updated_file(tmp_path, monkeypatch):
    a, b, c = (tmp_path / name for name in ("a.xlsx", "b.txt", "c.json"))
    a.write_bytes(b"previous")
    original = Path.replace

    def fail_last(source, target):
        if target == c:
            raise PermissionError("locked")
        return original(source, target)

    monkeypatch.setattr(Path, "replace", fail_last)
    with pytest.raises(PermissionError, match="locked"), staged_reports([a, b, c], []) as files:
        for path in files.values():
            path.write_bytes(b"revised")
    assert a.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [a]


def test_workbook_staff_text_remains_literal(demo_cfg, tmp_path):
    roster, _ = read_roster(demo_cfg, BASE)
    demo_cfg.staff[0].name = "=1+1"
    demo_cfg.staff[1].name = "#N/A"
    out = tmp_path / "report.xlsx"
    write_xlsx(demo_cfg, roster, out)
    book = load_workbook(out)
    try:
        for index, value in enumerate(("=1+1", "#N/A"), start=4):
            cell = book["勤務表"].cell(index, 2)
            assert (cell.data_type, cell.value) == ("s", value)
    finally:
        book.close()
