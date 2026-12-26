"""Tiny local web UI (stdlib only). Runs on 127.0.0.1; nothing leaves the PC."""
from __future__ import annotations

import base64
import json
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
<label><button onclick="document.getElementById('f').click()">手作りの勤務表を検査（xlsx/CSV）</button></label>
<input type="file" id="f" accept=".xlsx,.csv" style="display:none" onchange="checkFile(this.files[0])">
<a id="dl" style="display:none" href="/download">検査結果つきExcelをダウンロード</a></p>
<div id="kpi"></div><div id="grid"></div><pre id="rep"></pre>
<script>
async function info(){const r=await fetch('/info');const j=await r.json();document.getElementById('ward').textContent=j.ward+' / '+j.month+' / 職員'+j.staff+'人 / ルール'+j.rules+'件'}
function render(j){
 const k=document.getElementById('kpi');
 k.innerHTML=(j.seconds!=null?`<span class="kpi">最初の案まで <b>${j.seconds}</b>秒</span>`:'')+
  `<span class="kpi">必須設定の違反 <b style="color:${j.summary.hard?'#c00':'#080'}">${j.summary.hard}</b>件</span>`+
  `<span class="kpi">努力目標の未達 <b>${j.summary.soft}</b>件</span>`+
  (j.fair.groups||[]).map(g=>`<span class="kpi">${g.label}: ${g.min}〜${g.max}回</span>`).join('');
 let h='<table><tr><th>氏名</th>'+j.days.map(d=>`<th class="${d.we?'we':''}">${d.d}<br>${d.w}</th>`).join('')+'</tr>';
 for(const s of j.rows){h+=`<tr><td class="name">${s.name}</td>`+s.codes.map((c,i)=>`<td class="r-${j.roles[c]||''} ${s.bad.includes(i)?'bad':''}" title="${(s.why[i]||'').replace(/"/g,'')}">${c}</td>`).join('')+'</tr>'}
 document.getElementById('grid').innerHTML=h+'</table>';
 document.getElementById('rep').textContent=j.report;
 document.getElementById('dl').style.display='inline';
}
async function solve(){document.getElementById('rep').textContent='計算中…';const r=await fetch('/solve',{method:'POST'});render(await r.json())}
function checkFile(f){const rd=new FileReader();rd.onload=async()=>{const b64=rd.result.split(',')[1];
 const r=await fetch('/check',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:f.name,data:b64})});
 const j=await r.json(); if(j.error){document.getElementById('rep').textContent=j.error}else render(j)};rd.readAsDataURL(f)}
info();
</script></html>"""


class _State:
    cfg = None
    ward_path = None
    last_xlsx: bytes | None = None
    lock = threading.Lock()


def _payload(cfg, roster, seconds=None):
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
        _State.last_xlsx = p.read_bytes()
    return {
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
        self.send_header("Content-Length", str(len(b)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass

    def do_GET(self):
        cfg = _State.cfg
        if self.path == "/":
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if self.path == "/info":
            return self._send(200, json.dumps({"ward": cfg.ward, "month": f"{cfg.year}-{cfg.month:02d}", "staff": len(cfg.staff), "rules": len(cfg.rules)}, ensure_ascii=False))
        if self.path == "/download" and _State.last_xlsx:
            return self._send(200, _State.last_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                              {"Content-Disposition": "attachment; filename=roster.xlsx"})
        self._send(404, "{}")

    def do_POST(self):
        from .solver import solve
        cfg = _State.cfg
        n = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(n) if n else b""
        with _State.lock:
            if self.path in ("/solve", "/check"):
                _State.last_xlsx = None
            if self.path == "/solve":
                r = solve(cfg, time_limit=15)
                if r.roster is None:
                    return self._send(200, json.dumps({"error": f"作成できませんでした（{r.status}）"}, ensure_ascii=False))
                out = _payload(cfg, r.roster, r.seconds)
                if r.relaxed:
                    out["report"] = "注意: " + " ".join(r.notes) + "\n\n" + out["report"]
                return self._send(200, json.dumps(out, ensure_ascii=False))
            if self.path == "/check":
                j = json.loads(body)
                suffix = ".xlsx" if j["name"].lower().endswith("xlsx") else ".csv"
                with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
                    tf.write(base64.b64decode(j["data"]))
                try:
                    roster, warns = read_roster(cfg, tf.name)
                    if len(roster) < len(cfg.staff):
                        return self._send(200, json.dumps({"error": "名簿の全員分が見つかりません: " + " / ".join(warns)}, ensure_ascii=False))
                    return self._send(200, json.dumps(_payload(cfg, roster), ensure_ascii=False))
                except Exception as e:  # noqa: BLE001 - show the user what went wrong
                    return self._send(200, json.dumps({"error": f"読み込めませんでした: {e}"}, ensure_ascii=False))
                finally:
                    Path(tf.name).unlink(missing_ok=True)
        self._send(404, "{}")


def make_server(ward_path, port=8765):
    _State.cfg = load_config(ward_path)
    _State.ward_path = ward_path
    return ThreadingHTTPServer(("127.0.0.1", port), H)


def serve(ward_path, port=8765):
    srv = make_server(ward_path, port)
    print(f"http://127.0.0.1:{port} を開いてください（Ctrl+C で終了）")
    srv.serve_forever()
