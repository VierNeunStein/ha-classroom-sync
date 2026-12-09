# Classroom-Sync – Home-Assistant-App

Lädt die Materialien aller Google-Classroom-Kurse an Schultagen automatisch auf ein NAS
und spiegelt sie in einen Google-Drive-Ordner – komplett synchron zu Classroom
(Umbenennungen werden übernommen, Entferntes wird beiseitegelegt statt gelöscht).

## Installation

1. Einstellungen → Apps → App-Store → ⋮ → Repositorys → `https://github.com/VierNeunStein/ha-classroom-sync`
2. App **Classroom-Sync** installieren.
3. Einrichtung siehe [DOCS.md](classroom_sync/DOCS.md): Netzwerkspeicher einbinden,
   Google-Zugang (eigenes Cloud-Projekt) anlegen, `credentials.json` und `token.json` ablegen.

## Was synchronisiert wird

```
<Ziel>/<Kurs>/<Thema>/<Datum> <Titel>/<Dateien>
<Ziel>/<Kurs>/Ankündigungen/<Datum> <Titel>/<Dateien>
<Ziel>/_Aus Classroom entfernt/<Kurs>/…
```

Google-Docs/Tabellen/Präsentationen werden als .docx/.xlsx/.pptx exportiert, Links als .url-Verknüpfung.
Schultage: Montag–Freitag ohne Schulferien und Feiertage des Bundeslands (openholidaysapi.org).

Keine Zugangsdaten im Repository: die Google-Anmeldung liegt nur im Konfigurationsordner der App.

## Lizenz

MIT
