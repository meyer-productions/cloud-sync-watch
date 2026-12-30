# Technik

Python-Standardbibliothek und JavaScript ohne Abhängigkeiten.

| Pfad | Zweck |
|---|---|
| `src/package/lib/csw.py` | Konfiguration, Graph, Prüfung, Meldungen, Dienst (`daemon`, `status`, `cleanup`) |
| `src/package/lib/wizard.py` | Assistent: Anmeldung, App-Registrierung, Freigaben |
| `src/package/lib/api.py` | JSON-API der Oberfläche |
| `src/package/ui/` | DSM-Fenster (`CloudSyncWatch.js`), Oberfläche im iframe, `api.cgi` |
| `src/scripts/`, `src/conf/`, `src/INFO.in` | Paketrahmen für DSM 7 |
| `tests/fake_microsoft.py` | Attrappe für Entra ID und Graph, auch für den Demo-Server |

## Ablauf

Der Dienst schaut jede Minute, was fällig ist. Der Status liegt in `state.json`, die Konfiguration in
`config.json`, beide unter `/var/packages/CloudSyncWatch/var/` (0600). Dort liegt auch `service.log`.
Oberfläche und Dienst stimmen sich nur über diese Dateien und eine Dateisperre ab.

Kurze Netzunterbrüche lösen keinen Alarm aus.

## Assistent

1. Anmeldung mit Gerätecode über «Microsoft Graph Command Line Tools». Ist der Gerätecode per Conditional
   Access gesperrt, geht es über einen Link mit PKCE: Man kopiert die `http://localhost`-Adresse zurück.
2. App «NAS Cloud Sync Watch» suchen oder anlegen, Rolle `Sites.Selected` zuweisen, neues Secret erstellen.
   Erlaubt der Tenant keine 730 Tage, werden 365, 180 und 90 versucht.
3. Temporäre App mit `Sites.FullControl.All` anlegen, damit pro Site das Recht `read` erteilen, App löschen.
   Dieser Umweg ist nötig, weil ein Administrator mit delegierten Rechten Mitglied jeder Site sein müsste.
4. Neues Secret speichern, altes entfernen.

## Oberfläche

`CloudSyncWatch.js` öffnet ein DSM-Fenster mit `index.html` als iframe. Das Stylesheet liegt absichtlich unter
`ui/app/page.css`: Eine `ui/style.css` lädt DSM in den ganzen Desktop, ihre Regeln verändern dann DSM selbst.

## Anmeldung an der Oberfläche

DSM schützt CGI-Dateien von Paketen nicht selbst. `api.py` fragt deshalb bei jedem Aufruf
`authenticate.cgi` und lässt nur Mitglieder von `administrators` zu. Angenommen wird nur POST mit JSON,
der SynoToken kommt aus dem DSM-Fenster.

## Status per Kommandozeile

Falls Mail und Desktop-Meldung nicht reichen, kann der DSM-Aufgabenplaner den Status prüfen (Exit-Code 1
bei Störung oder gestopptem Dienst):

```bash
python3 /var/packages/CloudSyncWatch/target/lib/csw.py status
```

## Release

`VERSION` und `CHANGELOG.md` anpassen, dann einen Tag `v<version>` pushen. GitHub Actions testet, baut die
`.spk` und hängt sie an ein Release.

## Paketquelle

Das Paket-Zentrum fragt Quellen per POST ab (`arch`, `major`, `build`, `language` …). GitHub Pages lehnt POST mit
405 ab, darum steht `package-source/index.php` auf `https://meyer.productions/repo/dsm/`. Die Datei holt `packages.json`
aus dem neuesten Release (15 Minuten zwischengespeichert) und liefert sie aus. Download, Icon und Bild kommen direkt
von GitHub, das Repo muss dafür öffentlich sein. Nach einem neuen Tag ist auf dem Server nichts zu tun.

- Der Schrägstrich am Schluss der Adresse ist nötig, sonst geht der POST bei der Umleitung verloren.
- Eine Quelle gilt für alle DSM-Pakete von meyer.productions. Eine weitere App braucht eine Zeile in `PROJECTS` und
  eine `packages.json` im Release.
- Im Browser führt die Adresse auf die Projektseite.
- Vorabversionen (Prerelease) erscheinen nicht in der Paketquelle.
- Ist GitHub gestört, wird der letzte bekannte Stand ausgeliefert.
