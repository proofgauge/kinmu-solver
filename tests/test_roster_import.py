"""Import failures must precede any report or export."""
import csv
from datetime import datetime

import pytest
from openpyxl import load_workbook

from kinmu.cli import main
from kinmu.io_excel import read_roster, write_xlsx

from .conftest import DEMO

BASE = DEMO.parent / "base_roster.csv"


@pytest.fixture
def rows():
    with BASE.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.reader(stream))


def save(tmp_path, rows):
    path = tmp_path / "input.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        csv.writer(stream).writerows(rows)
    return path


@pytest.mark.parametrize("bad", ["2026-01-01", "2027-10-01", "2/1", "2027/0/1", "0", "32日"])
def test_foreign_or_invalid_date(demo_cfg, rows, tmp_path, bad):
    rows[0][2] = bad
    with pytest.raises(ValueError, match="1行3列.*対象外"):
        read_roster(demo_cfg, save(tmp_path, rows))


def test_order_and_spelling_are_independent(demo_cfg, rows, tmp_path):
    rows[0][2:7] = ["１日", "2", "1/3", "2027/1/4", "2027-01-05 00:00:00"]
    for row in rows:
        row[2:] = reversed(row[2:])
    assert read_roster(demo_cfg, save(tmp_path, rows)) == read_roster(demo_cfg, BASE)


@pytest.mark.parametrize("kind,reason", [
    ("date", "1日が重複"), ("row", "職員ID .*重複"), ("person", "一致しません"),
])
def test_ambiguous_rows_and_columns(demo_cfg, rows, tmp_path, kind, reason):
    if kind == "date":
        rows[0].append("1/1")
    elif kind == "row":
        rows.append(rows[1])
    else:
        rows[1][1] = rows[2][1]
    with pytest.raises(ValueError, match=reason):
        read_roster(demo_cfg, save(tmp_path, rows))


def test_duplicate_name_requires_id(demo_cfg, rows, tmp_path):
    demo_cfg.staff[1].name = demo_cfg.staff[0].name
    rows[2][1] = rows[1][1].replace(" ", "")
    assert len(read_roster(demo_cfg, save(tmp_path, rows))[0]) == len(demo_cfg.staff)
    rows[2][0] = ""
    with pytest.raises(ValueError, match="職員IDを併記"):
        read_roster(demo_cfg, save(tmp_path, rows))


def test_excel_date_cells_and_title(demo_cfg, tmp_path):
    path = tmp_path / "test.xlsx"
    roster, _ = read_roster(demo_cfg, BASE)
    write_xlsx(demo_cfg, roster, path)
    book = load_workbook(path)
    book["勤務表"]["C2"] = datetime(2027, 1, 1)
    book.save(path)
    assert read_roster(demo_cfg, path)[0] == roster
    book["勤務表"]["A1"] = "2026年1月 勤務表"
    book.save(path)
    book.close()
    with pytest.raises(ValueError, match="見出し"):
        read_roster(demo_cfg, path)


def test_cli_preserves_previous_result(rows, tmp_path, capsys):
    rows[0][2] = "2026-01-01"
    out = tmp_path / "checked.xlsx"
    out.write_bytes(b"previous")
    assert main(["check", str(DEMO), str(save(tmp_path, rows)), "-o", str(out)]) == 2
    assert "対象外" in capsys.readouterr().err
    assert out.read_bytes() == b"previous"
