"""Config loading and the time model.

Every shift has a start and end clock time relative to the date it is written on.
Times may go past 24:00 ("25:00" = 1:00 next day). If end <= start the shift
ends the next day. All rest-interval and calendar-day logic is derived from
these times, so the same rules work for 2-shift, 3-shift and care-home patterns.
"""
from __future__ import annotations

import calendar
import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DAY = 1440  # minutes


def parse_hhmm(s: str) -> int:
    s = str(s).strip()
    h, m = s.split(":")
    return int(h) * 60 + int(m)


@dataclass
class Shift:
    code: str
    name: str
    kind: str  # "work" or "off"
    start: int = 0  # minutes from 0:00 of the written date
    end: int = 0
    break_minutes: int = 0
    role: str = "other"  # day / evening / night / long_night / early / late / off / ake / leave
    night: bool = False  # overlaps 22:00-05:00 (computed if not given)
    assignable: bool = True  # solver may place it freely (False = only via requests)
    counts_as_day_off: bool = True  # for off codes: counts toward 公休数

    @property
    def is_work(self) -> bool:
        return self.kind == "work"

    @property
    def span(self) -> int:
        return self.end - self.start

    @property
    def work_minutes(self) -> int:
        return max(0, self.span - self.break_minutes) if self.is_work else 0

    def minutes_in_window(self, w_start: int, w_end: int) -> int:
        """Minutes of this shift inside a daily window [w_start, w_end) (window may wrap)."""
        if not self.is_work:
            return 0
        if w_end <= w_start:
            w_end += DAY
        total = 0
        for k in (-1, 0, 1, 2):
            a, b = w_start + k * DAY, w_end + k * DAY
            total += max(0, min(self.end, b) - max(self.start, a))
        return total


@dataclass
class Staff:
    id: str
    name: str
    employment: str = "常勤"
    skills: list[str] = field(default_factory=list)
    allowed: list[str] | None = None
    requests: list[dict] = field(default_factory=list)
    prev_tail: list[str] = field(default_factory=list)  # last days of previous month


@dataclass
class Config:
    ward: str
    year: int
    month: int
    shifts: dict[str, Shift]
    staff: list[Staff]
    coverage: list[dict]
    rules: list[dict]
    holidays: set[dt.date]
    sources: dict[str, dict]
    raw: dict
    include_files: tuple[Path, ...] = field(default=(), repr=False, compare=False)

    # ---- calendar
    @property
    def ndays(self) -> int:
        return calendar.monthrange(self.year, self.month)[1]

    def date(self, d: int) -> dt.date:
        return dt.date(self.year, self.month, d + 1)

    def is_weekend(self, d: int) -> bool:
        x = self.date(d)
        return x.weekday() >= 5 or x in self.holidays

    def day_type(self, d: int) -> str:
        x = self.date(d)
        if x in self.holidays:
            return "holiday"
        return {5: "saturday", 6: "sunday"}.get(x.weekday(), "weekday")

    # ---- codes
    @property
    def work_codes(self) -> list[str]:
        return [c for c, s in self.shifts.items() if s.is_work]

    @property
    def off_codes(self) -> list[str]:
        return [c for c, s in self.shifts.items() if not s.is_work]

    def expand(self, items) -> list[str]:
        """Expand code lists. '@night' = all night shifts, '@work', '@off', '@role:<r>'."""
        if items is None:
            return []
        if isinstance(items, str):
            items = [items]
        out: list[str] = []
        for it in items:
            if it == "@night":
                out += [c for c, s in self.shifts.items() if s.is_work and s.night]
            elif it == "@work":
                out += self.work_codes
            elif it == "@off":
                out += self.off_codes
            elif it == "@day_off":
                out += [c for c, s in self.shifts.items() if not s.is_work and s.counts_as_day_off]
            elif isinstance(it, str) and it.startswith("@role:"):
                r = it.split(":", 1)[1]
                out += [c for c, s in self.shifts.items() if s.role == r]
            else:
                if it not in self.shifts:
                    raise ValueError(f"未定義の勤務記号です: {it}")
                out.append(it)
        seen = []
        for c in out:
            if c not in seen:
                seen.append(c)
        return seen

    def select_staff(self, sel: dict | None) -> list[Staff]:
        if not sel:
            return list(self.staff)
        res = []
        for s in self.staff:
            ok = True
            if "staff" in sel and s.id not in sel["staff"] and s.name not in sel["staff"]:
                ok = False
            if "skills_any" in sel and not set(sel["skills_any"]) & set(s.skills):
                ok = False
            if "skills_none" in sel and set(sel["skills_none"]) & set(s.skills):
                ok = False
            if "employment" in sel and s.employment not in sel["employment"]:
                ok = False
            if "staff_exclude" in sel and (s.id in sel["staff_exclude"] or s.name in sel["staff_exclude"]):
                ok = False
            if ok:
                res.append(s)
        return res

    def staff_by_key(self, key: str) -> Staff:
        for s in self.staff:
            if s.id == key or s.name == key:
                return s
        raise KeyError(key)

    def allowed_codes(self, st: Staff) -> list[str]:
        if st.allowed:
            base = self.expand(st.allowed)
            # off codes are always allowed
            return [c for c in self.shifts if c in base or not self.shifts[c].is_work]
        return list(self.shifts)


def _night_flag(start: int, end: int) -> bool:
    # JNA guideline: a shift that touches 22:00-05:00 is a 夜勤.
    probe = Shift("x", "x", "work", start, end)
    return probe.minutes_in_window(22 * 60, 5 * 60) > 0


def load_holidays(raw: dict) -> set[dt.date]:
    out = set()
    for h in raw.get("holidays", []) or []:
        out.add(dt.date.fromisoformat(str(h)))
    return out


def build_config(raw: dict, base_dir: Path | None = None) -> Config:
    # includes: preset rule files
    rules: list[dict] = []
    sources: dict[str, dict] = {}
    include_files = []
    for inc in raw.get("include", []) or []:
        p = Path(inc)
        if not p.is_absolute():
            cand = (base_dir or Path.cwd()) / p
            p = cand if cand.exists() else Path(__file__).parent / "presets" / p.name
        # Remember the file actually read, including the bundled preset fallback.
        include_files.append(p.resolve(strict=True))
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        sources.update(data.get("sources", {}) or {})
        rules += data.get("rules", []) or []
    sources.update(raw.get("sources", {}) or {})
    user_rules = raw.get("rules", []) or []
    seen: set[str] = set()
    for r in user_rules:
        if r.get("id") in seen:
            raise ValueError(f"ward の rules に同じ id「{r['id']}」が2つあります。組み込みルール以外の設定変更は、元のルールを直接書き換えてください（追記すると両方が有効になります）")
        seen.add(r.get("id"))
    by_id = {r["id"]: r for r in user_rules if "id" in r}
    used: set[str] = set()
    merged: list[dict] = []
    for r in rules:
        o = by_id.get(r.get("id"))
        if o is not None:
            used.add(r["id"])
            if o.get("disabled"):
                continue
            r = {**r, **o}
        merged.append(r)
    for r in user_rules:
        if r.get("id") in used or r.get("disabled"):
            continue
        merged.append(r)

    shifts: dict[str, Shift] = {}
    for s in raw["shifts"]:
        kind = s.get("kind", "work")
        if kind == "work":
            st, en = parse_hhmm(s["start"]), parse_hhmm(s["end"])
            if en <= st:
                en += DAY
            night = s.get("night")
            if night is None:
                night = _night_flag(st, en)
            shifts[s["code"]] = Shift(
                s["code"], s.get("name", s["code"]), "work", st, en,
                int(s.get("break_minutes", 0)), s.get("role", "other"), bool(night), True, False,
            )
        else:
            shifts[s["code"]] = Shift(
                s["code"], s.get("name", s["code"]), "off", role=s.get("role", "off"),
                assignable=s.get("assignable", True),
                counts_as_day_off=s.get("counts_as_day_off", True),
            )
    staff = []
    for p in raw["staff"]:
        staff.append(Staff(
            id=str(p["id"]), name=p.get("name", str(p["id"])), employment=p.get("employment", "常勤"),
            skills=list(p.get("skills", []) or []), allowed=p.get("allowed_shifts"),
            requests=list(p.get("requests", []) or []), prev_tail=list(p.get("prev_month_tail", []) or []),
        ))
    y, m = map(int, str(raw["month"]).split("-"))
    return Config(
        ward=raw.get("ward", "病棟"), year=y, month=m, shifts=shifts, staff=staff,
        coverage=raw.get("coverage", []) or [], rules=merged, holidays=load_holidays(raw),
        sources=sources, raw=raw, include_files=tuple(include_files),
    )


def load_config(path: str | Path) -> Config:
    path = Path(path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return build_config(raw, path.parent)


def request_date_index(cfg: Config, value: Any) -> int:
    d = value if isinstance(value, dt.date) else dt.date.fromisoformat(str(value))
    if (d.year, d.month) != (cfg.year, cfg.month):
        raise ValueError(f"希望日 {d} は対象月 {cfg.year}-{cfg.month:02d} の外です")
    return d.day - 1
