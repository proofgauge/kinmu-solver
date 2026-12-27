"""CP-SAT roster solver (Google OR-Tools, Apache-2.0).

Model: one Boolean x[s, i, c] per staff s, timeline index i (previous-month tail
+ month days) and code c, with exactly one code per day. Every rule type in the
rule YAML becomes linear constraints or clauses over these Booleans. Hard rules
are constraints; soft rules get a violation literal that is penalised in the
objective. Fairness terms minimise the spread (max - min) of nights, weekend
work, etc. across the selected staff.

Approach follows the public OR-Tools employee-scheduling guide
(https://developers.google.com/optimization/scheduling/employee_scheduling);
the code is written from scratch for this project.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

from ortools.sat.python import cp_model

from .checker import (
    DEFAULT_CHAIN_MODE,
    DEFAULT_REVERSE_SCOPE,
    DEFAULT_WEEKEND_GUARD,
    is_reverse,
    legal_month_minutes,
    link_static,
    shift_night_minutes,
    unavailable_days,
    weekend_window,
    weekends,
)
from .model import DAY, Config, parse_hhmm

NON_SOLVER_TYPES = {"shift_span_max", "shift_start_not_before", "break_minimum"}  # shift-definition checks


@dataclass
class SolveResult:
    status: str
    roster: dict[str, list[str]] | None
    seconds: float
    objective: float | None = None
    first_solution_seconds: float | None = None
    relaxed: bool = False
    notes: list[str] = field(default_factory=list)


class _Builder:
    def __init__(self, cfg: Config, relax_hard: bool = False):
        self.cfg = cfg
        self.m = cp_model.CpModel()
        self.relax = relax_hard
        self.penalties: list = []
        self.x: dict = {}
        self.T = {}
        self.off = {}
        self.codes = list(cfg.shifts)
        for st in cfg.staff:
            off = len(st.prev_tail)
            self.off[st.id] = off
            n = off + cfg.ndays
            self.T[st.id] = n
            for i in range(n):
                for c in self.codes:
                    self.x[st.id, i, c] = self.m.NewBoolVar(f"x_{st.id}_{i}_{c}")
                self.m.AddExactlyOne(self.x[st.id, i, c] for c in self.codes)
            for i, c in enumerate(st.prev_tail):
                if c not in cfg.shifts:
                    raise ValueError(f"{st.name}: 前月末の勤務記号「{c}」が未定義です")
                self.m.Add(self.x[st.id, i, c] == 1)
        self._w, self._n = {}, {}
        self._chains = {}
        self._chain_limits = {}
        self.shortages: list[str] = []

    # ---- helpers
    def X(self, sid, i, c):
        return self.x[sid, i, c]

    def work(self, sid, i):
        if (sid, i) not in self._w:
            v = self.m.NewBoolVar("")
            self.m.Add(v == sum(self.x[sid, i, c] for c in self.cfg.work_codes))
            self._w[sid, i] = v
        return self._w[sid, i]

    def anyof(self, sid, i, codes):
        return sum(self.x[sid, i, c] for c in codes)

    def soft_info(self, rule):
        hard = rule.get("level", "hard") == "hard"
        if hard and not self.relax:
            return False, 0
        # Only used when the hard rules cannot all be met: break facility/guideline rules before breaking the law.
        legal = (rule.get("basis") or {}).get("kind") == "law"
        w = rule.get("weight", 10) if not hard else (10_000 if legal else 1000)
        return True, w

    def forbid(self, lits, rule, neg_extra=()):
        """Forbid conjunction of `lits` (unless one of `neg_extra` is true)."""
        soft, w = self.soft_info(rule)
        clause = [l.Not() for l in lits] + list(neg_extra)
        if soft:
            v = self.m.NewBoolVar("")
            clause.append(v)
            self.penalties.append(w * v)
        self.m.AddBoolOr(clause)

    def le(self, expr, bound, rule):
        soft, w = self.soft_info(rule)
        if soft:
            s = self.m.NewIntVar(0, 10_000, "")
            self.m.Add(expr <= bound + s)
            self.penalties.append(w * s)
        else:
            self.m.Add(expr <= bound)

    def ge(self, expr, bound, rule):
        soft, w = self.soft_info(rule)
        if soft:
            s = self.m.NewIntVar(0, 10_000, "")
            self.m.Add(expr + s >= bound)
            self.penalties.append(w * s)
        else:
            self.m.Add(expr >= bound)

    def targets(self, rule):
        return self.cfg.select_staff(rule.get("applies_to"))

    def capacity(self, pool, codes):
        """A safe upper bound for one coverage row, ignoring overlapping rows.

        A personal cap or exclusion is useful only if it covers every eligible code
        in this row. A narrower or soft limit cannot prove a shortage.
        """
        eligible = {st.id: set(codes).intersection(self.cfg.allowed_codes(st)) for st in pool}
        caps = {sid: self.cfg.ndays if options else 0 for sid, options in eligible.items()}
        for rule in self.cfg.rules:
            if rule.get("level", "hard") != "hard":
                continue
            if rule["type"] == "shift_count" and "max" in rule:
                limit = rule["max"]
            elif rule["type"] == "unavailable":
                limit = self.cfg.ndays - len(unavailable_days(self.cfg, rule))
            else:
                continue
            counted = set(self.cfg.expand(rule.get("shifts", "@work")))
            for st in self.targets(rule):
                if st.id in caps and eligible[st.id] <= counted:
                    caps[st.id] = min(caps[st.id], limit)
        return sum(caps.values())

    def month_range(self, sid):
        o = self.off[sid]
        return range(o, o + self.cfg.ndays)

    def link_info(self, c1, c2, k, codes, mode):
        """How shift c2 on day i-k is linked to c1 on day i: 'static', 'ake' (all days between must be 明け) or None."""
        sa, sb = self.cfg.shifts[c2], self.cfg.shifts[c1]
        if link_static(sa, sb, k, mode):
            return "static"
        if mode in ("through_ake", "either") and k >= 2:
            return "ake"
        return None

    def shift_pairs(self, preceding, following, minimum_minutes):
        """Precompute candidate gaps once per rule. None means adjacent days only."""
        stop = max(self.T.values(), default=0) if minimum_minutes is not None else 2
        pairs = []
        for earlier in preceding:
            for distance in range(1, stop):
                later_codes = [
                    later for later in following
                    if minimum_minutes is None or _gap(self.cfg, earlier, later, distance) < minimum_minutes
                ]
                # For every pair the gap increases by exactly one day per step.
                if not later_codes:
                    break
                pairs.extend((earlier, distance, later) for later in later_codes)
        return pairs

    def chain_len(self, sid, codes, cap, mode=DEFAULT_CHAIN_MODE):
        """Exact integer length of the chain of `codes` ending at index i (0 if i is not in `codes`).

        Consecutiveness follows `mode` (see checker.CHAIN_MODES); the chain's predecessor is the
        nearest earlier shift of `codes`, exactly like Timeline.chains in the checker.
        """
        # Several limits can refer to the same sequence. Build its exact lengths once.
        key = (sid, tuple(codes), cap, mode)
        if key in self._chains:
            return self._chains[key]
        cfg, m = self.cfg, self.m
        ake = [c for c, s in cfg.shifts.items() if not s.is_work and s.role == "ake"]
        K = 4
        r = []
        for i in range(self.T[sid]):
            n = self.anyof_bool(sid, i, codes)
            ri = m.NewIntVar(0, cap, "")
            m.Add(ri == 0).OnlyEnforceIf(n.Not())
            links = []
            for k in range(1, K + 1):
                j = i - k
                if j < 0:
                    break
                for c1 in codes:
                    for c2 in codes:
                        kind = self.link_info(c1, c2, k, codes, mode)
                        # Without an 明け code this gap cannot link two nights.
                        if kind is None or (kind == "ake" and not ake):
                            continue
                        lits = [self.x[sid, i, c1], self.x[sid, j, c2]]
                        L = m.NewBoolVar("")
                        between = range(j + 1, i)
                        conds = list(lits)
                        if kind == "static":
                            conds += [self.anyof_bool(sid, q, codes).Not() for q in between]
                        else:
                            conds += [self.anyof_bool(sid, q, ake) for q in between]
                        m.AddBoolAnd(conds).OnlyEnforceIf(L)
                        m.AddBoolOr([c.Not() for c in conds] + [L])
                        m.Add(ri == r[j] + 1).OnlyEnforceIf(L)
                        links.append(L)
            first = m.NewBoolVar("")  # in codes with no linked predecessor
            m.AddBoolAnd([n] + [l.Not() for l in links]).OnlyEnforceIf(first)
            m.AddBoolOr([n.Not()] + links + [first])
            m.Add(ri == 1).OnlyEnforceIf(first)
            r.append(ri)
        self._chains[key] = r
        return r

    def chain_at_least(self, length, threshold):
        """Share exact complementary bounds across rules on the same day and chain."""
        key = (length.Index(), threshold)
        if key not in self._chain_limits:
            reached = self.m.NewBoolVar("")
            self.m.Add(length >= threshold).OnlyEnforceIf(reached)
            self.m.Add(length < threshold).OnlyEnforceIf(reached.Not())
            self._chain_limits[key] = reached
        return self._chain_limits[key]

    def anyof_bool(self, sid, i, codes):
        key = (sid, i, tuple(codes))
        if not hasattr(self, "_ab"):
            self._ab = {}
        if key not in self._ab:
            v = self.m.NewBoolVar("")
            self.m.Add(v == self.anyof(sid, i, codes))
            self._ab[key] = v
        return self._ab[key]

    def free_day(self, sid, i):
        """暦日の休日: no work on day i and the previous day's shift does not run past midnight."""
        cfg = self.cfg
        intr = [c for c, s in cfg.shifts.items() if s.is_work and s.end > DAY]
        v = self.m.NewBoolVar("")
        lits = [self.work(sid, i)]
        if i > 0 and intr:
            p = self.m.NewBoolVar("")
            self.m.Add(p == self.anyof(sid, i - 1, intr))
            lits.append(p)
        # v <=> none of lits
        for l in lits:
            self.m.AddImplication(v, l.Not())
        self.m.AddBoolOr(lits + [v])
        return v


def _gap(cfg, c1, c2, k):
    return k * DAY + cfg.shifts[c2].start - cfg.shifts[c1].end


def build(cfg: Config, relax_hard=False) -> _Builder:
    b = _Builder(cfg, relax_hard)
    m = b.m
    nights = cfg.expand("@night")
    ake = [c for c, s in cfg.shifts.items() if not s.is_work and s.role == "ake"]

    # allowed shifts / non-assignable off codes / requests
    for st in cfg.staff:
        allowed = set(cfg.allowed_codes(st))
        req = {}
        for rq in st.requests:
            d = int(str(rq["date"]).split("-")[2]) - 1
            req[d] = (cfg.expand(rq.get("codes") or [rq.get("code", "休")]), rq.get("level", "hard"), rq)
        for d in range(cfg.ndays):
            i = b.off[st.id] + d
            for c in cfg.shifts:
                if c not in allowed:
                    m.Add(b.X(st.id, i, c) == 0)
                if not cfg.shifts[c].assignable and not (d in req and c in req[d][0]):
                    m.Add(b.X(st.id, i, c) == 0)
            if d in req:
                codes, lvl, rq = req[d]
                rule = {"level": lvl, "weight": rq.get("weight", 20)}
                b.ge(b.anyof(st.id, i, codes), 1, rule)
        # 明け only directly after a night shift
        for i in b.month_range(st.id):
            for a in ake:
                if i == 0:
                    m.Add(b.X(st.id, i, a) == 0)
                else:
                    m.Add(b.X(st.id, i, a) <= b.anyof(st.id, i - 1, nights))

    # coverage
    for cv in cfg.coverage:
        codes = cfg.expand(cv["shift"])
        rule = {"level": cv.get("level", "hard"), "weight": cv.get("weight", 50)}
        pool = cfg.select_staff(cv.get("applies_to"))
        required = 0
        if cv.get("skill"):
            pool = [s for s in pool if cv["skill"] in s.skills]
        for d in range(cfg.ndays):
            spec = cv.get(cfg.day_type(d)) or (cv.get("weekend") if cfg.is_weekend(d) else cv.get("weekday")) or cv.get("all")
            if not spec:
                continue
            expr = sum(b.anyof(s.id, b.off[s.id] + d, codes) for s in pool)
            if "min" in spec:
                required += spec["min"]
                b.ge(expr, spec["min"], rule)
            if "max" in spec:
                b.le(expr, spec["max"], rule)

        if required and not b.relax and rule["level"] == "hard":
            capacity = b.capacity(pool, codes)
            if required > capacity:
                b.shortages.append(f"勤務区分「{'・'.join(codes)}」の必要人数は延べ{required}人、割当上限は延べ{capacity}人です。")
                m.Add(False)

    fair_terms = []
    for rule in cfg.rules:
        t = rule["type"]
        if t in NON_SOLVER_TYPES:
            continue
        T = b.targets(rule)
        if t == "min_rest_hours":
            need = rule["hours"] * 60
            W = cfg.work_codes
            pairs = b.shift_pairs(W, W, need)
            for st in T:
                for i in range(b.T[st.id]):
                    for c1, k, c2 in pairs:
                        j = i + k
                        if b.off[st.id] <= j < b.T[st.id]:
                            b.forbid([b.X(st.id, i, c1), b.X(st.id, j, c2)], rule,
                                     [b.work(st.id, q) for q in range(i + 1, j)])
        elif t == "max_consecutive_work_days":
            L = rule["days"]
            for st in T:
                for i in range(b.T[st.id] - L):
                    if i + L < b.off[st.id]:
                        continue
                    b.le(sum(b.work(st.id, i + k) for k in range(L + 1)), L, rule)
        elif t == "max_consecutive":
            codes = cfg.expand(rule["shifts"])
            L = rule["count"]
            for st in T:
                r = b.chain_len(st.id, codes, b.T[st.id], rule.get("chain_mode", DEFAULT_CHAIN_MODE))
                for i in b.month_range(st.id):
                    b.le(r[i], L, rule)
        elif t == "shift_count":
            codes = cfg.expand(rule["shifts"])
            for st in T:
                expr = sum(b.anyof(st.id, i, codes) for i in b.month_range(st.id))
                if "max" in rule:
                    b.le(expr, rule["max"], rule)
                if "min" in rule:
                    b.ge(expr, rule["min"], rule)
        elif t == "rest_after_block":
            codes = cfg.expand(rule["shifts"])
            mode = rule.get("chain_mode", DEFAULT_CHAIN_MODE)
            need = rule["hours"] * 60 - rule.get("tolerance_minutes", 0)
            lo, hi = rule.get("min_block", 1), rule.get("max_block", 10**6)
            pairs = b.shift_pairs(codes, cfg.work_codes, need)
            if not pairs:
                continue
            for st in T:
                n = b.T[st.id]
                r = b.chain_len(st.id, codes, n, mode)
                for i in range(n):
                    # The clause below requires a matching shift at i. Its chain
                    # therefore has length 1..i+1, including any previous-month tail.
                    if lo > i + 1 or hi < lo:
                        continue
                    bounds = []
                    if lo > 1:
                        bounds.append(b.chain_at_least(r[i], lo))
                    if hi < i + 1:
                        bounds.append(b.chain_at_least(r[i], hi + 1).Not())
                    for c1, k, c2 in pairs:
                        j = i + k
                        if j >= n or j < b.off[st.id]:
                            continue
                        extra = [b.work(st.id, q) for q in range(i + 1, j)]
                        if c2 in codes:
                            kind = b.link_info(c2, c1, k, codes, mode)
                            if kind == "static":
                                continue  # the chain simply continues with c2
                            if kind == "ake" and ake:
                                allake = m.NewBoolVar("")
                                for q in range(i + 1, j):
                                    m.Add(b.anyof(st.id, q, ake) >= 1).OnlyEnforceIf(allake)
                                extra.append(allake)
                        b.forbid([*bounds, b.X(st.id, i, c1), b.X(st.id, j, c2)], rule, extra)
        elif t == "weekend_off":
            need = rule.get("min", 1)
            guard = rule.get("guard", DEFAULT_WEEKEND_GUARD)
            for st in T:
                o = b.off[st.id]
                ws = []
                for d in weekends(cfg):
                    i = o + d
                    v = m.NewBoolVar("")
                    lo, hi = weekend_window(guard, i)
                    for j in range(max(0, i - 2), min(b.T[st.id], i + 4)):
                        for c in cfg.work_codes:
                            sh = cfg.shifts[c]
                            if j * DAY + sh.start < hi and j * DAY + sh.end > lo:
                                m.Add(b.X(st.id, j, c) == 0).OnlyEnforceIf(v)
                    if guard == "adjacent_labels":
                        for j in (i - 1, i + 2):
                            if 0 <= j < b.T[st.id]:
                                m.Add(b.anyof(st.id, j, nights) == 0).OnlyEnforceIf(v)
                    ws.append(v)
                b.ge(sum(ws), need, rule)
        elif t == "legal_holidays":
            import datetime as dt
            mode = rule.get("mode", "4weeks")
            if mode == "weekly":
                period, need = 7, rule.get("min", 1)
                wsd = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"].index(rule["week_start"])
                first = cfg.date(0)
                anchor = first - dt.timedelta(days=(first.weekday() - wsd) % 7)
            else:
                period, need = 28, rule.get("min", 4)
                anchor = dt.date.fromisoformat(str(rule["start_date"])) if rule.get("start_date") else cfg.date(0)
            m0 = cfg.date(0)
            for st in T:
                o = b.off[st.id]
                start = anchor
                while start > m0 - dt.timedelta(days=period - 1):
                    start -= dt.timedelta(days=period)
                while start <= cfg.date(cfg.ndays - 1):
                    ds = [(start - m0).days + k for k in range(period)]
                    idx = [d + o for d in ds]
                    if idx[0] >= 0 and ds[-1] < cfg.ndays:
                        b.ge(sum(b.free_day(st.id, i) for i in idx), need, rule)
                    start += dt.timedelta(days=period)
        elif t == "forbidden_sequence":
            seq = [cfg.expand(e) for e in rule["sequence"]]
            k = len(seq)
            for st in T:
                for i in range(b.T[st.id] - k + 1):
                    if i + k - 1 < b.off[st.id]:
                        continue
                    b.le(sum(b.anyof(st.id, i + j, seq[j]) for j in range(k)), k - 1, rule)
        elif t == "reverse_rotation":
            roles = set(rule.get("roles", ["day", "evening", "night"]))
            lim = rule.get("reset_hours", 48) * 60
            adjacent_only = rule.get("scope", DEFAULT_REVERSE_SCOPE) == "adjacent_days"
            W = [c for c in cfg.work_codes if cfg.shifts[c].role in roles]
            pairs = [
                (c1, k, c2) for c1, k, c2 in b.shift_pairs(W, W, None if adjacent_only else lim)
                if is_reverse(cfg.shifts[c1], cfg.shifts[c2])
            ]
            for st in T:
                for i in range(b.T[st.id]):
                    for c1, k, c2 in pairs:
                        j = i + k
                        if b.off[st.id] <= j < b.T[st.id]:
                            b.forbid([b.X(st.id, i, c1), b.X(st.id, j, c2)], rule,
                                     [b.work(st.id, q) for q in range(i + 1, j)])
        elif t == "next_day_must_be":
            after, allowed = cfg.expand(rule["after"]), cfg.expand(rule["allowed"])
            for st in T:
                for i in range(b.T[st.id] - 1):
                    if i + 1 < b.off[st.id]:
                        continue
                    for c in after:
                        b.le(b.X(st.id, i, c) - b.anyof(st.id, i + 1, allowed), 0, rule)
        elif t == "pair_with":
            codes = cfg.expand(rule["shifts"])
            need = rule.get("min", 1)
            jun = [s for s in cfg.staff if rule["if_skill"] in s.skills]
            sen = [s for s in cfg.staff if rule["require_skill"] in s.skills and rule["if_skill"] not in s.skills]
            for d in range(cfg.ndays):
                for c in codes:
                    tot = sum(b.X(s.id, b.off[s.id] + d, c) for s in sen)
                    for j in jun:
                        b.ge(tot - need * b.X(j.id, b.off[j.id] + d, c), 0, rule)
        elif t == "skill_min":
            codes = cfg.expand(rule["shifts"])
            pool = [s for s in cfg.staff if rule["skill"] in s.skills]
            for d in range(cfg.ndays):
                for c in codes:
                    b.ge(sum(b.X(s.id, b.off[s.id] + d, c) for s in pool), rule["min"], rule)
        elif t == "not_together":
            codes = cfg.expand(rule.get("shifts", "@work"))
            people = [cfg.staff_by_key(k) for k in rule["staff"]]
            for d in range(cfg.ndays):
                for c in codes:
                    b.le(sum(b.X(p.id, b.off[p.id] + d, c) for p in people), 1, rule)
        elif t == "max_work_hours":
            lim = legal_month_minutes(cfg) if rule.get("legal_variable_month") else int(rule["hours"] * 60)
            for st in T:
                b.le(sum(cfg.shifts[c].work_minutes * b.X(st.id, i, c) for i in b.month_range(st.id) for c in cfg.work_codes), lim, rule)
        elif t == "days_off":
            codes = cfg.expand(rule.get("codes", "@day_off"))
            for st in T:
                expr = sum(b.anyof(st.id, i, codes) for i in b.month_range(st.id))
                if "min" in rule:
                    b.ge(expr, rule["min"], rule)
                if "max" in rule:
                    b.le(expr, rule["max"], rule)
        elif t == "unavailable":
            codes = cfg.expand(rule.get("shifts", "@work"))
            for st in T:
                for d in unavailable_days(cfg, rule):
                    b.le(b.anyof(st.id, b.off[st.id] + d, codes), 0, rule)
        elif t == "night_hours_avg":
            ws, we = parse_hhmm(rule["window"]["start"]), parse_hhmm(rule["window"]["end"])
            excl = set(rule.get("exclude_employment", []))
            minh = max(1, int(rule.get("exclude_below_hours", 0) * 60))
            cap = int(rule["max_avg_hours"] * 60)
            ho = rule.get("handover") or {}
            ho_min = ho.get("minutes", 0)
            ho_codes = set(cfg.expand(ho["shifts"])) if ho.get("shifts") else None
            num, den = [], []
            for st in cfg.staff:
                if st.employment in excl:
                    continue
                mins = sum(shift_night_minutes(cfg.shifts[c], ws, we, ho_min, ho_codes) * b.X(st.id, i, c)
                           for i in b.month_range(st.id) for c in cfg.work_codes)
                y = m.NewBoolVar("")
                if minh:
                    m.Add(mins >= minh).OnlyEnforceIf(y)
                num.append(mins)
                den.append(y)
            # sufficient condition: (included + excluded minutes) <= cap * included staff
            b.le(sum(num) - cap * sum(den), 0, rule)
        elif t == "fairness":
            codes = cfg.expand(rule.get("shifts", "@night"))
            metric = rule.get("metric", "count")
            people = T
            if not people:
                continue
            vals = []
            for st in people:
                days = list(b.month_range(st.id))
                if metric == "weekend_work":
                    days = [i for i in days if cfg.is_weekend(i - b.off[st.id])]
                vals.append(sum(b.anyof(st.id, i, codes) for i in days))
            hi = m.NewIntVar(0, cfg.ndays, "")
            lo = m.NewIntVar(0, cfg.ndays, "")
            for v in vals:
                m.Add(hi >= v)
                m.Add(lo <= v)
            fair_terms.append(rule.get("weight", 5) * (hi - lo))
        else:
            raise ValueError(f"未対応のルール種別: {t}")

    obj = sum(b.penalties) + sum(fair_terms)
    if b.penalties or fair_terms:
        m.Minimize(obj)
    return b


def solve(cfg: Config, time_limit: float = 20.0, workers: int = 8, seed: int = 1, relax_on_infeasible=True) -> SolveResult:
    """Share one CP-SAT search budget across the hard and optional relaxed attempts.

    Building the models and formatting the reports are outside this budget.
    Total elapsed time includes model construction. The time to the first
    solution measures solver search only, including any infeasible attempt.
    """
    if not math.isfinite(time_limit) or time_limit <= 0:
        raise ValueError("探索時間には正の有限な秒数を指定してください。")
    if not isinstance(workers, int) or not 0 <= workers < 2**31:
        raise ValueError("並列数には0以上の32ビット整数を指定してください。")
    if not isinstance(seed, int) or not -(2**31) <= seed < 2**31:
        raise ValueError("乱数シードには32ビット整数を指定してください。")

    t0 = time.monotonic()
    res = _solve_once(cfg, time_limit, workers, seed, relax=False)
    if res.status == "INFEASIBLE" and relax_on_infeasible:
        # A timeout does not prove infeasibility. Only a proof can trigger
        # a second search, and it must use only the remaining solver time.
        remaining = time_limit - res.seconds
        if remaining > 0:
            initial = res
            res = _solve_once(cfg, remaining, workers, seed, relax=True)
            res.notes[:0] = initial.notes
            if res.first_solution_seconds is not None:
                res.first_solution_seconds += initial.seconds
            res.relaxed = True
            if res.roster is not None:
                res.notes.append("必須条件をすべて同時に満たす解がなく、条件を緩和した参考案です。違反一覧を確認してください。")
            else:
                res.notes.append("必須条件を満たす解がなく、残り時間で参考案を作成できませんでした。")
        else:
            res.notes.append("必須条件を満たす解がなく、参考案を探す時間が残っていません。")
    elif res.status == "UNKNOWN":
        res.notes.append("時間内に解を確認できませんでした。実行可能性は未確定です。条件を変えず探索時間を延ばして再試行できます。")
    res.seconds = time.monotonic() - t0
    return res


def _candidate_budget(time_limit: float, build_seconds: float) -> float:
    """Bound the first pass without changing the shared CP-SAT time limit."""
    base = min(3.0, time_limit / 3)
    # On costly models, restarting immediately after presolve can pay most
    # of that cost twice. Build time is a local estimate of the setup cost.
    # Keep at least 10% of the requested budget for the parallel fallback.
    return min(0.9 * time_limit, max(base, 5.0 * build_seconds))


def _solve_once(cfg, time_limit, workers, seed, relax):
    start = time.monotonic()
    b = build(cfg, relax_hard=relax)
    build_seconds = time.monotonic() - start
    if relax or workers == 1 or not b.m.HasObjective():
        return _search(b, time_limit, workers, seed)

    # Reserve a bounded part of the existing budget for a first candidate.
    # A single SAT worker avoids competing LP solves on constrained hosts.
    first_limit = _candidate_budget(time_limit, build_seconds)
    initial = _search(b, first_limit, 1, seed, first_only=True)
    remaining = time_limit - initial.seconds
    if initial.status not in ("UNKNOWN", "FEASIBLE") or remaining <= 0:
        return initial
    if initial.roster is not None:
        for sid, row in initial.roster.items():
            for day, code in enumerate(row, b.off[sid]):
                b.m.AddHint(b.X(sid, day, code), 1)
    final = _search(b, remaining, workers, seed)
    if initial.roster is not None:
        if final.status == "UNKNOWN" or (
            final.status == "FEASIBLE" and final.objective > initial.objective
        ):
            initial.seconds += final.seconds
            return initial
        if final.roster is not None:
            final.first_solution_seconds = initial.first_solution_seconds
    elif final.first_solution_seconds is not None:
        final.first_solution_seconds += initial.seconds
    final.seconds += initial.seconds
    return final


def _search(b, time_limit, workers, seed, *, first_only=False):
    cfg = b.cfg
    s = cp_model.CpSolver()
    if first_only:
        s.parameters.stop_after_first_solution = True
        s.parameters.linearization_level = 0
        s.parameters.cp_model_probing_level = 0
    s.parameters.max_time_in_seconds = time_limit
    s.parameters.num_workers = workers
    s.parameters.random_seed = seed
    # Leave time for search on short roster runs. This changes search order only.
    s.parameters.max_presolve_iterations = 1
    cb = _FirstSolution()
    st = s.Solve(b.m, cb)
    name = s.StatusName(st)
    if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return SolveResult(name, None, s.WallTime(), notes=b.shortages if name == "INFEASIBLE" else [])
    roster = {}
    for p in cfg.staff:
        o = b.off[p.id]
        row = []
        for d in range(cfg.ndays):
            for c in b.codes:
                if s.Value(b.X(p.id, o + d, c)):
                    row.append(c)
                    break
        roster[p.id] = row
    return SolveResult(name, roster, s.WallTime(), s.ObjectiveValue(), cb.first)


class _FirstSolution(cp_model.CpSolverSolutionCallback):
    def __init__(self):
        super().__init__()
        self.first = None

    def on_solution_callback(self):
        if self.first is None:
            self.first = self.WallTime()
