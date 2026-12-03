import random

import cicciolona


def test_command_matches_only_onorevole():
    assert cicciolona.COMMAND_PAT.match("!onorevole")
    assert cicciolona.COMMAND_PAT.match("  !Onorevole per favore")
    assert not cicciolona.COMMAND_PAT.match("!onorevoli")
    assert not cicciolona.COMMAND_PAT.match("dico !onorevole")


def test_pick_never_repeats_a_recent_line():
    rng, recent, seen = random.Random(1), [], []
    for _ in range(200):
        line = cicciolona.pick(rng, recent)
        assert line not in seen[-cicciolona.RECENT:]
        seen.append(line)
    assert len(recent) == cicciolona.RECENT


def test_privmsg_pattern_reads_the_bot_log():
    m = cicciolona.PRIVMSG_PAT.search("22:30:01 < :nick!user@host.example PRIVMSG #example :!onorevole")
    assert (m["nick"], m["target"], m["text"]) == ("nick", "#example", "!onorevole")
