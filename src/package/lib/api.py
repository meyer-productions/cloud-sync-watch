"""Cloud Sync Watch: JSON-API für die Oberfläche (aufgerufen von ui/api.cgi)."""
import json
import os
import re
import secrets
import subprocess
import sys
import urllib.parse

import csw
import wizard

USER = ""                    # angemeldeter DSM-Benutzer des laufenden Aufrufs
AUTHENTICATE = "/usr/syno/synoman/webman/modules/authenticate.cgi"


def dsm_user():
    """Angemeldeter DSM-Benutzer oder ''. DSM prüft Paket-CGIs nicht selbst."""
    token = urllib.parse.unquote(os.environ.get("HTTP_X_SYNO_TOKEN", ""))
    env = dict(os.environ, REQUEST_METHOD="GET",
               QUERY_STRING="SynoToken=" + urllib.parse.quote(token) if token else "")
    env.pop("CONTENT_LENGTH", None)
    env.pop("CONTENT_TYPE", None)
    try:
        out = subprocess.run([AUTHENTICATE], env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=10).stdout.decode("utf-8", "replace").split("\n")
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = [ln.strip() for ln in out if ln.strip()]
    return lines[-1] if lines else ""


def is_admin(user):
    import grp
    try:
        return bool(user) and user in grp.getgrnam("administrators").gr_mem
    except KeyError:
        return False


# --- Eingaben ------------------------------------------------------------------

def text(d, key, label, required=True, limit=500):
    v = d.get(key, "")
    v = v.strip() if isinstance(v, str) else ""
    if required and not v:
        raise ValueError("%s fehlt." % label)
    if len(v) > limit or re.search(r"[\x00-\x1f\x7f]", v):
        raise ValueError("%s ist ungültig." % label)
    return v


def template(d, key, label):
    """Meldungsvorlage, mehrzeilig. Leer heisst Standardtext."""
    v = d.get(key, "")
    v = v.replace("\r\n", "\n").strip() if isinstance(v, str) else ""
    if len(v) > 2000 or re.search(r"[\x00-\x09\x0b-\x1f\x7f]", v) or \
            (key.endswith("_subject") and "\n" in v):
        raise ValueError("%s ist ungültig." % label)
    known = ("name", "zeit", "nas") if key.endswith("_subject") else csw.FIELDS
    for name in re.findall(r"\{(\w+)\}", v):
        if name not in known:
            raise ValueError("%s: Der Platzhalter {%s} ist hier nicht möglich." % (label, name))
    return v or csw.TEXTS[key]


def number(d, key, label, low, high):
    try:
        v = int(d.get(key))
    except (TypeError, ValueError):
        raise ValueError("%s ist keine Zahl." % label)
    if not low <= v <= high:
        raise ValueError("%s muss zwischen %d und %d liegen." % (label, low, high))
    return v


def upsert(items, item):
    for i, old in enumerate(items):
        if old["id"] == item["id"]:
            items[i] = item
            return
    items.append(item)


# --- Aktionen --------------------------------------------------------------------

def get(_):
    cfg = csw.load_config()
    st = csw.load_state()
    checks = []
    for c in cfg["checks"]:
        s = st["checks"].get(c["id"], {})
        granted = bool(csw.tenant_for(cfg, c))
        if granted and s.get("status") == "setup":
            s = {}                      # eben freigegeben, noch nicht neu geprüft
        checks.append(dict(c, granted=granted,
                           kind=csw.kind(csw.parse_url(c["url"])), file=csw.file_name(c),
                           status=s.get("status", "new") if c["enabled"] else "off",
                           message=s.get("message", ""), checked=s.get("checked"),
                           cloud_ts=s.get("cloud_ts")))
    mail = dict(cfg["settings"]["mail"])
    mail["has_password"] = bool(mail.pop("password"))
    tenants = [{k: t[k] for k in ("id", "name", "tenant", "client_id", "expires", "sites")}
               for t in cfg["tenants"]]
    alive = csw.service_alive()
    return {"checks": checks, "tenants": tenants,
            "settings": dict(cfg["settings"], mail=mail),
            "service": alive, "mail_error": st.get("mail_error", ""),
            "mail_stale": mail["mode"] == "dsm" and
            csw.time.time() - st.get("mail_pull", 0) > csw.MAIL_STALE,
            "mail_task_old": mail["mode"] == "dsm" and st.get("mail_task") != csw.MAIL_TASK,
            # Ohne Dienst arbeitet auch kein Assistent mehr, egal was in wizard.json steht
            "setup_left": bool(wizard.leftovers()) and not (
                alive and wizard.view()["state"] == "working"),
            "default_texts": csw.TEXTS, "pkg_user": csw.PKG, "user": USER}


def delete_tenant(d):
    with csw.locked():
        cfg = csw.load_config()
        cfg["tenants"] = [t for t in cfg["tenants"] if t["id"] != d.get("id")]
        csw.save_config(cfg)
        st = csw.load_state()
        st["checks"].pop(d.get("id"), None)
        csw.save_state(st)


def wizard_start(_):
    if not csw.load_config()["checks"]:
        raise ValueError("Zuerst mindestens eine Überwachung erfassen.")
    if not csw.service_alive():
        raise ValueError("Der Dienst läuft nicht. Bitte das Paket im Paket-Zentrum starten.")
    if wizard.view()["state"] == "working":
        raise ValueError("Der Assistent läuft bereits.")
    wizard.request()


def wizard_status(_):
    return wizard.view()


def wizard_code(d):
    wizard.submit(text(d, "address", "Die Adresse", limit=8000))


def wizard_cancel(_):
    if wizard.view()["state"] == "working":
        raise ValueError("Die Einrichtung läuft und wird noch fertig ausgeführt.")
    wizard.cancel()


def save_check(d):
    local = text(d, "local", "Der lokale Ordner").rstrip("/")
    csw.check_local(local)
    url = text(d, "url", "Die Cloud-Adresse", limit=3000)
    csw.parse_url(url)
    with csw.locked():
        cfg = csw.load_config()
        old = csw.find(cfg["checks"], d.get("id"))
        c = {"id": old["id"] if old else secrets.token_hex(4),
             "name": text(d, "name", "Die Bezeichnung", limit=80),
             "local": local, "url": url,
             "hidden": bool(d.get("hidden", True)),
             "enabled": bool(d.get("enabled", True))}
        moved = old and any(old[k] != c[k] for k in ("local", "url", "hidden"))
        if old and (moved or not old["enabled"]):
            # Neu beginnen, sonst zählen alte Uploads als ausstehend
            st = csw.load_state()
            alerted = st["checks"].pop(c["id"], {}).get("alerted")
            if alerted:
                st["checks"][c["id"]] = {"alerted": alerted, "checked": 0, "status": "new"}
            csw.save_state(st)
        upsert(cfg["checks"], c)
        csw.save_config(cfg)
    if moved and csw.local_file(old) != csw.local_file(c):
        csw.remove_local(old)
    return {"id": c["id"]}


def delete_check(d):
    with csw.locked():
        cfg = csw.load_config()
        c = csw.find(cfg["checks"], d.get("id"))
        if not c:
            return
        cfg["checks"].remove(c)
        csw.save_config(cfg)
        st = csw.load_state()
        st["checks"].pop(c["id"], None)
        csw.save_state(st)
    csw.remove_local(c)


def check(d):
    st = csw.run_check(d.get("id"))
    return {"status": st["status"], "message": st["message"]}


def _mail(d, old):
    password = text(d, "password", "Das Passwort", required=False)
    m = {"mode": d.get("mode"),
         "host": text(d, "host", "Der SMTP-Server", required=False),
         "port": number(d, "port", "Der Port", 1, 65535),
         "security": d.get("security"),
         "user": text(d, "user", "Der Benutzername", required=False),
         "password": password,
         "sender": text(d, "sender", "Der Absender", required=False),
         "to": text(d, "to", "Der Empfänger", required=False)}
    if not password and old["password"]:
        # Das gespeicherte Passwort nie an einen anderen Server schicken
        if (m["host"], m["user"]) == (old["host"], old["user"]):
            m["password"] = old["password"]
        elif m["mode"] == "smtp" and m["user"]:
            raise ValueError("Server oder Benutzername geändert: Bitte das Passwort neu eingeben.")
    if m["mode"] not in ("off", "dsm", "smtp"):
        raise ValueError("Der Versandweg ist ungültig.")
    if m["mode"] == "dsm" and not re.match(r"^[^@\s,;]+@[^@\s,;]+$", m["to"]):
        raise ValueError("Für den Versand über DSM braucht es genau eine Empfängeradresse.")
    if m["security"] not in ("starttls", "ssl", "none"):
        raise ValueError("Die Verschlüsselung ist ungültig.")
    if m["security"] == "none" and m["user"]:
        raise ValueError("Anmeldung nur mit Verschlüsselung (STARTTLS oder SSL/TLS).")
    if m["mode"] == "smtp" and not (m["host"] and m["to"] and (m["sender"] or m["user"])):
        raise ValueError("Für den Mailversand braucht es Server, Absender und Empfänger.")
    return m


def save_settings(d):
    texts = d.get("texts") if isinstance(d.get("texts"), dict) else {}
    labels = {"alarm_subject": "Der Betreff bei Störung", "alarm": "Der Text bei Störung",
              "ok_subject": "Der Betreff bei Entwarnung", "ok": "Der Text bei Entwarnung"}
    with csw.locked():
        cfg = csw.load_config()
        before = cfg["settings"]["mail"]["mode"]
        cfg["settings"] = {
            "interval_h": number(d, "interval_h", "Das Intervall", 1, 168),
            "tolerance_h": number(d, "tolerance_h", "Die Toleranz", 1, 336),
            "mail": _mail(d.get("mail") or {}, cfg["settings"]["mail"]),
            "texts": {k: template(texts, k, label) for k, label in labels.items()}}
        csw.save_config(cfg)
        mode = cfg["settings"]["mail"]["mode"]
        if mode != before:
            st = csw.load_state()
            st["outbox"] = []
            st["mail_error"] = ""
            st["mail_pull"] = int(csw.time.time())      # der Aufgabe Zeit für den ersten Abruf lassen
            csw.save_state(st)


def mail_task_done(_):
    with csw.locked():
        st = csw.load_state()
        st["mail_task"] = csw.MAIL_TASK
        csw.save_state(st)


def test_mail(_):
    mail = csw.load_config()["settings"]["mail"]
    csw.desktop("test", "")
    body = "Der Mailversand von Cloud Sync Watch funktioniert."
    if mail["mode"] == "off":
        return {"message": "Desktop-Meldung ausgelöst. Der Mailversand ist nicht aktiviert."}
    if mail["mode"] == "dsm":
        csw.queue_mail(body)
        return {"message": "Testmeldung an DSM übergeben, Desktop-Meldung ausgelöst."}
    try:
        csw.send_mail(mail, "Cloud Sync Watch: Testmeldung", body)
    except Exception as e:
        raise ValueError("Mailversand fehlgeschlagen: %s" % e)
    return {"message": "Testmail an %s gesendet, Desktop-Meldung ausgelöst." % mail["to"]}


def dirs(d):
    """Unterordner als Eingabehilfe (nur was der Paketbenutzer sehen darf)."""
    prefix = text(d, "prefix", "Der Pfad", required=False) or "/"
    base = prefix.rsplit("/", 1)[0] or "/"
    try:
        if base == "/":
            names = [n for n in os.listdir(csw.ROOT + "/") if re.match(r"^volume[A-Za-z]*\d+$", n)]
        elif re.match(r"^/volume[A-Za-z]*\d+(/|$)", base) and ".." not in base.split("/"):
            names = [n for n in os.listdir(csw.ROOT + base) if n[0] not in "@#."
                     and os.path.isdir(csw.ROOT + base + "/" + n)]
        else:
            names = []
    except OSError:
        names = []
    full = [base.rstrip("/") + "/" + n for n in sorted(names, key=str.lower)]
    return {"dirs": [f for f in full if f.lower().startswith(prefix.lower())][:100]}


def cloud_dirs(d):
    url = text(d, "url", "Die Cloud-Adresse", required=False, limit=3000)
    return {"dirs": csw.cloud_dirs(csw.load_config(), url)}


ACTIONS = {f.__name__: f for f in (
    get, delete_tenant, wizard_start, wizard_status, wizard_code, wizard_cancel,
    save_check, delete_check, check, save_settings, mail_task_done, test_mail, dirs,
    cloud_dirs)}


def handle(raw):
    try:
        req = json.loads(raw)
        action = ACTIONS[req["action"]]
        data = req.get("data") or {}
        if not isinstance(data, dict):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return 400, {"ok": False, "error": "Ungültige Anfrage."}
    try:
        return 200, {"ok": True, "data": action(data)}
    except (ValueError, csw.CheckError) as e:
        return 200, {"ok": False, "error": str(e)}
    except Exception as e:
        return 200, {"ok": False, "error": "Interner Fehler: %r" % e}


def respond(code, payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    head = ("Status: %d\r\nContent-Type: application/json; charset=utf-8\r\n"
            "Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n"
            "Content-Length: %d\r\n\r\n" % (code, len(body)))
    sys.stdout.buffer.write(head.encode() + body)


def main():
    global USER
    os.umask(0o077)
    # JSON als Content-Type erzwingt bei fremden Seiten einen CORS-Preflight
    if os.environ.get("REQUEST_METHOD") != "POST" or \
            not os.environ.get("CONTENT_TYPE", "").startswith("application/json"):
        return respond(405, {"ok": False, "error": "Nur POST mit JSON."})
    user = dsm_user()
    if not user:
        return respond(401, {"ok": False, "error": "Nicht angemeldet. Bitte DSM neu laden."})
    if not is_admin(user):
        return respond(403, {"ok": False, "error": "Nur für DSM-Administratoren."})
    USER = user
    length = int(os.environ.get("CONTENT_LENGTH") or 0)
    if length > 100000:
        return respond(413, {"ok": False, "error": "Anfrage zu gross."})
    respond(*handle(sys.stdin.buffer.read(length)))
