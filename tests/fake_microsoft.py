"""Attrappe für Entra ID und Microsoft Graph (ersetzt csw.http)."""
import base64
import json
import re
import urllib.parse

GRAPH_APP = "00000003-0000-0000-c000-000000000000"
TID = "11111111-2222-3333-4444-555555555555"
SITES = {
    "contoso-my.sharepoint.com:/personal/anna_contoso_com": "/personal/anna_contoso_com/Documents",
    "contoso-my.sharepoint.com:/personal/beat_contoso_com": "/personal/beat_contoso_com/Documents",
    "contoso-my.sharepoint.com:/personal/d_muster_contoso_com": "/personal/d_muster_contoso_com/Documents",
    "contoso.sharepoint.com:/sites/Projekte": "/sites/Projekte/Freigegebene Dokumente",
}


def jwt(data):
    return "x." + base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=") + ".x"


class Microsoft:
    def __init__(self):
        self.apps = {}          # id -> App
        self.roles = {}         # appId -> {Rolle}
        self.grants = {}        # site -> {appId}
        self.files = {}         # (site, pfad) -> Inhalt
        self.signed_in = True   # Admin hat den Gerätecode eingegeben
        self.device_error = None
        self.max_secret_days = 9999
        self.lag = 0            # so viele App-Anmeldungen scheitern (Replikation)
        self.down = False
        self.folders = {"": ["NAS", "Archiv"], "NAS": ["Büro & Co", "Fotos"]}
        self.fail_grant = None
        self.fail_delete = False
        self.titles = {"contoso-my.sharepoint.com:/personal/d_muster_contoso_com": "Dora Muster"}     # Site -> Anzeigename
        self.list_all = True    # getAllSites erlaubt
        self.log = []
        self.n = 0

    def new_id(self):
        self.n += 1
        return "%08d-0000-0000-0000-000000000000" % self.n

    def http(self, url, data=None, token=None, method=None, ctype=None):
        if self.down:
            import csw
            raise csw.CheckError("Keine Verbindung (Test).", transient=True)
        method = method or ("POST" if data else "GET")
        path = urllib.parse.unquote(url)
        self.log.append(method + " " + path)
        if "/oauth2/" in url:
            code, body = self.oauth(url, dict(urllib.parse.parse_qsl(data.decode())))
        else:
            code, body = self.graph(method, path.split("/v1.0", 1)[1],
                                    json.loads(data) if data else {}, token)
        return code, body if isinstance(body, bytes) else json.dumps(body).encode()

    def oauth(self, url, form):
        if url.endswith("devicecode"):
            return 200, {"device_code": "dev", "user_code": "ABCD1234", "interval": 1,
                         "verification_uri": "https://microsoft.com/devicelogin"}
        if form["grant_type"] == "client_credentials":
            app = next((a for a in self.apps.values() if a["appId"] == form["client_id"]), None)
            if self.lag:
                self.lag -= 1
                app = None
            if not app:
                return 400, {"error_description": "AADSTS700016: not found"}
            if form["client_secret"] not in app["secrets"].values():
                return 401, {"error_description": "AADSTS7000215: invalid"}
            return 200, {"access_token": "app:" + app["appId"]}
        if form["grant_type"].endswith("device_code"):
            if self.device_error:
                return 400, {"error": "access_denied", "error_description": self.device_error}
            if not self.signed_in:
                return 400, {"error": "authorization_pending"}
        elif form.get("code") != "good" or not form.get("code_verifier"):
            return 400, {"error": "invalid_grant", "error_description": "bad code"}
        return 200, {"access_token": "admin", "id_token": jwt({"tid": TID})}

    def graph(self, method, path, body, token):
        admin = token == "admin"
        app_id = token[4:] if token.startswith("app:") else None
        roles = self.roles.get(app_id, set())
        query = path.partition("?")[2]
        path = path.split("?")[0]
        if path.startswith("/sites"):
            return self.sites(method, path, body, app_id, roles)
        m = re.match(r"^/drives/(.+?)/root(?::/(.+):)?/children$", path)
        if m:
            return self.children(m[1], m[2] or "", query, app_id)
        if path.startswith("/drives/"):
            m = re.match(r"^/drives/(.+?)/root:/(.+):/content$", path)
            if app_id not in self.grants.get(m[1], ()):
                return 403, {"error": {"message": "accessDenied"}}
            text = self.files.get((m[1], m[2]))
            return (200, text.encode()) if text else (404, {"error": {"message": "itemNotFound"}})
        assert admin, "Nur mit Admin-Anmeldung: " + path
        m = re.match(r"^/(applications|servicePrincipals)\(appId='(.+)'\)$", path)
        if m:
            if m[2] == GRAPH_APP:
                return 200, {"id": "graph-sp", "appRoles": [
                    {"id": "r-selected", "value": "Sites.Selected"},
                    {"id": "r-full", "value": "Sites.FullControl.All"}]}
            app = next((a for a in self.apps.values() if a["appId"] == m[2]), None)
            if not app or (m[1] == "servicePrincipals" and not app["sp"]):
                return 404, {}
            return 200, {"id": app["id"] if m[1] == "applications" else "sp-" + app["appId"],
                         "appId": app["appId"]}
        if path == "/applications":
            app = {"id": self.new_id(), "appId": self.new_id(), "sp": False, "secrets": {},
                   "name": body["displayName"]}
            self.apps[app["id"]] = app
            return 201, {"id": app["id"], "appId": app["appId"]}
        if path == "/servicePrincipals":
            next(a for a in self.apps.values() if a["appId"] == body["appId"])["sp"] = True
            return 201, {"id": "sp-" + body["appId"]}
        m = re.match(r"^/servicePrincipals/sp-(.+)/appRoleAssignments$", path)
        if m:
            names = {"r-selected": "Sites.Selected", "r-full": "Sites.FullControl.All"}
            if method == "GET":
                return 200, {"value": [{"appRoleId": k, "resourceId": "graph-sp"}
                                       for k, v in names.items() if v in self.roles.get(m[1], ())]}
            self.roles.setdefault(m[1], set()).add(names[body["appRoleId"]])
            return 201, {}
        m = re.match(r"^/applications/([^/]+)(/addPassword|/removePassword)?$", path)
        if m:
            if m[1] not in self.apps:
                return 404, {}
            app = self.apps[m[1]]
            if method == "DELETE":
                if self.fail_delete:
                    return 403, {"error": {"message": "denied"}}
                del self.apps[m[1]]
                return 204, b""
            if m[2] == "/removePassword":
                del app["secrets"][body["keyId"]]
                return 204, b""
            return self.add_password(app, body)
        if path.startswith("/directory/deletedItems/"):
            return 204, b""
        raise AssertionError("Unbekannter Aufruf: %s %s" % (method, path))

    def children(self, ref, folder, query, app_id):
        """Je Seite ein Eintrag, damit das Blättern geprüft wird."""
        if app_id not in self.grants.get(ref, ()):
            return 403, {"error": {"message": "accessDenied"}}
        base = "https://%s%s" % (ref.split(":")[0], urllib.parse.quote(
            "/".join(p for p in (SITES[ref], folder) if p)))
        items = [{"name": n, "webUrl": base + "/" + urllib.parse.quote(n), "folder": {}}
                 for n in self.folders.get(folder, [])] + [{"name": "x.txt", "webUrl": base}]
        m = re.search(r"skip=(\d+)", query)
        i = int(m[1]) if m else 0
        page = {"value": items[i:i + 1]}
        if i + 1 < len(items):
            page["@odata.nextLink"] = "https://graph.microsoft.com/v1.0/drives/%s/root%s/children?skip=%d" % (
                urllib.parse.quote(ref), ":/%s:" % urllib.parse.quote(folder) if folder else "", i + 1)
        return 200, page

    def add_password(self, app, body):
        import calendar
        import time
        end = calendar.timegm(time.strptime(body["passwordCredential"]["endDateTime"],
                                            "%Y-%m-%dT%H:%M:%SZ"))
        if end - time.time() > self.max_secret_days * 86400:
            return 400, {"error": {"message": "Credential lifetime exceeds policy"}}
        key = self.new_id()
        app["secrets"][key] = "secret-" + key
        return 200, {"keyId": key, "secretText": "secret-" + key}

    def sites(self, method, path, body, app_id, roles):
        full = "Sites.FullControl.All" in roles
        if path == "/sites/root":
            return (200, {"webUrl": "https://contoso.sharepoint.com"}) if full else (403, {})
        if path in ("/sites/getAllSites", "/sites"):
            if not full or (path != "/sites" and not self.list_all):
                return 403, {}
            return 200, {"value": [{"displayName": t, "webUrl": "https://" + urllib.parse.quote(
                r.replace(":", "", 1))} for r, t in self.titles.items()]}
        rest = path[len("/sites/"):]
        ref = next((r for r in SITES if rest == r or rest.startswith(r + "/")), None)
        if not ref:
            return 404, {}
        if not full and app_id not in self.grants.get(ref, ()):
            return 403, {"error": {"message": "accessDenied"}}
        sub = rest[len(ref):]
        if sub == "":
            return 200, {"id": ref}
        if sub == "/permissions":
            assert full
            if method == "GET":
                return 200, {"value": [{"grantedToIdentitiesV2": [{"application": {"id": a}}]}
                                       for a in self.grants.get(ref, ())]}
            if ref == self.fail_grant:
                return 423, {"error": {"message": "locked"}}
            assert body["roles"] == ["read"]
            self.grants.setdefault(ref, set()).add(
                body["grantedToIdentities"][0]["application"]["id"])
            return 201, {}
        drive = {"id": ref, "name": "Dokumente", "webUrl": "https://%s%s" % (
            ref.split(":")[0], urllib.parse.quote(SITES[ref]))}
        return 200, drive if sub == "/drive" else {"value": [drive]}
