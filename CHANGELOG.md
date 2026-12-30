# Changelog

## 0.10.5 – 30.12.2026

Ergebnis einer Sicherheitsprüfung:

- Die DSM-Aufgabe für E-Mails führt keine Dateien des Pakets mehr aus. Nach dem Update die Einstellungen einmal
  speichern, damit sie neu angelegt wird
- Behoben: Bei kurzem Intervall und langer Toleranz konnte der Alarm ausbleiben
- Behoben: Eine Pipe anstelle der Prüfdatei hielt die ganze Überwachung an
- Lässt sich die temporäre Setup-App nicht löschen, warnt die App, und der nächste Lauf des Assistenten holt es nach
- Diese Warnung erscheint auch, wenn das Paket mitten im Assistenten gestoppt wird
- Zeitstempel in der Zukunft gelten als Störung, statt den Alarm zu unterdrücken
- Das gespeicherte Mailpasswort gilt nur für denselben Server und Benutzernamen
- Speichern der Einstellungen räumt übrig gebliebene DSM-Aufgaben auch ohne DSM-Versand weg und meldet Fehler dabei
- Paketquelle prüft Download-Links und Zwischenspeicher strenger

## 0.10.4 – 30.12.2026

- OneDrives aus Cloud Sync übernehmen, auch wenn Cloud Sync nur den Namen der Person kennt: Der Assistent sucht das
  passende OneDrive, sonst genügt die E-Mail-Adresse der Person

## 0.10.3 – 30.12.2026

- Der Assistent findet SharePoint-Sites auch über ihren Anzeigenamen und korrigiert die Adresse übernommener Aufträge

## 0.10.2 – 30.12.2026

- Behoben: «Aus Cloud Sync übernehmen» blieb stehen, wenn ein Aufruf keine Antwort bekam
- Behoben: Browser mit einer alten Kopie im Cache laden das App-Fenster jetzt neu

## 0.10.1 – 30.12.2026

- Behoben: Nach einem Update zeigte der Browser weiterhin die alte Oberfläche aus dem Cache

## 0.10.0 – 30.12.2026

- E-Mails über den Mailserver von DSM, ein eigener Mailserver bleibt möglich
- Texte der E-Mails in den Einstellungen änderbar
- Lokale Ordner und Cloud-Ordner auswählen statt Pfade eintippen
- Vorhandene Aufträge aus Cloud Sync übernehmen

## 0.9.2 – 30.12.2026

- Behoben: Nach dem Start der App verschwand das DSM-Hintergrundbild und die DSM-Oberfläche wurde verändert

## 0.9.1 – 30.12.2026

- Installation und Updates über eine eigene Paketquelle im Paket-Zentrum

## 0.9.0 – 30.12.2026

Erste Beta.

- Überwachung mehrerer OneDrive-for-Business- und SharePoint-Ordner
- Assistent zum Anlegen und Erneuern der App-Registrierung
- Meldungen auf dem DSM-Desktop und per E-Mail, mit Erinnerung, Entwarnung und Ablaufwarnung
- Versteckte Prüfdatei mit automatischem Rückfall auf einen sichtbaren Namen
