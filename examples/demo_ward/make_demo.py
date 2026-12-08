"""Generate the fictional demo ward (all names are made up). Deterministic."""
import random
from pathlib import Path

import yaml

random.seed(20270101)
HERE = Path(__file__).parent

names = [
    ("N01", "青木 美咲", "常勤", ["師長", "ベテラン"], ["日"]),
    ("N02", "石川 由紀", "常勤", ["リーダー", "ベテラン"], None),
    ("N03", "上田 真理", "常勤", ["リーダー", "ベテラン"], None),
    ("N04", "江口 彩", "常勤", ["リーダー", "ベテラン"], None),
    ("N05", "大野 恵", "常勤", ["リーダー", "ベテラン"], None),
    ("N06", "加藤 陽子", "常勤", ["リーダー", "ベテラン"], None),
    ("N07", "木村 早苗", "常勤", ["リーダー", "ベテラン"], None),
    ("N08", "工藤 麻衣", "常勤", ["リーダー", "ベテラン"], None),
    ("N09", "小林 香織", "常勤", ["リーダー", "ベテラン"], None),
    ("N10", "斉藤 舞", "常勤", ["リーダー", "ベテラン"], None),
    ("N11", "佐野 優子", "常勤", ["リーダー", "ベテラン"], None),
    ("N12", "島田 涼子", "常勤", ["リーダー", "ベテラン"], None),
    ("N13", "鈴木 千尋", "常勤", [], None),
    ("N14", "高橋 奈々", "常勤", [], None),
    ("N15", "田村 綾乃", "常勤", [], None),
    ("N16", "中川 未来", "常勤", [], None),
    ("N17", "西田 遥", "常勤", ["新人"], None),
    ("N18", "野口 葵", "常勤", ["新人"], None),
    ("N19", "橋本 結衣", "常勤", ["新人"], None),
    ("N20", "藤井 京子", "常勤", ["ベテラン", "深夜業免除請求"], None),
    ("N21", "松本 典子", "パート", ["ベテラン"], ["日"]),
    ("N22", "森 弘美", "パート", [], ["日"]),
]

staff = []
for sid, name, emp, skills, allowed in names:
    p = {"id": sid, "name": name, "employment": emp, "skills": skills}
    if allowed:
        p["allowed_shifts"] = allowed
    reqs = []
    days = random.sample(range(1, 32), 3)
    for i, d in enumerate(sorted(days)):
        reqs.append({"date": f"2027-01-{d:02d}", "code": "休", "level": "hard" if i < 2 else "soft"})
    if sid in ("N05", "N12"):
        reqs.append({"date": "2027-01-15", "code": "有", "level": "hard"})
    p["requests"] = reqs
    staff.append(p)

# previous-month tail: some staff ended December on nights (boundary handling demo)
tails = {"N02": ["日", "準", "準"], "N09": ["休", "深", "深"], "N14": ["日", "日", "日", "日", "日"]}
for p in staff:
    if p["id"] in tails:
        p["prev_month_tail"] = tails[p["id"]]

ward = {
    "ward": "架空総合病院 東3階病棟（内科・40床）※架空のデータです",
    "month": "2027-01",
    "holidays": ["2027-01-01", "2027-01-11"],
    "include": ["jna_2013.yaml", "lsa.yaml", "shinryo_hoshu.yaml"],
    "aliases": {"公": "休", "公休": "休", "日勤": "日", "準夜": "準", "深夜": "深", "年休": "有", "有休": "有"},
    "shifts": [
        {"code": "日", "name": "日勤", "start": "08:30", "end": "17:00", "break_minutes": 60, "role": "day"},
        {"code": "準", "name": "準夜勤", "start": "16:30", "end": "25:00", "break_minutes": 60, "role": "evening"},
        {"code": "深", "name": "深夜勤", "start": "00:30", "end": "09:00", "break_minutes": 60, "role": "night"},
        {"code": "休", "name": "公休", "kind": "off", "role": "off"},
        {"code": "有", "name": "年休", "kind": "off", "role": "leave", "assignable": False, "counts_as_day_off": False},
    ],
    "coverage": [
        {"shift": "日", "weekday": {"min": 7}, "saturday": {"min": 5}, "sunday": {"min": 5}, "holiday": {"min": 5}},
        {"shift": "準", "all": {"min": 2, "max": 2}},
        {"shift": "深", "all": {"min": 2, "max": 2}},
    ],
    "staff": staff,
    "rules": [
        # ---- facility rules (施設の取り決め: 出典なし・施設が決める値)
        {"id": "fac-leader", "type": "skill_min", "shifts": ["日", "準", "深"], "skill": "リーダー", "min": 1,
         "basis": {"kind": "facility"}, "text": "各勤務帯にリーダー1名以上"},
        {"id": "fac-newbie-pair", "type": "pair_with", "shifts": ["@night"], "if_skill": "新人", "require_skill": "ベテラン", "min": 1,
         "basis": {"kind": "facility"}, "text": "新人は夜勤にベテランと組む"},
        {"id": "fac-newbie-not-both", "type": "not_together", "staff": ["西田 遥", "野口 葵", "橋本 結衣"], "shifts": ["@night"],
         "basis": {"kind": "facility"}, "text": "新人どうしを同じ夜勤にしない"},
        {"id": "fac-pair-ng", "type": "not_together", "staff": ["工藤 麻衣", "小林 香織"], "shifts": ["@night"],
         "basis": {"kind": "facility"}, "text": "工藤さんと小林さんは夜勤で一緒にしない"},
        {"id": "fac-kato-nights", "type": "shift_count", "shifts": ["@night"], "max": 4, "applies_to": {"staff": ["加藤 陽子"]},
         "basis": {"kind": "facility"}, "text": "加藤さんは月4回まで夜勤"},
        {"id": "fac-daysoff-fulltime", "type": "days_off", "codes": ["休"], "min": 9, "max": 9, "applies_to": {"employment": ["常勤"]},
         "basis": {"kind": "facility"}, "text": "常勤の公休は月9日"},
        {"id": "fac-part-days", "type": "shift_count", "shifts": ["@work"], "min": 10, "max": 12, "applies_to": {"employment": ["パート"]},
         "basis": {"kind": "facility"}, "text": "パートは月10〜12日"},
        {"id": "fac-part-weekday", "type": "unavailable", "weekdays": [5, 6], "applies_to": {"employment": ["パート"]},
         "basis": {"kind": "facility"}, "text": "パートは土日は勤務なし"},
        {"id": "fair-nights", "type": "fairness", "shifts": ["@night"], "weight": 20,
         "applies_to": {"employment": ["常勤"], "skills_none": ["師長", "深夜業免除請求"], "staff_exclude": ["加藤 陽子"]},
         "basis": {"kind": "facility"}, "text": "夜勤回数をできるだけ均等に"},
        {"id": "fair-weekend", "type": "fairness", "metric": "weekend_work", "shifts": ["@work"], "weight": 10,
         "applies_to": {"employment": ["常勤"], "skills_none": ["師長"]},
         "basis": {"kind": "facility"}, "text": "土日祝の勤務をできるだけ均等に"},
    ],
}
(HERE / "ward.yaml").write_text(
    "# 架空の病棟（実在の人物・施設とは関係ありません）\n" + yaml.safe_dump(ward, allow_unicode=True, sort_keys=False, width=200),
    encoding="utf-8")
print("wrote", HERE / "ward.yaml")
