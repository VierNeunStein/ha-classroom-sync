"""Zeitsteuerung der App."""
import io
import json
import subprocess

import pytest
import run


@pytest.fixture(autouse=True)
def daten(tmp_path, monkeypatch):
    for name in ("STATUS_DATEI", "FEHLER_DATEI", "VERLAUF_DATEI", "FERIEN_DATEI"):
        monkeypatch.setattr(run, name, tmp_path / f"{name}.json")
    monkeypatch.setattr(run, "ferien_leer", {})
    monkeypatch.setattr(run, "status", {})
    return tmp_path


@pytest.mark.parametrize("inhalt", ["", "{halb", "[1, 2]"])
def test_beschaedigter_status_verhindert_den_start_nicht(inhalt):
    run.STATUS_DATEI.write_text(inhalt, encoding="utf-8")
    assert run.lade_status() == {}


def test_leere_ferien_werden_nicht_fuer_immer_gemerkt(monkeypatch):
    antwort, abfragen = [], []

    def urlopen(url, timeout):
        abfragen.append(url)
        return io.BytesIO(json.dumps(antwort).encode())

    monkeypatch.setattr(run.urllib.request, "urlopen", urlopen)
    assert run.freie_tage(2027) == run.freie_tage(2027) == []
    assert len(abfragen) == 2  # Schulferien und Feiertage, aber nicht bei jedem Aufruf neu
    assert not run.FERIEN_DATEI.exists()
    run.ferien_leer.clear()
    antwort.append({"startDate": "2027-01-01", "endDate": "2027-01-06"})
    assert run.freie_tage(2027)[0] == ["2027-01-01", "2027-01-06"]
    abfragen.clear()
    assert run.freie_tage(2027)
    assert not abfragen


def test_haengende_pruefung_wird_abgebrochen(daten, monkeypatch):
    monkeypatch.setattr(run, "KONFIG", daten)
    (daten / "token.json").write_text("{}", encoding="utf-8")

    def haengt(*_, timeout, **__):
        raise subprocess.TimeoutExpired("x", timeout)

    monkeypatch.setattr(run.subprocess, "run", haengt)
    assert run.stand_holen() is None


def test_sperre_wird_immer_frei(monkeypatch):
    def voll(*_):
        raise OSError("Speicher voll")

    monkeypatch.setattr(run, "speichere", voll)
    run.sync("Test")
    assert not run.sperre.locked()


@pytest.mark.parametrize(("einstellung", "pfad", "text"), [
    ("", "services/persistent_notification/create", r"\!\[x\](http://example.com/x.png)"),
    ("notify.handy", "services/notify/handy", "![x](http://example.com/x.png)"),
    ("handy", "services/notify/handy", "![x](http://example.com/x.png)")])
def test_meldung(monkeypatch, einstellung, pfad, text):
    gesendet = []
    monkeypatch.setattr(run, "MELDUNG", einstellung)
    monkeypatch.setattr(run, "ha_api", lambda p, d: gesendet.append((p, d["message"])))
    run.melden("Titel", "![x](http://example.com/x.png)")
    assert gesendet == [(pfad, text)]
