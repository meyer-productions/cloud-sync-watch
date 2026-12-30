#!/usr/bin/env python3
"""Baut dist/CloudSyncWatch-<version>.spk und dist/packages.json. Nur Standardbibliothek, läuft überall."""
import hashlib
import io
import json
import pathlib
import re
import tarfile
import time

BASE = pathlib.Path(__file__).resolve().parent.parent
SRC = BASE / "src"
REPO = "meyer-productions/cloud-sync-watch"
TEXT = {".py", ".cgi", ".js", ".html", ".css", ".in", ""}


def content(path):
    data = path.read_bytes()
    if path.suffix == ".html":
        data = data.replace(b"@VERSION@", (BASE / "VERSION").read_bytes().strip())
    return data.replace(b"\r\n", b"\n") if path.suffix in TEXT else data


def add(tar, name, data=None, mode=0o644):
    info = tarfile.TarInfo(name)
    info.mode = mode
    info.mtime = int(time.time())  # ohne Datum (1970) hält der Browser alte Dateien nach einem Update für aktuell
    info.uname = info.gname = "root"
    if data is None:
        info.type = tarfile.DIRTYPE
        info.mode = 0o755
        tar.addfile(info)
    else:
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))


def tree(tar, root, prefix="", executable=lambda p: False):
    for p in sorted(root.rglob("*")):
        if "__pycache__" in p.parts:
            continue
        name = prefix + p.relative_to(root).as_posix()
        if p.is_dir():
            add(tar, name)
        else:
            add(tar, name, content(p), 0o755 if executable(p) else 0o644)


def catalog(spk, info, version):
    """Katalogeintrag für die Paketquelle (package-source/index.php)."""
    field = dict(re.findall(r'^(\w+)="(.*)"$', info, re.M))
    data = spk.read_bytes()
    raw = "https://raw.githubusercontent.com/%s/v%s/" % (REPO, version)
    return {"packages": [{
        "package": field["package"],
        "version": field["version"],
        "dname": field["displayname"],
        "desc": field["description"],
        "desc_ger": field["description_ger"],
        "link": "https://github.com/%s/releases/download/v%s/%s" % (REPO, version, spk.name),
        "md5": hashlib.md5(data).hexdigest(),
        "size": len(data),
        "thumbnail": [raw + "src/package/ui/images/icon_64.png", raw + "src/package/ui/images/icon_256.png"],
        "thumbnail_retina": [raw + "src/package/ui/images/icon_256.png"],
        "snapshot": [raw + "docs/screenshots/overview-dark.png"],
        "qinst": True,
        "qupgrade": True,
        "qstart": True,
        "startable": field["startable"],
        "deppkgs": None,
        "conflictpkgs": None,
        "download_count": 0,
        "recent_download_count": 0,
        "maintainer": field["maintainer"],
        "maintainer_url": field["maintainer_url"],
        "distributor": field["distributor"],
        "distributor_url": field["maintainer_url"],
        "changelog": "https://github.com/%s/releases/tag/v%s" % (REPO, version),
    }]}


def build():
    version = (BASE / "VERSION").read_text().strip()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.GNU_FORMAT) as tar:
        tree(tar, SRC / "package", executable=lambda p: p.suffix == ".cgi")
    package = buf.getvalue()
    info = content(SRC / "INFO.in").decode("utf-8")
    info = info.replace("@VERSION@", version).replace("@MD5@", hashlib.md5(package).hexdigest())
    out = BASE / "dist" / ("CloudSyncWatch-%s.spk" % version)
    out.parent.mkdir(exist_ok=True)
    with tarfile.open(out, "w", format=tarfile.GNU_FORMAT) as tar:
        add(tar, "INFO", info.encode("utf-8"))
        add(tar, "package.tgz", package)
        add(tar, "PACKAGE_ICON.PNG", (SRC / "package/ui/images/icon_64.png").read_bytes())
        add(tar, "PACKAGE_ICON_256.PNG", (SRC / "package/ui/images/icon_256.png").read_bytes())
        add(tar, "LICENSE", content(BASE / "LICENSE"))
        add(tar, "conf")
        tree(tar, SRC / "conf", "conf/")
        add(tar, "scripts")
        tree(tar, SRC / "scripts", "scripts/", lambda p: True)
    (out.parent / "packages.json").write_text(
        json.dumps(catalog(out, info, version), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


if __name__ == "__main__":
    print(build())
