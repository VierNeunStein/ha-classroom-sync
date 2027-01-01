"""Überträgt einen lokalen Ordner (z. B. NAS/Schule) über die Drive-API nach
"Meine Ablage/<Name>" – ohne Google Drive für Desktop.

- Neue Dateien werden hochgeladen, geänderte (Größe/Änderungszeit) ersetzt.
- Umbenannte oder verschobene Dateien werden in Drive nur umbenannt/verschoben
  (erkannt an Größe + MD5), nicht neu hochgeladen.
- Gelöscht wird nie etwas: Dateien und Ordner, die nur in Drive liegen, bleiben dort.
  Nur ein Ordner, der durch eine Umbenennung in Drive leer geworden ist, wird entfernt.

Aufruf:  python drive_mirror.py <lokaler Ordner> [--drive-ordner Schule] [--pruefen]
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import os
import unicodedata
from pathlib import Path, PurePosixPath

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

import classroom_sync as cs

ORDNER_MIME = "application/vnd.google-apps.folder"
ZUGANGSDATEN = {"credentials.json", "token.json", "config.json"}  # nie nach Drive laden
AUSLASSEN = {cs.MANIFEST_NAME, cs.KURSE_NAME, "desktop.ini", "Thumbs.db", ".DS_Store"}


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def md5(pfad: Path) -> str:
    h = hashlib.md5()
    with open(pfad, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def rfc3339(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat().replace("+00:00", "Z")


def drive_zeit(s: str) -> float:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


class Spiegel:
    def __init__(self, drive, lokal: Path, drive_ordner: str, pruefen: bool):
        self.d = drive
        self.lokal = lokal
        self.name = drive_ordner
        self.pruefen = pruefen
        self.z = {"hochgeladen": 0, "ersetzt": 0, "verschoben": 0, "behalten": 0, "gleich": 0}

    # ---------------------------------------------------------- Bestand lesen
    def lokale_dateien(self) -> tuple[dict[str, Path], set[str]]:
        dateien, ordner = {}, set()
        for wurzel, dirs, files in os.walk(self.lokal):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            rel_dir = PurePosixPath(nfc(os.path.relpath(wurzel, self.lokal).replace("\\", "/")))
            if str(rel_dir) != ".":
                ordner.add(str(rel_dir))
            zugang = Path(wurzel).resolve() == cs.KONFIG.resolve()
            for f in files:
                if zugang and f in ZUGANGSDATEN:
                    continue
                if f in AUSLASSEN or f.endswith((".teil", ".tmp")) or f.startswith("~$"):
                    continue
                rel = str(rel_dir / nfc(f)) if str(rel_dir) != "." else nfc(f)
                dateien[rel] = Path(wurzel) / f
        return dateien, ordner

    def wurzel_id(self) -> str | None:
        q = (f"name = '{self.name.replace(chr(39), chr(92) + chr(39))}' and mimeType = '{ORDNER_MIME}' "
             "and 'root' in parents and trashed = false")
        treffer = self.d.files().list(q=q, fields="files(id)", spaces="drive").execute(
            num_retries=cs.VERSUCHE)["files"]
        if treffer:
            return treffer[0]["id"]
        if self.pruefen:
            return None
        return self.d.files().create(body={"name": self.name, "mimeType": ORDNER_MIME},
                                     fields="id").execute()["id"]

    def drive_bestand(self, wurzel: str) -> tuple[dict[str, dict], dict[str, str]]:
        """Alle Dateien/Ordner unterhalb der Wurzel: rel_pfad -> Metadaten.

        Liest nur den Ordnerbaum unter der Wurzel, Ebene für Ebene (bis zu 40 Ordner je
        Anfrage) – nicht das ganze Drive."""
        kinder: dict[str, list[dict]] = {}
        ebene = [wurzel]
        while ebene:
            naechste = []
            for i in range(0, len(ebene), 40):
                gruppe = ebene[i:i + 40]
                eltern = " or ".join(f"'{pid}' in parents" for pid in gruppe)
                token = None
                while True:
                    antwort = self.d.files().list(
                        q=f"({eltern}) and trashed = false", spaces="drive", pageSize=1000,
                        fields="nextPageToken, files(id,name,mimeType,parents,size,"
                               "md5Checksum,modifiedTime)",
                        pageToken=token).execute(num_retries=cs.VERSUCHE)
                    for f in antwort["files"]:
                        for pid in f.get("parents", []):
                            if pid in gruppe:
                                kinder.setdefault(pid, []).append(f)
                        if f["mimeType"] == ORDNER_MIME:
                            naechste.append(f["id"])
                    token = antwort.get("nextPageToken")
                    if not token:
                        break
            ebene = naechste
        dateien, ordner = {}, {"": wurzel}
        stapel = [(wurzel, "")]
        while stapel:
            pid, prefix = stapel.pop()
            for f in kinder.get(pid, []):
                rel = f"{prefix}/{nfc(f['name'])}" if prefix else nfc(f["name"])
                if f["mimeType"] == ORDNER_MIME:
                    if rel in ordner:  # doppelter Ordnername -> zweiten wie eine Datei entfernen
                        dateien.setdefault("\0dup:" + f["id"], f)
                        continue
                    ordner[rel] = f["id"]
                    stapel.append((f["id"], rel))
                elif f["mimeType"].startswith("application/vnd.google-apps."):
                    # Google-Dokumente gehören dem Nutzer und werden nie durch eine lokale
                    # Datei gleichen Namens ersetzt. "\0" kommt in keinem lokalen Pfad vor.
                    dateien[f"{rel}\0{f['id']}"] = f
                elif rel in dateien:  # doppelte Datei gleichen Namens -> Duplikat entfernen
                    dateien["\0dup:" + f["id"]] = f
                else:
                    dateien[rel] = f
        return dateien, ordner

    # ---------------------------------------------------------- Hilfen
    def ordner_id(self, rel_dir: str, ordner: dict[str, str]) -> str:
        if rel_dir in ordner:
            return ordner[rel_dir]
        eltern, _, name = rel_dir.rpartition("/")
        pid = self.ordner_id(eltern, ordner)
        if self.pruefen:
            ordner[rel_dir] = f"(neu:{rel_dir})"
        else:
            ordner[rel_dir] = self.d.files().create(
                body={"name": name, "mimeType": ORDNER_MIME, "parents": [pid]},
                fields="id").execute()["id"]
        return ordner[rel_dir]

    def hochladen(self, rel: str, pfad: Path, ordner: dict[str, str], ersetzen: dict | None) -> None:
        st = pfad.stat()
        print(f"   {'~ ersetzt' if ersetzen else '+ hoch'}: {rel}")
        self.z["ersetzt" if ersetzen else "hochgeladen"] += 1
        if self.pruefen:
            return
        media = MediaFileUpload(str(pfad), resumable=st.st_size > 5 * 1024 * 1024,
                                chunksize=8 * 1024 * 1024)
        if ersetzen:
            self.d.files().update(fileId=ersetzen["id"], media_body=media,
                                  body={"modifiedTime": rfc3339(st.st_mtime)}).execute(
                                      num_retries=cs.VERSUCHE)
        else:
            eltern = rel.rpartition("/")[0]
            self.d.files().create(media_body=media, fields="id", body={
                "name": PurePosixPath(rel).name, "parents": [self.ordner_id(eltern, ordner)],
                "modifiedTime": rfc3339(st.st_mtime)}).execute()

    def papierkorb(self, rel: str, fid: str) -> None:
        print(f"   - leerer Ordner nach Umbenennung entfernt: {rel}")
        if not self.pruefen:
            try:
                self.d.files().update(fileId=fid, body={"trashed": True}).execute(
                    num_retries=cs.VERSUCHE)
            except HttpError as e:
                if e.status_code != 404:
                    raise

    # ---------------------------------------------------------- Abgleich
    def lauf(self) -> dict:
        lokal, lokal_ordner = self.lokale_dateien()
        wurzel = self.wurzel_id()
        remote, ordner = self.drive_bestand(wurzel) if wurzel else ({}, {"": "(neu)"})
        print(f"\n== Drive-Spiegel: {self.lokal}  ->  Meine Ablage/{self.name} "
              f"({len(lokal)} lokal, {len([k for k in remote if not k.startswith(chr(0))])} in Drive)")

        nur_lokal = [r for r in lokal if r not in remote]
        nur_drive = {r: f for r, f in remote.items() if r not in lokal}

        # 1. Gleicher Pfad: unverändert oder ersetzen
        for rel, pfad in lokal.items():
            f = remote.get(rel)
            if not f:
                continue
            st = pfad.stat()
            gleich_gross = int(f.get("size", -1)) == st.st_size
            if gleich_gross and abs(drive_zeit(f["modifiedTime"]) - st.st_mtime) < 2:
                self.z["gleich"] += 1
            elif gleich_gross and f.get("md5Checksum") == md5(pfad):
                self.z["gleich"] += 1  # gleicher Inhalt, nur andere Zeit (z. B. robocopy-Kopie)
            else:
                self.hochladen(rel, pfad, ordner, ersetzen=f)

        # 2. Umbenannt/verschoben: gleiche Größe + MD5 an anderer Stelle in Drive
        kandidaten: dict[tuple[int, str], list[str]] = {}
        geleert: set[str] = set()
        for rel, f in nur_drive.items():
            if f.get("md5Checksum") and f.get("size"):
                kandidaten.setdefault((int(f["size"]), f["md5Checksum"]), []).append(rel)
        for rel in list(nur_lokal):
            pfad = lokal[rel]
            schluessel = (pfad.stat().st_size, None)
            if not any(k[0] == schluessel[0] for k in kandidaten):
                continue
            liste = kandidaten.get((schluessel[0], md5(pfad)))
            if not liste:
                continue
            alt_rel = liste.pop(0)
            f = nur_drive.pop(alt_rel)
            geleert.add(alt_rel.rpartition("/")[0])
            nur_lokal.remove(rel)
            print(f"   > verschoben: {alt_rel}  ->  {rel}")
            self.z["verschoben"] += 1
            if self.pruefen:
                continue
            neu_eltern = self.ordner_id(rel.rpartition("/")[0], ordner)
            alt_eltern = ",".join(f.get("parents", []))
            self.d.files().update(fileId=f["id"], addParents=neu_eltern, removeParents=alt_eltern,
                                  body={"name": PurePosixPath(rel).name}).execute(
                                      num_retries=cs.VERSUCHE)

        # 3. Neue Dateien hochladen
        for rel in sorted(nur_lokal):
            self.hochladen(rel, lokal[rel], ordner, ersetzen=None)

        # 4. Was nur in Drive liegt, bleibt. Nur Ordner, die erst durch eine Umbenennung in
        #    diesem Lauf leer geworden sind (alter Themenname), kommen weg.
        self.z["behalten"] = len(nur_drive)
        belegt = set(nur_drive) | set(lokal)
        hat_duplikate = any(k.startswith(chr(0)) for k in remote)
        for alt in sorted(geleert, key=lambda r: -r.count("/")):
            while alt and alt not in lokal_ordner and not hat_duplikate:
                # Auch Unterordner zählen: Leere Ordner des Nutzers sollen nicht mit verschwinden.
                if any(b.startswith(alt + "/") for b in (*belegt, *ordner)) or ordner.get(alt, "(").startswith("("):
                    break
                self.papierkorb(alt + "/", ordner.pop(alt))
                belegt.discard(alt)
                alt = alt.rpartition("/")[0]

        z = self.z
        print(f"Drive: {z['hochgeladen']} hochgeladen, {z['ersetzt']} ersetzt, {z['verschoben']} "
              f"verschoben, {z['gleich']} unverändert, {z['behalten']} nur in Drive (behalten)")
        return z


def main() -> None:
    ap = argparse.ArgumentParser(description="Lokalen Ordner nach Google Drive spiegeln")
    ap.add_argument("lokal")
    ap.add_argument("--drive-ordner", default="Schule")
    ap.add_argument("--ergebnis", help="Ergebnis zusätzlich als JSON in diese Datei schreiben")
    ap.add_argument("--pruefen", action="store_true", help="nur anzeigen, nichts ändern")
    args = ap.parse_args()
    drive = build("drive", "v3", credentials=cs.anmelden(), cache_discovery=False)
    z = Spiegel(drive, Path(args.lokal), args.drive_ordner, args.pruefen).lauf()
    if args.ergebnis:
        cs.schreibe_json(Path(args.ergebnis), z)


if __name__ == "__main__":
    main()
