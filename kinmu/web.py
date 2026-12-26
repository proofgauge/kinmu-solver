"""Tiny local web UI (stdlib only). Runs on 127.0.0.1; nothing leaves the PC."""
from __future__ import annotations

import base64
import json
import secrets
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .checker import WD, check
from .io_excel import read_roster, write_xlsx
from .model import load_config
from .report import fairness, summarize, text_report

PAGE = """<!doctype html><html lang="ja"><meta charset="utf-8"><title>kinmu-solver</title>
<style>
body{font-family:system-ui,'Hiragino Sans','Noto Sans JP',sans-serif;margin:20px;color:#222}
button{font-size:15px;padding:8px 16px;margin-right:8px;border-radius:6px;border:1px solid #888;background:#fff;cursor:pointer}
button.primary{background:#1f6feb;color:#fff;border-color:#1f6feb}
table{border-collapse:collapse;font-size:12px;margin-top:10px}
td,th{border:1px solid #ccc;padding:2px 4px;text-align:center;min-width:16px}
td.name{text-align:left;white-space:nowrap}
.we{color:#c00}.r-evening{background:#fce4d6}.r-night{background:#ddebf7}.r-long_night{background:#ddebf7}
.r-off{background:#eee}.r-leave{background:#e2efda}.r-ake{background:#ededed}.bad{outline:2px solid #c00;color:#c00;font-weight:bold}
pre{background:#f6f8fa;padding:10px;white-space:pre-wrap;font-size:13px}
.kpi{display:inline-block;margin:6px 16px 6px 0;font-size:18px}.kpi b{font-size:26px}
</style>
<h2>勤務表ソルバー <small>kinmu-solver（ローカルで動作・データは外に出ません）</small></h2>
<div id="ward"></div>
<p><button class="primary" onclick="solve()">勤務表を自動作成</button>
<label><input type="checkbox" id="strict">必須条件を緩和しない</label>
<label><button onclick="document.getElementById('f').click()">手作りの勤務表を検査（xlsx/CSV）</button></label>
<input type="file" id="f" accept=".xlsx,.csv" style="display:none" onchange="checkFile(this.files[0])">
<a id="dl" style="display:none" download="roster.xlsx">検査結果つきExcelをダウンロード</a></p>
<div id="kpi" aria-live="polite"></div><div id="grid"></div><pre id="rep" role="status"></pre>
<script>
async function info(){const r=await fetch('/info');const j=await r.json();document.getElementById('ward').textContent=j.ward+' / '+j.month+' / 職員'+j.staff+'人 / ルール'+j.rules+'件'}
const byId = id => document.getElementById(id);
function resetResult(message) {
 byId('kpi').replaceChildren();
 byId('grid').replaceChildren();
 byId('rep').textContent = message;
 byId('dl').style.display = 'none';
 byId('dl').removeAttribute('href');
}
function render(j) {
 if (j.error) return resetResult(j.error);
 const k = byId('kpi');
 function metric(label, value, unit, color) {
  const span = document.createElement('span');
  span.className = 'kpi';
  const b = document.createElement('b');
  b.textContent = value;
  if (color) b.style.color = color;
  span.append(label + ' ', b, unit);
  k.append(span);
 }
 if (j.seconds != null) metric('計算時間', j.seconds, '秒');
 metric('必須設定の違反', j.summary.hard, '件', j.summary.hard ? '#c00' : '#080');
 metric('努力目標の未達', j.summary.soft, '件');
 for (const g of j.fair.groups || []) metric(g.label, g.min + '〜' + g.max, '回');
 const table = document.createElement('table');
 const head = table.insertRow();
 function heading(title, cls = '') {
  const cell = document.createElement('th');
  cell.className = cls;
  cell.textContent = title;
  head.append(cell);
  return cell;
 }
 heading('氏名');
 for (const day of j.days) heading(day.d, day.we ? 'we' : '').append(document.createElement('br'), day.w);
 for (const person of j.rows) {
  const row = table.insertRow();
  const name = row.insertCell();
  name.className = 'name';
  name.textContent = person.name;
  person.codes.forEach((code, index) => {
   const cell = row.insertCell();
   cell.textContent = code;
   cell.className = 'r-' + (j.roles[code] || '') + (person.bad.includes(index) ? ' bad' : '');
   cell.title = person.why[index] || '';
  });
 }
 byId('grid').replaceChildren(table);
 byId('rep').textContent = j.report;
 byId('dl').href = j.download;
 byId('dl').style.display = 'inline';
}
async function request(path, payload) {
 const controls = document.querySelectorAll('input,button');
 controls.forEach(el => el.disabled = true);
 resetResult('計算中…');
 try {
  const response = await fetch(path, {
   method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)
  });
  const result = await response.json();
  if (!response.ok && !result.error) throw Error();
  render(result);
 } catch {
  resetResult('結果を取得できませんでした。ローカルサーバーを確認してください。');
 } finally {
  controls.forEach(el => el.disabled = false);
 }
}
function solve() { return request('/solve', {strict: byId('strict').checked}); }
function checkFile(file) {
 if (!file) return;
 byId('f').value = '';
 resetResult('読み込み中…');
 if (file.size > 8 * 1024 * 1024) return resetResult('ファイルは8 MiB以内にしてください。');
 const controls = document.querySelectorAll('input,button');
 controls.forEach(el => el.disabled = true);
 const reader = new FileReader();
 reader.onload = () => request('/check', {name:file.name, data:reader.result.split(',')[1]});
 reader.onerror = reader.onabort = () => {
  controls.forEach(el => el.disabled = false);
  resetResult('ファイルを読み込めませんでした。');
 };
 reader.readAsDataURL(file);
}
info();
</script></html>"""


class _Server(ThreadingHTTPServer):
    """The last workbook and its URL belong to one running server."""

    def __init__(self, address, cfg):
        self.cfg = cfg
        self.download = None
        self.lock = threading.Lock()
        super().__init__(address, H)


def _payload(cfg, roster, seconds=None, *, server=None):
    vs = check(cfg, roster)
    problems = [v.message for v in vs if v.rule_id == "structure"]
    if problems:
        raise ValueError("勤務記号を確認してください: " + " / ".join(problems))
    bad = {}
    for v in vs:
        if v.level == "hard" and v.staff and len(v.days) <= 10:
            for d in v.days:
                bad.setdefault(v.staff, {})[d] = v.message
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "r.xlsx"
        write_xlsx(cfg, roster, p, vs)
        url = "/download/" + secrets.token_urlsafe(18)
        if server is not None:
            server.download = (url, p.read_bytes())
    return {
        "download": url,
        "seconds": None if seconds is None else round(seconds, 1),
        "summary": summarize(vs),
        "fair": {k: v for k, v in fairness(cfg, roster).items() if k != "staff"},
        "days": [{"d": d + 1, "w": WD[cfg.date(d).weekday()], "we": cfg.is_weekend(d)} for d in range(cfg.ndays)],
        "roles": {c: s.role for c, s in cfg.shifts.items()},
        "rows": [{"name": s.name, "codes": roster[s.id], "bad": list(bad.get(s.name, {})),
                  "why": {str(k): m for k, m in bad.get(s.name, {}).items()}} for s in cfg.staff],
        "report": text_report(cfg, roster, vs),
    }


class H(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        b = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass

    def do_GET(self):
        cfg = self.server.cfg
        if self.path == "/":
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if self.path == "/info":
            return self._send(200, json.dumps({"ward": cfg.ward, "month": f"{cfg.year}-{cfg.month:02d}", "staff": len(cfg.staff), "rules": len(cfg.rules)}, ensure_ascii=False))
        if self.path.startswith("/download/"):
            download = self.server.download
            if not download or download[0] != self.path:
                return self._send(410, "結果が更新されました。もう一度作成または検査してください。", "text/plain; charset=utf-8")
            return self._send(200, download[1], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                              {"Content-Disposition": "attachment; filename=roster.xlsx"})
        self._send(404, "{}")

    def _result(self, data, status=200):
        self._send(status, json.dumps(data, ensure_ascii=False, allow_nan=False))

    def do_POST(self):
        if self.path not in ("/solve", "/check"):
            return self._result({}, 404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= 12 * 1024 * 1024:
                return self._result({"error": "データが大きすぎます。"}, 413)
            data = json.loads(self.rfile.read(size)) if size else {}
            if not isinstance(data, dict):
                raise TypeError
        except (TypeError, ValueError):
            return self._result({"error": "送信内容を確認してください。"}, 400)
        with self.server.lock:
            self.server.download = None
            try:
                result = self._solve(data) if self.path == "/solve" else self._check(data)
            except (TypeError, ValueError, OSError) as exc:
                return self._result({"error": f"処理できませんでした: {exc}"}, 400)
        self._result(result)

    def _solve(self, data):
        from .solver import solve

        cfg = self.server.cfg
        strict = data.get("strict", False)
        if not isinstance(strict, bool):
            raise TypeError("必須条件の指定を確認してください。")
        r = solve(cfg, time_limit=15, relax_on_infeasible=not strict)
        if r.roster is None:
            message = f"作成できませんでした（{r.status}）" + " ".join(r.notes)
            return {"error": message, "status": r.status}
        if strict and (r.relaxed or any(item.level == "hard" for item in check(cfg, r.roster))):
            return {"error": "必須条件の違反があるため、保存できません。"}
        out = _payload(cfg, r.roster, r.seconds, server=self.server)
        if r.relaxed:
            out["report"] = "注意: " + " ".join(r.notes) + "\n\n" + out["report"]
        return out

    def _check(self, data):
        cfg = self.server.cfg
        name, encoded = data.get("name"), data.get("data")
        if not isinstance(name, str) or not isinstance(encoded, str):
            raise TypeError("勤務表のファイルを選択してください。")
        suffix = Path(name).suffix.lower()
        if suffix not in (".xlsx", ".csv"):
            raise ValueError("xlsx または CSV を選択してください。")
        content = base64.b64decode(encoded, validate=True)
        if len(content) > 8 * 1024 * 1024:
            raise ValueError("ファイルは8 MiB以内にしてください。")
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / ("input" + suffix)
            path.write_bytes(content)
            try:
                roster, warns = read_roster(cfg, path)
            except Exception as exc:  # noqa: BLE001 - malformed spreadsheets raise library-specific exceptions
                return {"error": f"読み込めませんでした: {exc}"}
        if len(roster) < len(cfg.staff):
            return {"error": "名簿の全員分が見つかりません: " + " / ".join(warns)}
        return _payload(cfg, roster, server=self.server)


def make_server(ward_path, port=8765):
    return _Server(("127.0.0.1", port), load_config(ward_path))


def serve(ward_path, port=8765):
    srv = make_server(ward_path, port)
    print(f"http://127.0.0.1:{port} を開いてください（Ctrl+C で終了）")
    srv.serve_forever()
