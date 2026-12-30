#!/usr/bin/env python3
"""Cloud Sync Watch: Kernlogik, Dienst und Kommandozeile.

Prinzip: Pro Überwachung schreibt das NAS regelmässig einen Zeitstempel in eine
Testdatei im synchronisierten Ordner. Über Microsoft Graph wird geprüft, ob der
Zeitstempel in OneDrive bzw. SharePoint angekommen ist.

Nur Standardbibliothek, lauffähig ab Python 3.8 (DSM 7).

Aufruf:  csw.py daemon   Dienst (wird vom Paket gestartet)
         csw.py status   Störungen ausgeben, Exit-Code 1 bei Störung
         csw.py cleanup  Testdateien löschen (bei der Deinstallation)
         csw.py dsm-mail Bereite Meldungen ausgeben, nur noch für DSM-Aufgaben, die
                         vor 0.10.5 angelegt wurden (neue enthalten den Code selbst)
"""
import contextlib
import json
import os
import re
import signal
import smtplib
import socket
import ssl
import stat
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

try:
    import fcntl
except ImportError:  # nur für Tests unter Windows
    fcntl = None

PKG = "CloudSyncWatch"
APP_CLASS = "SYNO.SDS.CloudSyncWatch.Instance"
VAR = "/var/packages/%s/var" % PKG
ROOT = ""                    # nur für Tests: Verzeichnis, das / ersetzt
NOTIFY_BIN = "/usr/syno/bin/synodsmnotify"
CA_FILE = "/etc/ssl/certs/ca-certificates.crt"
LOGIN = "https://login.microsoftonline.com"
GRAPH = "https://graph.microsoft.com/v1.0"
LOCAL_RE = re.compile(r"^/volume[A-Za-z]*\d+/[^/@#][^/]*(/.*)?$")

RECHECK = 15 * 60            # solange ein Upload aussteht oder etwas gestört ist
REMIND = 24 * 3600           # Erinnerung, solange die Störung anhält
EXPIRY_WARN = 30 * 86400     # so lange vor Ablauf des Secrets warnen
EXPIRY_REMIND = 7 * 86400
MAIL_RETRY = 30 * 60
BOOT_GRACE = 15 * 60         # nach dem NAS-Start Cloud Sync Zeit lassen
HIDDEN_TRIAL = 2 * 3600      # kommt die versteckte Datei nie an, sichtbar versuchen
TRANSIENT_LIMIT = 3          # so viele Netzfehler in Folge, bis gemeldet wird
MAIL_STALE = 3600            # so lange darf die DSM-Aufgabe nichts abholen
MAIL_SOCKET = "\0" + PKG     # abstrakter Socket, braucht keine Dateirechte
MAIL_TASK = 2                # Stand der DSM-Aufgabe, die app.js anlegt

# Vorlagen der Meldungen, in den Einstellungen änderbar
TEXTS = {
    "alarm_subject": "Cloud Sync Störung: {name}",
    "alarm": "Störung: {name} ({ordner})\n{meldung}",
    "ok_subject": "Cloud Sync wieder in Ordnung: {name}",
    "ok": "Wieder in Ordnung: {name} ({ordner})",
}
FIELDS = ("name", "ordner", "meldung", "upload", "zeit", "nas")

DEFAULT_SETTINGS = {
    "interval_h": 6,
    "tolerance_h": 6,
    # mode: off, dsm (DSM-Mailserver über den Aufgabenplaner) oder smtp
    "mail": {"mode": "off", "host": "", "port": 587, "security": "starttls",
             "user": "", "password": "", "sender": "", "to": ""},
    "texts": TEXTS,
}


class CheckError(Exception):
    def __init__(self, message, transient=False):
        super().__init__(message)
        self.transient = transient


class NotFound(CheckError):
    pass


class NotGranted(Exception):
    pass


# --- Ablage ----------------------------------------------------------------

def _path(name):
    return os.path.join(VAR, name)


def _own(path):
    """Falls ein Aufruf als root läuft, gehört die Datei trotzdem dem Paket."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        st = os.stat(VAR)
        os.chown(path, st.st_uid, st.st_gid)


@contextlib.contextmanager
def locked():
    fd = os.open(_path("lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        _own(_path("lock"))
        if fcntl:
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _load(name, default):
    try:
        with open(_path(name), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def _save(name, data):
    tmp = _path(name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    _own(tmp)
    os.replace(tmp, _path(name))


def load_config():
    cfg = _load("config.json", {})
    settings = dict(DEFAULT_SETTINGS, **cfg.get("settings", {}))
    mail = dict(settings["mail"])
    if mail.pop("enabled", False):           # bis 0.9.2 gab es nur SMTP
        mail.setdefault("mode", "smtp")
    settings["mail"] = dict(DEFAULT_SETTINGS["mail"], **mail)
    settings["texts"] = dict(TEXTS, **settings["texts"])
    return {"tenants": cfg.get("tenants", []), "checks": cfg.get("checks", []),
            "settings": settings}


def save_config(cfg):
    _save("config.json", cfg)


def load_state():
    st = _load("state.json", {})
    st.setdefault("checks", {})
    return st


def save_state(st):
    _save("state.json", st)


def find(items, item_id):
    return next((i for i in items if i["id"] == item_id), None)


def log(msg):
    print("%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg), flush=True)


# --- HTTP / Graph ------------------------------------------------------------

def ssl_context():
    ctx = ssl.create_default_context()
    if os.path.exists(CA_FILE):
        ctx.load_verify_locations(CA_FILE)
    return ctx


def http(url, data=None, token=None, method=None, ctype=None):
    """Liefert (Status, Body). Wirft CheckError nur, wenn keine Antwort kommt."""
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None and ctype:
        req.add_header("Content-Type", ctype)
    if token:
        # «unredirected»: Der Download leitet auf eine vorsignierte URL um,
        # dorthin darf das Token nicht mitgehen.
        req.add_unredirected_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=30, context=ssl_context()) as r:
            return r.status, r.read(1 << 20)
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.read(1 << 16)
    except (OSError, ValueError) as e:
        reason = getattr(e, "reason", e)
        raise CheckError("Keine Verbindung zu %s (%s)."
                         % (urllib.parse.urlsplit(url).hostname, reason), transient=True)


def _json(body):
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


AADSTS = {
    "AADSTS7000222": "Das Secret ist abgelaufen. Bitte im Assistenten erneuern.",
    "AADSTS7000215": "Das Secret ist ungültig. Bitte im Assistenten erneuern.",
    "AADSTS700016": "Die App ist im Tenant nicht mehr vorhanden. Bitte den Assistenten ausführen.",
    "AADSTS90002": "Der Tenant wurde nicht gefunden.",
    "AADSTS900023": "Die Tenant-ID ist ungültig.",
}


def get_token(tenant):
    form = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "client_id": tenant["client_id"],
        "client_secret": tenant["secret"],
        "scope": "https://graph.microsoft.com/.default",
    }).encode()
    url = "%s/%s/oauth2/v2.0/token" % (LOGIN, urllib.parse.quote(tenant["tenant"], safe=""))
    code, body = http(url, form)
    data = _json(body)
    if code == 200 and data.get("access_token"):
        return data["access_token"]
    desc = str(data.get("error_description", ""))
    m = re.match(r"AADSTS\d+", desc)
    text = AADSTS.get(m.group(0)) if m else None
    text = text or desc.splitlines()[0][:250] if (text or desc) else "HTTP %d" % code
    raise CheckError("Zugang «%s»: %s" % (tenant["name"], text),
                     transient=code == 429 or code >= 500)


def graph(token, path):
    code, body = http(GRAPH + path, token=token)
    if code == 200:
        return body
    msg = str((_json(body).get("error") or {}).get("message", ""))[:200]
    if code == 404:
        raise NotFound("In der Cloud nicht gefunden (HTTP 404).")
    if code in (401, 403):
        raise CheckError("Kein Zugriff auf die Site (HTTP %d). Bitte den Assistenten "
                         "erneut ausführen. %s" % (code, msg))
    raise CheckError("Microsoft Graph meldet HTTP %d. %s" % (code, msg),
                     transient=code == 429 or code >= 500)


# --- Cloud-Ziel --------------------------------------------------------------

def parse_url(url):
    """Browser-Adresse eines OneDrive-/SharePoint-Ordners zerlegen.

    Rückgabe: {"host", "site", "folder"}; folder ist der serverrelative Pfad
    oder "" für die Standardbibliothek.
    """
    u = urllib.parse.urlsplit(url.strip())
    host = (u.hostname or "").lower()
    if host in ("onedrive.live.com", "1drv.ms"):
        raise ValueError("Private Microsoft-Konten (OneDrive Personal) werden nicht "
                         "unterstützt, nur OneDrive for Business und SharePoint.")
    if u.scheme != "https" or not re.match(r"^[a-z0-9-]+\.sharepoint\.(com|us|cn|de)$", host):
        raise ValueError("Bitte die https-Adresse aus dem Browser einfügen (…sharepoint.com/…).")
    q = {k.lower(): v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
    path = urllib.parse.unquote(u.path)

    m = re.match(r"^/:[a-z]:/([a-z])(/.*)$", path)
    if m:
        if m.group(1) != "r":
            raise ValueError("Das ist ein Freigabelink. Bitte den Ordner im Browser öffnen "
                             "und die Adresse aus der Adresszeile kopieren.")
        path = m.group(2)

    folder = q.get("id") or q.get("rootfolder") or ""
    listurl = q.get("listurl", "")
    if listurl.startswith("https://"):       # fremde Bibliothek, in OneDrive geöffnet
        other = urllib.parse.urlsplit(listurl)
        if re.match(r"^[a-z0-9-]+\.sharepoint\.(com|us|cn|de)$", (other.hostname or "").lower()):
            host = other.hostname.lower()
            folder = folder or urllib.parse.unquote(other.path)
    elif listurl.startswith("/"):
        folder = folder or listurl
    if not folder.startswith("/"):
        folder = path
        folder = re.sub(r"/_layouts/.*$", "", folder, flags=re.I)
        folder = re.sub(r"(/Forms)?/[^/]+\.aspx$", "", folder, flags=re.I)
        folder = re.sub(r"/SitePages$", "", folder, flags=re.I)
    folder = folder.rstrip("/")

    m = re.match(r"^/(personal|sites|teams)/[^/]+", folder, re.I)
    if m:
        site = m.group(0)
    elif host.endswith("-my.sharepoint.com") or "-my." in host:
        raise ValueError("Die Person ist aus der Adresse nicht ersichtlich. Bitte in OneDrive "
                         "einen Ordner öffnen und dann die Adresse kopieren.")
    else:
        site = ""
    return {"host": host, "site": site, "folder": "" if folder == site else folder}


def org(host):
    """«firma» aus firma.sharepoint.com bzw. firma-my.sharepoint.com."""
    return re.sub(r"-my$", "", host.split(".")[0])


def tenant_for(cfg, check):
    """Zugang mit Freigabe für die Site der Überwachung, sonst None."""
    ref = site_ref(parse_url(check["url"]))
    return next((t for t in cfg["tenants"] if ref in t.get("sites", [])), None)


def site_ref(target):
    return target["host"] + (":" + target["site"] if target["site"] else "")


def kind(target):
    return "OneDrive" if target["site"].lower().startswith("/personal/") else "SharePoint"


def resolve(token, url):
    """Bibliothek (Drive) und Ordner darin bestimmen."""
    t = parse_url(url)
    try:
        site = _json(graph(token, "/sites/" + urllib.parse.quote(site_ref(t), safe=":/")))
    except NotFound:
        raise CheckError("Die Site %s wurde nicht gefunden." % site_ref(t))
    sid = urllib.parse.quote(site["id"], safe=",")
    if not t["folder"]:
        return {"drive": _json(graph(token, "/sites/%s/drive" % sid))["id"], "folder": ""}
    best = None
    want = t["folder"].lower() + "/"
    drives = _json(graph(token, "/sites/%s/drives" % sid)).get("value", [])
    for d in drives:
        root = urllib.parse.unquote(urllib.parse.urlsplit(d["webUrl"]).path).rstrip("/")
        if want.startswith(root.lower() + "/") and (best is None or len(root) > len(best[1])):
            best = (d["id"], root)
    if not best:
        # Aus Cloud Sync übernommene Adressen enthalten den Anzeigenamen der Bibliothek
        for d in drives:
            root = "%s/%s" % (t["site"], d.get("name", ""))
            if d.get("name") and want.startswith(root.lower() + "/"):
                best = (d["id"], root)
    if not best:
        raise CheckError("Zur Adresse wurde keine Dokumentbibliothek gefunden.")
    return {"drive": best[0], "folder": t["folder"][len(best[1]):].strip("/")}


def cloud_dirs(cfg, url, tokens=None):
    """Ordner unter einer Adresse, ohne Adresse die freigegebenen Sites."""
    if not url:
        refs = sorted({r for t in cfg["tenants"] for r in t.get("sites", [])})
        return [{"name": r.split("/")[-1] if "/" in r else r,
                 "url": "https://" + urllib.parse.quote(r.replace(":", "", 1))} for r in refs]
    tenant = tenant_for(cfg, {"url": url})
    if not tenant:
        raise CheckError("Für diese Site fehlt die Freigabe. Bitte den Assistenten ausführen.")
    token = get_token(tenant)
    target = parse_url(url)
    if not target["folder"]:
        site = _json(graph(token, "/sites/" + urllib.parse.quote(site_ref(target), safe=":/")))
        path = "/sites/%s/drives?$select=name,webUrl" % urllib.parse.quote(site["id"], safe=",")
    else:
        dest = resolve(token, url)
        path = "/drives/%s/root%s/children?$select=name,webUrl,folder&$top=200" % (
            urllib.parse.quote(dest["drive"], safe="!"),
            ":/%s:" % urllib.parse.quote(dest["folder"]) if dest["folder"] else "")
    found = []
    for _ in range(25):                      # höchstens 5000 Einträge
        page = _json(graph(token, path))
        found += [{"name": i["name"], "url": i["webUrl"]} for i in page.get("value", [])
                  if not target["folder"] or "folder" in i]
        link = page.get("@odata.nextLink", "")
        if not link.startswith(GRAPH + "/"):
            break
        path = link[len(GRAPH):]
    return sorted(found, key=lambda i: i["name"].lower())


def file_name(check):
    """Mit Punkt am Anfang ist die Datei auf dem NAS und unter Windows versteckt."""
    return "%scloudsyncwatch-%s.txt" % ("." if check["hidden"] else "", check["id"])


def local_file(check):
    return ROOT + check["local"] + "/" + file_name(check)


def read_cloud(token, dest, check):
    path = "/".join(p for p in (dest["folder"], file_name(check)) if p)
    body = graph(token, "/drives/%s/root:/%s:/content"
                 % (urllib.parse.quote(dest["drive"], safe="!"), urllib.parse.quote(path)))
    text = body.decode("utf-8", "replace").strip()
    if not re.match(r"^\d{10}$", text):
        raise CheckError("Die Testdatei in der Cloud hat einen unerwarteten Inhalt.")
    if int(text) > time.time() + 600:      # sonst bliebe der Alarm bis dahin aus
        raise CheckError("Der Zeitstempel in der Cloud liegt in der Zukunft. Uhrzeit des NAS prüfen.")
    return int(text)


# --- Lokale Testdatei ----------------------------------------------------------

def check_local(path):
    if not LOCAL_RE.match(path) or ".." in path.split("/"):
        raise ValueError("Der lokale Ordner muss in einem freigegebenen Ordner liegen, "
                         "z. B. /volume1/Daten/OneDrive.")


def write_local(check, now):
    folder = check["local"]
    hint = ("Dem Systembenutzer «%s» Lese-/Schreibrechte auf den Ordner geben." % PKG)
    if not os.path.isdir(ROOT + folder):
        raise CheckError("Lokaler Ordner %s fehlt oder ist nicht zugänglich. %s" % (folder, hint))
    # Der Ordner gehört anderen: keinem Link folgen, an keiner Pipe hängen bleiben
    flags = (os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
             | getattr(os, "O_NONBLOCK", 0))
    try:
        fd = os.open(local_file(check), flags, 0o644)
        with os.fdopen(fd, "w") as f:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise CheckError("%s ist keine normale Datei. Bitte löschen." % file_name(check))
            f.truncate(0)
            f.write("%d\n" % now)
    except OSError as e:
        raise CheckError("Testdatei in %s nicht schreibbar (%s). %s"
                         % (folder, e.strerror, hint))


def show_file(check):
    """Cloud Sync überträgt versteckte Dateien hier offenbar nicht."""
    remove_local(check)
    with locked():
        cfg = load_config()
        item = find(cfg["checks"], check["id"])
        if item:
            item["hidden"] = False
            save_config(cfg)
    check["hidden"] = False


def remove_local(check):
    try:
        os.remove(local_file(check))
    except OSError:
        pass


# --- Prüfung -------------------------------------------------------------------

def evaluate(old, cloud_ts, now, tolerance):
    """Status aus Cloud-Zeitstempel und lokal geschriebenen Zeitstempeln."""
    waiting = [w for w in old.get("writes", []) if w > (cloud_ts or 0)]
    if waiting and now - waiting[0] > tolerance:
        hours = (now - waiting[0]) // 3600
        since = ("Letzter Upload: %s." % fmt(cloud_ts) if cloud_ts
                 else "Bisher ist keine Testdatei angekommen.")
        return waiting, "error", ("Seit %d Std. kommt nichts mehr in der Cloud an. %s "
                                  "Anmeldung in Cloud Sync prüfen." % (hours, since))
    if cloud_ts is None:
        return waiting, "pending", "Wartet auf den ersten Upload der Testdatei."
    return waiting, "ok", ""


def run_check(check_id, tokens=None):
    """Eine Überwachung prüfen, Status speichern und zurückgeben."""
    cfg = load_config()
    check = find(cfg["checks"], check_id)
    if not check:
        raise ValueError("Überwachung nicht gefunden.")
    tenant = tenant_for(cfg, check)
    old = load_state()["checks"].get(check_id, {})
    now = int(time.time())
    new = {"checked": now, "fails": 0, "cloud_ts": old.get("cloud_ts"),
           "dest": old.get("dest"), "writes": old.get("writes", [])}
    tokens = {} if tokens is None else tokens
    errors = []
    transient = False
    try:
        if not tenant:
            raise NotGranted()
        cached = tokens.get(tenant["id"])
        if isinstance(cached, CheckError):
            raise cached
        if not cached:
            try:
                cached = tokens[tenant["id"]] = get_token(tenant)
            except CheckError as e:
                tokens[tenant["id"]] = e
                raise
        dest = new["dest"]
        if not dest or dest.get("url") != check["url"]:
            dest = dict(resolve(cached, check["url"]), url=check["url"])
            new["dest"] = dest
        try:
            ts = read_cloud(cached, dest, check)
        except NotFound:
            ts = None
        new["cloud_ts"] = ts
        new["writes"], new["status"], new["message"] = evaluate(
            old, ts, now, cfg["settings"]["tolerance_h"] * 3600)
        if (ts is None and check["hidden"] and new["writes"]
                and now - new["writes"][0] > HIDDEN_TRIAL):
            show_file(check)
            new.update(writes=[], status="pending",
                       message="Die versteckte Prüfdatei kam nicht an, neuer Versuch mit "
                               "sichtbarer Datei.")
            old = dict(old, written=0)
        if new["status"] == "error":
            errors.append(new["message"])
    except NotGranted:
        new.update(status="setup", writes=[], cloud_ts=None,
                   message="Freigabe fehlt. Bitte mit Microsoft verbinden.")
    except CheckError as e:
        errors.append(str(e))
        transient = e.transient
    except (KeyError, ValueError) as e:
        errors.append("Unerwartete Antwort von Microsoft Graph (%s)." % e)

    last_write = old.get("written", 0)
    new["written"] = last_write
    if now - last_write >= cfg["settings"]["interval_h"] * 3600 - 60:
        try:
            write_local(check, now)
            if new.get("status") != "setup":
                # Reicht bei stündlichem Schreiben über die längste Toleranz (336 Std.) hinaus:
                # Auch gekürzt ist der älteste Eintrag noch alt genug für den Alarm
                new["writes"] = (new["writes"] + [now])[-400:]
                new["written"] = now
        except CheckError as e:
            errors.insert(0, str(e))
            transient = False
    if errors:
        new["status"] = "error"
        new["message"] = " ".join(errors)
        new["fails"] = old.get("fails", 0) + 1
        new["transient"] = transient

    with locked():
        st = load_state()
        cur = st["checks"].get(check_id, {})
        for key in ("alerted", "alert_try"):
            if key in cur:
                new[key] = cur[key]
        if find(load_config()["checks"], check_id):
            st["checks"][check_id] = new
            save_state(st)
    return new


def next_due(cfg, st):
    if not st:
        return 0
    quick = st.get("status") != "ok" or st.get("writes")
    wait = RECHECK if quick else cfg["settings"]["interval_h"] * 3600
    return min(st["checked"] + wait,
               max(st.get("written", 0) + cfg["settings"]["interval_h"] * 3600,
                   st["checked"] + RECHECK))


def is_alarm(st):
    return st.get("status") == "error" and (
        not st.get("transient") or st.get("fails", 0) >= TRANSIENT_LIMIT)


# --- Meldungen -------------------------------------------------------------------

def fmt(ts):
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(ts)) if ts else "nie"


def send_mail(mail, subject, body):
    to = [a for a in re.split(r"[,;\s]+", mail["to"]) if a]
    if not mail["host"] or not to:
        raise ValueError("SMTP-Server und Empfänger fehlen.")
    host = socket.gethostname()
    msg = EmailMessage()
    msg["Subject"] = "[%s] %s" % (host, subject)
    msg["From"] = mail["sender"] or mail["user"]
    msg["To"] = ", ".join(to)
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="cloudsyncwatch.local")
    msg.set_content(body)
    if mail["security"] == "ssl":
        smtp = smtplib.SMTP_SSL(mail["host"], int(mail["port"]), timeout=30,
                                context=ssl_context())
    else:
        smtp = smtplib.SMTP(mail["host"], int(mail["port"]), timeout=30)
    with smtp:
        if mail["security"] == "starttls":
            smtp.starttls(context=ssl_context())
        if mail["user"]:
            smtp.login(mail["user"], mail["password"])
        smtp.send_message(msg)


def render(template, values):
    """Platzhalter einsetzen; eingesetzte Werte werden nicht nochmals ersetzt."""
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), m.group(0))), template)


def queue_mail(text):
    """Meldung für die DSM-Aufgabe bereitlegen."""
    with locked():
        st = load_state()
        st["outbox"] = (st.get("outbox", []) + [{"ts": time.time(), "text": text}])[-20:]
        save_state(st)


def mail_allowed(uid):
    """Nur root und DSM-Administratoren dürfen Meldungen abholen."""
    import grp
    import pwd
    if uid == 0:
        return True
    try:
        return pwd.getpwuid(uid).pw_name in grp.getgrnam("administrators").gr_mem
    except KeyError:
        return False


def peer_uid(conn):
    return struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


def hand_over(conn):
    """Meldungen an die DSM-Aufgabe übergeben, gelöscht wird erst nach der Quittung."""
    conn.settimeout(10)
    if not mail_allowed(peer_uid(conn)):
        return
    with locked():
        st = load_state()
        st["mail_pull"] = int(time.time())
        box = st.get("outbox", [])
        save_state(st)
    conn.sendall("\n\n".join(m["text"] for m in box).encode("utf-8"))
    conn.shutdown(socket.SHUT_WR)
    if box and conn.recv(2) == b"ok":
        with locked():
            st = load_state()
            st["outbox"] = [m for m in st.get("outbox", []) if m not in box]
            save_state(st)


def mail_server():
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(MAIL_SOCKET)
    server.listen(4)
    while True:
        conn, _ = server.accept()
        with conn:
            try:
                hand_over(conn)
            except Exception as e:  # ein gestörter Abruf darf die Annahme nicht beenden
                log("Übergabe an die DSM-Aufgabe fehlgeschlagen: %r" % e)


def service_uid():
    import pwd
    return pwd.getpwnam(PKG).pw_uid


def dsm_mail():
    """Läuft in der DSM-Aufgabe. Exit-Code 1 löst dort den Mailversand aus."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(20)
        try:
            conn.connect(MAIL_SOCKET)
            if peer_uid(conn) != service_uid():
                return 0
        except (OSError, KeyError):
            return 0                         # Paket gestoppt oder entfernt
        with conn.makefile("rb") as f:
            text = f.read()
        if not text:
            return 0
        sys.stdout.buffer.write(text + b"\n")
        sys.stdout.buffer.flush()
        conn.sendall(b"ok")
    return 1


def desktop(key, text):
    if not os.path.exists(NOTIFY_BIN):
        return
    prefix = APP_CLASS + ":notification:"
    text = text.replace("<", "‹").replace(">", "›")     # DSM könnte HTML darstellen
    try:
        subprocess.run([NOTIFY_BIN, "-c", APP_CLASS, "@administrators",
                        prefix + key + "_title", prefix + key + "_msg", text],
                       timeout=15, check=False, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        log("Desktop-Meldung fehlgeschlagen: %s" % e)


def notify():
    """Neue Störungen, Erinnerungen und Entwarnungen melden."""
    cfg = load_config()
    states = load_state()["checks"]
    now = int(time.time())
    items = [(dict(c, info=c["local"]), states.get(c["id"], {}),
              c["enabled"] and is_alarm(states.get(c["id"], {})), REMIND)
             for c in cfg["checks"]]
    for t in cfg["tenants"]:
        left = t["expires"] - now
        text = ("Das Secret läuft am %s ab. Bitte in Cloud Sync Watch erneuern."
                % fmt(t["expires"])[:10])
        items.append(({"id": t["id"], "name": "Zugang " + t["name"], "info": "Microsoft 365",
                       "enabled": True},
                      dict(states.get(t["id"], {}), message=text if left < EXPIRY_WARN else "",
                           status="ok"), left < EXPIRY_WARN, EXPIRY_REMIND))
    bad, good, first = [], [], False
    for c, st, alarm, remind in items:
        if now - st.get("alert_try", 0) < MAIL_RETRY:
            continue
        if alarm:
            if now - st.get("alerted", 0) >= remind:
                bad.append((c, st))
                first = first or not st.get("alert_try")
        elif st.get("alerted") and (st.get("status") == "ok" or not c["enabled"]):
            good.append((c, st))
            first = first or not st.get("alert_try")
    if not bad and not good:
        return
    texts = cfg["settings"]["texts"]
    common = {"zeit": fmt(now), "nas": socket.gethostname()}
    parts = [render(texts[key], dict(common, name=c["name"], ordner=c["info"],
                                     meldung=st.get("message", ""), upload=fmt(st.get("cloud_ts"))))
             for key, group in (("alarm", bad), ("ok", good)) for c, st in group]
    body = "\n\n".join(p.strip() for p in parts)
    if first:
        if bad:
            desktop("alarm", ", ".join(c["name"] for c, _ in bad))
        if good:
            desktop("ok", ", ".join(c["name"] for c, _ in good))
    error = ""
    if cfg["settings"]["mail"]["mode"] == "dsm":
        queue_mail(body)
    elif cfg["settings"]["mail"]["mode"] == "smtp":
        subject = render(texts["alarm_subject" if bad else "ok_subject"],
                         dict(common, name=", ".join(c["name"] for c, _ in (bad or good))))
        try:
            send_mail(cfg["settings"]["mail"], subject[:180], body)
        except Exception as e:  # SMTP wirft sehr unterschiedliche Fehler
            error = "Mailversand fehlgeschlagen: %s" % e
            log(error)
    with locked():
        st = load_state()
        st["mail_error"] = error
        for c, _ in bad + good:
            cur = st["checks"].setdefault(c["id"], {"checked": 0})
            if error:
                cur["alert_try"] = now
            else:
                cur.pop("alert_try", None)
                if any(c is b for b, _ in bad):
                    cur["alerted"] = now
                else:
                    cur.pop("alerted", None)
        save_state(st)
    log("Gemeldet: %d Störung(en), %d Entwarnung(en)" % (len(bad), len(good)))


# --- Dienst und Kommandozeile ---------------------------------------------------

def uptime():
    try:
        with open("/proc/uptime") as f:
            return float(f.read().split()[0])
    except OSError:
        return BOOT_GRACE


def cycle():
    cfg = load_config()
    states = load_state()["checks"]
    tokens = {}
    for c in cfg["checks"]:
        if c["enabled"] and time.time() >= next_due(cfg, states.get(c["id"])):
            st = run_check(c["id"], tokens)
            log("%s: %s %s" % (c["name"], st["status"], st["message"]))
    notify()


def daemon():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    fd = os.open(_path("service.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    if fcntl:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            sys.exit("Der Dienst läuft bereits.")
    import wizard
    threading.Thread(target=wizard.loop, daemon=True).start()
    if hasattr(socket, "SO_PEERCRED"):
        threading.Thread(target=mail_server, daemon=True).start()
    log("Dienst gestartet")
    while True:
        try:
            if uptime() >= BOOT_GRACE:
                cycle()
        except Exception as e:  # der Dienst darf nie wegen eines Fehlers enden
            log("Fehler: %r" % e)
        time.sleep(60)


def service_alive():
    """Der Dienst hält eine Dateisperre, solange er läuft."""
    if not fcntl:
        return True
    try:
        fd = os.open(_path("service.lock"), os.O_RDWR)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def status():
    cfg = load_config()
    states = load_state()["checks"]
    bad = 0
    if not service_alive():
        print("STÖRUNG: Der Dienst von Cloud Sync Watch läuft nicht.")
        bad = 1
    for c in cfg["checks"]:
        st = states.get(c["id"], {})
        if c["enabled"] and is_alarm(st):
            print("STÖRUNG: %s (%s): %s" % (c["name"], c["local"], st["message"]))
            bad = 1
    return bad


if __name__ == "__main__":
    sys.modules["csw"] = sys.modules["__main__"]   # wizard importiert dieses Modul
    os.umask(0o077)
    if sys.argv[1:] == ["daemon"]:
        daemon()
    elif sys.argv[1:] == ["status"]:
        sys.exit(status())
    elif sys.argv[1:] == ["dsm-mail"]:
        sys.exit(dsm_mail())
    elif sys.argv[1:] == ["cleanup"]:
        for item in load_config()["checks"]:
            remove_local(item)
    else:
        sys.exit(__doc__)
