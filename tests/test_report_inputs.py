"""File delivery checks with one synthetic row and no solver search."""

import csv
import json
from io import BytesIO

import pytest
from openpyxl import load_workbook

from kinmu.cli import main


@pytest.fixture
def inputs(tmp_path):
    preset = tmp_path / "policies" / "result.json"
    preset.parent.mkdir()
    preset.write_text('{"rules": []}', encoding="utf-8")
    ward = tmp_path / "ward.yaml"
    ward.write_text(json.dumps({
        "month": "2027-02", "include": ["policies/result.json"],
        "shifts": [
            {"code": "Z", "kind": "off"},
            {"code": "D", "start": "09:00", "end": "17:00"},
        ],
        "staff": [{"id": "S1", "name": "Example"}],
    }), encoding="utf-8")
    roster = tmp_path / "input.csv"
    with roster.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["ID", "Name", *range(1, 29)])
        writer.writerow(["S1", "Example", *(["Z"] * 28)])
    return ward, roster, preset


@pytest.mark.parametrize("alias", ["direct", "hardlink", "parent"])
def test_check_cannot_replace_an_included_preset(inputs, tmp_path, alias, capsys):
    ward, roster, preset = inputs
    target = preset
    if alias == "hardlink":
        target = tmp_path / "linked.json"
        try:
            target.hardlink_to(preset)
        except OSError:
            pytest.skip("Hard links unavailable")
    if alias == "parent":
        target = preset.parent / "new" / ".." / preset.name
    out = tmp_path / "report.xlsx"
    out.write_bytes(b"previous")
    before = preset.read_bytes()
    assert main(["check", str(ward), str(roster), "-o", str(out), "--json", str(target)]) == 2
    assert "入力と各出力" in capsys.readouterr().err
    assert preset.read_bytes() == before
    assert out.read_bytes() == b"previous"
    if alias == "hardlink":
        assert target.samefile(preset)


def test_solve_rejects_a_preset_collision_before_search(inputs, capsys):
    ward, _, preset = inputs
    before = preset.read_bytes()
    assert main(["solve", str(ward), "-o", str(preset.parent)]) == 2
    error = capsys.readouterr().err
    assert "入力と各出力" in error and "勤務表を作成中" not in error
    assert preset.read_bytes() == before
    assert list(preset.parent.iterdir()) == [preset]


@pytest.mark.parametrize("excel,report", [
    ("out.csv", "out.json"), ("out.xlsm", "out.json"), ("out.xlsx", "result.xlsx"),
])
def test_mismatched_extensions_preserve_both_reports(inputs, tmp_path, excel, report):
    ward, roster, _ = inputs
    out, result = tmp_path / excel, tmp_path / report
    out.write_bytes(b"previous spreadsheet")
    result.write_bytes(b"previous report")
    assert main(["check", str(ward), str(roster), "-o", str(out), "--json", str(result)]) == 2
    assert out.read_bytes() == b"previous spreadsheet"
    assert result.read_bytes() == b"previous report"


@pytest.mark.parametrize("excel,report", [("report.XLSX", "report.JSON"), ("book", "result")])
def test_valid_paths_write_readable_reports(inputs, tmp_path, excel, report):
    ward, roster, preset = inputs
    out, result = tmp_path / excel, tmp_path / report
    original = preset.read_bytes()
    assert main(["check", str(ward), str(roster), "-o", str(out), "--json", str(result)]) == 0
    assert json.loads(result.read_text(encoding="utf-8")) == []
    book = load_workbook(BytesIO(out.read_bytes()), read_only=True)
    try:
        assert "勤務表" in book.sheetnames
    finally:
        book.close()
    assert preset.read_bytes() == original
