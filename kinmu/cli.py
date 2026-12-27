"""Command line: kinmu solve / check / validate-rules / rules-prompt / nl / presets / schema / serve."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

from . import __version__
from .checker import check
from .delivery import staged_reports, validate_paths
from .io_excel import read_roster, write_csv, write_xlsx
from .model import load_config
from .report import fairness, summarize, text_report


def cmd_solve(a):
    cfg = load_config(a.ward)
    out = Path(a.out)
    xlsx, csv, report, result = (out / name for name in ("roster.xlsx", "roster.csv", "report.txt", "result.json"))
    targets = [xlsx, csv, report, result]
    sources = [Path(a.ward), *cfg.include_files]
    validate_paths(targets, sources)
    from .solver import solve

    print(f"勤務表を作成中… {cfg.ward} {cfg.year}年{cfg.month}月 職員{len(cfg.staff)}人 ルール{len(cfg.rules)}件（探索時間は合計{a.time:g}秒まで）", file=sys.stderr)
    r = solve(cfg, time_limit=a.time, workers=a.workers, seed=a.seed, relax_on_infeasible=not a.strict)
    if r.roster is None:
        print(f"作成できませんでした（{r.status}）。出力は更新していません。", file=sys.stderr)
        for note in r.notes:
            print(note, file=sys.stderr)
        return 2
    v = check(cfg, r.roster)
    if a.strict and (r.relaxed or any(item.level == "hard" for item in v)):
        print("必須条件の違反があるため、出力は更新していません。", file=sys.stderr)
        return 1
    with staged_reports(targets, sources) as stage:
        write_xlsx(cfg, r.roster, stage[xlsx], v)
        write_csv(cfg, r.roster, stage[csv])
        rep = text_report(cfg, r.roster, v, title="自動作成した勤務表の検査")
        warnings = "".join("注意: " + note + "\n" for note in r.notes)
        stage[report].write_text(warnings + rep, encoding="utf-8")
        meta = {"status": r.status, "seconds": round(r.seconds, 2),
                "first_solution_seconds": round(r.first_solution_seconds, 2) if r.first_solution_seconds is not None else None,
                "relaxed": r.relaxed, "strict": a.strict, "notes": r.notes,
                "violations": summarize(v), "fairness": {k: x for k, x in fairness(cfg, r.roster).items() if k != "staff"}}
        stage[result].write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    for n in r.notes:
        print("注意: " + n)
    print(rep)
    fs = f"探索{r.first_solution_seconds:.1f}秒で最初の案、" if r.first_solution_seconds is not None else ""
    label = "参考案" if r.relaxed else ("最適案" if r.status == "OPTIMAL" else "候補案")
    print(f"\n完了: {fs}合計{r.seconds:.1f}秒で{label}（{r.status}）→ {out/'roster.xlsx'}, {out/'roster.csv'}")
    return 0 if summarize(v)["hard"] == 0 else 1


def cmd_check(a):
    cfg = load_config(a.ward)
    for option, name, suffix in (("--out", a.out, ".xlsx"), ("--json", a.json, ".json")):
        if name and Path(name).suffix.lower() not in ("", suffix):
            raise ValueError(f"{option} の出力には {suffix} を指定してください: {name}")
    targets = [Path(path) for path in (a.out, a.json) if path]
    sources = [Path(a.ward), Path(a.roster), *cfg.include_files]
    validate_paths(targets, sources)
    try:
        roster, warns = read_roster(cfg, a.roster)
    except ValueError as exc:
        print(f"勤務表を読み込めません: {exc}", file=sys.stderr)
        return 2
    for w in warns:
        print("読み込み注意: " + w)
    if len(roster) < len(cfg.staff):
        print("名簿の全員分が見つからないため検査できません。")
        return 2
    v = check(cfg, roster)
    problems = [item.message for item in v if item.rule_id == "structure"]
    if problems:
        print("勤務記号を確認してください。検査結果は更新していません。", file=sys.stderr)
        for problem in problems:
            print(problem, file=sys.stderr)
        return 2
    print(text_report(cfg, roster, v, title=f"勤務表チェック（{Path(a.roster).name}）"))
    with staged_reports(targets, sources) as stage:
        if a.out:
            write_xlsx(cfg, roster, stage[Path(a.out)], v, title="（検査結果つき）")
        if a.json:
            data = json.dumps([x.as_dict(cfg) for x in v], ensure_ascii=False, indent=2)
            stage[Path(a.json)].write_text(data, encoding="utf-8")
    if a.out:
        print(f"\n検査結果つきExcel: {a.out}（違反のセルは赤字、コメントに理由）")
    return 0 if summarize(v)["hard"] == 0 else 1


def cmd_validate(a):
    from .schema import override_notes, validate_rules
    doc = yaml.safe_load(Path(a.rules).read_text(encoding="utf-8"))
    if isinstance(doc, list):
        doc = {"rules": doc}
    cfg = load_config(a.ward) if a.ward else None
    errs = validate_rules(doc, cfg)
    if errs:
        print("NG: ルールファイルに問題があります")
        for e in errs:
            print("  - " + e)
        return 1
    print(f"OK: {len(doc.get('rules', []) or [])}件のルールはスキーマと名簿に合っています")
    for n in override_notes(doc, cfg):
        print("  " + n)
    for q in doc.get("questions", []) or []:
        print("  確認したい点: " + q)
    return 0


def cmd_prompt(a):
    from .nl import build_prompt
    cfg = load_config(a.ward)
    text = a.text if a.text else sys.stdin.read()
    print(build_prompt(cfg, text))
    return 0


def cmd_nl(a):
    from .nl import call_xai
    cfg = load_config(a.ward)
    if not a.xai:
        print("キー不要の方法: Grok Bot に skills/kinmu-rules/SKILL.md を読ませるか、`kinmu rules-prompt` の出力をGrokに貼ってください。\nxAI API を自分のキーで使う場合だけ --xai を付けます（XAI_API_KEY が必要・課金は利用者）。")
        return 2
    doc, errs = call_xai(cfg, a.text, a.model)
    print(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False))
    if errs:
        print("検証NG:\n  - " + "\n  - ".join(errs))
        return 1
    print("検証OK")
    return 0


def cmd_presets(a):
    pdir = Path(__file__).parent / "presets"
    for f in sorted(pdir.glob("*.yaml")):
        d = yaml.safe_load(f.read_text(encoding="utf-8"))
        print(f"\n## {f.name}")
        for sid, s in (d.get("sources") or {}).items():
            print(f"  出典 {sid}: {s['title']} {s['url']}")
        for r in d.get("rules", []):
            b = r.get("basis", {})
            print(f"  - {r['id']} [{b.get('kind')}/{r.get('level', 'hard')}] {b.get('section', '')}")
            if b.get("quote"):
                print(f"      「{b['quote']}」")
    return 0


def cmd_schema(a):
    from .schema import dump
    dump(Path(a.out))
    print(f"wrote {a.out}/rule.schema.json, rules-file.schema.json")
    return 0


def cmd_serve(a):
    from .web import serve
    serve(a.ward, a.port)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="kinmu", description="看護・介護の勤務表を作る・検査する（kinmu-solver）")
    p.add_argument("--version", action="version", version=__version__)
    sp = p.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("solve", help="勤務表を自動作成（Excel/CSV と検査レポートを出力）")
    s.add_argument("ward")
    s.add_argument("-o", "--out", default="out")
    s.add_argument("--time", type=float, default=20.0, help="探索時間の合計上限（秒）。モデル準備と書き出しは別")
    s.add_argument("--strict", action="store_true", help="必須条件を緩和せず、検査で必須の違反があれば保存しない")
    s.add_argument("--workers", type=int, default=8)
    s.add_argument("--seed", type=int, default=1)
    s.set_defaults(fn=cmd_solve)
    c = sp.add_parser("check", help="既存の勤務表（xlsx/CSV、どのツールで作ったものでも）を検査")
    c.add_argument("ward")
    c.add_argument("roster")
    c.add_argument("-o", "--out", help="検査結果つきExcelの出力先（.xlsx）")
    c.add_argument("--json", help="違反一覧をJSONで出力（.json）")
    c.set_defaults(fn=cmd_check)
    v = sp.add_parser("validate-rules", help="ルールYAMLをスキーマと名簿で検証（Grokが書いたルールの検品）")
    v.add_argument("rules")
    v.add_argument("--ward")
    v.set_defaults(fn=cmd_validate)
    q = sp.add_parser("rules-prompt", help="自然文ルールをGrokに変換させるためのプロンプトを出力（キー不要）")
    q.add_argument("ward")
    q.add_argument("text", nargs="?")
    q.set_defaults(fn=cmd_prompt)
    n = sp.add_parser("nl", help="自然文ルールをxAI APIで変換（任意。XAI_API_KEY が必要）")
    n.add_argument("ward")
    n.add_argument("text")
    n.add_argument("--xai", action="store_true")
    n.add_argument("--model")
    n.set_defaults(fn=cmd_nl)
    sp.add_parser("presets", help="組み込みルールと出典の一覧").set_defaults(fn=cmd_presets)
    sc = sp.add_parser("schema", help="JSONスキーマを書き出す")
    sc.add_argument("-o", "--out", default="schema")
    sc.set_defaults(fn=cmd_schema)
    w = sp.add_parser("serve", help="ローカルWeb画面（http://127.0.0.1:8765）")
    w.add_argument("ward")
    w.add_argument("--port", type=int, default=8765)
    w.set_defaults(fn=cmd_serve)
    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except (ValueError, OSError) as exc:
        if a.fn not in (cmd_check, cmd_solve):
            raise
        print(f"勤務表を処理できません: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
