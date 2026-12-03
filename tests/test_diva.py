import random
from pathlib import Path

import pytest

import diva

ROOT = Path(diva.__file__).parent
DIVE = ["cicciolona.json", "moana.json"]


def test_command_matches_only_the_command():
    pat = diva.command_pat("onorevole")
    assert pat.match("!onorevole")
    assert pat.match("  !Onorevole per favore")
    assert not pat.match("!onorevoli")
    assert not pat.match("dico !onorevole")
    assert diva.command_pat("pozzi").match("!pozzi")


def test_pick_never_repeats_a_recent_line():
    lines = diva.load_lines(ROOT / "cicciolona.json")
    rng, recent, seen = random.Random(1), [], []
    for _ in range(200):
        line = diva.pick(rng, lines, recent)
        assert line not in seen[-diva.RECENT:]
        seen.append(line)
    assert len(recent) == diva.RECENT


@pytest.mark.parametrize("name", DIVE)
def test_lines_fit_one_irc_line(name):
    lines = diva.load_lines(ROOT / name)
    assert len(lines) > diva.RECENT
    assert len(set(lines)) == len(lines)
    assert all(0 < len(line.encode()) < 400 and "\n" not in line for line in lines)


def test_privmsg_pattern_reads_the_bot_log():
    m = diva.PRIVMSG_PAT.search("22:30:01 < :nick!user@host.example PRIVMSG #chan :!onorevole")
    assert (m["nick"], m["target"], m["text"]) == ("nick", "#chan", "!onorevole")
