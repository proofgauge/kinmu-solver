"""Excel / CSV input and output."""
from __future__ import annotations

import csv
import re
import unicodedata
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .checker import WD, Violation, check
from .model import Config
from .report import BASIS_JA, LEVEL_JA, fairness, rule_index

ROLE_FILL = {"day": "FFFFFF", "evening": "FCE4D6", "night": "DDEBF7", "long_night": "DDEBF7",
             "early": "FFF2CC", "late": "FFF2CC", "off": "E7E6E6", "leave": "E2EFDA", "ake": "EDEDED"}
THIN = Side(style="thin", color="BFBFBF")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _fill(hex_):
    return PatternFill("solid", start_color=hex_, end_color=hex_)


def write_xlsx(cfg: Config, roster, path, violations: list[Violation] | None = None, title="勤務表"):
    if violations is None:
        violations = check(cfg, roster)
    wb = Workbook()
    ws = wb.active
    ws.title = "勤務表"
    n = cfg.ndays
    ws.cell(1, 1, f"{cfg.ward}　{cfg.year}年{cfg.month}月 {title}").font = Font(bold=True, size=13)
    ws.cell(2, 1, "職員ID")
    ws.cell(2, 2, "氏名")
    ws.cell(3, 2, "曜日")
    for d in range(n):
        c = ws.cell(2, 3 + d, d + 1)
        w = ws.cell(3, 3 + d, WD[cfg.date(d).weekday()])
        for x in (c, w):
            x.alignment = Alignment(horizontal="center")
            if cfg.is_weekend(d):
                x.font = Font(color="C00000", bold=True)
    tally_codes = list(cfg.shifts)
    col0 = 3 + n
    heads = tally_codes + ["夜勤計", "土日祝勤務", "労働時間"]
    for k, h in enumerate(heads):
        ws.cell(2, col0 + k, h).font = Font(bold=True)
    bad = {}
    for v in violations:
        if v.staff and v.level == "hard":
            for d in v.days:
                bad[(v.staff, d)] = v.message
    nights = set(cfg.expand("@night"))
    from openpyxl.comments import Comment
    for r, st in enumerate(cfg.staff):
        row = 4 + r
        ws.cell(row, 1, st.id)
        ws.cell(row, 2, st.name)
        codes = roster[st.id]
        for d, code in enumerate(codes):
            c = ws.cell(row, 3 + d, code)
            c.alignment = Alignment(horizontal="center")
            c.border = BOX
            sh = cfg.shifts.get(code)
            if sh:
                c.fill = _fill(ROLE_FILL.get(sh.role, "FFFFFF"))
            if (st.name, d) in bad:
                c.font = Font(color="C00000", bold=True)
                c.comment = Comment(bad[(st.name, d)], "kinmu")
        for k, code in enumerate(tally_codes):
            ws.cell(row, col0 + k, sum(1 for x in codes if x == code))
        ws.cell(row, col0 + len(tally_codes), sum(1 for x in codes if x in nights))
        ws.cell(row, col0 + len(tally_codes) + 1, sum(1 for d, x in enumerate(codes) if cfg.is_weekend(d) and cfg.shifts[x].is_work))
        ws.cell(row, col0 + len(tally_codes) + 2, round(sum(cfg.shifts[x].work_minutes for x in codes) / 60, 1))
    base = 5 + len(cfg.staff)
    ws.cell(base, 2, "人数").font = Font(bold=True)
    for k, code in enumerate(cfg.work_codes):
        ws.cell(base + 1 + k, 2, code)
        for d in range(n):
            ws.cell(base + 1 + k, 3 + d, sum(1 for st in cfg.staff if roster[st.id][d] == code)).alignment = Alignment(horizontal="center")
    ws.column_dimensions["A"].width = 7
    ws.column_dimensions["B"].width = 13
    for d in range(n):
        ws.column_dimensions[get_column_letter(3 + d)].width = 3.6
    ws.freeze_panes = "C4"

    # violations sheet
    ri = rule_index(cfg)
    vs = wb.create_sheet("違反チェック")
    vs.append(["区分", "根拠の種類", "ルールID", "職員", "日付", "内容", "根拠（出典の箇所）"])
    for v in sorted(violations, key=lambda v: ({"hard": 0, "soft": 1, "info": 2}[v.level], v.rule_id)):
        r = ri.get(v.rule_id, {})
        b = r.get("basis", {}) if isinstance(r.get("basis"), dict) else {}
        vs.append([LEVEL_JA[v.level], BASIS_JA.get(v.basis, v.basis), v.rule_id, v.staff or "",
                   ",".join(cfg.date(d).strftime("%m/%d") for d in v.days), v.message, b.get("section", r.get("text", ""))])
    for col, w in zip("ABCDEFG", (6, 10, 26, 12, 14, 80, 50)):
        vs.column_dimensions[col].width = w
    if len(violations) == 0:
        vs.append(["", "", "", "", "", "違反は見つかりませんでした", ""])

    # fairness sheet
    f = fairness(cfg, roster)
    fs = wb.create_sheet("公平性")
    fs.append(["項目", "対象人数", "最少", "最多", "差", "平均", "標準偏差"])
    for g in f["groups"]:
        fs.append([g["label"], g["n"], g["min"], g["max"], g["spread"], g["mean"], g["stdev"]])
    fs.append([])
    fs.append(["希望の反映", f"{f['requests']['honored']}/{f['requests']['total']}"])
    if "night_hours_avg" in f:
        fs.append(["月平均夜勤時間数（この表のみ）", f["night_hours_avg"]["avg"], "基準", f["night_hours_avg"]["limit"]])
    fs.append([])
    fs.append(["職員", "雇用", "夜勤", "土日祝勤務", "土日連休(前後夜勤なし)", "労働時間", "希望反映"])
    for r in f["staff"]:
        fs.append([r["name"], r["employment"], r["nights"], r["weekend_work"], r["weekend_off_full"], r["hours"], f"{r['requests_ok']}/{r['requests']}"])
    fs.column_dimensions["A"].width = 28

    # rules sheet
    rs = wb.create_sheet("ルールと出典")
    rs.append(["ルールID", "種類", "区分", "根拠の種類", "箇所", "原文", "URL"])
    for r in cfg.rules:
        b = r.get("basis", {}) if isinstance(r.get("basis"), dict) else {}
        src = cfg.sources.get(b.get("source", ""), {})
        rs.append([r.get("id", ""), r["type"], LEVEL_JA.get("soft" if r["type"] == "fairness" else r.get("level", "hard")), BASIS_JA.get(b.get("kind", "facility")),
                   b.get("section", r.get("text", "")), b.get("quote", ""), src.get("url", "")])
    for col, w in zip("ABCDEFG", (26, 22, 6, 10, 50, 60, 50)):
        rs.column_dimensions[col].width = w
    # This workbook contains precomputed totals. Values such as staff labels
    # and source notes must never be interpreted as formulas or Excel errors.
    for sheet in wb:
        for row in sheet.iter_rows():
            for cell in row:
                if cell.data_type in {"f", "e"} and isinstance(cell.value, str):
                    cell.data_type = "s"
    wb.save(path)


def write_csv(cfg: Config, roster, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "name"] + [cfg.date(d).isoformat() for d in range(cfg.ndays)])
        for st in cfg.staff:
            w.writerow([st.id, st.name] + roster[st.id])


def _norm(x) -> str:
    if x is None:
        return ""
    s = unicodedata.normalize("NFKC", str(x)).strip()
    return re.sub(r"\s+", " ", s)


def _rows_from(path: Path):
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        wb = load_workbook(path, data_only=True)
        try:
            ws = wb["勤務表"] if "勤務表" in wb.sheetnames else wb.worksheets[0]
            return [[_norm(c) for c in row] for row in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
    with open(path, encoding="utf-8-sig") as fh:
        return [[_norm(c) for c in row] for row in csv.reader(fh)]


def _day(value: str, cfg: Config) -> tuple[int, int, int] | None:
    if re.fullmatch(r"\d{1,2}日?", value):
        return cfg.year, cfg.month, int(value.rstrip("日"))
    if match := re.fullmatch(r"(\d{1,2})/(\d{1,2})", value):
        return cfg.year, int(match[1]), int(match[2])
    if match := re.fullmatch(r"(\d{4})([-/])(\d{1,2})\2(\d{1,2})(?: 00:00:00)?", value):
        return int(match[1]), int(match[3]), int(match[4])
    return None


def _header(rows, cfg: Config) -> tuple[int, dict[int, int]]:
    for i, row in enumerate(rows[:15]):
        dates = [(col, date) for col, cell in enumerate(row) if (date := _day(cell, cfg))]
        if len(dates) < cfg.ndays:
            continue
        columns = {}
        for col, (year, month, day) in dates:
            if (year, month) != (cfg.year, cfg.month) or not 1 <= day <= cfg.ndays:
                raise ValueError(f"{i+1}行{col+1}列の「{row[col]}」は{cfg.year}年{cfg.month}月の対象外です")
            if day in columns:
                raise ValueError(f"{i+1}行の{day}日が重複しています（{columns[day]+1}列と{col+1}列）")
            columns[day] = col
        # A sheet produced by write_xlsx has plain day numbers and a dated title in A1.
        if i == 1 and rows[0] and (match := re.search(r"(\d{4})年(\d{1,2})月", rows[0][0])):
            if (int(match[1]), int(match[2])) != (cfg.year, cfg.month):
                raise ValueError(f"見出しの{match[0]}は{cfg.year}年{cfg.month}月の対象外です")
        return i, columns
    raise ValueError("日付（1〜末日）の見出し行が見つかりません")


def _staff_index(cfg: Config) -> dict[str, set[str]]:
    keys: dict[str, set[str]] = {}
    for st in cfg.staff:
        for label in (_norm(st.id), _norm(st.name).replace(" ", "")):
            if label:
                keys.setdefault(label, set()).add(st.id)
    return keys


def _staff_id(cells, keys, number):
    candidates = None
    for cell in cells:
        matches = keys.get(cell, set()) | keys.get(cell.replace(" ", ""), set())
        if matches:
            candidates = matches if candidates is None else candidates & matches
    if candidates is None:
        return None
    if not candidates:
        raise ValueError(f"{number}行の職員IDと氏名が一致しません")
    if len(candidates) > 1:
        raise ValueError(f"{number}行の職員を特定できません。職員IDを併記してください")
    return next(iter(candidates))


def read_roster(cfg: Config, path) -> tuple[dict[str, list[str]], list[str]]:
    """Read a roster grid from xlsx/CSV made by any tool.

    Finds the header row whose cells contain day numbers 1..N (or ISO dates) and
    matches staff rows by ID or name. Code aliases come from `aliases:` in the
    config (e.g. 日勤: 日). Returns (roster, warnings).
    """
    rows = _rows_from(Path(path))
    n = cfg.ndays
    aliases = {_norm(k): v for k, v in (cfg.raw.get("aliases") or {}).items()}
    for code, sh in cfg.shifts.items():
        aliases.setdefault(_norm(sh.name), code)
    header_i, daycol = _header(rows, cfg)
    keys = _staff_index(cfg)
    roster, warns = {}, []
    first_day_col = min(daycol.values())
    for number, row in enumerate(rows[header_i + 1:], header_i + 2):
        sid = _staff_id(row[:first_day_col], keys, number)
        if sid is None:
            continue
        if sid in roster:
            raise ValueError(f"{number}行の職員ID {sid} が重複しています")
        codes = []
        for d in range(1, n + 1):
            j = daycol[d]
            raw = row[j] if j < len(row) else ""
            code = aliases.get(raw, raw)
            if code == "":
                warns.append(f"{sid} {d}日: 空欄")
            codes.append(code)
        roster[sid] = codes
    missing = [st.name for st in cfg.staff if st.id not in roster]
    if missing:
        warns.append("勤務表に見つからない職員: " + "、".join(missing))
    return roster, warns
