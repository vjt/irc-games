"""Il passo di uscita: mai una riga nostra in coda nella recvQ del server.

Il server e' rifatto qui com'e' in bahamut: ogni messaggio sposta il suo
orologio di 2 + len(params)//120 secondi, e il server legge un messaggio solo
se l'orologio e' meno di 10 s avanti rispetto al suo `now`, che sono secondi
interi."""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ircpace  # noqa: E402


class Clock:
    def __init__(self, t=1000.3):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, d):
        assert d > 0
        self.t += d


class Server:
    """L'orologio anti-flood di bahamut per un client."""

    def __init__(self):
        self.since = 0

    def arrive(self, t, params):
        now = math.floor(t)
        self.since = max(self.since, now)
        parsed_at_once = self.since - now < ircpace.PARSE_WINDOW
        self.since += ircpace.cost(params)
        return parsed_at_once


def test_cost_is_bahamuts():
    assert ircpace.cost("#c :x") == 2
    assert ircpace.cost("#c :" + "x" * 115) == 2      # 119 byte
    assert ircpace.cost("#c :" + "x" * 116) == 3      # 120 byte
    assert ircpace.cost("#c :" + "è" * 60) == 3       # i byte, non i caratteri


def test_a_scene_never_waits_in_the_recvq():
    clock, server = Clock(), Server()
    pacer = ircpace.Pacer("love", clock=clock, sleep=clock.sleep)
    lines = ["#c :" + "x" * n for n in (60, 140, 90, 250, 30, 130, 70, 150,
                                         110, 95, 120, 80, 200)]
    sent = []
    for params in lines:
        pacer.wait(params)
        sent.append(clock.t)
        assert server.arrive(clock.t + 0.2, params)   # 200 ms di viaggio
    # Le prime partono subito, poi il passo e' quello del server.
    assert sent[1] == sent[0]
    assert sent[-1] - sent[0] < sum(ircpace.cost(p) for p in lines)


def test_foreign_lines_move_the_clock_ours_do_not():
    clock = Clock()
    pacer = ircpace.Pacer("love", clock=clock, sleep=clock.sleep)
    pacer.observe("12:00:00 > [love] PRIVMSG #c :ciao")
    assert pacer.delay() == 0 and pacer.since == float("-inf")
    for _ in range(6):
        pacer.observe("12:00:00 > [yt] PRIVMSG #c :un titolo di video")
    pacer.observe("12:00:00 > PONG :irc.example.net")
    assert pacer.delay() > 0
    before = pacer.since
    pacer.observe("12:00:00 < :x!y@z PRIVMSG #c :in entrata, non conta")
    pacer.observe("12:00:00 ! LEAK_BLOCKED SAY #c words")
    assert pacer.since == before


def test_after_foreign_traffic_still_parsed_at_once():
    clock, server = Clock(), Server()
    pacer = ircpace.Pacer("love", clock=clock, sleep=clock.sleep)
    # Un altro sidecar ha appena mandato quattro righe.
    for _ in range(4):
        p = "#c :" + "y" * 100
        assert server.arrive(clock.t, p)
        pacer.observe(f"12:00:00 > [next] PRIVMSG {p}")
    for _ in range(10):
        p = "#c :" + "x" * 150
        pacer.wait(p)
        assert server.arrive(clock.t + 0.9, p)


def test_idle_clock_does_not_bank_credit():
    clock = Clock()
    pacer = ircpace.Pacer("love", clock=clock, sleep=clock.sleep)
    pacer.wait("#c :x")
    clock.t += 3600
    # Un'ora di silenzio non regala una raffica: il conto riparte da now.
    for _ in range(4):
        pacer.wait("#c :x")
    assert pacer.since - clock.t <= ircpace.WINDOW + 2
