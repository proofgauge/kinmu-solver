"""試運転の結果が依頼どおりかを、ソルバーとは別に確かめる。
  python examples/grok_trial/verify_trial.py examples/grok_trial/result_demo/roster.csv
"""
import copy
import csv
import datetime as dt
import sys
from pathlib import Path

from kinmu.checker import check, night_hours_stats
from kinmu.model import load_config

HERE = Path(__file__).parent


def verify_demo(csv_path):
    cfg = load_config(HERE / "ward_demo_with_rules.yaml")
    rows = list(csv.reader(open(csv_path, encoding="utf-8-sig")))
    days = [dt.date.fromisoformat(h) for h in rows[0][2:]]
    R = {r[1]: r[2:] for r in rows[1:]}
    out = {}
    out["k01 準→日の並び"] = sum(1 for c in R.values() for a, b in zip(c, c[1:]) if (a, b) == ("準", "日"))
    out["k02 加藤の夜勤回数"] = sum(x in ("準", "深") for x in R["加藤 陽子"])
    weds = [i for i, d in enumerate(days) if d.weekday() == 2]
    out["k03 鈴木の水曜(休なら反映)"] = "".join(R["鈴木 千尋"][i] for i in weds)
    vet = {s.name for s in cfg.staff if "ベテラン" in s.skills}
    out["k07 ベテラン2人未満の夜勤枠"] = sum(sum(1 for n in vet if R[n][i] == sh) < 2 for i in range(len(days)) for sh in ("準", "深"))
    rule = next(r for r in cfg.rules if r["id"] == "hoshu-72h")
    roster = {s.id: R[s.name] for s in cfg.staff}
    r2 = copy.deepcopy(rule)
    r2.pop("handover", None)
    out["k11 月平均夜勤時間(申し送り除外/なし)"] = f"{night_hours_stats(cfg, rule, roster)[0]:.1f}h / {night_hours_stats(cfg, r2, roster)[0]:.1f}h"
    out["必須設定の違反"] = sum(1 for v in check(cfg, roster) if v.level == "hard")
    return out


def verify_care():
    """k10: 夜・明・夜・明・夜 を、既定(either)と adjacent_nights とで検査する。"""
    res = {}
    for label, p in (("既定", HERE.parent / "care_2shift" / "ward.yaml"), ("上書き後", HERE / "ward_care_with_rules.yaml")):
        cfg = load_config(p)
        for s in cfg.staff:
            s.prev_tail = []
        r = {s.id: ["休"] * cfg.ndays for s in cfg.staff}
        r["C03"][2:7] = ["夜", "明", "夜", "明", "夜"]
        res[f"k10 夜明夜明夜の連続夜勤違反 ({label})"] = sum(1 for v in check(cfg, r) if v.rule_id == "fac-night-consec")
    return res


if __name__ == "__main__":
    for k, v in {**verify_demo(sys.argv[1]), **verify_care()}.items():
        print(f"{k}: {v}")
