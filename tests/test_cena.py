"""cena_counter: la configurazione dall'ambiente — niente default del
deployment, la pagina solo se c'e', i bridge e gli alias dei nick."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cena_counter as C  # noqa: E402


def line(nick, chan, text):
    return f"20:00:00 < :{nick}!~u@host.example PRIVMSG {chan} :{text}"


@pytest.fixture
def said(monkeypatch):
    out = []
    monkeypatch.setattr(C, "say", lambda chan, text: out.append((chan, text)))
    monkeypatch.setattr(C, "POLL_CHANS", {"#games"})
    monkeypatch.setattr(C, "EVENT", {})
    return out


def test_no_page_no_link(said, monkeypatch):
    monkeypatch.setattr(C, "PAGE", "")
    C.process(line("alice", "#games", "!cena"), C.empty(), ts=1, talk=True)
    assert said[-1][1].endswith("per aprire le danze."), said
    monkeypatch.setattr(C, "PAGE", "https://example.org/cena/")
    C.process(line("alice", "#games", "!cena"), C.empty(), ts=2, talk=True)
    assert said[-1][1].endswith(" https://example.org/cena/")


def test_bridge_and_aliases(said, monkeypatch):
    monkeypatch.setattr(C, "BRIDGE_NICKS", {"RelayBot"})
    monkeypatch.setattr(C, "NICK_ALIASES", {"alice_": "alice"})
    data = C.empty()
    assert C.process(line("RelayBot", "#games", "<bob> !cena roma"), data, ts=1)
    assert C.process(line("alice_", "#games", "!cena milano"), data, ts=2)
    assert set(data["votes"]) == {"bob", "alice"}
    assert not C.process(line("alice", "#other", "!cena napoli"), data, ts=3)


def test_daemon_needs_paths_and_channels(monkeypatch):
    monkeypatch.setattr(C, "LOG", "")
    monkeypatch.setattr(C.sys, "argv", ["cena_counter.py"])
    with pytest.raises(SystemExit, match="CENA_LOG"):
        C.main()
    monkeypatch.setattr(C, "LOG", "/x.log")
    monkeypatch.setattr(C, "STATE", C.Path("/x.json"))
    monkeypatch.setattr(C, "OUT_JSON", C.Path("/y.json"))
    monkeypatch.setattr(C, "POLL_CHANS", set())
    with pytest.raises(SystemExit, match="CENA_CHANS"):
        C.main()
