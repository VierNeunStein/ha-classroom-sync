# Änderungen

## Unveröffentlicht

- Eigene Dateien werden nicht mehr überschrieben: Liegt am Ziel schon eine Datei, die nicht von Classroom-Sync stammt, bekommt die aus Classroom den Zusatz „ (2)“. Bisher konnte sie beim Laden oder Umbenennen ersetzt werden.
- Zwei Beiträge mit gleichem Titel und Datum überschreiben sich nicht mehr gegenseitig die Beschreibung.
- Scheitert das Laden einer neuen Fassung, bleibt die bisherige an ihrem Platz. Was bis zu einem Abbruch geladen wurde, ist vermerkt.
- Sicherheit: Links werden nur noch gespeichert, wenn sie ins Internet führen (http, https, mailto). Andere, z. B. auf fremde Netzwerkfreigaben, werden gemeldet. Zeilenumbrüche in Adressen können keine weiteren Angaben in die Verknüpfung einschleusen.
- Sicherheit: `token.json` und `credentials.json` werden nie nach Drive hochgeladen, auch wenn der Konfigurationsordner im NAS-Ordner liegt.
- Sicherheit: Kurs- und Dateinamen werden in der Home-Assistant-Meldung nicht mehr als Links oder Bilder dargestellt.
- Google Drive: Google-Dokumente werden nicht durch eine gleichnamige Datei ersetzt, und leere eigene Unterordner verschwinden nicht mit einem umbenannten Ordner.
- Ein hängender Lauf wird nach 6 Stunden abgebrochen, statt alle weiteren zu blockieren. Kurze Störungen bei Google werden wiederholt.
- Eine beschädigte Statusdatei verhindert den Start nicht mehr. Fehlen die Feriendaten noch, wird später erneut gefragt.
- `bundesland` muss die Form `DE-NW` haben.

## 1.5.0

- Prüfintervall per Regler: Gibt es den Helfer `input_number.classroom_sync_prufintervall` (1–60 min), liest die App das Intervall der Schnellprüfung laufend daraus. Änderungen greifen sofort, ohne Neustart. Neues Sensor-Attribut `pruefintervall`.

## 1.4.1

- Links behalten ihren Namen: Classroom liefert Link-Titel nicht immer gleich (mal leer, mal anders), dadurch wurden dieselben Links bei jedem Lauf hin und her umbenannt. Jetzt wird ein Ersatzname wie „Link zu …“ nur noch durch einen echten Titel ersetzt, nie umgekehrt.

## 1.4.0

- Verlauf: Jede einzelne Änderung (neu, aktualisiert, umbenannt, verschoben, nicht mehr in Classroom) wird mit Kurs, Pfad und Zeitpunkt festgehalten. Die letzten 40 stehen im Sensor-Attribut `letzte_aenderungen`, z. B. für eine Tabelle im Dashboard.
- Neue Links werden jetzt auch als „neu“ gezählt.

## 1.3.0

- Schnellprüfung: tagsüber alle 10 Minuten (einstellbar) prüfen, ob in Classroom etwas Neues gepostet wurde, und dann sofort synchronisieren.
- Dateien aus dem Stream liegen im Ordner „Stream“ (bisher „Ankündigungen“, wird automatisch umbenannt).
- Ältere Fassungen geänderter Dateien kommen in den Unterordner „Ältere Fassungen“.
- Verständlichere Namen für Links: „Google-Formular“, „Google Meet (App Store)“, „Link zu claude.ai“ statt Fehlerseiten-Titeln wie „403 - Forbidden“ oder „Page Not Found“.
- Unsichtbare Steuerzeichen werden aus Datei- und Ordnernamen entfernt.
- Sensor-Attribut `ausloeser`: warum der letzte Lauf gestartet wurde.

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
