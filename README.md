<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/brand/banner-dark-1280x320.png">
  <img alt="Cloud Sync Watch – Know when your Synology stops syncing to Microsoft 365" src="docs/brand/banner-light-1280x320.png">
</picture>

<p align="center">
  <img alt="Lizenz MIT" src="https://img.shields.io/badge/Lizenz-MIT-F56230">
  <img alt="Synology DSM 7" src="https://img.shields.io/badge/Synology-DSM%207-222A31?logo=synology">
  <img alt="Python 3.8 und neuer" src="https://img.shields.io/badge/Python-3.8%2B-222A31?logo=python&logoColor=white">
  <img alt="Status Beta" src="https://img.shields.io/badge/Status-Beta-222A31">
</p>

**Meldet sich, wenn Synology Cloud Sync nichts mehr zu OneDrive for Business oder SharePoint hochlädt.**
Verliert Cloud Sync die Anmeldung, bleibt der Upload leicht unbemerkt stehen. Dieses DSM-Paket prüft
regelmässig, ob Dateien wirklich in der Cloud ankommen, und meldet Störungen auf dem DSM-Desktop und per E-Mail.

<p align="center">
  <img src="docs/screenshots/overview-dark.png" alt="Übersicht mit drei Überwachungen, eine davon gestört" width="80%">
</p>

> **Beta:** Getestet mit automatischen Tests und einer Microsoft-Attrappe, noch nicht breit auf echten
> NAS-Geräten. Rückmeldungen gerne als Issue.

## Funktionsweise

1. Das Paket schreibt alle 6 Stunden einen Zeitstempel in eine kleine Prüfdatei im Sync-Ordner.
2. Cloud Sync lädt sie hoch wie jede andere Datei.
3. Das Paket liest die Datei über Microsoft Graph aus der Cloud. Kommt der Zeitstempel nicht innert
   6 Stunden an, gibt es Alarm, danach täglich eine Erinnerung und am Schluss eine Entwarnung.

So fällt jede Ursache auf: abgelaufene Anmeldung, pausierte Aufgabe, voller Speicher. Intervall und
Toleranz sind einstellbar.

## Funktionen

- **Mehrere Personen und Sites:** beliebig viele OneDrives und SharePoint-Bibliotheken
- **Aus Cloud Sync übernehmen:** liest vorhandene Aufträge ein und schlägt die Cloud-Adresse vor
- **Ordner auswählen:** auf dem NAS und in freigegebenen Sites durchklicken
- **E-Mail über DSM** oder einen eigenen Mailserver, mit änderbaren Texten
- **Assistent für Microsoft 365:** legt die App-Registrierung an und erneuert sie, ohne Handarbeit in Entra ID
- **Nur die nötigen Rechte:** `Sites.Selected`, lesend, nur auf die eingerichteten Sites
- **Ablaufwarnung:** meldet sich 30 Tage, bevor das Secret abläuft
- **Versteckte Prüfdatei:** auf dem NAS ausgeblendet, siehe [Prüfdatei](#prüfdatei)
- **Oberfläche in DSM**, hell und dunkel, nur für Administratoren

## Voraussetzungen

- Synology NAS mit DSM 7.0 oder neuer und Cloud Sync, das hochlädt (nur Upload oder bidirektional)
- Microsoft 365 mit OneDrive for Business oder SharePoint. Private OneDrive-Konten gehen nicht.
- Für die Einrichtung ein globaler Administrator

## Installation

1. **Paket-Zentrum > Einstellungen > Paketquellen > Hinzufügen**: Name `meyer.productions`, Ort
   `https://meyer.productions/repo/dsm/` (mit Schrägstrich am Schluss).
2. Unter **Community** «Cloud Sync Watch» installieren. Den Hinweis auf den unbekannten Herausgeber bestätigen.
3. Schreibrecht erteilen: **Systemsteuerung > Freigegebener Ordner > (Ordner) > Bearbeiten >
   Berechtigungen**, oben «Interner Systembenutzer» wählen und `CloudSyncWatch` **Lesen/Schreiben** geben.
   Für jeden freigegebenen Ordner mit überwachten Daten nötig. Bei `homes` das Recht direkt auf dem
   Unterordner der Person setzen (File Station > Eigenschaften > Berechtigung).

Ohne Paketquelle: `CloudSyncWatch-<version>.spk` von der [Release-Seite](../../releases) laden und über
**Paket-Zentrum > Manuelle Installation** einspielen.

## Einrichtung

1. **Cloud Sync Watch** im DSM-Hauptmenü öffnen.
2. **Aus Cloud Sync übernehmen** und die vorgeschlagenen Cloud-Adressen prüfen. Cloud Sync liefert nur Anzeigenamen,
   der Vorschlag kann deshalb abweichen. Bei OneDrive unter **OneDrive von** die E-Mail-Adresse der Person eintragen,
   falls sie fehlt. Oder von Hand **Hinzufügen**: lokaler Ordner und die Adresse **desselben**
   Ordners in der Cloud (Adresszeile des Browsers, kein Freigabelink).
3. **Mit Microsoft verbinden**, den Code auf der Microsoft-Seite eingeben und anmelden. Den Rest erledigt der Assistent.
   Danach lassen sich die Ordner dieser Sites auch in der App auswählen.
4. Unter **Einstellungen** den Mailversand wählen und testen. «Über DSM» braucht einen eingerichteten Mailserver unter
   **Systemsteuerung > Benachrichtigung** und legt eine Aufgabe im Aufgabenplaner an, die unter deinem DSM-Konto läuft.
   Die E-Mails kommen damit bis zu 15 Minuten verzögert, den Betreff legt DSM fest.

<p align="center">
  <img src="docs/screenshots/wizard-dark.png" alt="Assistent mit Anmeldecode" width="48%">
  <img src="docs/screenshots/import-dark.png" alt="Aufträge aus Cloud Sync übernehmen" width="48%">
</p>

Kommt später eine Person oder Site dazu, erscheint «Freigabe fehlt». Dann den Assistenten nochmals starten.
Genauso wird das Secret erneuert.

## Prüfdatei

Die Datei heisst `.cloudsyncwatch-<id>.txt`. Durch den Punkt ist sie auf dem NAS und normalerweise auch im
Windows-Explorer ausgeblendet. **In OneDrive und SharePoint im Browser bleibt sie sichtbar**, dort gibt es
keine versteckten Dateien. Wer sie auch dort aus dem Weg haben will, überwacht einen unauffälligen Unterordner.

Kommt die versteckte Datei beim ersten Mal nach 2 Stunden nicht an, wechselt das Paket selbst auf einen
sichtbaren Namen. Ein Dateifilter in Cloud Sync darf `.txt` nicht ausschliessen.

## Updates und Deinstallation

- **Update:** Mit eingetragener Paketquelle zeigt das Paket-Zentrum neue Versionen selbst an, sonst die neue `.spk`
  manuell installieren. Einstellungen bleiben erhalten.
- **Deinstallation:** löscht die Prüfdateien auf dem NAS. Von Hand löschen: die App «NAS Cloud Sync Watch» in
  Entra ID und, falls vorhanden, die Aufgabe «Cloud Sync Watch: E-Mail» im DSM-Aufgabenplaner.

## Sicherheit

- Die Administrator-Anmeldung wird nicht gespeichert und nur während der Einrichtung verwendet.
- Für die Freigaben legt der Assistent eine temporäre App mit `Sites.FullControl.All` an und löscht sie am
  Schluss, auch bei einem Fehler. Misslingt das Löschen, warnt die App, und der nächste Lauf holt es nach.
- Wird eine Überwachung gelöscht, bleibt das Leserecht auf ihre Site bestehen. Ganz entziehen: die App
  «NAS Cloud Sync Watch» in Entra ID löschen und den Assistenten neu starten.
- Secret und Mailpasswort liegen im Klartext in einer Datei, die nur der Paketbenutzer und root lesen können.
  Die Oberfläche gibt sie nie aus.
- Das Paket läuft ohne root-Rechte und verbindet sich nur mit Microsoft und einem eigens eingetragenen
  Mailserver.
- Ordnerauswahl, Cloud-Sync-Aufträge und Aufgabenplaner nutzt die Oberfläche mit der DSM-Anmeldung des Administrators.
  Zugangsdaten von Cloud Sync liest sie nicht.

## Entwicklung

```bash
python tools/demo_server.py      # Oberfläche mit Beispieldaten auf http://127.0.0.1:8098
python -m pytest                 # Tests (pip install pytest)
python tools/build.py            # baut dist/CloudSyncWatch-<version>.spk und packages.json
```

Aufbau und Hintergründe: [docs/TECHNIK.md](docs/TECHNIK.md). Änderungen: [CHANGELOG.md](CHANGELOG.md).

## Markenhinweis

Unabhängiges Projekt, nicht verbunden mit Synology oder Microsoft. Synology, DSM und Cloud Sync sowie
Microsoft 365, OneDrive und SharePoint sind Marken der jeweiligen Inhaber.

## Lizenz

[MIT](LICENSE), © 2026 [meyer.productions](https://meyer.productions)
