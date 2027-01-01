"""Classroom-Sync: lädt die Materialien aller Google-Classroom-Kurse herunter.

Lädt nur, was lokal fehlt oder sich in Drive geändert hat, und hält die Ordner synchron:
umbenannte Kurse/Themen/Beiträge/Dateien werden lokal umbenannt. Gelöscht wird nie etwas:
was es in Classroom nicht mehr gibt (Datei, Beitrag oder ganzer Kurs), bleibt liegen. Ablage:
    <Ziel>/<Kurs>/<Thema>/<Datum> <Titel>/<Dateien>

Aufruf (siehe README.md):
    python classroom_sync.py            # alle aktiven Kurse synchronisieren
    python classroom_sync.py --pruefen  # nur anzeigen, was fehlt
    python classroom_sync.py --kurs LF6 # nur Kurse, deren Name "LF6" enthält
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import re
import sys
import unicodedata
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload

# Google darf die Berechtigungen anders benennen/zurückgeben, ohne dass die Anmeldung abbricht
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

HIER = Path(__file__).resolve().parent
# Ordner mit credentials.json/token.json/config.json; in der HA-App per Umgebungsvariable gesetzt
KONFIG = Path(os.environ.get("CLASSROOM_SYNC_KONFIG", HIER))
CREDENTIALS = KONFIG / "credentials.json"
TOKEN = KONFIG / "token.json"
CONFIG = KONFIG / "config.json"
OHNE_BROWSER = os.environ.get("CLASSROOM_SYNC_OHNE_BROWSER") == "1"
MANIFEST_NAME = ".classroom-sync.json"
KURSE_NAME = ".classroom-kurse.json"
ALTE_FASSUNGEN = "Ältere Fassungen"
STREAM = "Stream"          # Ordner für Dateien, die im Stream (als Ankündigung) gepostet wurden

SCOPES = [
    "https://www.googleapis.com/auth/classroom.courses.readonly",
    "https://www.googleapis.com/auth/classroom.courseworkmaterials.readonly",
    # entspricht "coursework.me.readonly"; Google meldet diesen Namen zurück
    "https://www.googleapis.com/auth/classroom.student-submissions.me.readonly",
    "https://www.googleapis.com/auth/classroom.announcements.readonly",
    "https://www.googleapis.com/auth/classroom.topics.readonly",
    # Lesen der Classroom-Anhänge + Schreiben des Spiegels nach "Meine Ablage/Schule"
    "https://www.googleapis.com/auth/drive",
]

# Google-eigene Formate können nicht direkt geladen, nur exportiert werden.
EXPORT = {
    "application/vnd.google-apps.document": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
    "application/vnd.google-apps.spreadsheet": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
    "application/vnd.google-apps.presentation": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation", ".pptx"),
    "application/vnd.google-apps.drawing": ("application/pdf", ".pdf"),
}

MAX_TITEL = 60
VERSUCHE = 3               # bei kurzen Störungen von Google so oft wiederholen


# ---------------------------------------------------------------- Hilfen

def umlaute_reparieren(name: str) -> str:
    """Repariert doppelt kodierte Umlaute wie 'BeschÃ¤ftigung' -> 'Beschäftigung'."""
    for _ in range(3):
        if "Ã" not in name and "Â" not in name:
            break
        for kodierung in ("latin-1", "cp1252"):
            try:
                name = name.encode(kodierung).decode("utf-8")
                break
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
        else:
            break
    return name


UNSICHTBAR = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")


GERAETENAME = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)\s*(\.|$)", re.I)


def sauber(name: str, max_len: int = 120) -> str:
    """Macht aus einem Titel einen gültigen Windows-Datei-/Ordnernamen."""
    name = UNSICHTBAR.sub("", unicodedata.normalize("NFC", umlaute_reparieren(name or "")))
    name = name.strip(" \"'„“”")
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", name)
    name = re.sub(r"\s+", " ", name).strip().rstrip(". ")
    if len(name) > max_len:
        stamm, punkt, endung = name.rpartition(".")
        if punkt and len(endung) <= 5:
            name = stamm[: max_len - len(endung) - 1].rstrip(". ") + "." + endung
        else:
            name = name[:max_len].rstrip(". ")
    if GERAETENAME.match(name):  # "NUL", "con.pdf": unter Windows Geräte, keine Dateien
        name = "_" + name
    return name or "Ohne Titel"


def alle_seiten(methode, schluessel: str, **kw) -> list:
    """Holt alle Seiten eines list()-Aufrufs der Google-API."""
    ergebnis, token = [], None
    while True:
        antwort = methode(pageToken=token, **kw).execute(num_retries=VERSUCHE)
        ergebnis += antwort.get(schluessel, [])
        token = antwort.get("nextPageToken")
        if not token:
            return ergebnis


def lade_json(pfad: Path, standard):
    try:
        return json.loads(pfad.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, ValueError):
        return standard


def schreibe_json(pfad: Path, daten) -> None:
    tmp = pfad.with_suffix(pfad.suffix + ".tmp")
    tmp.write_text(json.dumps(daten, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, pfad)


def schreibe_token(text: str) -> None:
    """token.json erlaubt den Zugriff auf das ganze Drive: nur für den Besitzer lesbar anlegen
    und in einem Zug austauschen, damit ein Abbruch keine halbe Datei hinterlässt."""
    tmp = TOKEN.with_name(f"{TOKEN.name}.{os.getpid()}.tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w",
                   encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, TOKEN)


# ---------------------------------------------------------------- Anmeldung

def anmelden(neu: bool = False) -> Credentials:
    creds = None
    if TOKEN.exists() and not neu:
        gespeichert = lade_json(TOKEN, {})
        if gespeichert and set(SCOPES) <= set(gespeichert.get("scopes") or SCOPES):
            creds = Credentials.from_authorized_user_info(gespeichert, SCOPES)
        # sonst fehlen Berechtigungen (z. B. Drive-Schreibrecht neu) -> neu anmelden
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError:
            creds = None  # Token widerrufen/abgelaufen -> neu anmelden
    if not creds or not creds.valid:
        if OHNE_BROWSER:
            sys.exit("Google-Anmeldung ungültig oder Berechtigung fehlt. Am Laptop einmal "
                     "'classroom_sync.py --anmelden' ausführen und token.json neu ablegen.")
        if not CREDENTIALS.exists():
            sys.exit(f"credentials.json fehlt in {KONFIG}. Siehe README.md, Schritt 1.")
        flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS), SCOPES)
        creds = flow.run_local_server(port=0, prompt="consent")
    schreibe_token(creds.to_json())
    return creds


# ---------------------------------------------------------------- Linknamen

# Titel, die Classroom von Schutz-/Ladeseiten übernimmt statt vom eigentlichen Inhalt
NICHTSSAGEND = re.compile(
    r"^\W*(\d{3}\W*)?(just a moment|attention required|access denied|forbidden|"
    r"(page |seite )?not found|seite nicht gefunden|bad request|unauthorized|bitte warten|"
    r"please wait|one moment|loading|redirecting|security check|captcha|cloudflare|"
    r"untitled|ohne titel|error|fehler|sign in|anmelden|login|app store)\W*$", re.I)

# Bekannte Adressen -> verständlicher Name (für Links ohne brauchbaren Titel)
BEKANNTE_LINKS = [
    (r"docs\.google\.com/forms/", "Google-Formular"),
    (r"docs\.google\.com/document/", "Google-Dokument"),
    (r"docs\.google\.com/spreadsheets/", "Google-Tabelle"),
    (r"docs\.google\.com/presentation/", "Google-Präsentation"),
    (r"drive\.google\.com/drive/folders/", "Google-Drive-Ordner"),
    (r"drive\.google\.com/", "Google-Drive-Datei"),
    (r"support\.google\.com/", "Google-Hilfe"),
    (r"(youtube\.com|youtu\.be)/", "YouTube-Video"),
]


STEUERZEICHEN = re.compile("[\x00-\x1f\x7f\x85\u2028\u2029]")


def sichere_url(url: str) -> str | None:
    """Adresse, die gefahrlos in eine .url-Datei darf, sonst None. Ein Zeilenumbruch könnte
    dort weitere Angaben einschleusen (z. B. IconFile auf einem fremden Server, an dem sich
    Windows schon beim Anzeigen des Ordners anmeldet), file: oder \\\\server ebenso."""
    url = STEUERZEICHEN.sub(lambda m: quote(m.group()), url.strip())
    try:
        art = urlparse(url).scheme.lower()
    except ValueError:
        return None
    if not art and re.match(r"[\w-]+(\.[\w-]+)+([/?#]|$)", url):
        return "https://" + url
    return url if art in ("http", "https", "mailto") else None


def linkname(url: str) -> str:
    """Verständlicher Name aus der Adresse, wenn Classroom keinen brauchbaren Titel hat,
    z. B. 'Google-Formular', 'Google Meet (App Store)' oder 'Link zu claude.ai'."""
    teile = urlparse(url)
    host = teile.netloc.lower().removeprefix("www.")
    if m := re.search(r"apps\.apple\.com/.*/app/([^/]+)/", url):
        return unquote(m.group(1)).replace("-", " ").title() + " (App Store)"
    for muster, name in BEKANNTE_LINKS:
        if re.search(muster, url):
            return name
    return f"Link zu {host}" if host else "Link"


# Von linkname() erzeugte Ersatznamen (auch mit " (2)" bei Dopplungen)
ERSATZNAME = re.compile(
    r"^(Link( zu .+)?|.+ \(App Store\)|"
    + "|".join(re.escape(name) for _, name in BEKANNTE_LINKS)
    + r")( \(\d+\))?$")


def guter_titel(titel: str) -> bool:
    titel = UNSICHTBAR.sub("", titel or "").strip()
    return bool(titel) and not titel.lower().startswith("http") and not NICHTSSAGEND.match(titel)


# ---------------------------------------------------------------- Sync

class Sync:
    """Hält einen Kursordner synchron zu Classroom.

    Jede erzeugte Datei steht im Manifest (.classroom-sync.json) unter einem festen Schlüssel
    (Beitrags-ID + Drive-ID bzw. Beschreibung/Link). Dadurch werden umbenannte Themen, Beiträge
    und Dateien lokal mit umbenannt. Was aus Classroom verschwindet, bleibt liegen (Eintrag wird
    als "verwaist" markiert) – gelöscht wird nie etwas.
    Eigene Dateien im Kursordner (nicht im Manifest) werden nie angefasst."""

    def __init__(self, classroom, drive, pruefen: bool):
        self.cr = classroom
        self.drive = drive
        self.pruefen = pruefen
        self.zaehler = {"neu": 0, "aktualisiert": 0, "verschoben": 0, "umbenannt": 0,
                        "behalten": 0, "vorhanden": 0, "fehler": 0, "alte_fassungen": 0}
        self.pro_kurs: dict[str, dict[str, int]] = {}  # Kursname -> neu/aktualisiert/umbenannt
        self.fehler_liste: list[str] = []
        self.aenderungen: list[dict] = []  # jede einzelne Änderung, für Verlauf/Dashboard
        self.kursname = ""

    def notieren(self, art: str, rel, alt: str | None = None) -> None:
        eintrag = {"art": art, "kurs": self.kursname, "pfad": Path(rel).as_posix()}
        if alt:
            eintrag["alt"] = alt
        self.aenderungen.append(eintrag)

    # -- Beiträge eines Kurses einsammeln
    def beitraege(self, kurs_id: str) -> tuple[list[dict], bool]:
        """Liefert (Beiträge, vollständig). vollständig=False, wenn eine Liste nicht lesbar war –
        dann wird in diesem Lauf nichts als verwaist markiert."""
        vollstaendig = True
        try:
            themen = {t["topicId"]: t["name"] for t in alle_seiten(
                self.cr.courses().topics().list, "topic", courseId=kurs_id)}
        except HttpError as e:
            print(f"   ! Themen nicht lesbar ({e.status_code})")
            themen, vollstaendig = {}, False
        liste = []

        def aufnehmen(eintraege, art):
            for e in eintraege:
                titel = e.get("title") or (e.get("text") or "").split("\n")[0]
                liste.append({
                    "id": e.get("id") or f"{art}:{e.get('creationTime')}",
                    "art": art,
                    "titel": titel,
                    "datum": (e.get("creationTime") or "")[:10],
                    "thema": themen.get(e.get("topicId"), "Kein Thema"),
                    "text": e.get("description") or e.get("text") or "",
                    "anhaenge": e.get("materials", []),
                })

        for methode, schluessel, art in (
            (self.cr.courses().courseWorkMaterials().list, "courseWorkMaterial", "Material"),
            (self.cr.courses().courseWork().list, "courseWork", "Aufgabe"),
            (self.cr.courses().announcements().list, "announcements", "Ankündigung"),
        ):
            try:
                aufnehmen(alle_seiten(methode, schluessel, courseId=kurs_id), art)
            except HttpError as e:
                print(f"   ! {art}en nicht lesbar ({e.status_code})")
                vollstaendig = False
        return liste, vollstaendig

    # -- einen Kurs synchronisieren
    def kurs(self, kurs: dict, ordner: Path) -> None:
        print(f"\n== {kurs['name']}  ->  {ordner}")
        self.kursname = kurs["name"]
        vorher = dict(self.zaehler)
        manifest_pfad = ordner / MANIFEST_NAME
        self.ordner = ordner
        self.manifest = lade_json(manifest_pfad, {})
        self.gesehen: set[str] = set()
        self.geleert: set[Path] = set()
        if not self.pruefen:
            ordner.mkdir(parents=True, exist_ok=True)

        try:
            self.beitraege_laden(kurs)
        finally:  # auch nach einem Abbruch festhalten, was schon geladen ist
            if not self.pruefen:
                schreibe_json(manifest_pfad, self.manifest)
        if not self.pruefen:
            self.geleerte_ordner_aufraeumen()
        delta = {k: self.zaehler[k] - vorher[k] for k in ("neu", "aktualisiert", "umbenannt")}
        if any(delta.values()):
            self.pro_kurs[kurs["name"]] = delta

    def beitraege_laden(self, kurs: dict) -> None:
        beitraege, vollstaendig = self.beitraege(kurs["id"])
        for b in beitraege:
            if b["art"] == "Ankündigung":
                rel = Path(STREAM) / sauber(f"{b['datum']} {b['titel']}", MAX_TITEL)
            else:
                rel = Path(sauber(b["thema"])) / sauber(f"{b['datum']} {b['titel']}", MAX_TITEL)
            if not b["anhaenge"] and b["art"] == "Ankündigung":
                continue  # reine Text-Ankündigungen ohne Anhang überspringen

            if b["text"].strip():
                self.textdatei(f"text:{b['id']}", rel / "_Beschreibung.txt",
                               b["text"].strip() + "\n")

            for a in b["anhaenge"]:
                df = (a.get("driveFile") or {}).get("driveFile") or {}
                schluessel = f"{b['id']}:{df.get('id')}" if df else None
                try:
                    if df:
                        self.drive_datei(df, rel, schluessel)
                    else:
                        self.verknuepfung(a, rel, b["id"])
                except HttpError as e:
                    self.zaehler["fehler"] += 1
                    if schluessel:  # bisherige Kopie behalten, nicht als entfernt werten
                        self.gesehen.add(schluessel)
                        self.gesehen.add(df.get("id"))
                    titel = df.get("title") or "Anhang"
                    if e.status_code == 404:
                        grund = "nicht mehr verfügbar (gelöscht oder kein Zugriff)"
                    elif e.status_code == 403:
                        grund = "Herunterladen gesperrt"
                    else:
                        grund = f"{e.status_code} {e.reason}"
                    print(f"   ! {rel / sauber(titel)}: {grund}")
                    self.fehler_liste.append(
                        f"{kurs['name']}: {(rel / sauber(titel)).as_posix()} – {grund}")

        if vollstaendig:
            self.verwaiste_markieren()
        else:
            print("   (Kurs nicht vollständig gelesen – heute wird nichts als verwaist markiert)")


    # -- Manifest-Eintrag finden (auch alte Einträge nur mit Drive-ID übernehmen)
    def eintrag_holen(self, schluessel: str, alt_id: str | None = None) -> dict | None:
        if schluessel in self.manifest:
            return self.manifest[schluessel]
        if alt_id and alt_id in self.manifest and "art" not in self.manifest[alt_id]:
            self.manifest[schluessel] = self.manifest.pop(alt_id)
            return self.manifest[schluessel]
        return None

    def belegte_pfade(self, ausser: str) -> set[str]:
        return {v["pfad"] for k, v in self.manifest.items() if k != ausser}

    def freier_platz(self, rel: Path, schluessel: str, passt=lambda pfad: False) -> Path:
        """Hängt " (2)", " (3)" … an, bis der Name frei ist. Belegt ist er durch andere Einträge
        im Manifest und durch eigene Dateien des Nutzers – die werden nie überschrieben.
        passt(pfad): True, wenn eine schon vorhandene Datei übernommen werden darf."""
        def gleich(p: str) -> str:  # Windows und NAS unterscheiden Groß/klein meist nicht
            return unicodedata.normalize("NFC", p).casefold()

        belegt = self.belegte_pfade(schluessel)
        belegt_gleich = {gleich(p) for p in belegt}
        eigener = (self.manifest.get(schluessel) or {}).get("pfad")
        kandidat, nr = rel, 2
        while True:
            name, pfad = kandidat.as_posix(), self.ordner / kandidat
            if name not in belegt:
                if name == eigener:
                    return kandidat
                if gleich(name) not in belegt_gleich and (
                        not pfad.exists() or passt(pfad)
                        or (eigener and (self.ordner / eigener).exists()
                            and os.path.samefile(self.ordner / eigener, pfad))):
                    return kandidat
            kandidat = rel.with_name(f"{rel.stem} ({nr}){rel.suffix}")
            nr += 1

    def umbenennen(self, alt_rel: str, neu_rel: Path) -> None:
        """Verschiebt eine bekannte Datei an ihren neuen Platz (Thema/Beitrag/Datei umbenannt)."""
        print(f"   » umbenannt: {alt_rel}  ->  {neu_rel.as_posix()}")
        self.zaehler["umbenannt"] += 1
        self.notieren("umbenannt", neu_rel, alt_rel)
        if self.pruefen:
            return
        ziel = self.ordner / neu_rel
        ziel.parent.mkdir(parents=True, exist_ok=True)
        os.replace(self.ordner / alt_rel, ziel)
        self.geleert.add((self.ordner / alt_rel).parent)

    # -- Drive-Datei laden, wenn sie fehlt oder geändert wurde
    def drive_datei(self, df: dict, rel: Path, schluessel: str) -> None:
        kursordner, manifest = self.ordner, self.manifest
        self.gesehen.add(schluessel)
        meta = self.drive.files().get(
            fileId=df["id"], supportsAllDrives=True,
            fields="id,name,mimeType,modifiedTime,size").execute(num_retries=VERSUCHE)
        mime = meta["mimeType"]
        name = meta.get("name") or df.get("title") or meta["id"]
        if mime in EXPORT:
            export_mime, endung = EXPORT[mime]
            if not name.lower().endswith(endung):
                name += endung
        elif mime.startswith("application/vnd.google-apps."):
            # Formulare, Sites usw. lassen sich nicht laden -> Verknüpfung
            url = df.get("alternateLink") or f"https://drive.google.com/open?id={meta['id']}"
            self.gesehen.discard(schluessel)
            self.verknuepfung({"link": {"url": url, "title": name}}, rel, schluessel)
            return
        else:
            export_mime = None

        eintrag = self.eintrag_holen(schluessel, meta["id"])
        groesse = int(meta["size"]) if meta.get("size") else None
        vorhanden = bool(eintrag) and (kursordner / eintrag["pfad"]).exists()

        def passt(pfad: Path) -> bool:  # z. B. von Hand geladen: übernehmen statt neu laden
            return not vorhanden and pfad.is_file() and (
                groesse is None or pfad.stat().st_size == groesse)

        ziel_rel = self.freier_platz(rel / sauber(name), schluessel, passt)
        ziel = kursordner / ziel_rel

        if vorhanden:
            if eintrag["pfad"] != ziel_rel.as_posix():
                self.umbenennen(eintrag["pfad"], ziel_rel)
                if not self.pruefen:
                    self.merken(schluessel, meta, ziel_rel, eintrag.get("geaendert"))
            if eintrag.get("geaendert") == meta["modifiedTime"]:
                self.zaehler["vorhanden"] += 1
                return
            aktion = "aktualisiert"
        elif passt(ziel):
            self.zaehler["vorhanden"] += 1
            self.merken(schluessel, meta, ziel_rel)
            return
        else:
            gefunden = self.suche_vorhandene(kursordner, sauber(name), groesse,
                                             self.belegte_pfade(schluessel))
            if gefunden:
                print(f"   > verschiebe {gefunden.relative_to(kursordner)}  ->  {ziel_rel}")
                self.zaehler["verschoben"] += 1
                self.notieren("verschoben", ziel_rel, gefunden.relative_to(kursordner).as_posix())
                if not self.pruefen:
                    ziel.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(gefunden, ziel)
                    self.geleert.add(gefunden.parent)
                    self.merken(schluessel, meta, ziel_rel)
                return
            aktion = "neu"

        print(f"   {'+' if aktion == 'neu' else '~'} {aktion}: {ziel_rel}")
        self.zaehler[aktion] += 1
        self.notieren(aktion, ziel_rel)
        if self.pruefen:
            return
        ziel.parent.mkdir(parents=True, exist_ok=True)
        if export_mime:
            anfrage = self.drive.files().export_media(fileId=meta["id"], mimeType=export_mime)
        else:
            anfrage = self.drive.files().get_media(fileId=meta["id"], supportsAllDrives=True)
        tmp = ziel.with_name(ziel.name + ".teil")
        try:
            with io.FileIO(tmp, "wb") as f:
                lader = MediaIoBaseDownload(f, anfrage, chunksize=8 * 1024 * 1024)
                fertig = False
                while not fertig:
                    _, fertig = lader.next_chunk(num_retries=VERSUCHE)
            # Erst jetzt, sonst fehlt die Datei an ihrem Platz, wenn das Laden scheitert
            if ziel.exists():
                self.alte_fassung_behalten(ziel)
            os.replace(tmp, ziel)
        finally:
            tmp.unlink(missing_ok=True)
        self.merken(schluessel, meta, ziel_rel)

    def alte_fassung_behalten(self, pfad: Path) -> None:
        """Vor dem Überschreiben: bisherige Fassung in den Unterordner 'Ältere Fassungen'
        legen, als '<Name> (Fassung bis JJJJ-MM-TT).<endung>'. Diese Kopie steht nicht im
        Manifest und wird nie angefasst."""
        ordner = pfad.parent / ALTE_FASSUNGEN
        ordner.mkdir(exist_ok=True)
        datum = dt.date.today().isoformat()
        alt = ordner / f"{pfad.stem} (Fassung bis {datum}){pfad.suffix}"
        nr = 2
        while alt.exists():
            alt = ordner / f"{pfad.stem} (Fassung bis {datum}, {nr}){pfad.suffix}"
            nr += 1
        os.replace(pfad, alt)
        self.zaehler["alte_fassungen"] += 1
        print(f"     (alte Fassung behalten: {ALTE_FASSUNGEN}/{alt.name})")

    def merken(self, schluessel: str, meta: dict, rel: Path, geaendert: str | None = None) -> None:
        self.manifest[schluessel] = {"pfad": rel.as_posix(), "id": meta["id"],
                                     "geaendert": geaendert or meta["modifiedTime"],
                                     "name": meta.get("name")}

    @staticmethod
    def suche_vorhandene(kursordner: Path, name: str, groesse: int | None,
                         belegt: set[str]) -> Path | None:
        """Findet eine schon vorhandene Datei gleichen Namens und gleicher Größe im Kursordner
        (z. B. von Hand geladen), damit sie verschoben statt neu geladen wird.
        Dateien, die schon zu einem anderen Anhang gehören (belegt), werden nicht angefasst."""
        if groesse is None or not kursordner.exists():
            return None
        ziel_nfc = unicodedata.normalize("NFC", name)
        belegt_nfc = {unicodedata.normalize("NFC", b) for b in belegt}
        for p in kursordner.rglob("*"):
            if p.is_file() and unicodedata.normalize("NFC", p.name) == ziel_nfc \
                    and p.stat().st_size == groesse \
                    and unicodedata.normalize("NFC", p.relative_to(kursordner).as_posix()) \
                    not in belegt_nfc:
                return p
        return None

    def verknuepfung(self, a: dict, rel: Path, beitrag_id: str) -> None:
        for art, url_feld in (("link", "url"), ("youtubeVideo", "alternateLink"),
                              ("form", "formUrl")):
            if art in a:
                url = a[art].get(url_feld, "")
                titel = (a[art].get("title") or "").strip()
                break
        else:
            return
        if not url:
            return
        schluessel = f"link:{beitrag_id}:{url}"
        adresse = sichere_url(url)
        if adresse is None:
            self.gesehen.add(schluessel)
            self.zaehler["fehler"] += 1
            grund = "Link nicht gespeichert (keine Internetadresse)"
            print(f"   ! {rel}: {grund}")
            self.fehler_liste.append(f"{self.kursname}: {rel.as_posix()} – {grund}")
            return
        gut = guter_titel(titel)
        if not gut:
            titel = linkname(adresse)
        name = sauber(titel, MAX_TITEL)
        # Classroom liefert Link-Titel nicht zuverlässig gleich (mal leer, mal neu ermittelt).
        # Ein vorhandener Link behält daher seinen Namen. Nur ein Ersatzname ("Link zu …",
        # "Google-Formular" …) wird durch einen echten Titel ersetzt, nie umgekehrt.
        eintrag = self.manifest.get(schluessel)
        if eintrag:
            alter_name = Path(eintrag["pfad"]).stem
            alt_gut = eintrag.get("titel_gut", not ERSATZNAME.match(alter_name))
            if alt_gut or not gut:
                name, gut = alter_name, alt_gut
        self.textdatei(schluessel, rel / f"{name}.url", f"[InternetShortcut]\nURL={adresse}\n")
        if schluessel in self.manifest:
            self.manifest[schluessel]["titel_gut"] = gut

    def textdatei(self, schluessel: str, rel: Path, inhalt: str) -> None:
        """Erzeugte Textdatei (Beschreibung, Verknüpfung) schreiben und im Manifest führen."""
        self.gesehen.add(schluessel)
        eintrag = self.manifest.get(schluessel)
        alt = self.ordner / eintrag["pfad"] if eintrag else None

        def passt(pfad: Path) -> bool:
            return pfad.is_file() and pfad.read_text(encoding="utf-8", errors="replace") == inhalt

        rel = self.freier_platz(rel, schluessel, passt)
        if eintrag and eintrag["pfad"] != rel.as_posix() and alt.exists():
            self.umbenennen(eintrag["pfad"], rel)
        pfad = self.ordner / rel
        if not eintrag and not pfad.exists() and rel.suffix == ".url":
            self.zaehler["neu"] += 1          # neuer Link
            self.notieren("neu", rel)
        if self.pruefen:
            return
        if not passt(pfad):
            if pfad.exists():  # geänderter Inhalt -> alte Fassung behalten
                self.alte_fassung_behalten(pfad)
            pfad.parent.mkdir(parents=True, exist_ok=True)
            pfad.write_text(inhalt, encoding="utf-8")
        self.manifest[schluessel] = {"pfad": rel.as_posix(), "art": "text"}

    def verwaiste_markieren(self) -> None:
        """Dateien, deren Beitrag/Anhang es in Classroom nicht mehr gibt, bleiben liegen.
        Der Manifest-Eintrag bleibt (als verwaist markiert), damit der Pfad nicht von einer
        neuen Datei überschrieben wird."""
        for schluessel in [k for k in self.manifest if k not in self.gesehen]:
            eintrag = self.manifest[schluessel]
            if (self.ordner / eintrag["pfad"]).exists():
                self.zaehler["behalten"] += 1
                if not eintrag.get("verwaist"):
                    print(f"   = nicht mehr in Classroom, bleibt erhalten: {eintrag['pfad']}")
                    self.notieren("entfernt", eintrag["pfad"])
            if not self.pruefen:
                eintrag["verwaist"] = True

    def geleerte_ordner_aufraeumen(self) -> None:
        """Nur Ordner, die durch eine Umbenennung in diesem Lauf leer geworden sind, entfernen
        (alter Themen-/Beitragsname). Alle anderen Ordner bleiben, auch leere."""
        for p in sorted(self.geleert, key=lambda p: len(p.parts), reverse=True):
            while p != self.ordner and self.ordner in p.parents:
                try:
                    p.rmdir()  # klappt nur, wenn der Ordner leer ist
                except OSError:
                    break
                p = p.parent


# ---------------------------------------------------------------- Start

def stand(classroom, kurse: list[dict]) -> dict:
    """Schneller Fingerabdruck: je Kurs die jüngste Änderungszeit von Material, Aufgaben und
    Ankündigungen (je eine Abfrage mit pageSize=1). Ändert er sich, gibt es etwas Neues."""
    ergebnis = {}
    for k in kurse:
        zeiten = []
        for methode in (classroom.courses().courseWorkMaterials().list,
                        classroom.courses().courseWork().list,
                        classroom.courses().announcements().list):
            try:
                antwort = methode(courseId=k["id"], pageSize=1, orderBy="updateTime desc").execute(
                    num_retries=VERSUCHE)
            except HttpError:
                continue
            for liste in antwort.values():
                if isinstance(liste, list) and liste:
                    zeiten.append(liste[0].get("updateTime", ""))
        ergebnis[k["id"]] = {"name": k["name"], "zeit": max(zeiten, default="")}
    return ergebnis


def main() -> None:
    ap = argparse.ArgumentParser(description="Google-Classroom-Materialien synchronisieren")
    ap.add_argument("--pruefen", action="store_true", help="nur anzeigen, nichts laden")
    ap.add_argument("--kurs", action="append", default=[],
                    help="nur Kurse, deren Name diesen Text enthält (mehrfach möglich)")
    ap.add_argument("--archiviert", action="store_true", help="auch archivierte Kurse")
    ap.add_argument("--liste", action="store_true", help="nur die Kurse auflisten")
    ap.add_argument("--anmelden", action="store_true",
                    help="Google-Anmeldung im Browser erneuern (token.json neu schreiben)")
    ap.add_argument("--ziel", help="Zielordner (überschreibt config.json)")
    ap.add_argument("--ergebnis", help="Ergebnis zusätzlich als JSON in diese Datei schreiben")
    ap.add_argument("--stand", help="nur prüfen, ob es Neues gibt: Fingerabdruck als JSON "
                                    "in diese Datei schreiben, nichts laden")
    args = ap.parse_args()

    if args.anmelden:
        anmelden(neu=True)
        print(f"Anmeldung gespeichert: {TOKEN}")
        return

    config = lade_json(CONFIG, {})
    ziel = Path(os.path.expandvars(args.ziel or config.get("ziel", r"%USERPROFILE%\Desktop\Classroom")))
    zuordnung = config.get("kurse", {})

    creds = anmelden()
    classroom = build("classroom", "v1", credentials=creds, cache_discovery=False)
    drive = build("drive", "v3", credentials=creds, cache_discovery=False)

    zustaende = ["ACTIVE"] + (["ARCHIVED"] if args.archiviert else [])
    kurse = alle_seiten(classroom.courses().list, "courses",
                        studentId="me", courseStates=zustaende)
    if args.kurs:
        kurse = [k for k in kurse if any(f.lower() in k["name"].lower() for f in args.kurs)]

    if args.stand:
        schreibe_json(Path(args.stand), stand(classroom, kurse))
        return
    if args.liste:
        for k in kurse:
            print(f"- {k['name']}  ({k.get('courseState')})")
        return
    if not kurse:
        sys.exit("Keine passenden Kurse gefunden.")

    s = Sync(classroom, drive, args.pruefen)
    kurs_ordner = lade_json(ziel / KURSE_NAME, {})  # Kurs-ID -> Ordnername (für Umbenennungen)
    for k in kurse:
        if k["name"] in zuordnung:
            ordner = Path(os.path.expandvars(zuordnung[k["name"]]))
        else:
            ordner = ziel / sauber(k["name"])
            alt = kurs_ordner.get(k["id"])
            if alt and alt != ordner.name and (ziel / alt).exists() and not ordner.exists():
                print(f"\n» Kurs umbenannt: {alt}  ->  {ordner.name}")
                s.zaehler["umbenannt"] += 1
                s.aenderungen.append({"art": "umbenannt", "kurs": k["name"],
                                      "pfad": ordner.name, "alt": alt})
                if not args.pruefen:
                    os.replace(ziel / alt, ordner)
            kurs_ordner[k["id"]] = ordner.name
        s.kurs(k, ordner)
    if not args.pruefen and ziel.exists():
        schreibe_json(ziel / KURSE_NAME, kurs_ordner)

    z = s.zaehler
    modus = "Prüfung (nichts geladen)" if args.pruefen else "Fertig"
    print(f"\n{modus}: {z['neu']} neu, {z['aktualisiert']} aktualisiert, "
          f"{z['verschoben']} verschoben, {z['umbenannt']} umbenannt, {z['behalten']} nicht mehr in Classroom (behalten), "
          f"{z['vorhanden']} schon vorhanden, {z['fehler']} Fehler")
    if args.ergebnis:
        schreibe_json(Path(args.ergebnis), {"zaehler": z, "pro_kurs": s.pro_kurs,
                                            "aenderungen": s.aenderungen,
                                            "fehler": s.fehler_liste})


if __name__ == "__main__":
    main()
