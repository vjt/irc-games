"""Invarianti dei guardiani: i bot oppano le persone protette dove sono op e
kickano chi deoppa o kicka una di loro o un bot. L'identita' e' la mask, mai
il nick.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import guardiani as g  # noqa: E402

# Le mask protette delle prove: un dominio intero (alice e i bot), amici con
# user@host esatto, un host con qualunque ident, un sottodominio di bot, IP fissi.
MASKS = {
    "*@*.example.org",
    "bob@bob.example.com", "carol@carol.example.com",
    "_dave@dave.example.com", "erin@erin.example.com",
    "*@solo.example.com",
    "*@*.bots.example.net", "*@*.robots.example.com",
    "*@192.0.2.36", "*@198.51.100.74", "*@203.0.113.75",
}


@pytest.fixture(autouse=True)
def masks(monkeypatch):
    monkeypatch.setattr(g, "MASKS", MASKS)

OWNER = "alice!antani@home.example.org"
BOT = "gamebot!~gamebot@bot.example.org"
EVIL = "pippo!~pippo@evil.example"
FAKE = "alice!~antani@evil.example"
FRIEND_B = "bob!bob@bob.example.com"
FRIEND_C = "carol!carol@carol.example.com"
FRIEND_D = "dave!_dave@dave.example.com"
FRIEND_E = "erin!erin@erin.example.com"


def L(src, rest):
    return f"03:00:00 < :{src} {rest}"


def setup(names="@gamebot pippo"):
    world = g.World()
    guard = g.Guard(world, "fifo")
    for line in [
        L("irc.example", "001 gamebot :Welcome gamebot!~gamebot@bot.example.org"),
        L(BOT, "JOIN #c"),
        L("irc.example", f"353 gamebot = #c :{names}"),
        L("irc.example", "366 gamebot #c :End"),
        L(EVIL, "PRIVMSG #c :ciao"),
    ]:
        g.feed(world, guard, line, None)
    return world, guard


def pong(world, guard, out):
    """The server answers the guard's PING: its PONG is read, then a flush.
    Returns what that read sent, without the PING it answered."""
    pings = [cmd for _, cmd in out if cmd.startswith("RAW:guard PING :")]
    if not pings:
        return [cmd for _, cmd in out]
    token = pings[-1].rsplit(":", 1)[1]
    sent = [cmd for _, cmd in out if not cmd.startswith("RAW:guard PING :")]
    more = []
    g.feed(world, guard, L("irc.example", f"PONG irc.example :{token}"), more)
    guard.flush(more)
    return sent + pong(world, guard, more)


def run(world, guard, line):
    """One line read alone, and the PONG of any PING it sent."""
    out = []
    g.feed(world, guard, line, out)
    guard.flush(out)
    return pong(world, guard, out)


def burst(world, guard, lines):
    """Lines read together from the log: one flush at the end, as in main()."""
    out = []
    for line in lines:
        g.feed(world, guard, line, out)
    guard.flush(out)
    return pong(world, guard, out)


def read(world, guard, lines):
    """Lines read together, the PONG still on its way: what went out."""
    out = []
    for line in lines:
        g.feed(world, guard, line, out)
    guard.flush(out)
    return [cmd for _, cmd in out]


def test_ops_alice_on_join():
    w, gd = setup()
    assert run(w, gd, L(OWNER, "JOIN #c")) == ["RAW:guard MODE #c +o alice"]


def test_impostor_nick_is_not_alice():
    w, gd = setup()
    assert run(w, gd, L(FAKE, "JOIN #c")) == []


def test_no_op_without_ops():
    w, gd = setup(names="gamebot pippo")
    assert run(w, gd, L(OWNER, "JOIN #c")) == []


def test_deop_alice_kicks_and_reops():
    w, gd = setup()
    run(w, gd, L(OWNER, "JOIN #c"))
    run(w, gd, L(BOT, "MODE #c +o alice"))
    out = run(w, gd, L(EVIL, "MODE #c -o alice"))
    assert out[0].startswith("RAW:guard KICK #c pippo :ao?!")
    assert out[1] == "RAW:guard MODE #c +o alice"


def test_mode_args_are_walked():
    w, gd = setup()
    run(w, gd, L(OWNER, "JOIN #c"))
    run(w, gd, L(BOT, "MODE #c +o alice"))
    out = run(w, gd, L(EVIL, "MODE #c +b-o *!*@x alice"))
    assert any(c.startswith("RAW:guard KICK #c pippo") for c in out)


def test_alice_deops_himself_stays_deopped():
    w, gd = setup()
    run(w, gd, L(OWNER, "JOIN #c"))
    run(w, gd, L(BOT, "MODE #c +o alice"))
    assert run(w, gd, L(OWNER, "MODE #c -o alice")) == []


def test_kick_of_alice_is_punished():
    w, gd = setup()
    run(w, gd, L(OWNER, "JOIN #c"))
    out = run(w, gd, L(EVIL, "KICK #c alice :fuori"))
    assert len(out) == 1 and out[0].startswith("RAW:guard KICK #c pippo :")


def test_alice_kicking_a_guardian_is_fine():
    w, gd = setup(names="@gamebot @quizbot")
    g.feed(w, gd, L("quizbot!~quiz@quiz.example.org", "PRIVMSG #c :x"), None)
    run(w, gd, L(OWNER, "JOIN #c"))
    assert run(w, gd, L(OWNER, "KICK #c quizbot :vai")) == []


def test_kick_of_partner_is_punished():
    w, gd = setup(names="@gamebot @quizbot pippo")
    g.feed(w, gd, L("quizbot!~quiz@quiz.example.org", "PRIVMSG #c :x"), None)
    out = run(w, gd, L(EVIL, "KICK #c quizbot :via"))
    assert out and out[0].startswith("RAW:guard KICK #c pippo")


def test_getting_ops_ops_alice_already_there():
    w, gd = setup(names="gamebot pippo")
    run(w, gd, L(OWNER, "JOIN #c"))
    assert run(w, gd, L(EVIL, "MODE #c +o gamebot")) == ["RAW:guard MODE #c +o alice"]


def test_nick_change_keeps_identity():
    w, gd = setup()
    run(w, gd, L(OWNER, "JOIN #c"))
    run(w, gd, L(BOT, "MODE #c +o alice"))
    run(w, gd, L(OWNER, "NICK alice`zZz"))
    out = run(w, gd, L(EVIL, "MODE #c -o alice`zZz"))
    assert out[-1] == "RAW:guard MODE #c +o alice`zZz"


def test_server_mode_is_not_punished():
    w, gd = setup()
    run(w, gd, L(OWNER, "JOIN #c"))
    run(w, gd, L(BOT, "MODE #c +o alice"))
    assert run(w, gd, L("irc.example", "MODE #c -o alice")) == []


# Bitch mode (dopo il takeover di un canale): op dati da fuori
# a gente di fuori si riprendono, insieme all'op di chi li ha dati.

def bitch_setup(monkeypatch, names="@gamebot @pippo tizio caio sempronio"):
    monkeypatch.setattr(g, "BITCH", {"#c"})
    return setup(names=names)


def test_bitch_foreign_op_reverted_opper_deopped_and_kicked(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    out = run(w, gd, L(EVIL, "MODE #c +o tizio"))
    assert out[0] == "RAW:guard MODE #c -oo tizio pippo"
    assert out[1].startswith("RAW:guard KICK #c pippo :ao?!")
    assert len(out) == 2


def test_bitch_inert_off_list(monkeypatch):
    monkeypatch.setattr(g, "BITCH", {"#altro"})
    w, gd = setup(names="@gamebot @pippo tizio")
    assert run(w, gd, L(EVIL, "MODE #c +o tizio")) == []


def test_bitch_inert_without_ops(monkeypatch):
    w, gd = bitch_setup(monkeypatch, names="gamebot @pippo tizio")
    assert run(w, gd, L(EVIL, "MODE #c +o tizio")) == []


def test_bitch_outsider_opped_by_alice_is_reverted_alice_untouched(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    run(w, gd, L(OWNER, "JOIN #c"))
    run(w, gd, L(BOT, "MODE #c +o alice"))
    assert run(w, gd, L(OWNER, "MODE #c +o tizio")) == ["RAW:guard MODE #c -o tizio"]


def test_bitch_outsider_opped_by_friend_is_reverted_friend_untouched(monkeypatch):
    w, gd = bitch_setup(monkeypatch, names="@gamebot @bob tizio")
    g.feed(w, gd, L(FRIEND_B, "PRIVMSG #c :x"), None)
    assert run(w, gd, L(FRIEND_B, "MODE #c +o tizio")) == ["RAW:guard MODE #c -o tizio"]


def test_bitch_friend_opping_friend_stays(monkeypatch):
    w, gd = bitch_setup(monkeypatch, names="@gamebot @bob dave")
    g.feed(w, gd, L(FRIEND_B, "PRIVMSG #c :x"), None)
    g.feed(w, gd, L(FRIEND_D, "PRIVMSG #c :x"), None)
    assert run(w, gd, L(FRIEND_B, "MODE #c +o dave")) == []


def test_friends_are_opped_on_join():
    for src in (FRIEND_B, FRIEND_C, FRIEND_D, FRIEND_E):
        w, gd = setup()
        nick = src.partition("!")[0]
        assert run(w, gd, L(src, "JOIN #c")) == [f"RAW:guard MODE #c +o {nick}"]


def test_friend_from_another_host_is_an_outsider():
    w, gd = setup()
    assert run(w, gd, L("bob!~bob@2001-db8-2fa.example", "JOIN #c")) == []


def test_any_ident_under_a_protected_domain():
    # `*@*.example.org`: whatever ident the client sends.
    w, gd = setup()
    assert run(w, gd, L("alice!other@home.example.org", "JOIN #c")) == [
        "RAW:guard MODE #c +o alice"]


def test_masks_not_listed_are_outsiders():
    # Hosts and IPv6 addresses that are not (or no longer) in the list.
    for src in ("OldBotA!bot@lotto.example",
                "OldBotB!botto@2001:db8:4ab:fe00:0:0:0:1",
                "OldBotC!bot@2001:db8:206:df00:0:1111:2222:3333"):
        w, gd = setup()
        assert run(w, gd, L(src, "JOIN #c")) == []


def test_any_ident_but_only_that_host():
    w, gd = setup()
    assert run(w, gd, L("x!~whoever@solo.example.com", "JOIN #c")) == [
        "RAW:guard MODE #c +o x"]
    for src in ("x!y@evil.solo.example.com", "x!y@example.com"):
        w, gd = setup()
        assert run(w, gd, L(src, "JOIN #c")) == []


def test_bots_any_ident_under_their_domain():
    w, gd = setup()
    assert run(w, gd, L("Samus!~samus@ceres.bots.example.net", "JOIN #c")) == [
        "RAW:guard MODE #c +o Samus"]
    for src in ("x!y@bots.example.net", "x!y@evilbots.example.net"):
        w, gd = setup()
        assert run(w, gd, L(src, "JOIN #c")) == []


def test_bots_on_fixed_ips():
    for src in ("BotA!~a@192.0.2.36", "BotB!~b@198.51.100.74",
                "BotC!~c@203.0.113.75"):
        w, gd = setup()
        nick = src.split("!")[0]
        assert run(w, gd, L(src, "JOIN #c")) == [f"RAW:guard MODE #c +o {nick}"]
    w, gd = setup()
    assert run(w, gd, L("x!y@192.0.2.37", "JOIN #c")) == []


def test_any_ident_under_another_domain():
    w, gd = setup()
    assert run(w, gd, L("RoboX!~robox@il.figlio.del.robots.example.com",
                        "JOIN #c")) == ["RAW:guard MODE #c +o RoboX"]
    for src in ("x!y@robots.example.com", "x!y@evilrobots.example.com"):
        w, gd = setup()
        assert run(w, gd, L(src, "JOIN #c")) == []


def test_domain_lookalikes_are_outsiders():
    for src in ("alice!other@evilexample.org",
                "alice!other@home.example.org.evil.example"):
        w, gd = setup()
        assert run(w, gd, L(src, "JOIN #c")) == []


def test_bitch_outsider_opping_alice_keeps_alice_loses_own_op(monkeypatch):
    # An outsider holding @ on a bitch channel should not have it, whatever
    # he does with it.
    w, gd = bitch_setup(monkeypatch)
    run(w, gd, L(OWNER, "JOIN #c"))
    assert run(w, gd, L(EVIL, "MODE #c +o alice")) == ["RAW:guard MODE #c -o pippo"]


def test_bitch_server_op_reverted(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    assert run(w, gd, L("irc.example", "MODE #c +o tizio")) == ["RAW:guard MODE #c -o tizio"]


def test_bitch_server_op_of_alice_stays(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    run(w, gd, L(OWNER, "JOIN #c"))
    assert run(w, gd, L("irc.example", "MODE #c +o alice")) == []


def test_bitch_batches_three_per_line(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    out = run(w, gd, L(EVIL, "MODE #c +ooo tizio caio sempronio"))
    assert out[:2] == ["RAW:guard MODE #c -ooo tizio caio sempronio",
                       "RAW:guard MODE #c -o pippo"]
    assert out[2].startswith("RAW:guard KICK #c pippo :")


def test_bitch_r_edit_reverted(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    out = run(w, gd, L(EVIL, "MODE #c -R+R *!*@buono *!*@cattivo"))
    assert out == ["RAW:guard MODE #c -o pippo",
                   "RAW:guard MODE #c +R *!*@buono", "RAW:guard MODE #c -R *!*@cattivo"]


def test_bitch_r_edit_by_alice_stays(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    run(w, gd, L(OWNER, "JOIN #c"))
    assert run(w, gd, L(OWNER, "MODE #c +R *!*@amico")) == []


def test_bitch_guardian_own_deop_does_not_loop(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    run(w, gd, L(EVIL, "MODE #c +o tizio"))
    assert run(w, gd, L(BOT, "MODE #c -oo tizio pippo")) == []


# Mask fresche: un nick visto solo nel NAMES non porta con se'
# la mask di chi lo usava prima; la WHO al join la rimpara.

IMPOSTOR_B = "bob!~bob@evil.example"


def rejoin(w, gd, names):
    """The bot reconnects and finds `names` in #c; returns what it sends."""
    out = []
    for line in [
        L("irc.example", "001 gamebot :Welcome"),
        L(BOT, "JOIN #c"),
        L("irc.example", f"353 gamebot = #c :{names}"),
        L("irc.example", "366 gamebot #c :End"),
    ]:
        o = []
        g.feed(w, gd, line, o)
        out += [cmd for _, cmd in o]
    return out


def who(nick, mask, flags="H"):
    user, _, host = mask.partition("@")
    return L("irc.example", f"352 gamebot #c {user} {host} irc.example {nick} {flags} :0 x")


def test_rejoin_asks_who_and_trusts_nobody_from_names():
    w, gd = setup()
    run(w, gd, L(FRIEND_B, "JOIN #c"))
    run(w, gd, L(FRIEND_B, "QUIT :bye"))
    # Someone else holds the nick "bob" when the bot comes back.
    assert rejoin(w, gd, "@gamebot bob") == ["RAW:guard WHO #c"]
    assert not w.trusted("bob")


def test_who_reply_decides_trust():
    w, gd = setup()
    run(w, gd, L(FRIEND_B, "JOIN #c"))
    rejoin(w, gd, "@gamebot bob")
    run(w, gd, who("bob", "~bob@evil.example"))
    assert run(w, gd, L("irc.example", "315 gamebot #c :End")) == []
    run(w, gd, who("bob", "bob@bob.example.com"))
    assert run(w, gd, L("irc.example", "315 gamebot #c :End")) == ["RAW:guard MODE #c +o bob"]


def test_names_keeps_masks_of_nicks_seen_all_along():
    w, gd = setup(names="@gamebot")
    run(w, gd, L(FRIEND_B, "JOIN #c"))
    g.feed(w, gd, L("irc.example", "353 gamebot = #c :@gamebot bob"), None)
    assert w.trusted("bob")


def test_impostor_on_names_not_opped_by_bitch_either(monkeypatch):
    w, gd = bitch_setup(monkeypatch, names="@gamebot")
    run(w, gd, L(FRIEND_B, "JOIN #c"))
    run(w, gd, L(FRIEND_B, "QUIT :bye"))
    rejoin(w, gd, "@gamebot bob pippo")
    out = run(w, gd, L(EVIL, "MODE #c +o bob"))
    assert out[0] == "RAW:guard MODE #c -oo bob pippo"


# Op trovati gia' li': nei canali bitch, dopo la WHO, chi non e' protetto lo perde.

def test_bitch_sweep_after_who(monkeypatch):
    w, gd = bitch_setup(monkeypatch, names="@gamebot")
    rejoin(w, gd, "@gamebot @bob @pippo @caio alice")
    for nick, mask, flags in [("gamebot", "~gamebot@bot.example.org", "H@"),
                              ("bob", "bob@bob.example.com", "H@"),
                              ("pippo", "~pippo@evil.example", "H@"),
                              ("caio", "~caio@altro.example", "G@"),
                              ("alice", "antani@home.example.org", "H")]:
        run(w, gd, who(nick, mask, flags))
    out = run(w, gd, L("irc.example", "315 gamebot #c :End"))
    assert sorted(out) == sorted(["RAW:guard MODE #c +o alice", "RAW:guard MODE #c -oo pippo caio"])


def test_no_sweep_off_bitch():
    w, gd = setup(names="@gamebot")
    rejoin(w, gd, "@gamebot @pippo")
    run(w, gd, who("pippo", "~pippo@evil.example", "H@"))
    assert run(w, gd, L("irc.example", "315 gamebot #c :End")) == []


# Modi che chiudono fuori i guardiani: chi non e' protetto non li mette.

def test_bitch_ban_on_guardian_reverted_actor_out(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    out = run(w, gd, L(EVIL, "MODE #c +b *!*gamebot@*.example.org"))
    assert out[0] == "RAW:guard MODE #c -o pippo"
    assert "RAW:guard MODE #c -b *!*gamebot@*.example.org" in out
    assert out[-1].startswith("RAW:guard KICK #c pippo :")


def test_bitch_ban_on_alice_gone_from_channel_reverted(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    run(w, gd, L(OWNER, "JOIN #c"))
    run(w, gd, L(EVIL, "KICK #c alice :via"))
    out = run(w, gd, L(EVIL, "MODE #c +b alice!*@*"))
    assert "RAW:guard MODE #c -b alice!*@*" in out


def test_bitch_ban_glob_is_irc_not_fnmatch(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    # [ is a literal in IRC masks, not a character class.
    out = run(w, gd, L(EVIL, "MODE #c +b [A]mbrogio!*@*"))
    assert not any("-b" in c for c in out)


def test_bitch_ban_on_outsider_stays_but_actor_deopped(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    assert run(w, gd, L(EVIL, "MODE #c +b *!*@altro.example")) == ["RAW:guard MODE #c -o pippo"]


def test_bitch_lockout_modes_reverted(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    out = run(w, gd, L(EVIL, "MODE #c +ikl segreto 2"))
    assert out[0] == "RAW:guard MODE #c -o pippo"
    assert set(out[1:-1]) == {"RAW:guard MODE #c -i", "RAW:guard MODE #c -k segreto",
                              "RAW:guard MODE #c -l"}
    assert out[-1].startswith("RAW:guard KICK #c pippo :")


def test_bitch_lockout_by_friend_stays(monkeypatch):
    w, gd = bitch_setup(monkeypatch, names="@gamebot @bob")
    g.feed(w, gd, L(FRIEND_B, "PRIVMSG #c :x"), None)
    assert run(w, gd, L(FRIEND_B, "MODE #c +ik chiave")) == []


def test_bitch_deop_of_alice_kicks_once(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    run(w, gd, L(OWNER, "JOIN #c"))
    run(w, gd, L(BOT, "MODE #c +o alice"))
    out = run(w, gd, L(EVIL, "MODE #c -o alice"))
    assert sum(c.startswith("RAW:guard KICK") for c in out) == 1
    assert "RAW:guard MODE #c -o pippo" in out and "RAW:guard MODE #c +o alice" in out


def test_masks_file_adds_to_env(tmp_path, monkeypatch):
    f = tmp_path / "masks"
    f.write_text("# chi\n*@*.example.org\n\nbob@bob.example.com  # amico\n")
    monkeypatch.setenv("GUARD_MASKS", "~carol@carol.example.com")
    monkeypatch.setenv("GUARD_MASKS_FILE", str(f))
    assert g.load_masks() == {"carol@carol.example.com", "*@*.example.org",
                              "bob@bob.example.com"}
    monkeypatch.delenv("GUARD_MASKS")
    monkeypatch.delenv("GUARD_MASKS_FILE")
    assert g.load_masks() == set()


def test_main_needs_logs_fifos_and_masks(monkeypatch):
    monkeypatch.setattr(g, "LOGS", [""])
    with pytest.raises(SystemExit, match="GUARD_LOG"):
        g.main()
    monkeypatch.setattr(g, "LOGS", ["/x.log"])
    monkeypatch.delenv("GUARD_FIFO", raising=False)
    with pytest.raises(SystemExit, match="GUARD_FIFO"):
        g.main()
    monkeypatch.setenv("GUARD_FIFO", "")
    monkeypatch.setattr(g, "MASKS", set())
    with pytest.raises(SystemExit, match="GUARD_MASKS"):
        g.main()


# Netjoin: dopo uno split il server rimanda tutti i JOIN insieme, poi ridà lui gli op.
# Ogni JOIN oppa solo chi entra, e gli op di una raffica escono a tre per riga.

def test_join_ops_only_the_joiner():
    w, gd = setup()
    assert run(w, gd, L(OWNER, "JOIN #c")) == ["RAW:guard MODE #c +o alice"]
    # alice is not opped yet: bob's join must not op her again.
    assert run(w, gd, L(FRIEND_B, "JOIN #c")) == ["RAW:guard MODE #c +o bob"]


def test_netjoin_ops_batched_once_each():
    w, gd = setup()
    out = burst(w, gd, [L(s, "JOIN #c") for s in (OWNER, FRIEND_B, FRIEND_C, FRIEND_D)])
    assert out == ["RAW:guard MODE #c +ooo alice bob carol", "RAW:guard MODE #c +o dave"]


def test_netjoin_server_reop_drops_pending():
    w, gd = setup()
    out = burst(w, gd, [L(s, "JOIN #c") for s in (OWNER, FRIEND_B, FRIEND_C)]
                + [L("irc.example", "MODE #c +oo alice bob")])
    assert out == ["RAW:guard MODE #c +o carol"]


def test_netjoin_quit_drops_pending():
    w, gd = setup()
    out = burst(w, gd, [L(OWNER, "JOIN #c"), L(FRIEND_B, "JOIN #c"), L(OWNER, "QUIT :split")])
    assert out == ["RAW:guard MODE #c +o bob"]


def test_netjoin_nick_change_keeps_pending():
    w, gd = setup()
    out = burst(w, gd, [L(OWNER, "JOIN #c"), L(OWNER, "NICK alice2")])
    assert out == ["RAW:guard MODE #c +o alice2"]


def test_replay_sends_nothing():
    w, gd = setup()
    g.feed(w, gd, L(OWNER, "JOIN #c"), None)
    out = []
    gd.flush(out)
    assert out == []


# A netjoin split across the log's reads (2026-12-21 16:57): the server's own
# re-op lands after the guard has seen the JOIN. Ops wait for the PONG.

def test_join_waits_for_the_pong():
    w, gd = setup()
    assert read(w, gd, [L(OWNER, "JOIN #c")]) == ["RAW:guard PING :guard1"]
    assert read(w, gd, [L("irc.example", "PONG irc.example :guard1")]) == \
        ["RAW:guard MODE #c +o alice"]


def test_netjoin_reop_in_a_later_read_is_not_repeated():
    w, gd = setup()
    assert read(w, gd, [L(OWNER, "JOIN #c")]) == ["RAW:guard PING :guard1"]
    assert read(w, gd, [L("irc.example", "MODE #c +o alice")]) == []
    assert read(w, gd, [L("irc.example", "PONG irc.example :guard1")]) == []


def test_one_ping_in_flight_batches_later_joins():
    w, gd = setup()
    assert read(w, gd, [L(OWNER, "JOIN #c")]) == ["RAW:guard PING :guard1"]
    assert read(w, gd, [L(FRIEND_B, "JOIN #c")]) == []
    assert read(w, gd, [L("irc.example", "PONG irc.example :guard1")]) == \
        ["RAW:guard MODE #c +oo alice bob"]


def test_join_after_the_pong_gets_its_own_ping():
    w, gd = setup()
    read(w, gd, [L(OWNER, "JOIN #c")])
    out = read(w, gd, [L("irc.example", "PONG irc.example :guard1"),
                       L(FRIEND_B, "JOIN #c")])
    assert out == ["RAW:guard MODE #c +o alice", "RAW:guard PING :guard2"]
    assert read(w, gd, [L("irc.example", "PONG irc.example :guard2")]) == \
        ["RAW:guard MODE #c +o bob"]


def test_someone_elses_pong_releases_nothing():
    w, gd = setup()
    read(w, gd, [L(OWNER, "JOIN #c")])
    assert read(w, gd, [L("irc.example", "PONG irc.example :irc.example")]) == []
    assert read(w, gd, [L("irc.example", "PONG irc.example :guard1")]) == \
        ["RAW:guard MODE #c +o alice"]


def test_reconnect_drops_the_ping_in_flight():
    w, gd = setup()
    read(w, gd, [L(OWNER, "JOIN #c")])
    g.feed(w, gd, L("irc.example", "001 gamebot :Welcome"), [])
    assert gd.sync is None and gd.pending == {}


# With GUARD_FIRST=1 the defence jumps the bot's queue (claude-ircbot FIRST);
# the re-ops stay RAW, behind it.

def test_defence_goes_first_when_the_bots_have_it(monkeypatch):
    monkeypatch.setattr(g, "DEFEND", "FIRST")
    w, gd = setup()
    run(w, gd, L(OWNER, "JOIN #c"))
    run(w, gd, L(BOT, "MODE #c +o alice"))
    out = run(w, gd, L(EVIL, "MODE #c -o alice"))
    assert out[0].startswith("FIRST:guard KICK #c pippo :ao?!")
    assert out[1] == "RAW:guard MODE #c +o alice"
