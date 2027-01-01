# Classroom-Sync

Lädt die Materialien aller Google-Classroom-Kurse (Kursaufgaben, Materialien und Dateien aus dem Stream)
automatisch herunter und legt sie an zwei Stellen ab:

- **NAS** (oder ein anderer eingebundener Netzwerkspeicher): `<Kurs>/<Thema>/<Datum> <Titel>/<Dateien>`,
  Dateien aus dem Stream (Ankündigungen) unter `<Kurs>/Stream/<Datum> <Titel>/<Dateien>`
- **Google Drive**: Ordner in „Meine Ablage“ mit demselben Inhalt

**Es wird nie etwas gelöscht** – weder auf dem NAS noch im Drive:

- Neue Kurse, Beiträge und Dateien werden automatisch geladen.
- Was in Classroom gelöscht wird (Datei, Beitrag oder ein ganzer Kurs), bleibt liegen.
- Umbenannte Kurse, Themen, Beiträge und Dateien werden mit umbenannt (verschoben, nicht neu geladen).
- Ändert eine Lehrkraft eine Datei, wird die neue Fassung geladen; die bisherige kommt in den
  Unterordner „Ältere Fassungen“ (als „Name (Fassung bis JJJJ-MM-TT)“). So bleiben alle Fassungen erhalten.
- Eigene Dateien in den Kursordnern werden nie angefasst, auch nicht im Drive-Ordner.

## Einrichtung

1. **Netzwerkspeicher einbinden:** Einstellungen → System → Speicher → „Netzwerkspeicher hinzufügen“,
   Name `NAS`, Verwendung **Freigabe (Share)**, Protokoll SMB/CIFS. Er erscheint dann unter `/share/NAS`.
2. **Google-Zugang:** eigenes Google-Cloud-Projekt mit Classroom- und Drive-API und
   OAuth-Client (Desktop). Einmal am PC anmelden: `python classroom_sync.py --anmelden`.
   `credentials.json` und `token.json` in den Konfigurationsordner legen
   (Standard: `/share/NAS/.classroom-sync`, also auf dem NAS im Ordner `.classroom-sync`).
3. App starten. Im Log steht der nächste Termin.

## Zeitplan

Zur eingestellten Uhrzeit an Schultagen. War Home Assistant zu dieser Zeit aus (Neustart, Update),
wird der Lauf beim nächsten Start nachgeholt. Ist das NAS nach dem Hochfahren noch nicht
eingebunden, wartet die App bis zu 30 Minuten darauf.

**Schnellprüfung auf Neues** (`auf_neues_pruefen`, Standard 10 Minuten, 0 = aus): Zwischen 6 und
22 Uhr fragt die App in diesem Abstand bei Classroom nach, ob in einem Kurs etwas Neues gepostet
oder geändert wurde (nur je ein kurzer Abruf pro Kurs). Wenn ja, synchronisiert sie sofort –
auch am Wochenende und in den Ferien. Gelöschte Beiträge lösen keinen Lauf aus (es wird ja
nichts gelöscht); geänderte Dateien ohne neuen Beitrag holt der tägliche Lauf.

**Intervall per Regler:** Legt man in Home Assistant den Helfer *Zahlenwert*
`input_number.classroom_sync_prufintervall` an (Name „Classroom-Sync Prüfintervall“, 1–60, Einheit min),
liest die App das Intervall alle 15 Sekunden daraus – ein Regler im Dashboard ändert es also sofort,
ohne Neustart. Ohne Helfer gilt `auf_neues_pruefen`. Mit `auf_neues_pruefen: 0` ist die Schnellprüfung
ganz aus. Das aktuelle Intervall steht im Sensor-Attribut `pruefintervall`.

## Status in Home Assistant

Die App setzt die Entität `sensor.classroom_sync`: Zustand `Bereit`, `Läuft`, `OK` oder `Fehler`,
dazu die Attribute `letzter_lauf`, `naechster_lauf`, `neu`, `aktualisiert`, `umbenannt`,
`pro_kurs`, `nicht_ladbar`, `drive` und `ausloeser` (Zeitplan, von Hand oder welcher Kurs Neues hatte).

`letzte_aenderungen` listet die letzten 40 einzelnen Änderungen, neueste zuerst, jeweils mit
`zeit`, `art` (`neu`, `aktualisiert`, `umbenannt`, `verschoben`, `entfernt` = nicht mehr in
Classroom, aber behalten), `kurs`, `pfad` und bei Umbenennungen `alt`. Nach einem Neustart von Home Assistant erscheint sie
spätestens nach 5 Minuten wieder.

## Meldungen

Bei neuen oder geänderten Dateien kommt eine Meldung mit den betroffenen Kursen. Anhänge, die
nicht geladen werden können (meist von der Lehrkraft gelöscht), werden nur beim ersten Mal gemeldet.

## Sofort synchronisieren

Aktion `hassio.addon_stdin` mit `addon: <slug>_classroom_sync` und `input: sync` – z. B. als
Skript oder Dashboard-Taste.

## Optionen

Siehe Reiter „Konfiguration“: Zielordner, Konfigurationsordner, Drive-Ordner, Uhrzeit,
nur Schultage (Ferien/Feiertage über openholidaysapi.org), Bundesland, Benachrichtigung.

## Sicherheit

`token.json` erlaubt den Zugriff auf das ganze Google Drive des angemeldeten Kontos. Den
Konfigurationsordner sollten auf dem NAS deshalb nur du und Home Assistant lesen können. Ist die
Datei in fremde Hände geraten: unter https://myaccount.google.com/permissions den Zugriff der App
entfernen und neu anmelden.
