"""Assistent: App-Registrierung in Entra ID anlegen, erneuern und Sites freigeben.

Läuft als Thread im Dienst. Die Oberfläche startet ihn über wizard.json und liest
dort den Fortschritt. Die Token der Admin-Anmeldung bleiben im Arbeitsspeicher.

Die Freigabe fremder OneDrives ist mit einer Admin-Anmeldung allein nicht möglich
(der Admin müsste Mitglied jeder Site sein). Darum entsteht für die Dauer des
Assistenten eine zweite App mit Sites.FullControl.All, die danach gelöscht wird.
Die dauerhafte App hat nur Sites.Selected mit Leserecht auf die gewählten Sites.
"""
import base64
import hashlib
import json
import re
import secrets
import time
import urllib.parse

import csw

# «Microsoft Graph Command Line Tools», öffentlicher Client von Microsoft
CLIENT = "14d82eec-204b-4c2f-b7e8-296a70dab67e"
GRAPH_APP = "00000003-0000-0000-c000-000000000000"
SCOPE = ("openid profile https://graph.microsoft.com/Application.ReadWrite.All "
         "https://graph.microsoft.com/AppRoleAssignment.ReadWrite.All")
OAUTH = csw.LOGIN + "/organizations/oauth2/v2.0/"
REDIRECT = "http://localhost"
APP_NAME = "NAS Cloud Sync Watch"
SETUP_NAME = "NAS Cloud Sync Watch Setup (temporär)"
SECRET_DAYS = (730, 365, 180, 90)     # Tenant-Richtlinien können die Dauer begrenzen
FILE = "wizard.json"
SETUP_FILE = "setup.json"              # Setup-Apps, deren Löschung noch nicht bestätigt ist
ACTIVE = ("requested", "login", "working")

sleep = time.sleep


class Cancelled(Exception):
    pass


# --- Austausch mit der Oberfläche ---------------------------------------------

def request():
    with csw.locked():
        csw._save(FILE, {"id": secrets.token_hex(8), "state": "requested",
                         "started": int(time.time()), "steps": []})


def cancel():
    with csw.locked():
        w = csw._load(FILE, {})
        if w.get("state") in ACTIVE:
            csw._save(FILE, {"state": "cancelled", "steps": w.get("steps", [])})


def submit(address):
    """Fallback ohne Gerätecode: Adresse der localhost-Seite nach der Anmeldung."""
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(address.strip()).query)
    with csw.locked():
        w = csw._load(FILE, {})
        if w.get("state") != "login":
            raise ValueError("Der Assistent wartet nicht auf eine Anmeldung.")
        if "error" in q:
            raise ValueError(q.get("error_description", q["error"])[0][:300])
        if not q.get("code") or q.get("state") != [w["id"]]:
            raise ValueError("Die Adresse gehört nicht zu dieser Anmeldung. Bitte die ganze "
                             "Adresse kopieren, sie beginnt mit http://localhost/?code=")
        w["code"] = q["code"][0]
        csw._save(FILE, w)


def view():
    w = csw._load(FILE, {"state": "idle"})
    return {k: w.get(k) for k in ("state", "user_code", "verify_url", "login_url",
                                  "message", "steps")}


def update(wid, step=None, **values):
    with csw.locked():
        w = csw._load(FILE, {})
        if w.get("id") != wid:
            raise Cancelled()
        if step:
            w["steps"].append(step)
        w.update(values)
        csw._save(FILE, w)
        return w


# --- Hilfen ----------------------------------------------------------------------

def call(token, method, path, data=None):
    code, body = csw.http(csw.GRAPH + path, token=token, method=method,
                          data=None if data is None else json.dumps(data).encode("utf-8"),
                          ctype="application/json")
    if 200 <= code < 300:
        return csw._json(body)
    msg = str((csw._json(body).get("error") or {}).get("message", ""))[:300]
    err = csw.NotFound if code == 404 else csw.CheckError
    raise err("%s (HTTP %d)" % (msg or "Fehler von Microsoft Graph", code),
              transient=code == 429 or code >= 500)


def retry(func, seconds, pause=5):
    """Neue Entra-Objekte sind nicht sofort überall sichtbar."""
    tries = max(1, seconds // pause)
    for n in range(tries):
        try:
            return func()
        except csw.CheckError:
            if n == tries - 1:
                raise
            sleep(pause)


def oauth(path, **form):
    code, body = csw.http(OAUTH + path, urllib.parse.urlencode(form).encode())
    return code, csw._json(body)


def claims(jwt):
    part = jwt.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


# --- Anmeldung ---------------------------------------------------------------------

def login(wid):
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    link = OAUTH + "authorize?" + urllib.parse.urlencode({
        "client_id": CLIENT, "response_type": "code", "redirect_uri": REDIRECT,
        "scope": SCOPE, "state": wid, "code_challenge": challenge,
        "code_challenge_method": "S256", "prompt": "select_account"})
    code, dev = oauth("devicecode", client_id=CLIENT, scope=SCOPE)
    if code != 200:
        dev = {}
    update(wid, state="login", login_url=link, user_code=dev.get("user_code", ""),
           verify_url=dev.get("verification_uri", ""))
    pause = int(dev.get("interval", 5))
    end = time.time() + 900
    next_poll = time.time() + pause
    while time.time() < end:
        sleep(1)
        w = update(wid)
        if w.get("code"):
            update(wid, code="")
            code, res = oauth("token", grant_type="authorization_code", client_id=CLIENT,
                              code=w["code"], redirect_uri=REDIRECT, scope=SCOPE,
                              code_verifier=verifier)
        elif dev.get("device_code") and time.time() >= next_poll:
            next_poll = time.time() + pause
            try:
                code, res = oauth(
                    "token", client_id=CLIENT, device_code=dev["device_code"],
                    grant_type="urn:ietf:params:oauth:grant-type:device_code")
            except csw.CheckError:
                continue
        else:
            continue
        if code == 200 and res.get("access_token"):
            return res["access_token"], claims(res["id_token"])["tid"]
        err = res.get("error", "")
        if err == "authorization_pending":
            continue
        if err == "slow_down":
            pause += 5
            continue
        if err == "expired_token":
            break
        text = str(res.get("error_description") or err or "HTTP %d" % code).splitlines()[0]
        if w.get("code"):
            raise csw.CheckError("Anmeldung fehlgeschlagen: " + text[:300])
        # Gerätecode z. B. durch Conditional Access gesperrt: der Link geht weiterhin
        dev = {}
        update(wid, user_code="", message="Anmeldung per Code nicht möglich: " + text[:300])
    raise csw.CheckError("Die Anmeldung ist abgelaufen. Bitte neu starten.")


# --- Apps in Entra ID ----------------------------------------------------------------

def create_app(token, name, role):
    app = call(token, "POST", "/applications", {
        "displayName": name, "signInAudience": "AzureADMyOrg",
        "requiredResourceAccess": [{"resourceAppId": GRAPH_APP,
                                    "resourceAccess": [{"id": role, "type": "Role"}]}]})
    return app


def ensure_role(token, app, resource, role):
    """Dienstprinzipal anlegen und Anwendungsberechtigung samt Admin-Zustimmung."""
    def principal():
        try:
            return call(token, "GET", "/servicePrincipals(appId='%s')" % app["appId"])
        except csw.NotFound:
            return call(token, "POST", "/servicePrincipals", {"appId": app["appId"]})

    sp = retry(principal, 60)

    def assign():
        path = "/servicePrincipals/%s/appRoleAssignments" % sp["id"]
        have = call(token, "GET", path).get("value", [])
        if not any(a["appRoleId"] == role and a["resourceId"] == resource for a in have):
            call(token, "POST", path, {"principalId": sp["id"], "resourceId": resource,
                                       "appRoleId": role})
    try:
        retry(assign, 60)
    except csw.CheckError as e:
        raise csw.CheckError("Die Berechtigung konnte nicht erteilt werden. Dafür braucht es "
                             "die Rolle Globaler Administrator oder Administrator für "
                             "privilegierte Rollen. %s" % e)


def add_secret(token, app, seconds):
    end = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + seconds))
    return retry(lambda: call(token, "POST", "/applications/%s/addPassword" % app["id"], {
        "passwordCredential": {"displayName": "NAS", "endDateTime": end}}), 20)


def delete_app(token, app):
    retry(lambda: call(token, "DELETE", "/applications/" + app["id"]), 30)
    try:     # auch aus den gelöschten Objekten entfernen
        retry(lambda: call(token, "DELETE", "/directory/deletedItems/" + app["id"]), 20)
    except csw.CheckError:
        pass


def leftovers(tid=None):
    return [s for s in csw._load(SETUP_FILE, []) if tid in (None, s["tenant"])]


def track(tid, app_id, pending):
    with csw.locked():
        rest = [s for s in leftovers() if s["id"] != app_id]
        csw._save(SETUP_FILE, rest + ([{"tenant": tid, "id": app_id}] if pending else []))


def remove_setup(token, tid, app_id):
    """Setup-App löschen. Misslingt es, versucht es der nächste Lauf nochmals."""
    try:
        try:
            delete_app(token, {"id": app_id})
        except csw.NotFound:
            pass
        track(tid, app_id, False)
        return "Temporäre Setup-App gelöscht."
    except csw.CheckError as e:
        return "FEHLER: Die App «%s» liess sich nicht löschen. %s" % (SETUP_NAME, e)


def main_app(token, tid, resource, role, tenant):
    app = None
    if tenant:
        try:
            app = call(token, "GET", "/applications(appId='%s')" % tenant["client_id"])
        except csw.NotFound:
            pass
    created = app is None
    app = app or create_app(token, APP_NAME, role)
    ensure_role(token, app, resource, role)
    for n, days in enumerate(SECRET_DAYS):
        try:
            pw = add_secret(token, app, days * 86400)
            break
        except csw.CheckError as e:
            if e.transient or n == len(SECRET_DAYS) - 1:
                raise
    new = {"tenant": tid, "client_id": app["appId"], "secret": pw["secretText"],
           "key_id": pw["keyId"], "expires": int(time.time()) + days * 86400, "name": tid}
    retry(lambda: csw.get_token(new), 120)
    return app, new, created


# --- Ablauf ------------------------------------------------------------------------

def grant(token, ref, app_id):
    site = call(token, "GET", "/sites/" + urllib.parse.quote(ref, safe=":/"))
    path = "/sites/%s/permissions" % urllib.parse.quote(site["id"], safe=",")
    for p in call(token, "GET", path).get("value", []):
        ids = p.get("grantedToIdentitiesV2") or p.get("grantedToIdentities") or []
        if any((i.get("application") or {}).get("id") == app_id for i in ids):
            return
    call(token, "POST", path, {"roles": ["read"], "grantedToIdentities": [
        {"application": {"id": app_id, "displayName": APP_NAME}}]})


def all_sites(token):
    try:
        path, sites = "/sites/getAllSites", []
        for _ in range(100):
            page = call(token, "GET", path)
            sites += page.get("value", [])
            link = page.get("@odata.nextLink", "")
            if not link.startswith(csw.GRAPH + "/"):
                break
            path = link[len(csw.GRAPH):]
        return sites
    except csw.CheckError:
        return call(token, "GET", "/sites?search=*").get("value", [])


def plain(name):
    return re.sub(r"[\W_]+", "", name).casefold()


def find_site(token, ref):
    """Site über den Anzeigenamen suchen: Cloud Sync liefert nur diesen, nicht die Adresse."""
    host, _, site = ref.partition(":")
    if not site:
        raise csw.CheckError("Site nicht gefunden. Bitte die Adresse der Überwachung prüfen.")
    area = "personal" if site.lower().startswith("/personal/") else "sites|teams"
    want = plain(site.split("/")[2])
    exact, similar = set(), set()
    for s in all_sites(token):
        u = urllib.parse.urlsplit(s.get("webUrl", ""))
        path = urllib.parse.unquote(u.path).rstrip("/")
        if (u.hostname or "").lower() != host or not re.match(r"^/(%s)/[^/]+$" % area, path, re.I):
            continue
        name = plain(s.get("displayName") or "")
        if name and name == want:
            exact.add(path)
        elif name and want and (name in want or want in name):
            similar.add(path)
    if len(exact) == 1:
        return host + ":" + exact.pop()
    hits = sorted(exact or similar)[:5]
    raise csw.CheckError("Site nicht gefunden. %sBitte den Ordner im Browser öffnen und die Adresse "
                         "in der Überwachung eintragen." % (
                             "Möglich wäre: %s. " % ", ".join(hits) if hits else ""))


def move_checks(old, new):
    """Überwachungen auf die richtige Site-Adresse umstellen."""
    with csw.locked():
        cfg = csw.load_config()
        for c in cfg["checks"]:
            t = csw.parse_url(c["url"])
            if csw.site_ref(t) == old:
                c["url"] = "https://" + urllib.parse.quote(
                    new.replace(":", "", 1) + t["folder"][len(t["site"]):])
        csw.save_config(cfg)


def provision(wid, token, tid):
    update(wid, state="working", step="Angemeldet.", user_code="", login_url="", message="")
    graph_sp = call(token, "GET", "/servicePrincipals(appId='%s')?$select=id,appRoles" % GRAPH_APP)
    roles = {r["value"]: r["id"] for r in graph_sp["appRoles"]}
    for s in leftovers(tid):
        update(wid, step=remove_setup(token, tid, s["id"]))
    setup = create_app(token, SETUP_NAME, roles["Sites.FullControl.All"])
    try:
        track(tid, setup["id"], True)
        ensure_role(token, setup, graph_sp["id"], roles["Sites.FullControl.All"])
        cred = {"tenant": tid, "client_id": setup["appId"], "name": "Setup",
                "secret": add_secret(token, setup, 7200)["secretText"]}
        update(wid, step="Temporäre Setup-App angelegt.")

        def root():      # neues Token pro Versuch, bis die Berechtigung darin steht
            t = csw.get_token(cred)
            return t, call(t, "GET", "/sites/root")
        admin, site = retry(root, 240, 10)
        host = urllib.parse.urlsplit(site["webUrl"]).hostname.lower()

        cfg = csw.load_config()
        refs = sorted({csw.site_ref(csw.parse_url(c["url"])) for c in cfg["checks"]
                       if csw.org(csw.parse_url(c["url"])["host"]) == csw.org(host)})
        if not refs:
            raise csw.CheckError("Keine Überwachung gehört zu %s. Mit dem richtigen Konto "
                                 "angemeldet?" % host)
        old = next((t for t in cfg["tenants"] if t["tenant"] == tid), None)
        app, new, created = main_app(token, tid, graph_sp["id"], roles["Sites.Selected"], old)
        new.update(id=old["id"] if old else secrets.token_hex(4), name=host, host=host,
                   sites=list(old.get("sites", [])) if old and not created else [])
        store(new)
        update(wid, step="App «%s» %s, Secret gültig bis %s." % (
            APP_NAME, "angelegt" if created else "erneuert", csw.fmt(new["expires"])[:10]))
        if old and not created and old.get("key_id"):
            try:
                call(token, "POST", "/applications/%s/removePassword" % app["id"],
                     {"keyId": old["key_id"]})
                update(wid, step="Altes Secret entfernt.")
            except csw.CheckError as e:
                update(wid, step="Altes Secret nicht entfernt: %s" % e)

        failed = 0
        for ref in refs:
            try:
                try:
                    retry(lambda: grant(admin, ref, app["appId"]), 20)
                except csw.NotFound:
                    wrong, ref = ref, find_site(admin, ref)
                    retry(lambda: grant(admin, ref, app["appId"]), 20)
                    move_checks(wrong, ref)
                    update(wid, step="Adresse korrigiert: %s statt %s" % (ref, wrong))
                if ref not in new["sites"]:
                    new["sites"].append(ref)
                update(wid, step="Leserecht erteilt: " + ref)
            except csw.CheckError as e:
                failed += 1
                update(wid, step="FEHLER bei %s: %s" % (ref, e))
        store(new, reset=True)
    finally:
        note = remove_setup(token, tid, setup["id"])
        csw.log(note)
        try:
            update(wid, step=note)
        except Cancelled:
            pass
    if failed:
        raise csw.CheckError("%d Freigabe(n) fehlgeschlagen, siehe Protokoll." % failed)
    if leftovers(tid):
        raise csw.CheckError("Der Zugang ist eingerichtet, aber die temporäre App «%s» ist noch in "
                             "Entra ID. Bitte den Assistenten nochmals ausführen oder sie dort von "
                             "Hand löschen." % SETUP_NAME)


def store(tenant, reset=False):
    with csw.locked():
        cfg = csw.load_config()
        cfg["tenants"] = [t for t in cfg["tenants"] if t["id"] != tenant["id"]] + [tenant]
        csw.save_config(cfg)
        if reset:        # Überwachungen dieses Tenants gleich neu prüfen
            st = csw.load_state()
            for c in cfg["checks"]:
                if c["id"] in st["checks"] and csw.tenant_for(cfg, c) is tenant:
                    st["checks"][c["id"]]["checked"] = 0
            csw.save_state(st)


def run(wid):
    try:
        token, tid = login(wid)
        provision(wid, token, tid)
        update(wid, state="done", message="Einrichtung abgeschlossen.")
    except Cancelled:
        pass
    except Exception as e:
        text = str(e) if isinstance(e, csw.CheckError) else "Interner Fehler: %r" % e
        csw.log("Assistent: " + text)
        try:
            update(wid, state="failed", message=text, user_code="", login_url="", code="")
        except Cancelled:
            pass


def loop():
    w = csw._load(FILE, {})
    if w.get("state") in ("login", "working"):      # Dienst wurde dazwischen neu gestartet
        update(w["id"], state="failed", message="Der Dienst wurde neu gestartet. Bitte den "
               "Assistenten nochmals ausführen, er löscht auch eine übrig gebliebene "
               "App «%s»." % SETUP_NAME)
    while True:
        try:
            w = csw._load(FILE, {})
            if w.get("state") == "requested":
                run(w["id"])
        except Exception as e:
            csw.log("Assistent: %r" % e)
        sleep(1)
