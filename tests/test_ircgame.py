"""ircgame: parsing del bot.log, tracker di op/voci/modi/presenza, Outbox
col freno e col +c deciso al momento dell'uscita. Niente FIFO vera."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest  # noqa: E402

import ircgame as G  # noqa: E402


def L(s):
    return f"12:00:00 < {s}"


def test_load_nets(monkeypatch, tmp_path):
    monkeypatch.setenv("X_NETS", "main|/a.log|/a.send|#A,#b ; other|/i.log|/i.send|#c")
    n = G.load_nets("X_NETS", "x_state", tmp_path)
    assert n["main"]["chans"] == {"#a", "#b"}
    assert n["main"]["state"] == tmp_path / "x_state.json"
    assert n["other"]["state"] == tmp_path / "x_state.other.json"
    monkeypatch.setattr(G, "MAIN_NET", "other")
    n = G.load_nets("X_NETS", "x_state", tmp_path)
    assert n["main"]["state"] == tmp_path / "x_state.main.json"
    assert n["other"]["state"] == tmp_path / "x_state.json"


def test_load_nets_obbligatoria(monkeypatch, tmp_path):
    monkeypatch.setenv("X_NETS", "")
    with pytest.raises(SystemExit, match="X_NETS is required"):
        G.load_nets("X_NETS", "x", tmp_path)


def test_privmsg_pat():
    m = G.PRIVMSG_PAT.search(L(":alice!~a@host PRIVMSG gamebot :!play 3"))
    assert m["nick"] == "alice" and m["target"] == "gamebot" and m["text"] == "!play 3"
    assert G.PRIVMSG_PAT.search("12:00:00 > PRIVMSG #t :nostra") is None


def test_joined_lines_under_limit():
    lines = G.joined_lines(["x" * 100] * 9)
    assert len(lines) > 1 and all(len(s.encode()) <= G.MAX_LINE for s in lines)


def test_strip_codes():
    assert G.strip_codes("\x02a\x02 \x0304,1b\x03 \x0312c \x0fd\x16e\x1df\x1fg") == "a b c defg"


def test_json_roundtrip(tmp_path):
    p = tmp_path / "s.json"
    assert G.load_json(p, {"x": 1}) == {"x": 1}
    G.save_json(p, {"a": "è"})
    assert G.load_json(p, None) == {"a": "è"}


def test_tracker_names_ops_voices():
    t = G.Tracker()
    t.feed(L(":srv 353 gamebot = #T :gamebot @Op +Voce altro"))
    assert t.feed(L(":srv 366 gamebot #T :End of /NAMES list.")) == ("names", "#t")
    assert t.members["#t"] == {"gamebot", "op", "voce", "altro"}
    assert t.is_op("OP", "#t") and not t.is_op("altro", "#t")
    assert t.voices["#t"] == {"voce"}
    # un NAMES nuovo rifa' la fotografia
    t.feed(L(":srv 353 gamebot = #t :@altro"))
    t.feed(L(":srv 366 gamebot #t :End"))
    assert t.ops["#t"] == {"altro"} and t.members["#t"] == {"altro"}


def test_tracker_presence_events():
    t = G.Tracker()
    t.feed(L(":srv 353 gamebot = #t :@a b"))
    t.feed(L(":srv 366 gamebot #t :End"))
    assert t.feed(L(":c!x@h JOIN :#T")) == ("join", "#t", "c")
    assert "c" in t.members["#t"]
    assert t.feed(L(":a!x@h NICK :A2")) == ("nick", "a", "A2")
    assert t.is_op("a2", "#t") and "a2" in t.members["#t"]
    assert t.feed(L(":b!x@h PART #t :ciao")) == ("part", "#t", "b")
    assert t.feed(L(":A2!x@h KICK #t c :fuori")) == ("kick", "#t", "c")
    assert t.members["#t"] == {"a2"}
    assert t.feed(L(":A2!x@h QUIT :Ping timeout")) == ("quit", None, "A2", False)
    assert not t.is_op("a2", "#t")


def test_tracker_netsplit():
    t = G.Tracker()
    ev = t.feed(L(":x!y@h QUIT :irc.example.net hub.example.net"))
    assert ev == ("quit", None, "x", True)
    assert t.feed(L(":x!y@h QUIT :Quit: a dopo"))[3] is False


def test_tracker_ison():
    t = G.Tracker()
    assert t.feed(L(":srv 303 gamebot :Alfa beta")) == ("ison", {"alfa", "beta"})
    assert t.feed(L(":srv 303 gamebot :")) == ("ison", set())


def test_tracker_modes():
    t = G.Tracker()
    t.feed(L(":srv 324 gamebot #t +ntc"))
    assert t.has_mode("#T", "c")
    t.feed(L(":op!x@h MODE #t -c+l 10"))
    assert not t.has_mode("#t", "c") and t.has_mode("#t", "l")
    t.feed(L(":op!x@h MODE #t +bc *!*@x"))
    assert t.has_mode("#t", "c")
    assert t.feed(L(":srv 404 gamebot #u :Cannot send to channel")) == ("404", "#u")
    assert t.has_mode("#u", "c")


def test_tracker_can_speak():
    t = G.Tracker()
    t.feed(L(":srv 324 gamebot #t +nt"))
    assert t.can_speak("#t", "gamebot")
    t.feed(L(":op!x@h MODE #t +M"))
    assert not t.can_speak("#t", "gamebot")
    t.feed(L(":op!x@h MODE #t +v gamebot"))
    assert t.can_speak("#t", "gamebot")
    t.feed(L(":op!x@h MODE #t -v+m gamebot"))
    assert not t.can_speak("#t", "gamebot")
    t.feed(L(":op!x@h MODE #t +o gamebot"))
    assert t.can_speak("#t", "gamebot")


def test_outbox_rate_limit():
    o = G.Outbox("", "t", G.Tracker(), burst=3, gap=1.0)
    for i in range(5):
        o.say("#t", f"r{i}")
    assert o.flush(now=0) == 1.0 and len(o.sent) == 3
    assert o.flush(now=1) == 1.0 and len(o.sent) == 3
    assert o.flush(now=3.5) is None and len(o.sent) == 5


def test_outbox_strip_decided_at_send_time():
    t = G.Tracker()
    o = G.Outbox("", "t", t)
    o.say("#t", "\x02uno\x02")
    t.feed(L(":op!x@h MODE #t +c"))          # il modo cambia con la riga in coda
    o.say("#t", "\x02due\x02")
    o.say("nick", "\x02query\x02")           # le query non hanno modi
    o.flush(now=0, force=True)
    assert o.sent == [("#t", "uno"), ("#t", "due"), ("nick", "\x02query\x02")]
    t.feed(L(":op!x@h MODE #t -c"))
    o.say("#t", "\x02tre\x02")
    o.flush(now=1, force=True)
    assert o.sent[-1] == ("#t", "\x02tre\x02")


def test_outbox_404_resends_stripped_once():
    t = G.Tracker()
    o = G.Outbox("", "t", t)
    o.say("#t", "\x02bold\x02")
    o.say("#t", "liscia")
    o.flush(now=0, force=True)
    ev = t.feed(L(":srv 404 gamebot #t :Cannot send to channel"))
    assert o.on_404(ev[1], now=1) == 1        # solo la riga con codici
    o.flush(now=1, force=True)
    assert o.sent[-1] == ("#t", "bold")
    # il secondo 404 non ha piu' niente da ripulire: niente loop
    assert o.on_404("#t", now=2) == 0
    # una riga troppo vecchia non si rimanda
    t.feed(L(":op!x@h MODE #t -c"))
    o.say("#t", "\x02vecchia\x02")
    o.flush(now=10, force=True)
    assert o.on_404("#t", now=10 + o.RESEND_S + 1) == 0


def test_can_control_op_or_staff_host(monkeypatch):
    monkeypatch.setattr(G, "CONTROL_SUFFIX", ".example.net")
    t = G.Tracker()
    t.feed("12:00:00 < :srv 353 me = #lobby :@op uno")
    t.feed("12:00:00 < :srv 366 me #lobby :End")
    assert G.can_control(t, "#lobby", "op", "a.b")
    assert not G.can_control(t, "#lobby", "uno", "a.b")
    for host in ("staff.example.net", "X.Helper.Example.Net", "sonic.example.net",
                 "localop.example.net", "void.example.net", "devel.example.net"):
        assert G.can_control(t, "#lobby", "uno", host), host
    for host in ("example.net", "evilexample.net", "staff.example.net.evil.org", ""):
        assert not G.can_control(t, "#lobby", "uno", host), host
    trust = G.parse_trust("alice *.example.org, alice 2001:db8::42 ,alice trusted.example.com")
    assert trust == [("alice", "*.example.org"), ("alice", "2001:db8::42"),
                     ("alice", "trusted.example.com")]
    assert G.can_control(t, "#lobby", "ALICE", "a.example.org", trust)
    assert G.can_control(t, "#lobby", "alice", "2001:db8::42", trust)
    assert not G.can_control(t, "#lobby", "alice", "2001:db8::43", trust)
    assert not G.can_control(t, "#lobby", "uno", "a.example.org", trust)
    assert not G.can_control(t, "#lobby", "alice", "a.example.org")   # senza trust


def test_load_trust_env(monkeypatch):
    monkeypatch.delenv("IRCGAME_TRUST", raising=False)
    assert G.load_trust() == []
    monkeypatch.setenv("IRCGAME_TRUST", "alice *.example.org")
    assert G.load_trust() == [("alice", "*.example.org")]
    monkeypatch.setenv("IRCGAME_TRUST", "solonick")
    with pytest.raises(SystemExit):
        G.load_trust()


def test_load_trust_file(monkeypatch, tmp_path):
    f = tmp_path / "trust"
    f.write_text("# chi comanda\nalice *.example.org\n\nbob 2001:db8::42   # casa\n")
    monkeypatch.setenv("IRCGAME_TRUST", "carol host.example.com")
    monkeypatch.setenv("IRCGAME_TRUST_FILE", str(f))
    assert G.load_trust() == [("carol", "host.example.com"), ("alice", "*.example.org"),
                              ("bob", "2001:db8::42")]
    monkeypatch.delenv("IRCGAME_TRUST")
    assert G.load_trust()[0] == ("alice", "*.example.org")
    monkeypatch.setenv("IRCGAME_TRUST_FILE", str(tmp_path / "manca"))
    with pytest.raises(SystemExit):
        G.load_trust()


def test_staff_suffix_spento(monkeypatch):
    monkeypatch.setattr(G, "CONTROL_SUFFIX", "")
    assert not G.staff_host("staff.example.net")
    assert not G.staff_host("")


def test_nick_aliases(monkeypatch):
    monkeypatch.setenv("X_ALIASES", "alice`afk=alice, Alice_=alice")
    assert G.nick_aliases("X_ALIASES") == {"alice`afk": "alice", "alice_": "alice"}
    monkeypatch.delenv("X_ALIASES")
    assert G.nick_aliases("X_ALIASES") == {}
    monkeypatch.setenv("X_ALIASES", "senzauguale")
    with pytest.raises(SystemExit):
        G.nick_aliases("X_ALIASES")


def test_line_reader_tutte_le_righe_di_una_lettura():
    """Due righe arrivate insieme escono dalla stessa lettura. Con select() +
    readline() la seconda restava nel buffer di Python, che select() non vede,
    fino alla riga successiva (suore 2026-12-19: un `.bang` sparato nello
    stesso secondo del vincitore servito 4 s dopo, «l'hai mancata per 4.0
    secondi»)."""
    r, w = os.pipe()
    t = G.LineReader(r)
    assert t.fileno() == r
    os.write(w, b"a\nb\n")
    assert t.read() == ["a\n", "b\n"]
    # pezzo di riga: aspetta il resto, anche a meta' di un carattere UTF-8
    e = "è".encode()
    os.write(w, b"c " + e[:1])
    assert t.read() == []
    os.write(w, e[1:] + b"\nd")
    assert t.read() == ["c è\n"]
    os.write(w, b"\n")
    assert t.read() == ["d\n"]
    assert not t.eof
    os.close(w)
    assert t.read() == [] and t.eof
    os.close(r)


def test_tail_righe_insieme_dal_file(tmp_path):
    """Tail vero su un file: due righe scritte con una write() sola escono
    entrambe dalla prima lettura dopo select()."""
    import select
    import time
    log = tmp_path / "bot.log"
    log.write_text("")
    t = G.Tail(str(log))
    try:
        got = []
        deadline = time.time() + 10
        # tail -n 0 legge solo cio' che arriva dopo il suo avvio: si riscrive
        # finche' la prima coppia non esce, poi si controlla che esca intera.
        while not got and time.time() < deadline:
            with log.open("a") as f:
                f.write("uno\ndue\n")
            if select.select([t], [], [], 0.5)[0]:
                got = t.read()
        assert got and len(got) % 2 == 0
        assert got[-2:] == ["uno\n", "due\n"]
    finally:
        t.close()
