# Änderungen

## 1.2.1

- App beendet sich beim Stoppen/Update sauber statt nach 10 Sekunden hart abgebrochen zu werden.

## 1.2.0

- Verpasster Termin (HA oder App war um die Uhrzeit aus) wird beim Start nachgeholt.
- Nach dem Hochfahren wird bis zu 30 Minuten auf das eingebundene NAS gewartet, statt den Tag auszulassen.
- Neue Entität `sensor.classroom_sync` mit Status, letztem/nächstem Lauf und Änderungen pro Kurs.
- Meldung nennt die Kurse, z. B. „WL: 2 neu“.
- Nicht ladbare Anhänge (von der Lehrkraft gelöscht) werden nur einmal gemeldet, nicht bei jedem Lauf.
- Ändert eine Lehrkraft eine Datei, bleibt die bisherige Fassung als „Name (alt JJJJ-MM-TT)“ erhalten.
- Links mit nichtssagendem Titel („Just a moment…“) werden nach ihrer Adresse benannt.
- Google Drive: es wird nur noch der Zielordner gelesen, nicht das ganze Drive (schneller).
- Icon und Änderungsprotokoll.

## 1.1.0

- Es wird nie etwas gelöscht: was in Classroom verschwindet (Datei, Beitrag oder ganzer Kurs),
  bleibt auf dem NAS und im Drive liegen.

## 1.0.0

- Erste Version: Classroom → NAS → Google Drive an Schultagen.
