# Technik

Python-Standardbibliothek und JavaScript ohne Abhängigkeiten.

| Pfad | Zweck |
|---|---|
| `src/package/lib/csw.py` | Konfiguration, Graph, Prüfung, Meldungen, Dienst (`daemon`, `status`, `cleanup`, `dsm-mail`) |
| `src/package/lib/wizard.py` | Assistent: Anmeldung, App-Registrierung, Freigaben |
| `src/package/lib/api.py` | JSON-API der Oberfläche |
| `src/package/ui/` | DSM-Fenster (`window.js`), Oberfläche im iframe, `api.cgi` |
| `src/scripts/`, `src/conf/`, `src/INFO.in` | Paketrahmen für DSM 7 |
| `tests/fake_microsoft.py` | Attrappe für Entra ID und Graph, auch für den Demo-Server |

## Ablauf

Der Dienst schaut jede Minute, was fällig ist. Der Status liegt in `state.json`, die Konfiguration in
`config.json`, beide unter `/var/packages/CloudSyncWatch/var/` (0600). Dort liegt auch `service.log`.
Oberfläche und Dienst stimmen sich nur über diese Dateien und eine Dateisperre ab.

Kurze Netzunterbrüche lösen keinen Alarm aus.

Alarm gibt es, wenn der älteste noch nicht angekommene Upload älter ist als die Toleranz. Die Liste `writes` behält 400
Einträge, bei stündlichem Schreiben mehr als die längste Toleranz von 336 Stunden. Wer Intervall oder Toleranz
erweitert, muss diese Grenze mitziehen. Ein Zeitstempel aus der Zukunft gilt als Störung.

## Assistent

1. Anmeldung mit Gerätecode über «Microsoft Graph Command Line Tools». Ist der Gerätecode per Conditional
   Access gesperrt, geht es über einen Link mit PKCE: Man kopiert die `http://localhost`-Adresse zurück.
2. App «NAS Cloud Sync Watch» suchen oder anlegen, Rolle `Sites.Selected` zuweisen, neues Secret erstellen.
   Erlaubt der Tenant keine 730 Tage, werden 365, 180 und 90 versucht.
3. Temporäre App mit `Sites.FullControl.All` anlegen, damit pro Site das Recht `read` erteilen, App löschen.
   Dieser Umweg ist nötig, weil ein Administrator mit delegierten Rechten Mitglied jeder Site sein müsste.
   Findet Graph eine Site nicht, sucht der Assistent sie über den Anzeigenamen und korrigiert die Adresse der
   Überwachung, aber nur bei genau einem Treffer. Cloud Sync liefert nämlich nur Anzeigenamen.
4. Neues Secret speichern, altes entfernen.

Die ID der temporären App steht in `setup.json`, bis ihre Löschung bestätigt ist. Bleibt sie übrig, zum Beispiel weil
das Paket mitten im Ablauf gestoppt wurde, warnt die Oberfläche, und der nächste Lauf löscht sie zuerst.

## Oberfläche

`window.js` öffnet ein DSM-Fenster mit `index.html` als iframe. Das Stylesheet liegt absichtlich unter
`ui/app/page.css`: Eine `ui/style.css` lädt DSM in den ganzen Desktop, ihre Regeln verändern dann DSM selbst.

## Anmeldung an der Oberfläche

DSM schützt CGI-Dateien von Paketen nicht selbst. `api.py` fragt deshalb bei jedem Aufruf
`authenticate.cgi` und lässt nur Mitglieder von `administrators` zu. Angenommen wird nur POST mit JSON,
der SynoToken kommt aus dem DSM-Fenster.

## Aufrufe an DSM

`app.js` ruft `/webapi/entry.cgi` mit der Sitzung des Administrators auf, das Paket selbst hat diese Rechte nicht:

- `SYNO.FileStation.List`: Ordnerauswahl und echte Pfade (`real_path`)
- `SYNO.CloudSync` (`list_conn`, `get_property`, `list_sess`): vorhandene Aufträge. Die Schnittstelle ist nicht
  dokumentiert und kann sich mit einem Update ändern, darum bleibt die Eingabe von Hand immer möglich.
- `SYNO.Core.TaskScheduler`: Aufgabe für den Mailversand, ebenfalls nicht dokumentiert

Cloud-Ordner listet dagegen `api.py` über Graph auf, sichtbar sind nur Sites mit Freigabe.

## Mailversand über DSM

Drittpakete dürfen die DSM-Mailvorlagen nicht verwenden. DSM verschickt aber die Ausgabe einer Aufgabe, wenn sie mit
Fehlercode endet. Die Aufgabe läuft alle 15 Minuten unter dem Konto des Administrators. Darum steht ihr Code in der
Aufgabe selbst (`TASK_CODE` in `app.js`) und nicht in einer Datei, die der Paketbenutzer ändern könnte:

1. Der Dienst legt Meldungen in `state.json` bereit (`outbox`, höchstens 20).
2. Die Aufgabe holt sie über einen abstrakten Unix-Socket ab und gibt sie aus. Der Dienst übergibt nur an root und
   Mitglieder von `administrators`, die Aufgabe prüft umgekehrt, ob sie mit dem Paketbenutzer spricht.
3. Nach der Quittung löscht der Dienst die Meldungen, die Aufgabe endet mit 1. Ohne Meldung endet sie mit 0.

Holt eine Stunde lang niemand etwas ab, warnt die Oberfläche. Ändert sich `TASK_CODE`, `MAIL_TASK` in `csw.py` erhöhen:
Die Oberfläche bittet dann, die Einstellungen neu zu speichern. `csw.py dsm-mail` bleibt für ältere Aufgaben.

## Status per Kommandozeile

Falls Mail und Desktop-Meldung nicht reichen, kann der DSM-Aufgabenplaner den Status prüfen (Exit-Code 1
bei Störung oder gestopptem Dienst). Als Benutzer der Aufgabe `CloudSyncWatch` wählen, nicht `root`:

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
