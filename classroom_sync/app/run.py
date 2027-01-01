"""Home-Assistant-App "Classroom-Sync": Zeitsteuerung.

An jedem Schultag (ohne Ferien/Feiertage des Bundeslands) zur eingestellten Uhrzeit:
1. Google Classroom -> NAS-Ordner (classroom_sync.py)
2. NAS-Ordner -> Google Drive "Meine Ablage/<Ordner>" (drive_mirror.py)
Gelöscht wird dabei nie etwas.

- Verpasster Lauf (HA/App war um die Uhrzeit aus): wird beim Start nachgeholt.
- Status als Entität sensor.classroom_sync in Home Assistant.
- Sofort-Sync: Aktion "hassio.addon_stdin" mit input "sync" an diese App schicken.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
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
PRUEFEN_MIN = int(OPTIONEN.get("auf_neues_pruefen", 10) or 0)   # 0 = aus
PRUEFEN_VON, PRUEFEN_BIS = 6, 22                                 # nur tagsüber prüfen
# Intervall live aus HA (Regler im Dashboard); fehlt der Helfer, gilt PRUEFEN_MIN
INTERVALL_HELFER = "input_number.classroom_sync_prufintervall"
INTERVALL_GRENZEN = (1, 60)
API = "https://openholidaysapi.org/{art}?countryIsoCode=DE&subdivisionCode={land}" \
      "&languageIsoCode=DE&validFrom={jahr}-01-01&validTo={jahr}-12-31"
STATUS_DATEI = Path("/data/status.json")      # bleibt über Neustarts und Updates erhalten
FEHLER_DATEI = Path("/data/bekannte_fehler.json")
VERLAUF_DATEI = Path("/data/verlauf.json")    # einzelne Änderungen der letzten Läufe
VERLAUF_MAX = 300                              # so viele Einträge in der Datei behalten
VERLAUF_SENSOR = 40                            # so viele davon im Sensor (Dashboard) zeigen
SENSOR = "sensor.classroom_sync"
FERIEN_DATEI = Path("/data/ferien.json")
HOECHSTDAUER = 6 * 3600                        # ein hängender Lauf blockiert sonst alle weiteren (s)
HOECHSTDAUER_PRUEFUNG = 5 * 60
NAS_WARTEN = 30 * 60                           # so lange auf das eingebundene NAS warten (s)

sperre = threading.Lock()
ferien_leer: dict[str, float] = {}             # wann zuletzt keine Ferien gemeldet wurden


def log(text: str) -> None:
    print(f"{dt.datetime.now(TZ):%Y-%m-%d %H:%M:%S}  {text}", flush=True)


def lade(pfad: Path, standard):
    try:
        return json.loads(pfad.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return standard


def speichere(pfad: Path, daten) -> None:
    """In einem Zug austauschen: Ein Abbruch mitten im Schreiben lässt die alte Datei heil."""
    tmp = pfad.with_name(pfad.name + ".tmp")
    tmp.write_text(json.dumps(daten, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, pfad)


def lade_status() -> dict:
    """Eine beschädigte Statusdatei darf den Start nicht verhindern."""
    daten = lade(STATUS_DATEI, {})
    return daten if isinstance(daten, dict) else {}


status: dict = lade_status()


# ------------------------------------------------------------------ Schultage
def freie_tage(jahr: int) -> list[list[str]]:
    cache = lade(FERIEN_DATEI, {})
    schluessel = f"{BUNDESLAND}-{jahr}"
    if schluessel in cache:
        return cache[schluessel]
    if time.monotonic() - ferien_leer.get(schluessel, float("-inf")) < 6 * 3600:
        return []
    tage = []
    for art in ("SchoolHolidays", "PublicHolidays"):
        with urllib.request.urlopen(API.format(art=art, land=BUNDESLAND, jahr=jahr), timeout=20) as r:
            tage += [[e["startDate"], e["endDate"]] for e in json.load(r)]
    if not tage:  # noch nicht veröffentlicht oder Störung: später noch einmal fragen
        ferien_leer[schluessel] = time.monotonic()
        return []
    cache[schluessel] = tage
    speichere(FERIEN_DATEI, cache)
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


def termin_heute(jetzt: dt.datetime) -> dt.datetime:
    h, m = (int(x) for x in UHRZEIT.split(":"))
    return jetzt.replace(hour=h, minute=m, second=0, microsecond=0)


def naechster_termin(jetzt: dt.datetime) -> dt.datetime:
    """Nächster Termin, an dem wirklich synchronisiert wird (Schultage berücksichtigt)."""
    lauf = termin_heute(jetzt)
    if lauf <= jetzt:
        lauf += dt.timedelta(days=1)
    for _ in range(60):
        if not NUR_SCHULTAGE or ist_schultag(lauf.date())[0]:
            break
        lauf += dt.timedelta(days=1)
    return lauf


# ------------------------------------------------------------------ Home Assistant
def ha_api(pfad: str, daten: dict) -> None:
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return
    req = urllib.request.Request(f"http://supervisor/core/api/{pfad}", method="POST",
                                 data=json.dumps(daten).encode(), headers={
                                     "Authorization": f"Bearer {token}",
                                     "Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=20).read()


def ha_zustand(entity_id: str) -> str | None:
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return None
    req = urllib.request.Request(f"http://supervisor/core/api/states/{entity_id}",
                                 headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r).get("state")
    except Exception:  # noqa: BLE001  (404 = Helfer gibt es nicht)
        return None


def pruefintervall() -> int:
    """Minuten zwischen zwei Schnellprüfungen: Regler in HA, sonst App-Option."""
    try:
        wert = round(float(ha_zustand(INTERVALL_HELFER)))
    except (TypeError, ValueError):
        return PRUEFEN_MIN
    return max(INTERVALL_GRENZEN[0], min(INTERVALL_GRENZEN[1], wert))


def ohne_markdown(text: str) -> str:
    """Kurs- und Dateinamen stammen von anderen: In der HA-Meldung sollen daraus keine Links
    oder Bilder werden."""
    return re.sub(r"([\\`*_\[\]<>!|~#])", r"\\\1", text)


def melden(titel: str, text: str) -> None:
    try:
        if MELDUNG:
            domain, _, dienst = MELDUNG.rpartition(".")
            domain = domain or "notify"
            ha_api(f"services/{domain}/{dienst}", {"title": titel, "message": text})
        else:
            ha_api("services/persistent_notification/create",
                   {"title": titel, "message": ohne_markdown(text), "notification_id": "classroom_sync"})
    except Exception as e:  # noqa: BLE001
        log(f"Benachrichtigung fehlgeschlagen: {e}")


def sensor_melden(zustand: str | None = None) -> None:
    """Status als sensor.classroom_sync in HA anzeigen (wird regelmäßig erneuert, weil HA
    per API gesetzte Zustände nach einem Neustart vergisst)."""
    if zustand:
        status["zustand"] = zustand
    try:
        naechster = naechster_termin(dt.datetime.now(TZ))
    except Exception:  # noqa: BLE001
        naechster = None
    attribute = {
        "friendly_name": "Classroom-Sync",
        "icon": "mdi:google-classroom",
        "letzter_lauf": status.get("letzter_start"),
        "letzter_erfolg": status.get("letzter_erfolg"),
        "naechster_lauf": naechster.isoformat() if naechster else None,
        "neu": status.get("neu", 0),
        "aktualisiert": status.get("aktualisiert", 0),
        "umbenannt": status.get("umbenannt", 0),
        "pro_kurs": status.get("pro_kurs", {}),
        "nicht_ladbar": status.get("fehler_anzahl", 0),
        "drive": status.get("drive", ""),
        "ausloeser": status.get("ausloeser", ""),
        "pruefintervall": status.get("pruefintervall") if PRUEFEN_MIN else None,
        "letzte_aenderungen": lade(VERLAUF_DATEI, [])[:VERLAUF_SENSOR],
        "meldung": status.get("meldung", ""),
    }
    try:
        ha_api(f"states/{SENSOR}", {"state": status.get("zustand", "Bereit"), "attributes": attribute})
    except Exception as e:  # noqa: BLE001
        log(f"Sensor nicht gesetzt: {e}")


# ------------------------------------------------------------------ Sync
def auf_nas_warten() -> bool:
    """Direkt nach dem Hochfahren ist der Netzwerkspeicher oft noch nicht eingebunden."""
    ende = dt.datetime.now(TZ) + dt.timedelta(seconds=NAS_WARTEN)
    gemeldet = False
    # Nicht eingebunden = Ordner fehlt oder ist leer. Dann auf keinen Fall in den lokalen
    # HA-Speicher schreiben, sondern warten.
    def bereit() -> bool:
        try:
            return NAS.exists() or (NAS.parent.exists() and any(NAS.parent.iterdir()))
        except OSError:
            return False

    while not bereit():
        if dt.datetime.now(TZ) >= ende:
            return False
        if not gemeldet:
            log(f"Warte auf das NAS ({NAS.parent}) …")
            gemeldet = True
        threading.Event().wait(30)
    return True


def ausfuehren(befehl: list[str], env: dict) -> subprocess.CompletedProcess:
    p = subprocess.run([sys.executable, "-u", *befehl], env=env, cwd=HIER,
                       capture_output=True, text=True, encoding="utf-8", timeout=HOECHSTDAUER)
    for zeile in (p.stdout + p.stderr).splitlines():
        if zeile.strip():
            print("  " + zeile, flush=True)
    return p


def meldetext(pro_kurs: dict, neue_fehler: list[str]) -> tuple[str, str]:
    summe = {k: sum(v.get(k, 0) for v in pro_kurs.values()) for k in ("neu", "aktualisiert", "umbenannt")}
    teile = [f"{n} {'neue Datei' if k == 'neu' and n == 1 else 'neue Dateien' if k == 'neu' else k}"
             for k, n in summe.items() if n]
    titel = "Classroom: " + (", ".join(teile) if teile else "nicht ladbare Anhänge")
    zeilen = []
    for kurs, z in sorted(pro_kurs.items()):
        werte = ", ".join(f"{n} {k}" for k, n in z.items() if n)
        zeilen.append(f"{kurs}: {werte}")
    if neue_fehler:
        zeilen.append("Nicht ladbar:")
        zeilen += [f"• {f}" for f in neue_fehler[:5]]
        if len(neue_fehler) > 5:
            zeilen.append(f"… und {len(neue_fehler) - 5} weitere")
    return titel, "\n".join(zeilen)


def umgebung() -> dict:
    return dict(os.environ, CLASSROOM_SYNC_KONFIG=str(KONFIG), CLASSROOM_SYNC_OHNE_BROWSER="1",
                PYTHONIOENCODING="utf-8")


def stand_holen() -> dict | None:
    """Fingerabdruck der Kurse (jüngste Änderung je Kurs) – None, wenn nicht lesbar."""
    if not (KONFIG / "token.json").exists():
        return None
    with tempfile.TemporaryDirectory() as tmp:
        datei = Path(tmp, "stand.json")
        try:
            p = subprocess.run([sys.executable, "classroom_sync.py", "--stand", str(datei)],
                               env=umgebung(), cwd=HIER, capture_output=True, text=True,
                               encoding="utf-8", timeout=HOECHSTDAUER_PRUEFUNG)
        except subprocess.TimeoutExpired:
            return None
        return lade(datei, None) if p.returncode == 0 else None


def neues_pruefen() -> None:
    """Tagsüber im eingestellten Abstand: Gibt es in Classroom etwas Neues -> sofort syncen.
    Das Intervall wird alle 15 s aus HA gelesen, eine Änderung am Regler greift also sofort."""
    lage = {"letzte": time.monotonic(), "fehlversuche": 0}
    while True:
        threading.Event().wait(15)
        try:
            einmal_pruefen(lage)
        except Exception as e:  # noqa: BLE001 – sonst endete die Schnellprüfung unbemerkt
            log(f"Schnellprüfung: {e}")


def einmal_pruefen(lage: dict) -> None:
    minuten = pruefintervall()
    if minuten != status.get("pruefintervall"):
        log(f"Schnellprüfung: Intervall jetzt {minuten} min")
        status["pruefintervall"] = minuten
        sensor_melden()
    if time.monotonic() - lage["letzte"] < minuten * 60:
        return
    lage["letzte"] = time.monotonic()
    if sperre.locked() or not PRUEFEN_VON <= dt.datetime.now(TZ).hour < PRUEFEN_BIS:
        return
    neu = stand_holen()
    if neu is None:
        lage["fehlversuche"] += 1
        if lage["fehlversuche"] == 3:
            log("Schnellprüfung: Classroom seit 3 Versuchen nicht erreichbar")
        return
    lage["fehlversuche"] = 0
    alt = status.get("stand")
    if alt is None:
        status["stand"] = neu
        speichere(STATUS_DATEI, status)
        return
    geaendert = [v["name"] for k, v in neu.items()
                 if k not in alt or v.get("zeit", "") > alt[k].get("zeit", "")]
    if geaendert:
        sync("neu in Classroom: " + ", ".join(geaendert))


def verlauf_ergaenzen(aenderungen: list[dict]) -> None:
    """Neue Änderungen vorne an den Verlauf hängen (neueste zuerst), mit Zeitpunkt."""
    if not aenderungen:
        return
    zeit = dt.datetime.now(TZ).isoformat(timespec="seconds")
    neu = [dict(e, zeit=zeit) for e in reversed(aenderungen)]
    speichere(VERLAUF_DATEI, (neu + lade(VERLAUF_DATEI, []))[:VERLAUF_MAX])


def sync(grund: str) -> None:
    if not sperre.acquire(blocking=False):
        log("Sync läuft schon – übersprungen")
        return
    try:
        log(f"Sync startet ({grund})")
        status["letzter_start"] = dt.datetime.now(TZ).isoformat(timespec="seconds")
        status["ausloeser"] = grund
        speichere(STATUS_DATEI, status)
        sensor_melden("Läuft")
        if not auf_nas_warten():
            fehler("NAS nicht erreichbar – heute nichts synchronisiert.")
            return
        if not (KONFIG / "token.json").exists():
            fehler(f"Google-Anmeldung fehlt (token.json in {KONFIG}).")
            return
        NAS.mkdir(parents=True, exist_ok=True)
        env = umgebung()
        stand_vorher = stand_holen() if PRUEFEN_MIN else None  # vor dem Laden, damit nichts durchrutscht
        with tempfile.TemporaryDirectory() as tmp:
            erg1, erg2 = Path(tmp, "classroom.json"), Path(tmp, "drive.json")
            p = ausfuehren(["classroom_sync.py", "--ziel", str(NAS), "--ergebnis", str(erg1)], env)
            if p.returncode != 0:
                fehler((p.stderr.strip().splitlines() or ["unbekannter Fehler"])[-1][:250])
                return
            classroom = lade(erg1, {})
            p2 = ausfuehren(["drive_mirror.py", str(NAS), "--drive-ordner", DRIVE_ORDNER,
                             "--ergebnis", str(erg2)], env)
            drive = lade(erg2, {})

        z, pro_kurs = classroom.get("zaehler", {}), classroom.get("pro_kurs", {})
        verlauf_ergaenzen(classroom.get("aenderungen", []))
        alle_fehler = classroom.get("fehler", [])
        bekannt = set(lade(FEHLER_DATEI, []))
        neue_fehler = [f for f in alle_fehler if f not in bekannt]
        speichere(FEHLER_DATEI, alle_fehler)  # behobene Fehler fallen heraus

        drive_text = (f"{drive.get('hochgeladen', 0)} hochgeladen, {drive.get('ersetzt', 0)} ersetzt, "
                      f"{drive.get('verschoben', 0)} verschoben" if drive else "Fehler")
        status.update(letzter_erfolg=dt.datetime.now(TZ).isoformat(timespec="seconds"),
                      neu=z.get("neu", 0), aktualisiert=z.get("aktualisiert", 0),
                      umbenannt=z.get("umbenannt", 0), pro_kurs=pro_kurs,
                      fehler_anzahl=len(alle_fehler), drive=drive_text, meldung="")
        log(f"Fertig: {z.get('neu', 0)} neu, {z.get('aktualisiert', 0)} aktualisiert, "
            f"{z.get('umbenannt', 0)} umbenannt, {len(alle_fehler)} nicht ladbar "
            f"({len(neue_fehler)} davon neu) | Drive: {drive_text}")

        if p2.returncode != 0:
            fehler("Google Drive: " + ((p2.stderr.strip().splitlines() or ["?"])[-1])[:200])
            return
        if stand_vorher is not None:
            status["stand"] = stand_vorher
        if pro_kurs or neue_fehler:
            melden(*meldetext(pro_kurs, neue_fehler))
        sensor_melden("OK")
    except Exception as e:  # noqa: BLE001
        fehler(f"Sync abgebrochen: {e}"[:250])
    finally:
        try:
            speichere(STATUS_DATEI, status)
        except OSError as e:  # z. B. Speicher voll
            log(f"Status nicht gespeichert: {e}")
        finally:
            sperre.release()


def fehler(text: str) -> None:
    log(text)
    status["meldung"] = text
    sensor_melden("Fehler")
    melden("Classroom-Sync: Fehler", text)


# ------------------------------------------------------------------ Start
def stdin_lesen() -> None:
    for zeile in sys.stdin:
        befehl = zeile.strip().strip('"').lower()
        if befehl in ("sync", "jetzt", "start"):
            threading.Thread(target=sync, args=("von Hand",), daemon=True).start()
        elif befehl:
            log(f"Unbekannter Befehl: {befehl!r} (erlaubt: sync)")


def heute_verpasst(jetzt: dt.datetime) -> bool:
    """True, wenn der heutige Termin schon vorbei ist, aber seitdem kein Lauf gestartet wurde."""
    termin = termin_heute(jetzt)
    if jetzt < termin:
        return False
    if NUR_SCHULTAGE and not ist_schultag(jetzt.date())[0]:
        return False
    letzter = status.get("letzter_start")
    return not letzter or dt.datetime.fromisoformat(letzter) < termin


def main() -> None:
    # Die App läuft als PID 1: ohne eigenen Handler ignoriert Python SIGTERM, und Docker
    # beendet sie beim Stoppen/Update erst nach 10 s hart (Exit-Code 137).
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    log(f"Classroom-Sync gestartet. NAS: {NAS} | Drive: Meine Ablage/{DRIVE_ORDNER} | "
        f"täglich {UHRZEIT}{' an Schultagen' if NUR_SCHULTAGE else ''} ({BUNDESLAND})")
    threading.Thread(target=stdin_lesen, daemon=True).start()
    if PRUEFEN_MIN:
        log(f"Schnellprüfung auf Neues ({PRUEFEN_VON}–{PRUEFEN_BIS} Uhr), Intervall über "
            f"{INTERVALL_HELFER} (sonst {PRUEFEN_MIN} min)")
        threading.Thread(target=neues_pruefen, daemon=True).start()
    sensor_melden(status.get("zustand") if status.get("zustand") != "Läuft" else "Bereit")
    if OPTIONEN.get("beim_start_synchronisieren"):
        sync("beim Start")
    elif heute_verpasst(dt.datetime.now(TZ)):
        sync(f"nachgeholt, Termin {UHRZEIT} verpasst")
    while True:
        ziel = naechster_termin(dt.datetime.now(TZ))
        log(f"Nächster Termin: {ziel:%a %d.%m.%Y %H:%M}")
        while (rest := (ziel - dt.datetime.now(TZ)).total_seconds()) > 0:
            threading.Event().wait(min(rest, 300))
            if not sperre.locked():
                sensor_melden()
        sync("Zeitplan")


if __name__ == "__main__":
    main()
