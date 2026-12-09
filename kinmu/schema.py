"""Strict JSON Schema for rule entries + semantic validation against a ward config.

The schema is what the Grok Bot skill (skills/kinmu-rules/SKILL.md) and the
optional --xai mode must produce. Anything that does not validate is rejected,
so a language model can never slip an unknown rule type, an undefined shift code
or an uncited legal claim into a roster.
"""
from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

CODES = {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}}
CODES_OR_STR = {"oneOf": [CODES, {"type": "string", "minLength": 1}]}
HOURS = {"type": "number", "exclusiveMinimum": 0, "maximum": 400}
COUNT = {"type": "integer", "minimum": 0, "maximum": 31}
CHAIN_MODE = {"enum": ["adjacent_nights", "through_ake", "either"]}
HHMM = {"type": "string", "pattern": r"^([01]?\d|2[0-9]|3[0-9]|4[0-7]):[0-5]\d$"}
DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}

COMMON = {
    "id": {"type": "string", "pattern": r"^[a-z0-9][a-z0-9-]{1,60}$"},
    "type": {"type": "string"},
    "level": {"enum": ["hard", "soft"]},
    "weight": {"type": "integer", "minimum": 1, "maximum": 1000},
    "text": {"type": "string", "description": "元の自然文（人が書いた言葉）"},
    "note": {"type": "string"},
    "disabled": {"type": "boolean"},
    "applies_to": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "staff": {"type": "array", "items": {"type": "string"}, "minItems": 1},
            "staff_exclude": {"type": "array", "items": {"type": "string"}, "minItems": 1},
            "skills_any": {"type": "array", "items": {"type": "string"}, "minItems": 1},
            "skills_none": {"type": "array", "items": {"type": "string"}, "minItems": 1},
            "employment": {"type": "array", "items": {"type": "string"}, "minItems": 1},
        },
    },
    "basis": {
        "type": "object", "additionalProperties": False, "required": ["kind"],
        "properties": {
            "kind": {"enum": ["law", "guideline", "reimbursement", "facility"]},
            "source": {"type": "string"}, "section": {"type": "string"},
            "quote": {"type": "string"}, "also": {"type": "string"},
        },
    },
}

TYPES: dict[str, tuple[dict, list[str]]] = {
    "min_rest_hours": ({"hours": HOURS}, ["hours"]),
    "max_consecutive_work_days": ({"days": {"type": "integer", "minimum": 1, "maximum": 31}}, ["days"]),
    "max_consecutive": ({"shifts": CODES, "count": {"type": "integer", "minimum": 1, "maximum": 31}, "chain_mode": CHAIN_MODE}, ["shifts", "count"]),
    "shift_count": ({"shifts": CODES, "min": COUNT, "max": COUNT}, ["shifts"]),
    "rest_after_block": ({"shifts": CODES, "min_block": {"type": "integer", "minimum": 1}, "max_block": {"type": "integer", "minimum": 1}, "hours": HOURS,
                         "chain_mode": CHAIN_MODE, "tolerance_minutes": {"type": "integer", "minimum": 0, "maximum": 240}}, ["shifts", "hours"]),
    "weekend_off": ({"min": COUNT, "guard": {"enum": ["jna_faq", "calendar_days", "adjacent_labels"]}}, ["min"]),
    "legal_holidays": ({"mode": {"enum": ["4weeks", "weekly"]}, "min": COUNT, "start_date": {"oneOf": [DATE, {"type": "null"}]},
                        "week_start": {"enum": ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]}}, ["mode"]),
    "forbidden_sequence": ({"sequence": {"type": "array", "minItems": 2, "maxItems": 7, "items": CODES_OR_STR}}, ["sequence"]),
    "reverse_rotation": ({"scope": {"enum": ["adjacent_days", "within_reset"]}, "reset_hours": {"type": "number", "minimum": 0, "maximum": 168}, "roles": {"type": "array", "minItems": 1, "items": {"type": "string"}}}, []),
    "next_day_must_be": ({"after": CODES, "allowed": CODES}, ["after", "allowed"]),
    "pair_with": ({"shifts": CODES, "if_skill": {"type": "string"}, "require_skill": {"type": "string"}, "min": {"type": "integer", "minimum": 1, "maximum": 10}},
                  ["shifts", "if_skill", "require_skill"]),
    "skill_min": ({"shifts": CODES, "skill": {"type": "string"}, "min": {"type": "integer", "minimum": 1, "maximum": 50}}, ["shifts", "skill", "min"]),
    "not_together": ({"staff": {"type": "array", "minItems": 2, "items": {"type": "string"}}, "shifts": CODES}, ["staff"]),
    "max_work_hours": ({"hours": HOURS, "legal_variable_month": {"type": "boolean"}}, []),
    "days_off": ({"codes": CODES, "min": COUNT, "max": COUNT}, []),
    "unavailable": ({"shifts": CODES, "weekdays": {"type": "array", "items": {"type": "integer", "minimum": 0, "maximum": 6}, "minItems": 1},
                     "dates": {"type": "array", "items": DATE, "minItems": 1}}, []),
    "shift_span_max": ({"hours": HOURS}, ["hours"]),
    "shift_start_not_before": ({"not_before": HHMM, "roles": {"type": "array", "items": {"type": "string"}}}, ["not_before"]),
    "break_minimum": ({"shifts": CODES, "min_break": {"type": "integer", "minimum": 0},
                       "tiers": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["over_hours", "min_break"],
                                                            "properties": {"over_hours": HOURS, "min_break": {"type": "integer", "minimum": 0}}}}}, []),
    "night_hours_avg": ({"max_avg_hours": HOURS, "window": {"type": "object", "additionalProperties": False, "required": ["start", "end"],
                                                           "properties": {"start": HHMM, "end": HHMM}},
                         "exclude_employment": {"type": "array", "items": {"type": "string"}}, "exclude_below_hours": {"type": "number", "minimum": 0},
                         "handover": {"type": "object", "additionalProperties": False, "required": ["minutes"],
                                      "properties": {"minutes": {"type": "integer", "minimum": 1, "maximum": 120}, "shifts": CODES}}},
                        ["max_avg_hours", "window"]),
    "fairness": ({"shifts": CODES, "metric": {"enum": ["count", "weekend_work"]}}, []),
}

TYPE_DOC_JA = {
    "min_rest_hours": "勤務と勤務の間隔を hours 時間以上あける",
    "max_consecutive_work_days": "連続勤務を days 日以内にする",
    "max_consecutive": "shifts の勤務の連続を count 回までにする（chain_mode: adjacent_nights=夜の区間が隣り合う／through_ake=明けだけをはさむ／either=どちらか。省略時 either）",
    "shift_count": "1か月の shifts の回数を min〜max 回にする（applies_to で人を絞れる）",
    "rest_after_block": "shifts が min_block〜max_block 回続いた後、次の勤務まで hours 時間以上あける（chain_mode は max_consecutive と同じ。tolerance_minutes: 「おおむね」の許容分）",
    "weekend_off": "土日とも休みを月 min 回以上（guard: jna_faq=土曜0:00〜月曜5:00に勤務なし／calendar_days=土日の暦日のみ／adjacent_labels=暦日＋金・月に夜勤なし。省略時 jna_faq）",
    "reverse_rotation": "逆循環（開始時刻が早くなる並び）を禁止。scope: adjacent_days=連続する日の勤務どうしだけ（省略時）／within_reset=間隔が reset_hours 時間（省略時48）未満。roles 省略時 day/evening/night",
    "legal_holidays": "暦日の休日を4週4日以上（mode 4weeks）または毎週1日以上（weekly）",
    "forbidden_sequence": "連続する日の並び sequence を禁止する（例 [深, 準]）",
    "next_day_must_be": "after の翌日は allowed のどれかにする（例: 夜勤明けは休み）",
    "pair_with": "shifts で if_skill の人がいる日は require_skill の人を min 人以上同じ勤務に",
    "skill_min": "各日 shifts ごとに skill を持つ人を min 人以上",
    "not_together": "staff のうち2人以上を同じ日の同じ勤務にしない",
    "max_work_hours": "月の労働時間を hours 時間以下（legal_variable_month: 労基法32条の2の枠）",
    "days_off": "1か月の休み（codes）を min〜max 日にする",
    "unavailable": "applies_to の人を shifts へ入れない（weekdays 0=月〜6=日 / dates で日を限定。省略で全日）",
    "shift_span_max": "シフト定義: 拘束時間 hours 時間以内",
    "shift_start_not_before": "シフト定義: 始業を not_before より前にしない",
    "break_minimum": "シフト定義: 休憩時間の下限",
    "night_hours_avg": "月平均夜勤時間数を max_avg_hours 以下（診療報酬の72時間要件の目安。handover: 申し送り時間を除く場合の分数と対象勤務）",
    "fairness": "shifts の回数（metric weekend_work なら土日祝勤務）の差を小さくする（努力目標）",
}


def rule_schema() -> dict:
    branches = []
    for t, (props, req) in TYPES.items():
        branches.append({
            "if": {"properties": {"type": {"const": t}}, "required": ["type"]},
            "then": {"properties": {**COMMON, **props}, "required": ["type", *req], "additionalProperties": False},
        })
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://example.invalid/kinmu-solver/rules.schema.json",
        "title": "kinmu-solver rule",
        "type": "object",
        "required": ["type"],
        "properties": {"type": {"enum": list(TYPES)}},
        "allOf": branches,
    }


def rules_file_schema() -> dict:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "kinmu-solver rules file",
        "type": "object",
        "anyOf": [{"required": ["rules"]}, {"required": ["questions"]}],
        "additionalProperties": False,
        "properties": {
            "rules": {"type": "array", "items": {"$ref": "#/$defs/rule"}},
            "questions": {"type": "array", "items": {"type": "string"}, "description": "変換できなかった・確認が必要な点"},
        },
        "$defs": {"rule": rule_schema()},
    }


def dump(dirpath: Path):
    dirpath.mkdir(parents=True, exist_ok=True)
    (dirpath / "rule.schema.json").write_text(json.dumps(rule_schema(), ensure_ascii=False, indent=2), encoding="utf-8")
    (dirpath / "rules-file.schema.json").write_text(json.dumps(rules_file_schema(), ensure_ascii=False, indent=2), encoding="utf-8")


_V = Draft202012Validator(rules_file_schema())


def _existing_rules(cfg) -> dict:
    return {r["id"]: r for r in cfg.rules if r.get("id")}


def expand_overrides(doc: dict, cfg) -> tuple[dict, list[str], list[str]]:
    """A rule whose id matches a rule already in the ward (built-in preset or ward.yaml) is a settings override.
    kinmu merges it as {**existing, **override} when it loads ward.yaml, so the override may omit 'type'.
    Returns (doc with overrides merged, for validation; errors; human-readable notes)."""
    if cfg is None or not isinstance(doc, dict) or not isinstance(doc.get("rules"), list):
        return doc, [], []
    existing, errs, notes, rules = _existing_rules(cfg), [], [], []
    for k, r in enumerate(doc["rules"]):
        if isinstance(r, dict) and "type" not in r and r.get("id") not in existing:
            near = [i for i in existing if i.split("-")[0] == str(r.get("id", "")).split("-")[0]][:6]
            errs.append(f"rules[{k}]({r.get('id')}): 種別 type がありません。既存ルールの設定だけを変えるときは、id を ward に実在するルールの id に合わせてください"
                        f"（この病棟のルール id の例: {', '.join(near or list(existing)[:6])}。一覧は kinmu presets）")
            rules.append(r)
            continue
        if not isinstance(r, dict) or "id" not in r or r["id"] not in existing:
            rules.append(r)
            continue
        base = existing[r["id"]]
        where = f"rules[{k}]({r['id']})"
        if "type" in r and r["type"] != base["type"]:
            errs.append(f"{where}: この id は既存ルール（種別 {base['type']}）と同じです。別の id にするか、種別を {base['type']} にして設定だけ変えてください"
                        "（黙って別のルールに置き換わるのを防ぐための検査です）")
            rules.append(r)
            continue
        changed = [f"{a}={b}" for a, b in r.items() if a not in ("id", "type", "text") and base.get(a) != b]
        notes.append(f"既存ルール {r['id']} の設定を上書き: " + (", ".join(changed) or "（変更なし）"))
        rules.append({**base, **r})
    return {**doc, "rules": rules}, errs, notes


def override_notes(doc: dict, cfg) -> list[str]:
    return expand_overrides(doc, cfg)[2]


def validate_rules(doc: dict, cfg=None) -> list[str]:
    """Return a list of Japanese error messages (empty = valid)."""
    doc, errs, _ = expand_overrides(doc, cfg)
    if errs:
        return errs
    errs = []
    for e in sorted(_V.iter_errors(doc), key=lambda e: list(e.path)):
        loc = "/".join(str(p) for p in e.path) or "(root)"
        errs.append(f"スキーマ違反 {loc}: {e.message}")
    if errs:
        return errs
    ids = set()
    for k, r in enumerate(doc.get("rules", [])):
        where = f"rules[{k}]({r.get('id', r['type'])})"
        if r.get("id") in ids:
            errs.append(f"{where}: id が重複しています")
        ids.add(r.get("id"))
        b = r.get("basis") or {"kind": "facility"}
        if b["kind"] in ("law", "guideline", "reimbursement") and not (b.get("source") and b.get("section")):
            errs.append(f"{where}: 法令・指針・診療報酬を根拠とする場合は source と section が必須です（出典なしで法的根拠を名乗れません）")
        elif cfg is not None and b["kind"] != "facility" and b.get("source") and b["source"] not in cfg.sources:
            errs.append(f"{where}: 出典「{b['source']}」は登録された出典ではありません（登録済み: {', '.join(cfg.sources)}）。"
                        "条文の番号を推測で書くことはできません。根拠が確かでなければ basis は {kind: facility} にしてください")
        for a, bb in (("min", "max"), ("min_block", "max_block")):
            if a in r and bb in r and r[a] > r[bb]:
                errs.append(f"{where}: {a} が {bb} より大きいです")
        if r["type"] == "shift_count" and "min" not in r and "max" not in r:
            errs.append(f"{where}: min か max のどちらかが必要です")
        if r["type"] == "days_off" and "min" not in r and "max" not in r:
            errs.append(f"{where}: min か max のどちらかが必要です")
        if r["type"] == "max_work_hours" and not ("hours" in r or r.get("legal_variable_month")):
            errs.append(f"{where}: hours か legal_variable_month が必要です")
        if r["type"] == "legal_holidays" and r.get("mode") == "weekly" and "week_start" not in r:
            errs.append(f"{where}: mode weekly には week_start が必要です")
        if r["type"] == "night_hours_avg":
            errs += _check_night_window(r["window"], where)
        if cfg is not None:
            errs += _semantic(cfg, r, where)
    return errs


def _check_night_window(w, where) -> list[str]:
    """保医発 別添2 第2 4(3)ア: 夜勤時間帯 = 22:00〜翌5:00を含む連続16時間。"""
    from .model import parse_hhmm
    a, b = parse_hhmm(w["start"]), parse_hhmm(w["end"])
    length = (b - a) % (24 * 60) or 24 * 60
    inside = (22 * 60 - a) % (24 * 60) + 7 * 60 <= length  # 22:00 から翌5:00までが窓に収まるか
    if length != 16 * 60 or not inside:
        return [f"{where}.window: 夜勤時間帯は「午後10時から翌日の午前5時までの時間を含めた連続する16時間」です（保医発 別添2 第2 4(3)ア）。{w['start']}〜{w['end']}はこれに当てはまりません"]
    return []


def _semantic(cfg, r, where) -> list[str]:
    errs = []
    for key in ("shifts", "after", "allowed", "codes"):
        if key in r:
            try:
                cfg.expand(r[key])
            except ValueError as e:
                errs.append(f"{where}.{key}: {e}")
    if (r.get("handover") or {}).get("shifts"):
        try:
            cfg.expand(r["handover"]["shifts"])
        except ValueError as e:
            errs.append(f"{where}.handover.shifts: {e}")
    if r.get("roles") and r["type"] == "reverse_rotation":
        known = {s.role for s in cfg.shifts.values()}
        for ro in r["roles"]:
            if ro not in known:
                errs.append(f"{where}.roles: 勤務の role「{ro}」を持つ勤務がありません")
    if "sequence" in r:
        for e in r["sequence"]:
            try:
                cfg.expand(e)
            except ValueError as ex:
                errs.append(f"{where}.sequence: {ex}")
    names = {s.id for s in cfg.staff} | {s.name for s in cfg.staff}
    people = list(r.get("staff", [])) if r["type"] == "not_together" else []
    sel = r.get("applies_to") or {}
    people += sel.get("staff", []) + sel.get("staff_exclude", [])
    for p in people:
        if p not in names:
            errs.append(f"{where}: 職員「{p}」が名簿にいません")
    skills = {k for s in cfg.staff for k in s.skills}
    for key in ("if_skill", "require_skill", "skill"):
        if key in r and r[key] not in skills:
            errs.append(f"{where}: 資格・属性「{r[key]}」を持つ職員が名簿にいません")
    for key in ("skills_any", "skills_none"):
        for k in sel.get(key, []):
            if k not in skills:
                errs.append(f"{where}: 資格・属性「{k}」を持つ職員が名簿にいません")
    return errs
