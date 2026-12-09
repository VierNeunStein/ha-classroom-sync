# Classroom-Sync

Lädt die Materialien aller Google-Classroom-Kurse (Kursaufgaben, Materialien, Ankündigungen)
an Schultagen automatisch herunter und legt sie an zwei Stellen ab:

- **NAS** (oder ein anderer eingebundener Netzwerkspeicher): `<Kurs>/<Thema>/<Datum> <Titel>/<Dateien>`
- **Google Drive**: Ordner in „Meine Ablage“ mit demselben Inhalt

**Es wird nie etwas gelöscht** – weder auf dem NAS noch im Drive:

- Neue Kurse, Beiträge und Dateien werden automatisch geladen.
- Was in Classroom gelöscht wird (Datei, Beitrag oder ein ganzer Kurs), bleibt liegen.
- Umbenannte Kurse, Themen, Beiträge und Dateien werden mit umbenannt (verschoben, nicht neu geladen).
- In Drive geänderte Dateien werden neu geladen (Google Drive behält die alte Version im Versionsverlauf).
- Eigene Dateien in den Kursordnern werden nie angefasst, auch nicht im Drive-Ordner.

## Einrichtung

1. **Netzwerkspeicher einbinden:** Einstellungen → System → Speicher → „Netzwerkspeicher hinzufügen“,
   Name `NAS`, Verwendung **Freigabe (Share)**, Protokoll SMB/CIFS. Er erscheint dann unter `/share/NAS`.
2. **Google-Zugang:** eigenes Google-Cloud-Projekt mit Classroom- und Drive-API und
   OAuth-Client (Desktop). Einmal am PC anmelden: `python classroom_sync.py --anmelden`.
   `credentials.json` und `token.json` in den Konfigurationsordner legen
   (Standard: `/share/NAS/.classroom-sync`, also auf dem NAS im Ordner `.classroom-sync`).
3. App starten. Im Log steht der nächste Termin.

## Sofort synchronisieren

Aktion `hassio.addon_stdin` mit `addon: <slug>_classroom_sync` und `input: sync` – z. B. als
Skript oder Dashboard-Taste.

## Optionen

Siehe Reiter „Konfiguration“: Zielordner, Konfigurationsordner, Drive-Ordner, Uhrzeit,
nur Schultage (Ferien/Feiertage über openholidaysapi.org), Bundesland, Benachrichtigung.
