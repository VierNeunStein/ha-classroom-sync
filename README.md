# Classroom-Sync – Home-Assistant-App

Lädt die Materialien aller Google-Classroom-Kurse an Schultagen automatisch auf ein NAS
und überträgt sie in einen Google-Drive-Ordner. Neues kommt automatisch dazu, Umbenennungen
werden übernommen, und **gelöscht wird nie etwas** – auch nicht, wenn es in Classroom verschwindet.

## Installation

1. Einstellungen → Apps → App-Store → ⋮ → Repositorys → `https://github.com/VierNeunStein/ha-classroom-sync`
2. App **Classroom-Sync** installieren.
3. Einrichtung siehe [DOCS.md](classroom_sync/DOCS.md): Netzwerkspeicher einbinden,
   Google-Zugang (eigenes Cloud-Projekt) anlegen, `credentials.json` und `token.json` ablegen.

## Was synchronisiert wird

```
<Ziel>/<Kurs>/<Thema>/<Datum> <Titel>/<Dateien>
<Ziel>/<Kurs>/Stream/<Datum> <Titel>/<Dateien>
```

Neue Beiträge werden tagsüber alle 10 Minuten erkannt und sofort geladen. Es wird nie etwas gelöscht.
Google-Docs/Tabellen/Präsentationen werden als .docx/.xlsx/.pptx exportiert, Links als .url-Verknüpfung.
Schultage: Montag–Freitag ohne Schulferien und Feiertage des Bundeslands (openholidaysapi.org).

Keine Zugangsdaten im Repository: die Google-Anmeldung liegt nur im Konfigurationsordner der App.

## Lizenz

MIT
