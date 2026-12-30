#!/usr/bin/env python3
"""Oberfläche mit Beispieldaten und Microsoft-Attrappe: python tools/demo_server.py [--empty]"""
import http.server
import json
import os
import pathlib
import sys
import tempfile
import threading
import time

BASE = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(BASE / "src/package/lib"), str(BASE / "tests")]
import api  # noqa: E402
import csw  # noqa: E402
import fake_microsoft  # noqa: E402
import wizard  # noqa: E402

PORT = int(os.environ.get("PORT", 8098))
ONEDRIVE = "https://contoso-my.sharepoint.com/personal/%s_contoso_com/Documents/NAS"
SAMPLES = [
    ("OneDrive Anna", "/volume1/homes/anna/OneDrive", ONEDRIVE % "anna"),
    ("OneDrive Beat", "/volume1/homes/beat/OneDrive", ONEDRIVE % "beat"),
    ("SharePoint Projekte", "/volume1/Projekte",
     "https://contoso.sharepoint.com/sites/Projekte/Freigegebene%20Dokumente/NAS"),
]


def prepare(root, ms):
    for _, local, _ in SAMPLES:
        pathlib.Path(root + local).mkdir(parents=True)
    if "--empty" in sys.argv:
        return
    now = int(time.time())
    for name, local, url in SAMPLES:
        api.save_check({"name": name, "local": local, "url": url})
    wizard.sleep = lambda s: None
    wizard.request()
    wizard.run(csw._load("wizard.json", {})["id"])
    wizard.sleep = time.sleep
    st = csw.load_state()
    for i, c in enumerate(csw.load_config()["checks"]):
        age = 14 * 3600 if i == 1 else 900 * (i + 1)
        ref = csw.site_ref(csw.parse_url(c["url"]))
        ms.files[(ref, "NAS/" + csw.file_name(c))] = str(now - age)
        st["checks"][c["id"]] = {"checked": 0, "written": now,
                                 "writes": [now - age + 1] if i == 1 else []}
    csw.save_state(st)
    for c in csw.load_config()["checks"]:
        csw.run_check(c["id"])


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a):
        super().__init__(*a, directory=str(BASE / "src/package/ui"))

    def do_POST(self):
        code, res = api.handle(self.rfile.read(int(self.headers["Content-Length"])))
        body = json.dumps(res).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    ms = fake_microsoft.Microsoft()
    with tempfile.TemporaryDirectory() as tmp:
        csw.VAR = csw.ROOT = tmp
        csw.http = ms.http
        csw.service_alive = lambda: True
        prepare(tmp, ms)
        ms.signed_in = "--login" not in sys.argv      # --login: beim Gerätecode stehen bleiben
        threading.Thread(target=wizard.loop, daemon=True).start()
        print("http://127.0.0.1:%d" % PORT, flush=True)
        http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
