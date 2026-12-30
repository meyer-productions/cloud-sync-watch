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
import urllib.parse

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
    for local in [s[1] for s in SAMPLES] + ["/volume1/homes/carla/OneDrive", "/volume1/homes/dora/OneDrive",
                                             "/volume1/homes/emil/OneDrive", "/volume1/Archiv"]:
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


TASKS = []


def dsm(form):
    """Attrappe der DSM-Schnittstelle: Aufgabenplaner, File Station und Cloud Sync."""
    name, method = form.pop("api"), form.pop("method")
    form.pop("version")
    p = {k: json.loads(v) for k, v in form.items()}
    root = pathlib.Path(csw.ROOT + "/volume1")
    if name == "SYNO.Core.TaskScheduler":
        if method == "create":
            TASKS.append(dict(p, id=len(TASKS) + 1))
            return {"id": TASKS[-1]["id"]}
        if method == "delete":
            ids = [t["id"] for t in p["tasks"]]
            TASKS[:] = [t for t in TASKS if t["id"] not in ids]
        return {"tasks": TASKS} if method == "list" else {}
    if name == "SYNO.FileStation.List":
        base = p.get("folder_path", "")
        items = [{"name": d.name, "path": base + "/" + d.name, "isdir": True,
                  "additional": {"real_path": "/volume1%s/%s" % (base, d.name)}}
                 for d in (root / base.strip("/")).iterdir() if d.is_dir()]
        return {"files" if base else "shares": items}
    if name == "SYNO.CloudSync":
        cid = p.get("connection_id")
        if method == "list_conn":
            return {"is_admin_mode": False, "conn": [
                {"id": 1, "type": "od_v1_business", "resource": "https://contoso-my.sharepoint.com/"},
                {"id": 2, "type": "spo", "resource": "https://contoso.sharepoint.com/"},
                {"id": 3, "type": "dropbox"},
                {"id": 4, "type": "od_v1_business", "resource": "", "user_name": "Dora Muster"},
                {"id": 5, "type": "od_v1_business", "resource": ""}]}
        if method == "get_property" and cid in (4, 5):
            return {}
        if method == "list_sess" and cid in (4, 5):
            return {"sess": [{"local_sync_path": "/homes/%s/OneDrive" % ("dora" if cid == 4 else "emil"),
                              "remote_sync_path": "/NAS", "sync_direction": "ONLY_UPLOAD"}]}
        if method == "get_property":
            return {"user_name": "carla@contoso.com"} if cid == 1 else {"bucket_name": "/Projekte/Dokumente"}
        if method == "list_sess":
            return {"sess": [
                {"local_sync_path": "/homes/carla/OneDrive", "remote_sync_path": "/NAS", "sync_direction": "ONLY_UPLOAD"}
            ] if cid == 1 else [
                {"local_sync_path": "/Projekte", "remote_sync_path": "/NAS", "sync_direction": "ONLY_UPLOAD"},
                {"local_sync_path": "/Archiv", "remote_sync_path": "/Archiv", "sync_direction": "ONLY_DOWNLOAD"}]}
    raise KeyError(name)


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a):
        super().__init__(*a, directory=str(BASE / "src/package/ui"))

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/webapi/entry.cgi":
            try:
                form = dict(urllib.parse.parse_qsl(raw.decode()))
                code, res = 200, {"success": True, "data": dsm(form)}
            except KeyError:
                code, res = 200, {"success": False, "error": {"code": 102}}
        else:
            code, res = api.handle(raw)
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
        api.USER = "admin"
        prepare(tmp, ms)
        ms.signed_in = "--login" not in sys.argv      # --login: beim Gerätecode stehen bleiben
        threading.Thread(target=wizard.loop, daemon=True).start()
        print("http://127.0.0.1:%d" % PORT, flush=True)
        http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
