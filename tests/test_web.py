import base64
import json
import threading
import urllib.request

from kinmu.web import make_server

from .conftest import DEMO


def test_web_check_endpoint():
    srv = make_server(DEMO, 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        html = urllib.request.urlopen(f"http://127.0.0.1:{port}/").read().decode()
        assert "勤務表ソルバー" in html
        data = base64.b64encode((DEMO.parent / "handmade_roster.xlsx").read_bytes()).decode()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/check", data=json.dumps({"name": "h.xlsx", "data": data}).encode(),
                                     headers={"Content-Type": "application/json"})
        j = json.loads(urllib.request.urlopen(req).read())
        assert j["summary"]["hard"] > 0 and len(j["rows"]) == 22
    finally:
        srv.shutdown()
