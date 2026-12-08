"""Plain-Japanese rules -> rule YAML.

Two zero-cost paths and one optional paid path:
  1. Grok Bot skill (skills/kinmu-rules/SKILL.md): the bot reads the ward file,
     writes the rules, and runs `kinmu validate-rules`. No API key.
  2. `kinmu rules-prompt`: prints a self-contained prompt to paste into any Grok
     chat. The answer is then checked with `kinmu validate-rules`.
  3. `kinmu nl --xai`: calls the xAI API ONLY if XAI_API_KEY is set (user pays).
Whatever path is used, output must pass schema.validate_rules before use.
"""
from __future__ import annotations

import json
import os
import urllib.request

import yaml

from .model import Config
from .schema import TYPE_DOC_JA, rules_file_schema, validate_rules

SYSTEM = """あなたは看護・介護の勤務表ルールを、kinmu-solver のルールYAMLに変換する係です。
厳守事項:
- 出力は JSON のみ: {"rules": [...], "questions": [...]}。スキーマ外のキーは書かない。
- 1つの文につき原則1ルール。元の文を text に必ず入れる。id は英小文字・数字・ハイフン。
- 勤務記号・職員名・資格名は、下の「病棟の情報」にあるものだけを使う。「〜さん」は名簿の氏名に直す。
- 根拠 basis は原則 {"kind": "facility"}。利用者が条文や指針の箇所を明示した場合だけ law/guideline とし、source と section を書く。法律や指針の数字を推測で書かない。
- 「必ず」「〜しない」は level: hard。「なるべく」「できれば」は level: soft（weight 1〜100）。
- 意味が2通り以上に取れる、名簿にない人・記号が出てくる、数値がない、といった場合はルールを作らず questions に日本語で質問を書く。
- 曜日は 0=月 1=火 2=水 3=木 4=金 5=土 6=日。
- 「夜勤」は @night（22時〜5時にかかる勤務すべて）、「勤務」は @work、「休み」は @off で指定できる。
"""


def ward_context(cfg: Config) -> str:
    sh = [f"- {c}: {s.name}" + (f" {s.start // 60:02d}:{s.start % 60:02d}-{s.end // 60:02d}:{s.end % 60:02d}" if s.is_work else "（休み）")
          + (" [夜勤]" if s.night else "") for c, s in cfg.shifts.items()]
    skills = sorted({k for s in cfg.staff for k in s.skills})
    emp = sorted({s.employment for s in cfg.staff})
    names = "、".join(s.name for s in cfg.staff)
    types = "\n".join(f"- {t}: {d}" for t, d in TYPE_DOC_JA.items())
    return (f"病棟の情報\n勤務記号:\n" + "\n".join(sh) + f"\n資格・属性: {'、'.join(skills)}\n雇用形態: {'、'.join(emp)}\n職員: {names}\n\n"
            f"使えるルール種別:\n{types}\n")


def build_prompt(cfg: Config, text: str) -> str:
    schema = json.dumps(rules_file_schema(), ensure_ascii=False)
    return f"{SYSTEM}\n{ward_context(cfg)}\nJSONスキーマ:\n{schema}\n\n変換する文:\n{text.strip()}\n"


def parse_answer(answer: str) -> dict:
    s = answer.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1].rsplit("```", 1)[0]
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return yaml.safe_load(s)


def call_xai(cfg: Config, text: str, model: str | None = None, timeout: int = 60) -> tuple[dict, list[str]]:
    """Optional. Uses the user's own XAI_API_KEY. Never called by the tests."""
    key = os.environ.get("XAI_API_KEY")
    if not key:
        raise RuntimeError("XAI_API_KEY が設定されていません（--xai は任意機能です。キーなしなら Grok Bot スキルか rules-prompt を使ってください）")
    body = {
        "model": model or os.environ.get("XAI_MODEL", "grok-4.7"),
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": build_prompt(cfg, text)}],
        "temperature": 0,
        "response_format": {"type": "json_schema", "json_schema": {"name": "kinmu_rules", "schema": rules_file_schema()}},
    }
    req = urllib.request.Request("https://api.x.ai/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    doc = parse_answer(data["choices"][0]["message"]["content"])
    return doc, validate_rules(doc, cfg)
