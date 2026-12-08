"""impiccato: la configurazione dall'ambiente — reti obbligatorie, categorie
vietate per canale, cataloghi in piu'. La meccanica la prova `selftest`."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import impiccato as I  # noqa: E402


def test_selftest(capsys):
    I.selftest()
    assert "selftest ok" in capsys.readouterr().out


def test_nets_obbligatorie(monkeypatch):
    monkeypatch.delenv("IMPICCATO_NETS", raising=False)
    with pytest.raises(SystemExit, match="IMPICCATO_NETS is required"):
        I.load_nets()


def test_parse_exclude():
    assert I.parse_exclude("") == {}
    assert I.parse_exclude("#Lobby:goliardia+moda, #b:cucina") == {
        "#lobby": {"goliardia", "moda"}, "#b": {"cucina"}}
    with pytest.raises(SystemExit):
        I.parse_exclude("#lobby")


def test_domande_extra(monkeypatch, tmp_path):
    base, extra = tmp_path / "base.json", tmp_path / "extra.json"
    base.write_text(json.dumps({"domande": [{"q": "Uno?", "a": "uno", "cat": "t"}]}))
    extra.write_text(json.dumps({"domande": [{"q": "Due?", "a": "due", "cat": "x"}]}))
    monkeypatch.setattr(I, "DOMANDE", base)
    monkeypatch.setattr(I, "DOMANDE_EXTRA", [extra])
    assert [d["q"] for d in I.load_domande()] == ["Uno?", "Due?"]


def test_catalogo_extra_mancante(monkeypatch, tmp_path):
    monkeypatch.setattr(I, "DOMANDE_EXTRA", [tmp_path / "manca.json"])
    with pytest.raises(SystemExit, match="manca.json"):
        I.load_domande()
