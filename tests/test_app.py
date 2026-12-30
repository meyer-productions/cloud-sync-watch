import http.client
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import api
import csw
import wizard

ANNA = ("https://contoso-my.sharepoint.com/my?id=%2Fpersonal%2Fanna%5Fcontoso%5Fcom"
        "%2FDocuments%2FNAS&viewid=1")
TEAM = ("https://contoso.sharepoint.com/sites/Projekte/Freigegebene%20Dokumente/Forms/"
        "AllItems.aspx?id=%2Fsites%2FProjekte%2FFreigegebene%20Dokumente%2FNAS%20Sync")
ANNA_REF = "contoso-my.sharepoint.com:/personal/anna_contoso_com"
TEAM_REF = "contoso.sharepoint.com:/sites/Projekte"
HOUR = 3600


def call(action, **data):
    code, res = api.handle(json.dumps({"action": action, "data": data}))
    assert code == 200
    if not res["ok"]:
        raise ValueError(res["error"])
    return res["data"]


def add(name="Anna", local="/volume1/Daten/Anna", url=ANNA, **kw):
    return call("save_check", name=name, local=local, url=url, **kw)["id"]


def setup_wizard():
    call("wizard_start")
    wizard.run(csw._load("wizard.json", {})["id"])
    return call("wizard_status")


def upload(ms, cid, ref=ANNA_REF, folder="NAS"):
    """Spielt Cloud Sync: lokale Datei in die Cloud kopieren."""
    c = csw.find(csw.load_config()["checks"], cid)
    with open(csw.local_file(c)) as f:
        ms.files[(ref, folder + "/" + csw.file_name(c))] = f.read()


@pytest.mark.parametrize("url,host,site,folder", [
    (ANNA, "contoso-my.sharepoint.com", "/personal/anna_contoso_com",
     "/personal/anna_contoso_com/Documents/NAS"),
    (TEAM, "contoso.sharepoint.com", "/sites/Projekte",
     "/sites/Projekte/Freigegebene Dokumente/NAS Sync"),
    ("https://contoso.sharepoint.com/sites/Projekte", "contoso.sharepoint.com", "/sites/Projekte", ""),
    ("https://contoso.sharepoint.com/sites/Projekte/SitePages/Home.aspx",
     "contoso.sharepoint.com", "/sites/Projekte", ""),
    ("https://contoso.sharepoint.com/:f:/r/sites/Projekte/Docs/A%20B?csf=1",
     "contoso.sharepoint.com", "/sites/Projekte", "/sites/Projekte/Docs/A B"),
    ("https://contoso.sharepoint.com/Docs/Forms/AllItems.aspx", "contoso.sharepoint.com", "", "/Docs"),
    ("https://contoso-my.sharepoint.com/my?id=%2Fsites%2FProjekte%2FDocs%2FX&listurl="
     "https%3A%2F%2Fcontoso%2Esharepoint%2Ecom%2Fsites%2FProjekte%2FDocs",
     "contoso.sharepoint.com", "/sites/Projekte", "/sites/Projekte/Docs/X"),
])
def test_parse_url(url, host, site, folder):
    assert csw.parse_url(url) == {"host": host, "site": site, "folder": folder}


@pytest.mark.parametrize("url", [
    "https://contoso.sharepoint.com/:f:/s/Projekte/Eabc", "https://contoso-my.sharepoint.com/my",
    "https://onedrive.live.com/?id=root", "https://sharepoint.com.evil.ch/sites/x",
    "http://contoso.sharepoint.com/sites/x", "https://evil.ch/x.sharepoint.com", ""])
def test_parse_url_rejects(url):
    with pytest.raises(ValueError):
        csw.parse_url(url)


@pytest.mark.parametrize("path", ["/etc", "/volume1", "/volume1/@appstore/x", "/volume1/a/../../etc",
                                  "volume1/a", "/volume1/#recycle"])
def test_local_folder_rejects(path):
    with pytest.raises(ValueError):
        csw.check_local(path)


def test_wizard_creates_everything_and_cleans_up(ms):
    a = add()
    b = add("Projekte", "/volume1/Daten/Projekte", TEAM)
    assert call("check", id=a)["status"] == "setup"
    ms.lag = 3
    res = setup_wizard()
    assert res["state"] == "done", res
    assert {c["status"] for c in call("get")["checks"]} == {"new"}
    (app,) = ms.apps.values()                      # Setup-App ist weg
    assert app["name"] == wizard.APP_NAME
    assert ms.roles[app["appId"]] == {"Sites.Selected"}
    assert ms.grants == {ANNA_REF: {app["appId"]}, TEAM_REF: {app["appId"]}}
    for cid, ref, folder in ((a, ANNA_REF, "NAS"), (b, TEAM_REF, "NAS Sync")):
        assert call("check", id=cid)["status"] == "pending"
        upload(ms, cid, ref, folder)
        assert call("check", id=cid)["status"] == "ok"
    assert all(c["granted"] for c in call("get")["checks"])


def test_wizard_renews_secret(ms):
    add()
    setup_wizard()
    first = csw.load_config()["tenants"][0]
    ms.max_secret_days = 200
    assert setup_wizard()["state"] == "done"
    (second,) = csw.load_config()["tenants"]
    assert second["client_id"] == first["client_id"] and second["secret"] != first["secret"]
    assert 179 < (second["expires"] - csw.time.time()) / 86400 < 181
    (app,) = ms.apps.values()
    assert list(app["secrets"].values()) == [second["secret"]]


def test_wizard_recreates_deleted_app(ms):
    add()
    setup_wizard()
    ms.apps.clear()
    assert setup_wizard()["state"] == "done"
    assert len(csw.load_config()["tenants"]) == 1 and len(ms.apps) == 1


def test_wizard_failure_still_removes_setup_app(ms):
    add()
    ms.fail_grant = ANNA_REF
    res = setup_wizard()
    assert res["state"] == "failed" and "Freigabe" in res["message"]
    assert [a["name"] for a in ms.apps.values()] == [wizard.APP_NAME]
    assert not call("get")["checks"][0]["granted"]


def test_wizard_retries_setup_app_removal(ms):
    add()
    ms.fail_delete = True
    res = setup_wizard()
    assert res["state"] == "failed" and wizard.SETUP_NAME in res["message"]
    assert call("get")["setup_left"] and len(ms.apps) == 2
    ms.fail_delete = False
    assert setup_wizard()["state"] == "done"
    assert not call("get")["setup_left"]
    assert [a["name"] for a in ms.apps.values()] == [wizard.APP_NAME]


def test_wizard_warns_when_service_stops_midway(ms, monkeypatch):
    add()
    wizard.track(fake_tid(), "rest", True)
    csw._save(wizard.FILE, {"id": "x", "state": "working", "steps": []})
    monkeypatch.setattr(csw, "service_alive", lambda: True)
    assert not call("get")["setup_left"]
    monkeypatch.setattr(csw, "service_alive", lambda: False)
    assert call("get")["setup_left"]


def test_wizard_accepts_setup_app_removed_by_hand(ms):
    add()
    wizard.track(fake_tid(), "weg", True)
    assert setup_wizard()["state"] == "done" and not wizard.leftovers()


def fake_tid():
    import fake_microsoft
    return fake_microsoft.TID


@pytest.mark.parametrize("list_all", [True, False])
def test_wizard_finds_site_by_title(ms, list_all):
    ms.titles = {TEAM_REF: "Team Büro-Projekte", ANNA_REF: "TeamBüroProjekte"}
    ms.list_all = list_all
    cid = add(url="https://contoso.sharepoint.com/sites/TeamB%C3%BCro-Projekte/Dokumente/NAS%20X")
    res = setup_wizard()
    assert res["state"] == "done" and any("Adresse korrigiert" in s for s in res["steps"])
    c = call("get")["checks"][0]
    assert c["granted"]
    assert c["url"] == "https://contoso.sharepoint.com/sites/Projekte/Dokumente/NAS%20X"
    csw.run_check(cid)
    upload(ms, cid, TEAM_REF, "NAS X")
    assert csw.run_check(cid)["status"] == "ok"


def test_wizard_finds_onedrive_by_person(ms):
    ms.titles["contoso.sharepoint.com:/sites/Projekte"] = "Dora Muster"      # keine Person
    add(url="https://contoso-my.sharepoint.com/personal/Dora%20Muster/Documents/NAS")
    assert setup_wizard()["state"] == "done"
    c = call("get")["checks"][0]
    assert c["granted"] and c["kind"] == "OneDrive"
    assert c["url"] == "https://contoso-my.sharepoint.com/personal/d_muster_contoso_com/Documents/NAS"


def test_wizard_does_not_guess_site(ms):
    other = "contoso.sharepoint.com:/sites/Projekte2"
    url = "https://contoso.sharepoint.com/sites/TeamX/Dokumente"
    for titles in ({TEAM_REF: "Team X", other: "TeamX"}, {TEAM_REF: "Team X Archiv"}):
        ms.titles = titles
        if not csw.load_config()["checks"]:
            add(url=url)
        res = setup_wizard()
        assert res["state"] == "failed" and any("/sites/Projekte" in s for s in res["steps"])
        assert call("get")["checks"][0]["url"] == url and not ms.grants.get(TEAM_REF)


def test_wizard_wrong_tenant(ms):
    add(url="https://fabrikam.sharepoint.com/sites/x/Docs")
    res = setup_wizard()
    assert res["state"] == "failed" and "contoso" in res["message"]
    assert not ms.apps


def test_wizard_link_login_when_device_code_blocked(ms, clock, monkeypatch):
    add()
    ms.device_error = "AADSTS53003: blocked by Conditional Access"
    call("wizard_start")
    wid = csw._load("wizard.json", {})["id"]
    sent = []

    def sleep(seconds):
        clock.sleep(seconds)
        w = call("wizard_status")
        if w["state"] == "login" and w["message"] and not sent:
            assert "53003" in w["message"] and w["user_code"] == ""
            with pytest.raises(ValueError):
                call("wizard_code", address="http://localhost/?code=good&state=falsch")
            call("wizard_code", address="http://localhost/?code=good&state=" + wid)
            sent.append(1)
    monkeypatch.setattr(wizard, "sleep", sleep)
    wizard.run(wid)
    assert sent and call("wizard_status")["state"] == "done"


def test_wizard_cancel(ms, monkeypatch):
    add()
    ms.signed_in = False
    call("wizard_start")
    monkeypatch.setattr(wizard, "sleep", lambda s: call("wizard_cancel"))
    wizard.run(csw._load("wizard.json", {})["id"])
    assert call("wizard_status")["state"] == "cancelled" and not ms.apps


def ready(ms):
    cid = add()
    setup_wizard()
    csw.run_check(cid)
    upload(ms, cid)
    assert csw.run_check(cid)["status"] == "ok"
    return cid


def run_hours(clock, hours, each=None):
    for _ in range(int(hours * 4)):
        clock.now += 900
        csw.cycle()
        if each:
            each()


def test_alarm_reminder_and_recovery(ms, clock, monkeypatch):
    mails = []
    monkeypatch.setattr(csw, "send_mail", lambda m, s, b: mails.append((s, b)))
    call("save_settings", interval_h=6, tolerance_h=6, mail={
        "mode": "smtp", "host": "smtp", "port": 587, "security": "starttls",
        "user": "u", "password": "p", "sender": "", "to": "x@example.com"})
    cid = ready(ms)
    run_hours(clock, 48, lambda: upload(ms, cid))
    assert mails == []
    run_hours(clock, 12.5)                          # Cloud Sync steht
    assert len(mails) == 1 and "Störung" in mails[0][0] and "Anmeldung" in mails[0][1]
    run_hours(clock, 23)
    assert len(mails) == 1
    run_hours(clock, 2)
    assert len(mails) == 2                          # Erinnerung nach 24 h
    upload(ms, cid)
    run_hours(clock, 1)
    assert len(mails) == 3 and "wieder in Ordnung" in mails[2][0]
    assert call("get")["settings"]["mail"]["has_password"]


def test_alarm_with_short_interval_and_long_tolerance(ms, clock):
    call("save_settings", interval_h=1, tolerance_h=336, texts={}, mail={"mode": "off", "port": 25, "security": "none"})
    cid = ready(ms)
    run_hours(clock, 330)
    assert csw.load_state()["checks"][cid]["status"] == "ok"
    first = csw.load_state()["checks"][cid]["writes"][0]
    run_hours(clock, 170)
    st = csw.load_state()["checks"][cid]
    assert st["status"] == "error" and len(st["writes"]) == 400
    for key in ms.files:                # ein einzelner alter Upload kommt verspätet an
        ms.files[key] = str(first)
    run_hours(clock, 1)
    assert csw.load_state()["checks"][cid]["status"] == "error"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="nur Linux")
@pytest.mark.parametrize("reader", [False, True])
def test_pipe_does_not_block(ms, reader):
    cid = add()
    path = csw.local_file(csw.find(csw.load_config()["checks"], cid))
    os.mkfifo(path)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK) if reader else None
    assert call("check", id=cid)["status"] == "error"
    assert stat.S_ISFIFO(os.stat(path).st_mode)
    if reader:
        os.close(fd)


def test_hidden_file_falls_back_to_visible(ms, clock):
    cid = add()
    setup_wizard()

    def cloud_sync_ignores_dotfiles():
        if not csw.find(csw.load_config()["checks"], cid)["hidden"]:
            upload(ms, cid)
    csw.run_check(cid)
    folder = ms.root / "volume1/Daten/Anna"
    assert [f.name for f in folder.iterdir()] == [".cloudsyncwatch-%s.txt" % cid]
    run_hours(clock, 3, cloud_sync_ignores_dotfiles)
    assert [f.name for f in folder.iterdir()] == ["cloudsyncwatch-%s.txt" % cid]
    assert call("get")["checks"][0]["status"] == "ok"


def test_short_outage_is_silent(ms, clock):
    cid = ready(ms)
    ms.log.clear()
    ms.down = True
    clock.now += 7 * HOUR
    csw.cycle()
    assert not any(x.startswith("desktop") for x in ms.log)
    run_hours(clock, 1)
    assert any(x.startswith("desktop alarm") for x in ms.log)
    assert csw.load_state()["checks"][cid]["status"] == "error"


def test_secret_expiry_warning(ms, clock):
    cid = ready(ms)
    ms.log.clear()
    cfg = csw.load_config()
    cfg["tenants"][0]["expires"] = int(clock.now + 20 * 86400)
    csw.save_config(cfg)
    run_hours(clock, 24, lambda: upload(ms, cid))
    assert sum(x.startswith("desktop alarm Zugang") for x in ms.log) == 1


def test_missing_folder_and_delete(ms):
    cid = add(local="/volume1/Daten/Fehlt")
    res = call("check", id=cid)
    assert res["status"] == "error" and csw.PKG in res["message"]
    ok = add("Zwei")
    call("check", id=ok)
    assert os.listdir(str(ms.root / "volume1/Daten/Anna"))
    call("delete_check", id=ok)
    assert not os.listdir(str(ms.root / "volume1/Daten/Anna"))


def dsm_mail_on(**texts):
    call("save_settings", interval_h=6, tolerance_h=6, texts=texts, mail={
        "mode": "dsm", "port": 587, "security": "starttls", "to": "x@example.com"})


def test_old_smtp_setting_is_kept(ms):
    csw._save("config.json", {"settings": {"mail": {"enabled": True, "host": "h"}}})
    assert csw.load_config()["settings"]["mail"]["mode"] == "smtp"
    csw._save("config.json", {"settings": {"mail": {"enabled": False, "host": "h"}}})
    assert csw.load_config()["settings"]["mail"]["mode"] == "off"


def test_dsm_mail_queue_with_own_texts(ms, clock):
    dsm_mail_on(alarm="ACHTUNG {name} / {meldung}")
    cid = ready(ms)
    run_hours(clock, 13)
    box = csw.load_state()["outbox"]
    assert len(box) == 1 and box[0]["text"].startswith("ACHTUNG Anna / ")
    assert call("get")["mail_stale"]                # niemand holt ab
    upload(ms, cid)
    run_hours(clock, 1)
    assert csw.load_state()["outbox"][1]["text"].startswith("Wieder in Ordnung: Anna")


@pytest.mark.parametrize("texts", [{"alarm": "{foo}"}, {"alarm_subject": "a\nb"},
                                   {"ok_subject": "{meldung}"}, {"ok": "a\x00"}])
def test_bad_templates(ms, texts):
    with pytest.raises(ValueError):
        dsm_mail_on(**texts)


def test_render_does_not_expand_values():
    assert csw.render("{name} {meldung}", {"name": "{meldung}", "meldung": "x"}) == "{meldung} x"


def task_code():
    """Der Code, den app.js in die DSM-Aufgabe schreibt."""
    ui = os.path.join(os.path.dirname(api.__file__), "..", "ui", "app.js")
    with open(ui, encoding="utf-8") as f:
        code = re.search(r"TASK_CODE = String\.raw`(.*?)`", f.read(), re.S)[1]
    assert "'" not in code and "${" not in code
    return code


def test_saved_password_stays_with_its_server(ms):
    def save(**kw):
        mail = dict({"mode": "smtp", "host": "a.example", "port": 587, "security": "starttls", "user": "u",
                     "password": "", "sender": "", "to": "x@example.com"}, **kw)
        return api.handle(json.dumps({"action": "save_settings", "data": {
            "interval_h": 6, "tolerance_h": 24, "texts": {}, "mail": mail}}))[1]["ok"]
    assert save(password="geheim") and save(port=465, security="ssl")
    assert csw.load_config()["settings"]["mail"]["password"] == "geheim"
    assert not save(host="b.example") and not save(user="v")
    assert save(host="b.example", mode="off")
    assert csw.load_config()["settings"]["mail"]["password"] == ""


def test_future_timestamp_is_an_error(ms, clock):
    cid = ready(ms)
    for key in ms.files:
        ms.files[key] = "9999999999"
    run_hours(clock, 48)
    assert csw.load_state()["checks"][cid]["status"] == "error"


def test_mail_task_marker(ms):
    dsm_mail_on()
    assert call("get")["mail_task_old"]
    call("mail_task_done")
    assert not call("get")["mail_task_old"]


@pytest.mark.skipif(not hasattr(socket, "SO_PEERCRED"), reason="nur Linux")
def test_mail_task_code(ms, monkeypatch):
    import pwd
    name = "csw-task-%d" % os.getpid()
    code = task_code().replace('"\\0CloudSyncWatch"', '"\\0%s"' % name)
    assert name in code

    def task(user=pwd.getpwuid(os.getuid()).pw_name):
        script = "%s -I -c '%s'" % (sys.executable, code.replace('"CloudSyncWatch"', '"%s"' % user))
        r = subprocess.run(["sh", "-c", script], stdout=subprocess.PIPE, timeout=30)
        return r.returncode, r.stdout.decode()
    assert task() == (0, "")                        # Dienst läuft nicht
    monkeypatch.setattr(csw, "MAIL_SOCKET", "\0" + name)
    monkeypatch.setattr(csw, "mail_allowed", lambda uid: uid == os.getuid())
    dsm_mail_on()
    threading.Thread(target=csw.mail_server, daemon=True).start()
    deadline = time.monotonic() + 5
    while name not in open("/proc/net/unix").read() and time.monotonic() < deadline:
        pass
    assert task() == (0, "")                        # nichts zu melden
    call("test_mail")
    assert task("nobody") == (0, "")                # fremder Dienst am Socket
    code_, out = task()
    assert code_ == 1 and "funktioniert" in out
    while csw.load_state()["outbox"] and time.monotonic() < deadline:
        pass
    assert task() == (0, "")


@pytest.mark.skipif(not hasattr(socket, "SO_PEERCRED"), reason="nur Linux")
def test_dsm_mail_handover(ms, monkeypatch, capfdbinary):
    monkeypatch.setattr(csw, "MAIL_SOCKET", "\0csw-test-%d" % os.getpid())
    monkeypatch.setattr(csw, "service_uid", os.getuid)
    assert csw.dsm_mail() == 0                      # Dienst läuft nicht
    allowed = [False]
    monkeypatch.setattr(csw, "mail_allowed", lambda uid: uid == os.getuid() and allowed[0])
    dsm_mail_on()
    call("test_mail")
    threading.Thread(target=csw.mail_server, daemon=True).start()
    deadline = time.monotonic() + 5
    while csw.MAIL_SOCKET[1:] not in open("/proc/net/unix").read() and time.monotonic() < deadline:
        pass
    assert csw.dsm_mail() == 0                      # kein Administrator
    allowed[0] = True
    assert csw.dsm_mail() == 1
    assert "funktioniert".encode() in capfdbinary.readouterr().out
    while csw.load_state()["outbox"] and time.monotonic() < deadline:
        pass
    assert csw.dsm_mail() == 0                      # nur einmal
    monkeypatch.setattr(csw, "service_uid", lambda: -5)
    call("test_mail")
    assert csw.dsm_mail() == 0                      # fremder Dienst am Socket


def test_cloud_dirs(ms):
    assert call("cloud_dirs")["dirs"] == []
    with pytest.raises(ValueError, match="Freigabe"):
        call("cloud_dirs", url=TEAM)
    add(url=TEAM)
    setup_wizard()
    site = call("cloud_dirs")["dirs"]
    assert [d["name"] for d in site] == ["Projekte"]
    lib = call("cloud_dirs", url=site[0]["url"])["dirs"]
    assert [d["name"] for d in lib] == ["Dokumente"]
    top = call("cloud_dirs", url=lib[0]["url"])["dirs"]
    assert [d["name"] for d in top] == ["Archiv", "NAS"]
    sub = call("cloud_dirs", url=top[1]["url"])["dirs"]
    assert [d["name"] for d in sub] == ["Büro & Co", "Fotos"]
    assert csw.parse_url(sub[0]["url"])["folder"].endswith("/NAS/Büro & Co")


def test_library_display_name(ms):
    """Cloud Sync kennt nur den Anzeigenamen der Bibliothek."""
    cid = add(url="https://contoso.sharepoint.com/sites/Projekte/Dokumente/NAS")
    setup_wizard()
    csw.run_check(cid)
    upload(ms, cid, TEAM_REF)
    assert csw.run_check(cid)["status"] == "ok"


def test_no_secrets_in_api(ms):
    ready(ms)
    dump = json.dumps(call("get"))
    assert csw.load_config()["tenants"][0]["secret"] not in dump
    assert "password\"" not in dump.replace("has_password\"", "")


def test_dirs(ms):
    assert call("dirs", prefix="/volume1/Daten/P")["dirs"] == ["/volume1/Daten/Projekte"]
    assert call("dirs", prefix="/etc/")["dirs"] == []
    assert call("dirs", prefix="/volume1/../")["dirs"] == []


def test_bad_requests():
    assert api.handle("x")[0] == 400
    assert api.handle('{"action":"handle"}')[0] == 400
    assert api.handle("[]")[0] == 400


@pytest.mark.parametrize("env,code", [
    ({"REQUEST_METHOD": "GET"}, 405),
    ({"REQUEST_METHOD": "POST", "CONTENT_TYPE": "text/plain"}, 405),
    ({"REQUEST_METHOD": "POST", "CONTENT_TYPE": "application/json"}, 401)])
def test_cgi_without_login(env, code):
    cgi = os.path.join(os.path.dirname(api.__file__), "..", "ui", "api.cgi")
    out = subprocess.run([sys.executable, cgi], env=dict(os.environ, **env), input=b"{}",
                         stdout=subprocess.PIPE, check=True).stdout
    assert out.startswith(b"Status: %d" % code)


@pytest.mark.skipif(sys.platform == "win32", reason="DSM-Benutzerprüfung braucht Linux")
@pytest.mark.parametrize("admin,code", [(True, 200), (False, 403)])
def test_cgi_login(tmp_path, monkeypatch, capfdbinary, admin, code):
    import io
    auth = tmp_path / "authenticate.cgi"
    auth.write_text('#!/bin/sh\n[ "$QUERY_STRING" = "SynoToken=abc" ] && echo anna\n')
    auth.chmod(0o755)
    monkeypatch.setattr(api, "AUTHENTICATE", str(auth))
    monkeypatch.setattr(api, "is_admin", lambda u: admin and u == "anna")
    body = b'{"action":"dirs","data":{"prefix":"/etc/"}}'
    for k, v in {"REQUEST_METHOD": "POST", "CONTENT_TYPE": "application/json",
                 "HTTP_X_SYNO_TOKEN": "abc", "CONTENT_LENGTH": str(len(body))}.items():
        monkeypatch.setenv(k, v)

    class In:
        buffer = io.BytesIO(body)
    monkeypatch.setattr(sys, "stdin", In)
    api.main()
    sys.stdout.flush()
    assert capfdbinary.readouterr().out.startswith(b"Status: %d" % code)


@pytest.mark.skipif(sys.platform == "win32", reason="start-stop-status braucht Linux")
def test_service_script(tmp_path):
    base = os.path.join(os.path.dirname(api.__file__), "..", "..")
    script = os.path.join(base, "scripts", "start-stop-status")
    fake = tmp_path / "lib"
    fake.mkdir()
    for f in ("csw.py", "wizard.py"):
        src = open(os.path.join(base, "package/lib", f), encoding="utf-8").read()
        (fake / f).write_text(re.sub(r'^VAR = .*$', 'VAR = %r' % str(tmp_path), src, flags=re.M),
                              encoding="utf-8")
    env = dict(os.environ, SYNOPKG_PKGVAR=str(tmp_path), SYNOPKG_PKGDEST=str(tmp_path))

    def ctl(cmd):
        return subprocess.run(["sh", script, cmd], env=env).returncode
    assert ctl("status") == 3
    assert ctl("start") == 0 and ctl("status") == 0
    out = subprocess.run([sys.executable, str(fake / "csw.py"), "status"])
    assert out.returncode == 0
    assert ctl("stop") == 0 and ctl("status") == 3
    assert subprocess.run([sys.executable, str(fake / "csw.py"), "status"]).returncode == 1


def test_package():
    import build
    with tarfile.open(build.build()) as spk:
        names = {m.name: m for m in spk.getmembers()}
        assert {"INFO", "package.tgz", "PACKAGE_ICON.PNG", "PACKAGE_ICON_256.PNG",
                "conf/privilege", "scripts/start-stop-status"} <= set(names)
        assert names["scripts/start-stop-status"].mode == 0o755
        assert b"@" not in spk.extractfile("INFO").read()
        with tarfile.open(fileobj=spk.extractfile("package.tgz")) as pkg:
            inner = {m.name: m for m in pkg.getmembers()}
            assert inner["ui/api.cgi"].mode == 0o755
            assert b"\r" not in pkg.extractfile("ui/api.cgi").read()
            # DSM lädt ui/style.css in den ganzen Desktop, Stylesheets der iframe-Seite gehören nach ui/app/
            assert [n for n in inner if n.endswith(".css")] == ["ui/app/page.css"]
            # Nach einem Update darf der Browser keine alte Oberfläche zeigen
            version = (build.BASE / "VERSION").read_text().strip()
            page = pkg.extractfile("ui/index.html").read().decode("utf-8")
            assert 'href="app/page.css?v=%s"' % version in page and 'src="app.js?v=%s"' % version in page
            assert "@VERSION@" not in page
            assert b'index.html?t=" + Date.now()' in pkg.extractfile("ui/window.js").read()
            assert all(m.mtime > 1700000000 for m in pkg.getmembers())
            assert "ui/images/icon_256.png" in inner and "lib/wizard.py" in inner


def test_catalog_matches_package():
    import build
    spk = build.build()
    entry = json.loads((spk.parent / "packages.json").read_text(encoding="utf-8"))["packages"][0]
    with tarfile.open(spk) as tar:
        info = tar.extractfile("INFO").read().decode("utf-8")
    assert 'version="%s"' % entry["version"] in info
    assert entry["md5"] == build.hashlib.md5(spk.read_bytes()).hexdigest()
    assert entry["size"] == spk.stat().st_size
    assert entry["link"].endswith("/" + spk.name)
    for url in entry["thumbnail"] + entry["thumbnail_retina"] + entry["snapshot"]:
        assert (build.BASE / url.split("/", 6)[6]).is_file()


@pytest.mark.skipif(not shutil.which("php"), reason="PHP fehlt")
def test_package_source(tmp_path):
    import build
    spk = build.build()
    good = (spk.parent / "packages.json").read_bytes()
    upstream = {"status": 200, "body": good, "hits": 0}

    class GitHub(BaseHTTPRequestHandler):
        def do_GET(self):
            upstream["hits"] += 1
            path = "/meyer-productions/cloud-sync-watch/releases/latest/download/packages.json"
            self.send_response(upstream["status"] if self.path == path else 404)
            self.end_headers()
            self.wfile.write(upstream["body"])

        def log_message(self, *args):
            pass

    github = HTTPServer(("127.0.0.1", 0), GitHub)
    threading.Thread(target=github.serve_forever, daemon=True).start()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = dict(os.environ, TMPDIR=str(tmp_path), DSM_GITHUB_URL="http://127.0.0.1:%d" % github.server_port)
    php = subprocess.Popen(["php", "-S", "127.0.0.1:%d" % port, "-t", str(build.BASE / "package-source")],
                           env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def ask(**extra):
        form = dict(arch="x86_64", major="7", minor="2", build="72806", language="enu", unique="synology_test")
        form.update(extra)
        url = "http://127.0.0.1:%d/" % port
        try:
            with urllib.request.urlopen(url, urllib.parse.urlencode(form).encode(), timeout=10) as r:
                return r.status, json.load(r)["packages"]
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)["packages"]

    def expire():
        for f in tmp_path.glob("dsm-source-*"):
            os.utime(str(f), (1, 1))

    try:
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", port), 1).close()
                break
            except OSError:
                time.sleep(0.1)
        # Aufruf im Browser führt auf die Projektseite
        browser = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        browser.request("GET", "/")
        answer = browser.getresponse()
        assert (answer.status, answer.getheader("Location")) == (302, "https://meyer.productions/projekte/")
        browser.close()
        # Fremder Download-Link wird abgelehnt, ohne Cache gibt es 503
        upstream["body"] = good.replace(b"github.com/meyer-productions", b"example.org/x")
        assert ask() == (503, [])
        upstream["body"] = good.replace(b"/releases/download/", b"/releases/download/../../../../x/")
        assert ask() == (503, [])
        upstream["body"] = good
        status, packages = ask()
        assert status == 200 and packages[0]["package"] == "CloudSyncWatch"
        assert packages[0]["desc"].startswith("Alerts") and "desc_ger" not in packages[0]
        hits = upstream["hits"]
        assert ask(language="ger")[1][0]["desc"].startswith("Meldet")
        assert upstream["hits"] == hits  # aus dem Cache
        assert ask(major="6") == (200, [])
        # GitHub gestört: alter Stand bleibt verfügbar
        expire()
        upstream["status"] = 500
        assert ask()[1][0]["package"] == "CloudSyncWatch"
    finally:
        php.terminate()
        php.wait()
        github.shutdown()
