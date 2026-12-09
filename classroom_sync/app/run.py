"""Home-Assistant-App "Classroom-Sync": Zeitsteuerung.

An jedem Schultag (NRW, ohne Ferien/Feiertage) zur eingestellten Uhrzeit:
1. Google Classroom -> NAS-Ordner (classroom_sync.py)
2. NAS-Ordner -> Google Drive "Meine Ablage/<Ordner>" (drive_mirror.py)

Sofort-Sync: Aktion "hassio.addon_stdin" mit input "sync" an diese App schicken.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

HIER = Path(__file__).resolve().parent
TZ = ZoneInfo("Europe/Berlin")
OPTIONEN = json.loads(Path("/data/options.json").read_text(encoding="utf-8")) \
    if Path("/data/options.json").exists() else {}

NAS = Path(OPTIONEN.get("nas_ordner", "/share/NAS/Schule"))
KONFIG = Path(OPTIONEN.get("konfig_ordner", "/share/NAS/.classroom-sync"))
DRIVE_ORDNER = OPTIONEN.get("drive_ordner", "Schule")
UHRZEIT = OPTIONEN.get("uhrzeit", "14:30")
NUR_SCHULTAGE = OPTIONEN.get("nur_schultage", True)
BUNDESLAND = OPTIONEN.get("bundesland", "DE-NW")
MELDUNG = (OPTIONEN.get("benachrichtigung") or "").strip()
API = "https://openholidaysapi.org/{art}?countryIsoCode=DE&subdivisionCode={land}" \
      "&languageIsoCode=DE&validFrom={jahr}-01-01&validTo={jahr}-12-31"

sperre = threading.Lock()


def log(text: str) -> None:
    print(f"{dt.datetime.now(TZ):%Y-%m-%d %H:%M:%S}  {text}", flush=True)


# ------------------------------------------------------------------ Schultage
def freie_tage(jahr: int) -> list[list[str]]:
    cache_pfad = KONFIG / "ferien.json"
    cache = json.loads(cache_pfad.read_text(encoding="utf-8")) if cache_pfad.exists() else {}
    schluessel = f"{BUNDESLAND}-{jahr}"
    if schluessel in cache:
        return cache[schluessel]
    tage = []
    for art in ("SchoolHolidays", "PublicHolidays"):
        with urllib.request.urlopen(API.format(art=art, land=BUNDESLAND, jahr=jahr), timeout=20) as r:
            tage += [[e["startDate"], e["endDate"]] for e in json.load(r)]
    cache[schluessel] = tage
    cache_pfad.write_text(json.dumps(cache, indent=1), encoding="utf-8")
    return tage


def ist_schultag(tag: dt.date) -> tuple[bool, str]:
    if tag.weekday() >= 5:
        return False, "Wochenende"
    try:
        for start, ende in freie_tage(tag.year):
            if start <= tag.isoformat() <= ende:
                return False, f"Ferien/Feiertag ({start} bis {ende})"
    except Exception as e:  # noqa: BLE001 – offline: lieber synchronisieren
        log(f"Ferien-Daten nicht abrufbar ({e}) – synchronisiere trotzdem")
    return True, "Schultag"


# ------------------------------------------------------------------ Meldungen
def melden(titel: str, text: str) -> None:
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return
    if MELDUNG:
        domain, _, dienst = MELDUNG.partition(".")
        url, daten = f"http://supervisor/core/api/services/{domain}/{dienst}", \
            {"title": titel, "message": text}
    else:
        url, daten = "http://supervisor/core/api/services/persistent_notification/create", \
            {"title": titel, "message": text, "notification_id": "classroom_sync"}
    req = urllib.request.Request(url, data=json.dumps(daten).encode(), method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=20).read()
    except Exception as e:  # noqa: BLE001
        log(f"Benachrichtigung fehlgeschlagen: {e}")


# ------------------------------------------------------------------ Sync
def sync(grund: str) -> None:
    if not sperre.acquire(blocking=False):
        log("Sync läuft schon – übersprungen")
        return
    try:
        log(f"Sync startet ({grund})")
        if not NAS.parent.exists():
            log(f"NAS nicht eingebunden: {NAS.parent} fehlt (Einstellungen → System → Speicher)")
            melden("Classroom-Sync: Fehler", "NAS nicht erreichbar – heute nichts synchronisiert.")
            return
        if not (KONFIG / "token.json").exists():
            log(f"token.json fehlt in {KONFIG}")
            melden("Classroom-Sync: Fehler", "Google-Anmeldung fehlt (token.json).")
            return
        NAS.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, CLASSROOM_SYNC_KONFIG=str(KONFIG), CLASSROOM_SYNC_OHNE_BROWSER="1",
                   PYTHONIOENCODING="utf-8")
        p = subprocess.run([sys.executable, "-u", str(HIER / "classroom_sync.py"), "--ziel", str(NAS)],
                           env=env, cwd=HIER, capture_output=True, text=True, encoding="utf-8")
        ausgabe = p.stdout + p.stderr
        for zeile in ausgabe.splitlines():
            if zeile.strip():
                print("  " + zeile, flush=True)
        if p.returncode != 0:
            fehler = (p.stderr.strip().splitlines() or ["unbekannter Fehler"])[-1]
            melden("Classroom-Sync: Fehler", fehler[:250])
            return
        fertig = next((z for z in reversed(p.stdout.splitlines()) if z.startswith("Fertig")), "")

        p2 = subprocess.run([sys.executable, "-u", str(HIER / "drive_mirror.py"), str(NAS),
                             "--drive-ordner", DRIVE_ORDNER],
                            env=env, cwd=HIER, capture_output=True, text=True, encoding="utf-8")
        for zeile in (p2.stdout + p2.stderr).splitlines():
            if zeile.strip():
                print("  " + zeile, flush=True)
        drive = next((z for z in reversed(p2.stdout.splitlines()) if z.startswith("Drive:")), "")
        if p2.returncode != 0:
            melden("Classroom-Sync: Drive-Fehler",
                   ((p2.stderr.strip().splitlines() or ["?"])[-1])[:250])

        zahlen = {art: int(m.group(1)) if (m := re.search(rf"(\d+) {art}", fertig)) else 0
                  for art in ("neu", "aktualisiert", "umbenannt", "entfernt")}
        log(f"Fertig. {fertig} | {drive}")
        if any(zahlen.values()):
            text = ", ".join(f"{n} {art}" for art, n in zahlen.items() if n)
            melden("Classroom-Sync", f"{text} – NAS und Google Drive sind aktuell.")
    except Exception as e:  # noqa: BLE001
        log(f"Sync abgebrochen: {e}")
        melden("Classroom-Sync: Fehler", str(e)[:250])
    finally:
        sperre.release()


def stdin_lesen() -> None:
    for zeile in sys.stdin:
        befehl = zeile.strip().strip('"').lower()
        if befehl in ("sync", "jetzt", "start"):
            threading.Thread(target=sync, args=("von Hand",), daemon=True).start()
        elif befehl:
            log(f"Unbekannter Befehl: {befehl!r} (erlaubt: sync)")


def naechster_lauf(jetzt: dt.datetime) -> dt.datetime:
    h, m = (int(x) for x in UHRZEIT.split(":"))
    lauf = jetzt.replace(hour=h, minute=m, second=0, microsecond=0)
    return lauf if lauf > jetzt else lauf + dt.timedelta(days=1)


def main() -> None:
    log(f"Classroom-Sync gestartet. NAS: {NAS} | Drive: Meine Ablage/{DRIVE_ORDNER} | "
        f"täglich {UHRZEIT}{' an Schultagen' if NUR_SCHULTAGE else ''} ({BUNDESLAND})")
    threading.Thread(target=stdin_lesen, daemon=True).start()
    if OPTIONEN.get("beim_start_synchronisieren"):
        sync("beim Start")
    while True:
        ziel = naechster_lauf(dt.datetime.now(TZ))
        log(f"Nächster Termin: {ziel:%a %d.%m.%Y %H:%M}")
        while (rest := (ziel - dt.datetime.now(TZ)).total_seconds()) > 0:
            threading.Event().wait(min(rest, 300))
        schultag, grund = ist_schultag(ziel.date())
        if NUR_SCHULTAGE and not schultag:
            log(f"Kein Sync: {grund}")
            continue
        sync("Zeitplan")


if __name__ == "__main__":
    main()
