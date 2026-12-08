"""Render the web UI with real results into static HTML and screenshot it with headless Chrome (local only)."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kinmu.io_excel import read_roster  # noqa: E402
from kinmu.model import load_config  # noqa: E402
from kinmu.web import PAGE, _payload  # noqa: E402

cfg = load_config(ROOT / "examples/demo_ward/ward.yaml")
out = ROOT / "docs/img"
meta = json.loads((ROOT / "examples/demo_ward/demo-output/result.json").read_text(encoding="utf-8"))
jobs = [("solve", read_roster(cfg, ROOT / "examples/demo_ward/demo-output/roster.csv")[0], meta["first_solution_seconds"]),
        ("check", read_roster(cfg, ROOT / "examples/demo_ward/handmade_roster.xlsx")[0], None)]
for name, roster, secs in jobs:
    p = _payload(cfg, roster, secs)
    p["report"] = p["report"][:1800] + "\n…"
    html = PAGE.replace("info();", "document.getElementById('ward').textContent=%s;render(%s);" % (
        json.dumps(f"{cfg.ward} / {cfg.year}-{cfg.month:02d} / 職員{len(cfg.staff)}人 / ルール{len(cfg.rules)}件", ensure_ascii=False),
        json.dumps(p, ensure_ascii=False)))
    f = out / f"_{name}.html"
    f.write_text(html, encoding="utf-8")
    subprocess.run(["google-chrome", "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                    f"--screenshot={out / (name + '.png')}", "--window-size=1500,1150", "--virtual-time-budget=3000",
                    f.as_uri()], check=True, capture_output=True)
    f.unlink()
    print("wrote", out / (name + ".png"))
