"""NAS -> Google Drive, mit einem nachgebauten Drive."""
import classroom_sync as cs
import drive_mirror as dm
import pytest

PDF = "application/pdf"


class Antwort:
    def __init__(self, daten):
        self.daten = daten

    def execute(self, **_):
        return self.daten


class Drive:
    def __init__(self):
        self.d = {}
        self.dazu("w", "Schule", "root")

    def dazu(self, fid, name, eltern="w", mime=dm.ORDNER_MIME, **rest):
        self.d[fid] = {"id": fid, "name": name, "mimeType": mime, "parents": [eltern], **rest}

    def files(self):
        return self

    def list(self, q, **_):
        return Antwort({"files": [f for f in self.d.values() if not f.get("trashed")
                                  and f"'{f['parents'][0]}' in parents" in q]})

    def create(self, body, media_body=None, **_):
        fid = f"n{len(self.d)}"
        self.d[fid] = {"mimeType": PDF, **body, "id": fid}
        return Antwort({"id": fid})

    def update(self, fileId, body, media_body=None, addParents=None, removeParents=None):
        self.d[fileId].update(body)
        if media_body:
            self.d[fileId]["ersetzt"] = True
        if addParents:
            self.d[fileId]["parents"] = [addParents]
        return Antwort({})


@pytest.fixture
def drive():
    return Drive()


def lauf(drive, ordner):
    return dm.Spiegel(drive, ordner, "Schule", False).lauf()


def lege(ordner, rel):
    ziel = ordner / rel
    ziel.parent.mkdir(parents=True, exist_ok=True)
    ziel.write_bytes(b"inhalt")
    return {"mime": PDF, "size": "6", "md5Checksum": dm.md5(ziel),
            "modifiedTime": "2020-01-01T00:00:00Z"}


def test_zugangsdaten_werden_nicht_hochgeladen(drive, tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "KONFIG", tmp_path / "konfig")
    for rel in ("konfig/token.json", "konfig/credentials.json", "konfig/notiz.txt", "Info/token.json"):
        lege(tmp_path, rel)
    lauf(drive, tmp_path)
    # token.json aus "Info" ist eine gewöhnliche Datei
    assert sorted(f["name"] for f in drive.d.values() if f["mimeType"] == PDF) == [
        "notiz.txt", "token.json"]


def test_google_dokument_gleichen_namens_wird_nicht_ersetzt(drive, tmp_path):
    lege(tmp_path, "x.docx")
    drive.dazu("g", "x.docx", mime="application/vnd.google-apps.document",
               modifiedTime="2020-01-01T00:00:00Z")
    assert lauf(drive, tmp_path)["hochgeladen"] == 1
    assert "ersetzt" not in drive.d["g"]


def test_umbenannte_ordner_werden_mitgezogen(drive, tmp_path):
    meta = lege(tmp_path, "Neu/Blatt/a.pdf")
    drive.dazu("o", "Alt")
    drive.dazu("u", "Blatt", "o")
    drive.dazu("f", "a.pdf", "u", **meta)
    assert lauf(drive, tmp_path)["verschoben"] == 1
    assert drive.d["o"]["trashed"]
    assert drive.d["u"]["trashed"]
    assert "trashed" not in drive.d["f"]


def test_leere_unterordner_des_nutzers_bleiben(drive, tmp_path):
    meta = lege(tmp_path, "Neu/a.pdf")
    drive.dazu("o", "Alt")
    drive.dazu("u", "Meine Notizen", "o")
    drive.dazu("f", "a.pdf", "o", **meta)
    lauf(drive, tmp_path)
    assert "trashed" not in drive.d["o"]
