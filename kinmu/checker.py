"""Rule checker (A2). Pure Python, independent of the solver.

It evaluates any roster grid (from this tool, Excel, another product) against the
same rule YAML the solver uses. The solver's own output is re-checked with this
module, so the checker is the single source of truth.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .model import DAY, Config, Staff

WD = "月火水木金土日"


@dataclass
class Violation:
    rule_id: str
    level: str  # hard / soft / info
    message: str
    staff: str | None = None
    days: list[int] = field(default_factory=list)  # 0-based day index in month
    basis: str = ""  # law / guideline / reimbursement / facility

    def as_dict(self, cfg: Config) -> dict:
        return {
            "rule_id": self.rule_id, "level": self.level, "basis": self.basis,
            "staff": self.staff, "dates": [cfg.date(d).isoformat() for d in self.days],
            "message": self.message,
        }


def dlabel(cfg: Config, d: int) -> str:
    x = cfg.date(d)
    return f"{x.month}/{x.day}({WD[x.weekday()]})"


# 連続の数え方（max_consecutive / rest_after_block の chain_mode）
CHAIN_MODES = ("adjacent_nights", "through_ake", "either")
DEFAULT_CHAIN_MODE = "either"
REVERSE_SCOPES = ("adjacent_days", "within_reset")
DEFAULT_REVERSE_SCOPE = "adjacent_days"
WEEKEND_GUARDS = ("jna_faq", "calendar_days", "adjacent_labels")
DEFAULT_WEEKEND_GUARD = "jna_faq"


def night_span_of(sh, day_off: int, day: int):
    """(first_k, last_k) of night periods N_k touched by shift `sh` written on timeline day `day`."""
    a, b = day * DAY + sh.start, day * DAY + sh.end
    ks = [k for k in range(day - 2, day + 2)
          if a < k * DAY + 29 * 60 and b > k * DAY + 22 * 60]
    return (min(ks), max(ks)) if ks else None


def link_static(sa, sb, k: int, mode: str) -> bool:
    """Shift sa on day 0 and shift sb on day k (k>=1): consecutive by the 'adjacent' criterion?

    adjacent_nights: both are night shifts and the night periods they touch are adjacent
    (or the same); two non-night shifts are consecutive only on consecutive days.
    through_ake mode links directly adjacent days (k == 1) here and ake-separated ones in Timeline.linked.
    """
    if sa is None or sb is None:
        return False
    if mode in ("through_ake",):
        return k == 1
    if sa.night and sb.night:
        na, nb = night_span_of(sa, 0, 0), night_span_of(sb, 0, k)
        return na is not None and nb is not None and nb[0] - na[1] <= 1
    return k == 1


class Timeline:
    """One staff member's codes including the previous-month tail."""

    def __init__(self, cfg: Config, st: Staff, codes: list[str]):
        self.cfg, self.st = cfg, st
        self.tail = list(st.prev_tail)
        self.off = len(self.tail)
        self.seq = self.tail + list(codes)

    def month_day(self, i: int) -> int:
        return i - self.off

    def sh(self, i: int):
        return self.cfg.shifts.get(self.seq[i])

    def is_work(self, i: int) -> bool:
        s = self.sh(i)
        return bool(s and s.is_work)

    def interval(self, i: int):
        s = self.sh(i)
        return (i * DAY + s.start, i * DAY + s.end)

    def free_day(self, i: int) -> bool:
        """暦日 (0:00-24:00) completely free of work."""
        a, b = i * DAY, (i + 1) * DAY
        for j in (i - 1, i):
            if 0 <= j < len(self.seq) and self.is_work(j):
                s, e = self.interval(j)
                if s < b and e > a:
                    return False
        if i - 1 < 0 and self.off == 0:
            pass  # unknown previous day: assume free
        return True

    # ---- 夜勤の連続（基準4）の数え方 -------------------------------------------------
    # 夜の区間 N_k = k日 22:00 〜 翌 5:00（JNA ガイドラインの「夜勤」= この時間帯にかかる勤務）。
    def night_span(self, i: int):
        """(first, last) index k of the night periods N_k that the work shift on day i touches, or None."""
        s = self.sh(i)
        if not (s and s.is_work):
            return None
        return night_span_of(s, 0, i)

    def linked(self, a: int, b: int, mode: str) -> bool:
        """Are the same-group shifts on timeline days a < b consecutive under `mode`?"""
        return link_static(self.sh(a), self.sh(b), b - a, mode) or (
            mode in ("through_ake", "either") and b - a >= 2 and all(self._is_ake(q) for q in range(a + 1, b)))

    def _is_ake(self, q: int) -> bool:
        s = self.sh(q)
        return bool(s and not s.is_work and s.role == "ake")

    def chains(self, codes: set[str], mode: str = DEFAULT_CHAIN_MODE) -> list[list[int]]:
        """Chains of shifts in `codes`; consecutiveness depends on `mode` (see CHAIN_MODES)."""
        idx = [i for i, c in enumerate(self.seq) if c in codes]
        out: list[list[int]] = []
        for i in idx:
            if out and self.linked(out[-1][-1], i, mode):
                out[-1].append(i)
            else:
                out.append([i])
        return out


def _levels(rule: dict) -> str:
    return rule.get("level", "hard")


def check(cfg: Config, roster: dict[str, list[str]]) -> list[Violation]:
    out: list[Violation] = []
    tls = {st.id: Timeline(cfg, st, roster[st.id]) for st in cfg.staff if st.id in roster}

    # ---- structural: unknown codes, allowed shifts
    for st in cfg.staff:
        if st.id not in roster:
            out.append(Violation("structure", "hard", f"{st.name}: 勤務表に行がありません", st.name))
            continue
        allowed = set(cfg.allowed_codes(st))
        for d, c in enumerate(roster[st.id]):
            if c not in cfg.shifts:
                out.append(Violation("structure", "hard", f"{st.name} {dlabel(cfg, d)}: 未定義の勤務記号「{c}」", st.name, [d]))
            elif c not in allowed:
                out.append(Violation("allowed_shifts", "hard",
                                     f"{st.name} {dlabel(cfg, d)}: この職員には割り当てられない勤務「{c}」です", st.name, [d], "facility"))
    if any(v.rule_id == "structure" for v in out):
        return out

    # ---- requests (希望休など)
    for st in cfg.staff:
        for rq in st.requests:
            d = int(str(rq["date"]).split("-")[2]) - 1
            want = rq.get("codes") or [rq.get("code", "休")]
            want = cfg.expand(want)
            if roster[st.id][d] not in want:
                lvl = rq.get("level", "hard")
                out.append(Violation("requests", lvl,
                                     f"{st.name} {dlabel(cfg, d)}: 希望「{'/'.join(want)}」が反映されていません（実際は「{roster[st.id][d]}」）",
                                     st.name, [d], "facility"))

    # ---- coverage
    for cv in cfg.coverage:
        codes = cfg.expand(cv["shift"])
        for d in range(cfg.ndays):
            spec = cv.get(cfg.day_type(d)) or (cv.get("weekend") if cfg.is_weekend(d) else cv.get("weekday")) or cv.get("all")
            if not spec:
                continue
            pool = [st for st in cfg.select_staff(cv.get("applies_to"))]
            if cv.get("skill"):
                pool = [st for st in pool if cv["skill"] in st.skills]
            n = sum(1 for st in pool if roster[st.id][d] in codes)
            what = f"「{'/'.join(codes)}」" + (f"の{cv['skill']}" if cv.get("skill") else "")
            if "min" in spec and n < spec["min"]:
                out.append(Violation(cv.get("id", "coverage"), cv.get("level", "hard"),
                                     f"{dlabel(cfg, d)}: {what}が{n}人（必要{spec['min']}人以上）", None, [d], "facility"))
            if "max" in spec and n > spec["max"]:
                out.append(Violation(cv.get("id", "coverage"), cv.get("level", "hard"),
                                     f"{dlabel(cfg, d)}: {what}が{n}人（上限{spec['max']}人）", None, [d], "facility"))

    for rule in cfg.rules:
        fn = CHECKS.get(rule["type"])
        if fn is None:
            out.append(Violation(rule.get("id", "?"), "info", f"未対応のルール種別: {rule['type']}"))
            continue
        for v in fn(cfg, rule, roster, tls):
            v.rule_id = rule.get("id", rule["type"])
            if v.level != "info":
                v.level = _levels(rule)
            v.basis = rule.get("basis", {}).get("kind", "facility") if isinstance(rule.get("basis"), dict) else "facility"
            out.append(v)
    return out


# ------------------------------------------------------------------ rule checks

def _targets(cfg, rule, tls):
    return [tls[s.id] for s in cfg.select_staff(rule.get("applies_to")) if s.id in tls]


def c_min_rest(cfg, rule, roster, tls):
    need = rule["hours"] * 60
    for tl in _targets(cfg, rule, tls):
        works = [i for i in range(len(tl.seq)) if tl.is_work(i)]
        for a, b in zip(works, works[1:]):
            if tl.month_day(b) < 0:
                continue
            gap = tl.interval(b)[0] - tl.interval(a)[1]
            if gap < need:
                days = [x for x in (tl.month_day(a), tl.month_day(b)) if x >= 0]
                g = f"{gap // 60}時間{gap % 60:02d}分" if gap >= 0 else "重複"
                yield Violation("", "", f"{tl.st.name} {_lab(cfg, tl, a)}「{tl.seq[a]}」→{_lab(cfg, tl, b)}「{tl.seq[b]}」の勤務間隔が{g}（{rule['hours']}時間以上が必要）", tl.st.name, days)


def _lab(cfg, tl, i):
    d = tl.month_day(i)
    return dlabel(cfg, d) if d >= 0 else f"前月末{-d}日前"


def c_max_consec_work(cfg, rule, roster, tls):
    lim = rule["days"]
    for tl in _targets(cfg, rule, tls):
        run = []
        for i in range(len(tl.seq) + 1):
            if i < len(tl.seq) and tl.is_work(i):
                run.append(i)
                continue
            if len(run) > lim and tl.month_day(run[-1]) >= 0:
                yield Violation("", "", f"{tl.st.name} {_lab(cfg, tl, run[0])}〜{_lab(cfg, tl, run[-1])}: {len(run)}日連続勤務（{lim}日以内）",
                                tl.st.name, [tl.month_day(x) for x in run if tl.month_day(x) >= 0])
            run = []


def c_max_consecutive(cfg, rule, roster, tls):
    codes = set(cfg.expand(rule["shifts"]))
    lim = rule["count"]
    for tl in _targets(cfg, rule, tls):
        for ch in tl.chains(codes, rule.get("chain_mode", DEFAULT_CHAIN_MODE)):
            if len(ch) > lim and tl.month_day(ch[-1]) >= 0:
                yield Violation("", "", f"{tl.st.name} {_lab(cfg, tl, ch[0])}〜: 「{'/'.join(sorted(codes))}」が{len(ch)}回連続（{lim}回まで）",
                                tl.st.name, [tl.month_day(x) for x in ch if tl.month_day(x) >= 0])


def c_shift_count(cfg, rule, roster, tls):
    codes = set(cfg.expand(rule["shifts"]))
    for tl in _targets(cfg, rule, tls):
        n = sum(1 for c in roster[tl.st.id] if c in codes)
        if "max" in rule and n > rule["max"]:
            yield Violation("", "", f"{tl.st.name}: 「{'/'.join(sorted(codes))}」が月{n}回（上限{rule['max']}回）", tl.st.name)
        if "min" in rule and n < rule["min"]:
            yield Violation("", "", f"{tl.st.name}: 「{'/'.join(sorted(codes))}」が月{n}回（下限{rule['min']}回）", tl.st.name)


def c_rest_after_block(cfg, rule, roster, tls):
    codes = set(cfg.expand(rule["shifts"]))
    tol = rule.get("tolerance_minutes", 0)
    need = rule["hours"] * 60 - tol
    lo, hi = rule.get("min_block", 1), rule.get("max_block", 10**6)
    for tl in _targets(cfg, rule, tls):
        for ch in tl.chains(codes, rule.get("chain_mode", DEFAULT_CHAIN_MODE)):
            if not (lo <= len(ch) <= hi):
                continue
            last = ch[-1]
            nxt = next((j for j in range(last + 1, len(tl.seq)) if tl.is_work(j)), None)
            if nxt is None or tl.month_day(nxt) < 0:
                continue
            gap = tl.interval(nxt)[0] - tl.interval(last)[1]
            if gap < need:
                yield Violation("", "", f"{tl.st.name} {_lab(cfg, tl, last)}までの夜勤{len(ch)}回の後、{_lab(cfg, tl, nxt)}「{tl.seq[nxt]}」まで{gap // 60}時間{gap % 60:02d}分（{rule['hours']}時間以上" + (f"・許容{tol}分" if tol else "") + "）",
                                tl.st.name, [x for x in (tl.month_day(last), tl.month_day(nxt)) if x >= 0])


def weekends(cfg):
    return [d for d in range(cfg.ndays - 1) if cfg.date(d).weekday() == 5]


def weekend_window(guard: str, i: int) -> tuple[int, int]:
    """Timeline-minute window that must be free of work for a weekend whose Saturday is timeline day i."""
    if guard == "jna_faq":
        return i * DAY, (i + 2) * DAY + 5 * 60  # 土曜0:00〜月曜5:00（日曜の夜〜月曜早朝にかかる深夜勤も不可）
    return i * DAY, (i + 2) * DAY  # calendar_days / adjacent_labels: 土日の暦日0:00〜24:00


def weekend_ok(cfg, tl, d, guard=DEFAULT_WEEKEND_GUARD):
    i = d + tl.off
    lo, hi = weekend_window(guard, i)
    for j in range(max(0, i - 2), min(len(tl.seq), i + 4)):
        if tl.is_work(j):
            a, b = tl.interval(j)
            if a < hi and b > lo:
                return False
    if guard == "adjacent_labels":
        for j in (i - 1, i + 2):
            if 0 <= j < len(tl.seq) and tl.is_work(j) and tl.sh(j).night:
                return False
    return True


GUARD_TEXT = {"jna_faq": "（土曜0:00〜月曜5:00に勤務なし）", "calendar_days": "（土日の暦日に勤務なし）",
              "adjacent_labels": "（土日の暦日に勤務なし＋金曜・月曜に夜勤なし）"}


def c_weekend_off(cfg, rule, roster, tls):
    need = rule.get("min", 1)
    guard = rule.get("guard", DEFAULT_WEEKEND_GUARD)
    for tl in _targets(cfg, rule, tls):
        n = sum(1 for d in weekends(cfg) if weekend_ok(cfg, tl, d, guard))
        if n < need:
            yield Violation("", "", f"{tl.st.name}: 土日とも休み{GUARD_TEXT[guard]}が{n}回（月{need}回以上）", tl.st.name)


def c_legal_holidays(cfg, rule, roster, tls):
    import datetime as dt
    mode = rule.get("mode", "4weeks")
    if mode == "weekly":
        period, need = 7, rule.get("min", 1)
        ws = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"].index(rule["week_start"])
        first = cfg.date(0)
        anchor = first - dt.timedelta(days=(first.weekday() - ws) % 7)
    else:
        period, need = 28, rule.get("min", 4)
        anchor = dt.date.fromisoformat(str(rule["start_date"])) if rule.get("start_date") else cfg.date(0)
    m0 = cfg.date(0)
    for tl in _targets(cfg, rule, tls):
        start = anchor
        while start > m0 - dt.timedelta(days=period - 1):
            start -= dt.timedelta(days=period)
        while start <= cfg.date(cfg.ndays - 1):
            ds = [(start - m0).days + k for k in range(period)]
            idx = [d + tl.off for d in ds]
            if idx[0] >= 0 and ds[-1] < cfg.ndays:
                free = sum(1 for i in idx if tl.free_day(i) and not tl.is_work(i))
                if free < need:
                    a, b = ds[0], ds[-1]
                    la = dlabel(cfg, a) if a >= 0 else f"前月{-a}日前"
                    yield Violation("", "", f"{tl.st.name} {la}〜{dlabel(cfg, b)}の{period}日間で暦日の休日が{free}日（{need}日以上）。夜勤明け・準夜明けの日は暦日の休日に数えません",
                                    tl.st.name, [d for d in ds if d >= 0])
            start += dt.timedelta(days=period)


def _match(cfg, item, code):
    return code in cfg.expand(item)


def c_forbidden_sequence(cfg, rule, roster, tls):
    seq = rule["sequence"]
    k = len(seq)
    for tl in _targets(cfg, rule, tls):
        for i in range(len(tl.seq) - k + 1):
            if all(_match(cfg, seq[j], tl.seq[i + j]) for j in range(k)) and tl.month_day(i + k - 1) >= 0:
                yield Violation("", "", f"{tl.st.name} {_lab(cfg, tl, i)}〜: 禁止パターン「{'→'.join(tl.seq[i:i + k])}」", tl.st.name,
                                [tl.month_day(i + j) for j in range(k) if tl.month_day(i + j) >= 0])


def is_reverse(sa, sb) -> bool:
    """Start time of sb is earlier on the clock face than that of sa (circular difference in (-12h, 0))."""
    return (sb.start - sa.start) % DAY > DAY // 2


def c_reverse_rotation(cfg, rule, roster, tls):
    roles = set(rule.get("roles", ["day", "evening", "night"]))
    lim = rule.get("reset_hours", 48) * 60
    adjacent_only = rule.get("scope", DEFAULT_REVERSE_SCOPE) == "adjacent_days"
    for tl in _targets(cfg, rule, tls):
        last_work = None
        for j in range(len(tl.seq)):
            if not tl.is_work(j):
                continue
            if last_work is not None and not (adjacent_only and j - last_work != 1):
                i = last_work
                sa, sb = tl.sh(i), tl.sh(j)
                if sa.role in roles and sb.role in roles and tl.month_day(j) >= 0:
                    gap = tl.interval(j)[0] - tl.interval(i)[1]
                    if (adjacent_only or gap < lim) and is_reverse(sa, sb):
                        why = "連続する日" if adjacent_only else f"{rule.get('reset_hours', 48)}時間未満"
                        yield Violation("", "", f"{tl.st.name} {_lab(cfg, tl, i)}〜: 逆循環「{tl.seq[i]}→{tl.seq[j]}」（間隔{gap // 60}時間{gap % 60:02d}分・{why}）",
                                        tl.st.name, [x for x in (tl.month_day(i), tl.month_day(j)) if x >= 0])
            last_work = j


def c_next_day(cfg, rule, roster, tls):
    after = set(cfg.expand(rule["after"]))
    allowed = set(cfg.expand(rule["allowed"]))
    for tl in _targets(cfg, rule, tls):
        for i in range(len(tl.seq) - 1):
            if tl.seq[i] in after and tl.seq[i + 1] not in allowed and tl.month_day(i + 1) >= 0:
                yield Violation("", "", f"{tl.st.name} {_lab(cfg, tl, i)}「{tl.seq[i]}」の翌日が「{tl.seq[i + 1]}」（「{'/'.join(sorted(allowed))}」のみ可）",
                                tl.st.name, [x for x in (tl.month_day(i), tl.month_day(i + 1)) if x >= 0])


def c_pair_with(cfg, rule, roster, tls):
    codes = cfg.expand(rule["shifts"])
    need = rule.get("min", 1)
    for d in range(cfg.ndays):
        for c in codes:
            on = [st for st in cfg.staff if roster[st.id][d] == c]
            juniors = [st for st in on if rule["if_skill"] in st.skills]
            if not juniors:
                continue
            seniors = [st for st in on if rule["require_skill"] in st.skills and st not in juniors]
            if len(seniors) < need:
                yield Violation("", "", f"{dlabel(cfg, d)}「{c}」: {rule['if_skill']}（{'、'.join(s.name for s in juniors)}）がいるのに{rule['require_skill']}が{len(seniors)}人（{need}人以上）",
                                None, [d])


def c_skill_min(cfg, rule, roster, tls):
    codes = cfg.expand(rule["shifts"])
    for d in range(cfg.ndays):
        for c in codes:
            n = sum(1 for st in cfg.staff if roster[st.id][d] == c and rule["skill"] in st.skills)
            if n < rule["min"]:
                yield Violation("", "", f"{dlabel(cfg, d)}「{c}」: {rule['skill']}が{n}人（{rule['min']}人以上）", None, [d])


def c_not_together(cfg, rule, roster, tls):
    codes = cfg.expand(rule.get("shifts", "@work"))
    people = [cfg.staff_by_key(k) for k in rule["staff"]]
    for d in range(cfg.ndays):
        for c in codes:
            on = [p for p in people if roster[p.id][d] == c]
            if len(on) > 1:
                yield Violation("", "", f"{dlabel(cfg, d)}「{c}」: {'と'.join(p.name for p in on)}が同じ勤務", None, [d])


def legal_month_minutes(cfg) -> int:
    # 労基法32条の2: 1か月を平均して週40時間 -> 40 * 暦日数 / 7
    return math.floor(40 * 60 * cfg.ndays / 7)


def c_max_work_hours(cfg, rule, roster, tls):
    lim = legal_month_minutes(cfg) if rule.get("legal_variable_month") else int(rule["hours"] * 60)
    for tl in _targets(cfg, rule, tls):
        tot = sum(cfg.shifts[c].work_minutes for c in roster[tl.st.id])
        if tot > lim:
            yield Violation("", "", f"{tl.st.name}: 月の労働時間{tot / 60:.1f}時間（上限{lim / 60:.1f}時間）", tl.st.name)


def c_days_off(cfg, rule, roster, tls):
    codes = set(cfg.expand(rule.get("codes", "@day_off")))
    for tl in _targets(cfg, rule, tls):
        n = sum(1 for c in roster[tl.st.id] if c in codes)
        if "min" in rule and n < rule["min"]:
            yield Violation("", "", f"{tl.st.name}: 休み（{'/'.join(sorted(codes))}）が{n}日（{rule['min']}日以上）", tl.st.name)
        if "max" in rule and n > rule["max"]:
            yield Violation("", "", f"{tl.st.name}: 休み（{'/'.join(sorted(codes))}）が{n}日（{rule['max']}日以下）", tl.st.name)


def unavailable_days(cfg, rule) -> list[int]:
    wds = rule.get("weekdays")
    dates = {int(str(x).split("-")[2]) - 1 for x in rule.get("dates", []) or []}
    days = []
    for d in range(cfg.ndays):
        if (wds is None and not dates) or (wds is not None and cfg.date(d).weekday() in wds) or d in dates:
            days.append(d)
    return days


def c_unavailable(cfg, rule, roster, tls):
    codes = set(cfg.expand(rule.get("shifts", "@work")))
    for tl in _targets(cfg, rule, tls):
        for d in unavailable_days(cfg, rule):
            if roster[tl.st.id][d] in codes:
                yield Violation("", "", f"{tl.st.name} {dlabel(cfg, d)}: 「{roster[tl.st.id][d]}」は入れられない日です", tl.st.name, [d])


def c_shift_span(cfg, rule, roster, tls):
    for s in cfg.shifts.values():
        if s.is_work and s.span > rule["hours"] * 60:
            yield Violation("", "", f"勤務「{s.code}」の拘束時間が{s.span / 60:.1f}時間（{rule['hours']}時間以内）")


def c_shift_start(cfg, rule, roster, tls):
    from .model import parse_hhmm
    lim = parse_hhmm(rule["not_before"])
    for s in cfg.shifts.values():
        if s.is_work and s.role in rule.get("roles", ["early", "day"]) and (s.start % DAY) < lim and not s.night:
            yield Violation("", "", f"勤務「{s.code}」の始業{s.start // 60 % 24}:{s.start % 60:02d}は{rule['not_before']}より前です")


def c_break_minimum(cfg, rule, roster, tls):
    only = set(cfg.expand(rule["shifts"])) if rule.get("shifts") else None
    for s in cfg.shifts.values():
        if not s.is_work or (only is not None and s.code not in only):
            continue
        need = rule.get("min_break", 0)
        for t in rule.get("tiers", []):
            if s.work_minutes > t["over_hours"] * 60:
                need = max(need, t["min_break"])
        if s.break_minutes < need:
            yield Violation("", "", f"勤務「{s.code}」: 労働{s.work_minutes / 60:.1f}時間に休憩{s.break_minutes}分（{need}分以上）")


def shift_night_minutes(sh, ws, we, ho_min=0, ho_codes=None) -> int:
    """Minutes of `sh` inside the 夜勤時間帯 [ws, we). If the ward chose to exclude handover
    (保医発 カ(ホ)), the last `ho_min` minutes of the outgoing shifts in `ho_codes` are removed first."""
    if not sh.is_work:
        return 0
    if ho_min and (ho_codes is None or sh.code in ho_codes):
        from dataclasses import replace
        sh = replace(sh, end=max(sh.start, sh.end - ho_min))
    return sh.minutes_in_window(ws, we)


def night_hours_stats(cfg, rule, roster):
    from .model import parse_hhmm
    ws, we = parse_hhmm(rule["window"]["start"]), parse_hhmm(rule["window"]["end"])
    excl_emp = set(rule.get("exclude_employment", []))
    min_h = rule.get("exclude_below_hours", 0) * 60
    ho = rule.get("handover") or {}
    ho_min = ho.get("minutes", 0)
    ho_codes = set(cfg.expand(ho["shifts"])) if ho.get("shifts") else None
    per = {}
    for st in cfg.staff:
        if st.employment in excl_emp:
            continue
        m = sum(shift_night_minutes(cfg.shifts[c], ws, we, ho_min, ho_codes) for c in roster[st.id])
        if m > 0 and m >= min_h:
            per[st.name] = m
    avg = (sum(per.values()) / len(per) / 60) if per else 0.0
    return avg, per


def c_night_hours_avg(cfg, rule, roster, tls):
    avg, per = night_hours_stats(cfg, rule, roster)
    if avg > rule["max_avg_hours"]:
        yield Violation("", "", f"月平均夜勤時間数 {avg:.1f}時間（{rule['max_avg_hours']}時間以下。対象{len(per)}人）")
    else:
        yield Violation("", "info", f"月平均夜勤時間数 {avg:.1f}時間（基準{rule['max_avg_hours']}時間以下。対象{len(per)}人・この勤務表のみで計算）")


def c_fairness(cfg, rule, roster, tls):
    return iter(())  # reported in fairness section, not as violation


CHECKS = {
    "min_rest_hours": c_min_rest,
    "max_consecutive_work_days": c_max_consec_work,
    "max_consecutive": c_max_consecutive,
    "shift_count": c_shift_count,
    "rest_after_block": c_rest_after_block,
    "weekend_off": c_weekend_off,
    "legal_holidays": c_legal_holidays,
    "forbidden_sequence": c_forbidden_sequence,
    "reverse_rotation": c_reverse_rotation,
    "next_day_must_be": c_next_day,
    "pair_with": c_pair_with,
    "skill_min": c_skill_min,
    "not_together": c_not_together,
    "max_work_hours": c_max_work_hours,
    "days_off": c_days_off,
    "unavailable": c_unavailable,
    "shift_span_max": c_shift_span,
    "shift_start_not_before": c_shift_start,
    "break_minimum": c_break_minimum,
    "night_hours_avg": c_night_hours_avg,
    "fairness": c_fairness,
}
