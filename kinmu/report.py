"""Fairness numbers and the Japanese violation report."""
from __future__ import annotations

import statistics
from collections import Counter, defaultdict

from .checker import Violation, check, night_hours_stats, weekend_ok
from .model import Config

BASIS_JA = {"law": "法令", "guideline": "指針(推奨)", "reimbursement": "診療報酬", "facility": "施設ルール", "": "-"}
LEVEL_JA = {"hard": "必須設定", "soft": "努力目標", "info": "参考"}


def staff_stats(cfg: Config, roster: dict[str, list[str]]) -> list[dict]:
    nights = set(cfg.expand("@night"))
    rows = []
    from .checker import Timeline, weekends
    for st in cfg.staff:
        codes = roster[st.id]
        cnt = Counter(codes)
        tl = Timeline(cfg, st, codes)
        req = st.requests
        ok = 0
        for rq in req:
            d = int(str(rq["date"]).split("-")[2]) - 1
            want = cfg.expand(rq.get("codes") or [rq.get("code", "休")])
            ok += codes[d] in want
        rows.append({
            "id": st.id, "name": st.name, "employment": st.employment,
            "counts": {c: cnt.get(c, 0) for c in cfg.shifts},
            "nights": sum(1 for c in codes if c in nights),
            "weekend_work": sum(1 for d, c in enumerate(codes) if cfg.is_weekend(d) and cfg.shifts[c].is_work),
            "weekend_off_full": sum(1 for d in weekends(cfg) if weekend_ok(cfg, tl, d, "jna_faq")),
            "hours": round(sum(cfg.shifts[c].work_minutes for c in codes) / 60, 1),
            "requests": len(req), "requests_ok": ok,
        })
    return rows


def fairness(cfg: Config, roster) -> dict:
    rows = staff_stats(cfg, roster)
    out = {"groups": []}
    for rule in cfg.rules:
        if rule["type"] != "fairness":
            continue
        ids = {s.id for s in cfg.select_staff(rule.get("applies_to"))}
        key = "weekend_work" if rule.get("metric") == "weekend_work" else "nights"
        vals = [r[key] for r in rows if r["id"] in ids]
        if not vals:
            continue
        out["groups"].append({
            "rule_id": rule.get("id"),
            "label": rule.get("text") or ("土日祝の勤務回数" if key == "weekend_work" else "「" + "/".join(cfg.expand(rule.get("shifts", "@night"))) + "」の回数"), "metric": key, "n": len(vals),
            "min": min(vals), "max": max(vals), "spread": max(vals) - min(vals),
            "mean": round(statistics.mean(vals), 2), "stdev": round(statistics.pstdev(vals), 2),
        })
    tot = sum(r["requests"] for r in rows)
    ok = sum(r["requests_ok"] for r in rows)
    out["requests"] = {"total": tot, "honored": ok, "rate": round(ok / tot, 3) if tot else 1.0}
    hard = [r for st in cfg.staff for r in st.requests if r.get("level", "hard") == "hard"]
    hok = 0
    for st in cfg.staff:
        for rq in st.requests:
            if rq.get("level", "hard") != "hard":
                continue
            d = int(str(rq["date"]).split("-")[2]) - 1
            hok += roster[st.id][d] in cfg.expand(rq.get("codes") or [rq.get("code", "休")])
    out["requests_hard"] = {"total": len(hard), "honored": hok}
    for rule in cfg.rules:
        if rule["type"] == "night_hours_avg":
            avg, per = night_hours_stats(cfg, rule, roster)
            out["night_hours_avg"] = {"avg": round(avg, 1), "limit": rule["max_avg_hours"], "n": len(per)}
    out["staff"] = rows
    return out


def summarize(violations: list[Violation]) -> dict:
    c = Counter(v.level for v in violations)
    return {"hard": c.get("hard", 0), "soft": c.get("soft", 0), "info": c.get("info", 0)}


def rule_index(cfg: Config) -> dict[str, dict]:
    return {r.get("id", r["type"]): r for r in cfg.rules}


def text_report(cfg: Config, roster, violations=None, title="勤務表チェック結果", max_lines=60) -> str:
    if violations is None:
        violations = check(cfg, roster)
    s = summarize(violations)
    ri = rule_index(cfg)
    L = [f"■ {title}  {cfg.ward}  {cfg.year}年{cfg.month}月（職員{len(cfg.staff)}人）",
         f"  必須設定のルール違反: {s['hard']}件 / 努力目標の未達: {s['soft']}件（[法令]=法的義務、[指針(推奨)]=日本看護協会の推奨、[施設ルール]=施設の取り決め）"]
    by_rule = defaultdict(list)
    for v in violations:
        if v.level != "info":
            by_rule[v.rule_id].append(v)
    prio = {"law": 0, "reimbursement": 1, "guideline": 2, "facility": 3}
    order = sorted(by_rule, key=lambda k: (by_rule[k][0].level != "hard", prio.get(by_rule[k][0].basis, 4), k))
    n = 0
    for rid in order:
        vs = by_rule[rid]
        r = ri.get(rid, {})
        b = r.get("basis", {}) if isinstance(r.get("basis"), dict) else {}
        src = b.get("section", r.get("text", ""))
        head = f"\n[{LEVEL_JA[vs[0].level]}][{BASIS_JA.get(vs[0].basis, vs[0].basis)}] {rid}（{len(vs)}件）"
        if src:
            head += f"  根拠: {src}"
        L.append(head)
        for v in vs[:8]:
            L.append(f"   - {v.message}")
            n += 1
        if len(vs) > 8:
            L.append(f"   …ほか{len(vs) - 8}件")
        if n > max_lines:
            L.append("   …（省略。全件はExcelの「違反チェック」シートを参照）")
            break
    for v in violations:
        if v.level == "info":
            L.append(f"\n[参考] {v.message}")
    f = fairness(cfg, roster)
    L.append("\n■ 公平性")
    for g in f["groups"]:
        L.append(f"  {g['label']}: 最少{g['min']}〜最多{g['max']}（差{g['spread']}、平均{g['mean']}、標準偏差{g['stdev']}、対象{g['n']}人）")
    rq = f["requests"]
    L.append(f"  希望の反映: {rq['honored']}/{rq['total']}件（必須の希望 {f['requests_hard']['honored']}/{f['requests_hard']['total']}件）")
    return "\n".join(L)
