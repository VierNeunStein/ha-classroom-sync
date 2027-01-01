"""Classroom -> NAS. Im Mittelpunkt: Eigene Dateien des Nutzers gehen nie verloren."""
import json
import os
from pathlib import Path

import classroom_sync as cs
import pytest

KURS = {"id": "k1", "name": "Mathe"}
BEITRAG = Path("Thema", "2026-09-01 Blatt")


class Antwort:
    def __init__(self, daten):
        self.daten = daten

    def execute(self, **_):
        return self.daten


class Drive:
    """Dateien: id -> (Name, Inhalt, Änderungszeit)"""

    def __init__(self):
        self.dateien = {}
        self.stoerung = None

    def files(self):
        return self

    def get(self, fileId, **_):
        name, inhalt, zeit = self.dateien[fileId]
        return Antwort({"id": fileId, "name": name, "mimeType": "application/pdf",
                        "modifiedTime": zeit, "size": str(len(inhalt))})

    def get_media(self, fileId, **_):
        return self, fileId


class Lader:
    """Ersetzt MediaIoBaseDownload; bei einer Störung ist die Datei erst halb geschrieben."""

    def __init__(self, f, anfrage, chunksize):
        self.f, (self.drive, self.id) = f, anfrage

    def next_chunk(self, num_retries=0):
        inhalt = self.drive.dateien[self.id][1]
        self.f.write(inhalt[:2])
        if self.drive.stoerung:
            raise self.drive.stoerung
        self.f.write(inhalt[2:])
        return None, True


@pytest.fixture
def umgebung(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "MediaIoBaseDownload", Lader)
    drive = Drive()

    def lauf(*beitraege):
        s = cs.Sync(None, drive, pruefen=False)
        s.beitraege = lambda _id: (list(beitraege), True)
        s.kurs(KURS, tmp_path)
        return s

    return tmp_path, drive, lauf


def beitrag(*anhaenge, text="", nr="b1"):
    return {"id": nr, "art": "Material", "titel": "Blatt", "datum": "2026-09-01",
            "thema": "Thema", "text": text, "anhaenge": list(anhaenge)}


def datei(fid):
    return {"driveFile": {"driveFile": {"id": fid, "title": fid}}}


def link(url, titel="Seite"):
    return {"link": {"url": url, "title": titel}}


def inhalte(ordner):
    return {p.relative_to(ordner).as_posix(): p.read_bytes() for p in ordner.rglob("*")
            if p.is_file() and p.name != cs.MANIFEST_NAME}


def im_beitrag(name):
    return (BEITRAG / name).as_posix()


def lege(ordner, name, inhalt):
    ziel = ordner / BEITRAG / name
    ziel.parent.mkdir(parents=True, exist_ok=True)
    ziel.write_bytes(inhalt)


def test_zweiter_lauf_aendert_nichts(umgebung):
    ordner, drive, lauf = umgebung
    drive.dateien["d1"] = ("a.pdf", b"inhalt", "1")
    b = beitrag(datei("d1"), link("https://example.com/x"), text="Hallo")
    lauf(b)
    vorher = inhalte(ordner)
    assert set(vorher) == {im_beitrag(n) for n in ("a.pdf", "Seite.url", "_Beschreibung.txt")}
    s = lauf(b)
    assert inhalte(ordner) == vorher
    assert s.zaehler["neu"] == s.zaehler["umbenannt"] == s.zaehler["alte_fassungen"] == 0


def test_eigene_dateien_am_ziel_bleiben(umgebung):
    ordner, drive, lauf = umgebung
    eigene = {"a.pdf": b"meine Loesung", "_Beschreibung.txt": b"Notizen", "Seite.url": b"mein Link"}
    for name, inhalt in eigene.items():
        lege(ordner, name, inhalt)
    drive.dateien["d1"] = ("a.pdf", b"inhalt", "1")
    b = beitrag(datei("d1"), link("https://example.com/x"), text="Hallo")
    for _ in range(2):  # der zweite Lauf darf nichts hin und her schieben
        s = lauf(b)
        da = inhalte(ordner)
        assert all(da[im_beitrag(name)] == inhalt for name, inhalt in eigene.items())
        assert da[im_beitrag("a (2).pdf")] == b"inhalt"
        assert len(da) == 6
    assert s.zaehler["neu"] == s.zaehler["umbenannt"] == 0


def test_umbenennen_ueberschreibt_keine_eigene_datei(umgebung):
    ordner, drive, lauf = umgebung
    drive.dateien["d1"] = ("a.pdf", b"inhalt", "1")
    lauf(beitrag(datei("d1")))
    lege(ordner, "b.pdf", b"meine Loesung")
    drive.dateien["d1"] = ("b.pdf", b"inhalt", "1")
    lauf(beitrag(datei("d1")))
    assert inhalte(ordner) == {im_beitrag("b.pdf"): b"meine Loesung",
                               im_beitrag("b (2).pdf"): b"inhalt"}


def test_nur_die_schreibweise_geaendert(umgebung):
    ordner, drive, lauf = umgebung
    for name in ("blatt.pdf", "Blatt.pdf"):
        drive.dateien["d1"] = (name, b"inhalt", "1")
        lauf(beitrag(datei("d1")))
    assert inhalte(ordner) == {im_beitrag("Blatt.pdf"): b"inhalt"}


def test_zwei_dateien_mit_anderer_schreibweise(umgebung):
    ordner, drive, lauf = umgebung
    drive.dateien.update(d1=("blatt.pdf", b"eins", "1"), d2=("Blatt.pdf", b"zwei", "1"))
    lauf(beitrag(datei("d1"), datei("d2")))
    assert sorted(inhalte(ordner).values()) == [b"eins", b"zwei"]


def test_von_hand_geladene_datei_wird_uebernommen(umgebung):
    ordner, drive, lauf = umgebung
    lege(ordner, "a.pdf", b"inhalt")
    drive.dateien["d1"] = ("a.pdf", b"inhalt", "1")
    s = lauf(beitrag(datei("d1")))
    assert s.zaehler["vorhanden"] == 1
    assert len(inhalte(ordner)) == 1


def test_neue_fassung_behaelt_die_alte(umgebung):
    ordner, drive, lauf = umgebung
    for inhalt, zeit in ((b"alt", "1"), (b"neu!", "2")):
        drive.dateien["d1"] = ("a.pdf", inhalt, zeit)
        lauf(beitrag(datei("d1")))
    da = inhalte(ordner)
    assert da[im_beitrag("a.pdf")] == b"neu!"
    assert sorted(da.values()) == [b"alt", b"neu!"]


def test_abbruch_beim_laden(umgebung):
    """Die bisherige Fassung bleibt an ihrem Platz, und das schon Geladene ist vermerkt."""
    ordner, drive, lauf = umgebung
    drive.dateien["d1"] = ("a.pdf", b"alt", "1")
    lauf(beitrag(datei("d1")))
    drive.dateien["d1"] = ("a.pdf", b"neu!", "2")
    drive.stoerung = ConnectionError("weg")
    with pytest.raises(ConnectionError):
        lauf(beitrag(datei("d1"), text="Neu dazu"))
    assert inhalte(ordner) == {
        im_beitrag("a.pdf"): b"alt",
        im_beitrag("_Beschreibung.txt"): f"Neu dazu{os.linesep}".encode()}
    manifest = json.loads((ordner / cs.MANIFEST_NAME).read_text(encoding="utf-8"))
    assert set(manifest) == {"b1:d1", "text:b1"}


def test_zwei_beitraege_mit_gleichem_titel(umgebung):
    ordner, _, lauf = umgebung
    for _ in range(2):
        lauf(beitrag(text="eins", nr="b1"), beitrag(text="zwei", nr="b2"))
    assert sorted(v.strip() for v in inhalte(ordner).values()) == [b"eins", b"zwei"]


@pytest.mark.parametrize("url", [
    "file://server/freigabe/x", r"\\server\freigabe", "//server/freigabe", "javascript:alert(1)",
    "search-ms:query=x", r"C:\Ordner\programm.exe", "http://[kaputt"])
def test_andere_links_als_internetadressen_werden_gemeldet(umgebung, url):
    ordner, _, lauf = umgebung
    s = lauf(beitrag(link(url)))
    assert inhalte(ordner) == {}
    assert len(s.fehler_liste) == 1


def test_zeilenumbruch_im_link_fuegt_keine_zeile_ein(umgebung):
    ordner, _, lauf = umgebung
    lauf(beitrag(link("https://example.com/\r\nIconFile=x\u2028y")))
    (inhalt,) = inhalte(ordner).values()
    assert len(inhalt.decode("utf-8").splitlines()) == 2


@pytest.mark.parametrize("url", [
    "https://example.com/a?b=c d#e", "HTTP://example.com", "mailto:a@example.com"])
def test_gewoehnliche_links_bleiben_wie_sie_sind(url):
    assert cs.sichere_url(url) == url


def test_link_ohne_protokoll():
    assert cs.sichere_url("www.example.com/x") == "https://www.example.com/x"


@pytest.mark.parametrize(("name", "erwartet"), [
    ("../../etc/passwd", "..-..-etc-passwd"), ("..", "Ohne Titel"), ("NUL", "_NUL"),
    ("con.pdf", "_con.pdf"), ("Konto.pdf", "Konto.pdf"), ("", "Ohne Titel")])
def test_sauber(name, erwartet):
    assert cs.sauber(name) == erwartet


def test_token_wird_in_einem_zug_ausgetauscht(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "TOKEN", tmp_path / "token.json")
    cs.schreibe_token("eins")
    cs.schreibe_token("zwei")
    assert [p.name for p in tmp_path.iterdir()] == ["token.json"]
    assert cs.TOKEN.read_text(encoding="utf-8") == "zwei"
