"""`!list` in NEXT_LIST_CHAN -> one line, NEXT_LIST_LINE, pointing elsewhere.

The bot answers in channel, clean register, throttled per nick (10') and per
channel (60'') so listers cannot make it flood. Only that channel, never a
vote, never during backfill.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import next_counter  # noqa: E402

BEST = ("dio", "madonna", "cristo", "porco", "porca")


def line(nick, chan, text):
    return f"22:02:22 < :{nick}!~u@host.example PRIVMSG {chan} :{text}"


@pytest.fixture
def said(monkeypatch):
    monkeypatch.setattr(next_counter, "POLL_CHANS", {"#dev", "#chat"})
    monkeypatch.setattr(next_counter, "LIST_CHAN", "#dev")
    monkeypatch.setattr(next_counter, "LIST_LINE", "{nick}: il warez sta su #games")
    monkeypatch.setattr(next_counter, "LIST_IGNORE", {"listbot", "gamebot"})
    out = []
    monkeypatch.setattr(next_counter, "say", lambda chan, text: out.append((chan, text)))
    next_counter._list_by_nick.clear()
    next_counter._list_by_chan.clear()
    return out


def run(text, nick="Pippo85", chan="#dev", ts=1000.0, talk=True):
    data = next_counter.empty()
    changed = next_counter.process(line(nick, chan, text), data, ts=ts, talk=talk)
    assert changed is False
    assert data["votes"] == {}


@pytest.mark.parametrize("text", ["!list", "!lista", "!LIST", "! list", "!list  ", "!lista film"])
def test_list_points_elsewhere(said, text):
    run(text)
    assert said == [("#dev", "Pippo85: il warez sta su #games")]


def test_line_is_clean(said):
    run("!list")
    assert not any(b in said[0][1].lower() for b in BEST)


@pytest.mark.parametrize("text", ["!listone", "!sito", "ho fatto !list", "list", "!next"])
def test_other_lines_are_not_list(said, text):
    run(text)
    assert all("#games" not in t for _c, t in said)


def test_only_the_list_channel(said):
    run("!list", chan="#chat")
    run("!list", chan="#games")
    assert said == []


def test_no_line_no_pointer(said, monkeypatch):
    monkeypatch.setattr(next_counter, "LIST_LINE", "")
    run("!list")
    assert said == []


def test_backfill_stays_mute(said):
    run("!list", talk=False)
    assert said == []


def test_bots_ignored(said):
    run("!list", nick="ListBot")
    run("!list", nick="GameBot")
    assert said == []


def test_throttle_per_nick(said):
    run("!list", ts=1000.0)
    run("!lista", ts=1000.0 + next_counter.LIST_CHAN_SEC + 1)
    assert len(said) == 1
    run("!list", ts=1000.0 + next_counter.LIST_NICK_SEC + 1)
    assert len(said) == 2


def test_throttle_per_channel(said):
    run("!list", nick="a", ts=1000.0)
    run("!list", nick="b", ts=1010.0)
    assert [t for _c, t in said] == ["a: il warez sta su #games"]
    run("!list", nick="b", ts=1000.0 + next_counter.LIST_CHAN_SEC + 1)
    assert [t for _c, t in said][-1] == "b: il warez sta su #games"


BALLOT = {"title": "dopo la 1.0", "issues_url": "https://example.org/issues/",
          "options": {"search": [1, "Ricerca"], "voice": [2, "Voce"]},
          "aliases": {"ricerca": "search", "TTS": "voice"}}


def test_ballot_from_file(tmp_path, monkeypatch):
    import json
    f = tmp_path / "ballot.json"
    f.write_text(json.dumps(BALLOT))
    title, url, options, aliases = next_counter.load_ballot(f)
    assert (title, url) == ("dopo la 1.0", "https://example.org/issues/")
    assert options == {"search": (1, "Ricerca"), "voice": (2, "Voce")}
    monkeypatch.setattr(next_counter, "OPTIONS", options)
    monkeypatch.setattr(next_counter, "ALIASES", aliases)
    assert next_counter.resolve("Ricerca") == "search"
    assert next_counter.resolve("tts") == "voice"
    assert next_counter.resolve("nope") is None
    f.write_text(json.dumps(dict(BALLOT, aliases={"x": "fuori"})))
    with pytest.raises(SystemExit, match="aliases outside the ballot"):
        next_counter.load_ballot(f)


def test_daemon_needs_the_ballot(monkeypatch):
    monkeypatch.setattr(next_counter, "OPTIONS", {})
    monkeypatch.setattr(next_counter.sys, "argv", ["next_counter.py"])
    with pytest.raises(SystemExit, match="NEXT_BALLOT"):
        next_counter.main()
