"""Invarianti dei guardiani (vjt 2026-11-05): gamebot e Mike oppano vjt dove
sono op e kickano chi deoppa o kicka vjt o loro. L'identita' e' la mask, mai
il nick.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import guardiani as g  # noqa: E402

VJT = "vjt!user@example.org"
AMB = "gamebot!user@example.org"
EVIL = "pippo!~pippo@evil.example"
FAKE = "vjt!~antani@evil.example"
TOM = "tom!user@example.org"
player = "player!user@example.org"
GOSUB = "gosub!user@example.org"
SARAH = "player!user@example.org"


def L(src, rest):
    return f"03:00:00 < :{src} {rest}"


def setup(names="@gamebot pippo"):
    world = g.World()
    guard = g.Guard(world, "fifo")
    for line in [
        L("irc.example", "001 gamebot :Welcome gamebot!user@example.org"),
        L(AMB, "JOIN #c"),
        L("irc.example", f"353 gamebot = #c :{names}"),
        L("irc.example", "366 gamebot #c :End"),
        L(EVIL, "PRIVMSG #c :ciao"),
    ]:
        g.feed(world, guard, line, None)
    return world, guard


def run(world, guard, line):
    out = []
    g.feed(world, guard, line, out)
    return [cmd for _, cmd in out]


def test_ops_vjt_on_join():
    w, gd = setup()
    assert run(w, gd, L(VJT, "JOIN #c")) == ["RAW:guard MODE #c +o vjt"]


def test_impostor_nick_is_not_vjt():
    w, gd = setup()
    assert run(w, gd, L(FAKE, "JOIN #c")) == []


def test_no_op_without_ops():
    w, gd = setup(names="gamebot pippo")
    assert run(w, gd, L(VJT, "JOIN #c")) == []


def test_deop_vjt_kicks_and_reops():
    w, gd = setup()
    run(w, gd, L(VJT, "JOIN #c"))
    run(w, gd, L(AMB, "MODE #c +o vjt"))
    out = run(w, gd, L(EVIL, "MODE #c -o vjt"))
    assert out[0].startswith("RAW:guard KICK #c pippo :ao?!")
    assert out[1] == "RAW:guard MODE #c +o vjt"


def test_mode_args_are_walked():
    w, gd = setup()
    run(w, gd, L(VJT, "JOIN #c"))
    run(w, gd, L(AMB, "MODE #c +o vjt"))
    out = run(w, gd, L(EVIL, "MODE #c +b-o *!*@x vjt"))
    assert any(c.startswith("RAW:guard KICK #c pippo") for c in out)


def test_vjt_deops_himself_stays_deopped():
    w, gd = setup()
    run(w, gd, L(VJT, "JOIN #c"))
    run(w, gd, L(AMB, "MODE #c +o vjt"))
    assert run(w, gd, L(VJT, "MODE #c -o vjt")) == []


def test_kick_of_vjt_is_punished():
    w, gd = setup()
    run(w, gd, L(VJT, "JOIN #c"))
    out = run(w, gd, L(EVIL, "KICK #c vjt :fuori"))
    assert len(out) == 1 and out[0].startswith("RAW:guard KICK #c pippo :")


def test_vjt_kicking_a_guardian_is_fine():
    w, gd = setup(names="@gamebot @gamebot")
    g.feed(w, gd, L("gamebot!user@example.org", "PRIVMSG #c :x"), None)
    run(w, gd, L(VJT, "JOIN #c"))
    assert run(w, gd, L(VJT, "KICK #c gamebot :vai")) == []


def test_kick_of_partner_is_punished():
    w, gd = setup(names="@gamebot @gamebot pippo")
    g.feed(w, gd, L("gamebot!user@example.org", "PRIVMSG #c :x"), None)
    out = run(w, gd, L(EVIL, "KICK #c gamebot :via"))
    assert out and out[0].startswith("RAW:guard KICK #c pippo")


def test_getting_ops_ops_vjt_already_there():
    w, gd = setup(names="gamebot pippo")
    run(w, gd, L(VJT, "JOIN #c"))
    assert run(w, gd, L(EVIL, "MODE #c +o gamebot")) == ["RAW:guard MODE #c +o vjt"]


def test_nick_change_keeps_identity():
    w, gd = setup()
    run(w, gd, L(VJT, "JOIN #c"))
    run(w, gd, L(AMB, "MODE #c +o vjt"))
    run(w, gd, L(VJT, "NICK vjt`zZz"))
    out = run(w, gd, L(EVIL, "MODE #c -o vjt`zZz"))
    assert out[-1] == "RAW:guard MODE #c +o vjt`zZz"


def test_server_mode_is_not_punished():
    w, gd = setup()
    run(w, gd, L(VJT, "JOIN #c"))
    run(w, gd, L(AMB, "MODE #c +o vjt"))
    assert run(w, gd, L("irc.example", "MODE #c -o vjt")) == []


# Bitch mode (vjt 2026-11-09, dopo il takeover di #example): op dati da fuori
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


def test_bitch_outsider_opped_by_vjt_is_reverted_vjt_untouched(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    run(w, gd, L(VJT, "JOIN #c"))
    run(w, gd, L(AMB, "MODE #c +o vjt"))
    assert run(w, gd, L(VJT, "MODE #c +o tizio")) == ["RAW:guard MODE #c -o tizio"]


def test_bitch_outsider_opped_by_friend_is_reverted_friend_untouched(monkeypatch):
    w, gd = bitch_setup(monkeypatch, names="@gamebot @tom tizio")
    g.feed(w, gd, L(TOM, "PRIVMSG #c :x"), None)
    assert run(w, gd, L(TOM, "MODE #c +o tizio")) == ["RAW:guard MODE #c -o tizio"]


def test_bitch_friend_opping_friend_stays(monkeypatch):
    w, gd = bitch_setup(monkeypatch, names="@gamebot @tom gosub")
    g.feed(w, gd, L(TOM, "PRIVMSG #c :x"), None)
    g.feed(w, gd, L(GOSUB, "PRIVMSG #c :x"), None)
    assert run(w, gd, L(TOM, "MODE #c +o gosub")) == []


def test_friends_are_opped_on_join():
    for src in (TOM, player, GOSUB, SARAH):
        w, gd = setup()
        nick = src.partition("!")[0]
        assert run(w, gd, L(src, "JOIN #c")) == [f"RAW:guard MODE #c +o {nick}"]


def test_friend_from_another_host_is_an_outsider():
    w, gd = setup()
    assert run(w, gd, L("tom!~tom@2001-db8-2.example", "JOIN #c")) == []


def test_vjt_any_ident_under_grappa_chat():
    # vjt 2026-11-20: auth = *@*.example.org, whatever ident grappa sends.
    w, gd = setup()
    assert run(w, gd, L("vjt!user@example.org", "JOIN #c")) == [
        "RAW:guard MODE #c +o vjt"]


def test_player_bots_are_outsiders():
    # vjt 2026-12-08: VanBasten, Rijkaard and Re out of the trust.
    for src in ("VanBasten!user@example.org",
                "Rijkaard!botto@2001:db8::2",
                "Re!bot@2001:db8::3"):
        w, gd = setup()
        assert run(w, gd, L(src, "JOIN #c")) == []


def test_player_any_ident_but_only_that_host():
    w, gd = setup()
    assert run(w, gd, L("x!user@example.org", "JOIN #c")) == [
        "RAW:guard MODE #c +o x"]
    for src in ("x!user@example.org", "x!user@example.org"):
        w, gd = setup()
        assert run(w, gd, L(src, "JOIN #c")) == []


def test_lucy_bots_any_ident_under_example_info():
    w, gd = setup()
    assert run(w, gd, L("Samus!user@example.org", "JOIN #c")) == [
        "RAW:guard MODE #c +o Samus"]
    for src in ("x!user@example.org", "x!y@evilexample.org"):
        w, gd = setup()
        assert run(w, gd, L(src, "JOIN #c")) == []


def test_lucy_bots_on_fixed_ips():
    for src in ("BelloFiGo!~FiGo@192.0.2.10", "DanPeterson!~dan@192.0.2.11",
                "GerryScotti!~gerry@192.0.2.12"):
        w, gd = setup()
        nick = src.split("!")[0]
        assert run(w, gd, L(src, "JOIN #c")) == [f"RAW:guard MODE #c +o {nick}"]
    w, gd = setup()
    assert run(w, gd, L("x!y@192.0.2.10", "JOIN #c")) == []


def test_gamebot_any_ident_under_diomaiale_com():
    w, gd = setup()
    assert run(w, gd, L("gamebot!user@example.org",
                        "JOIN #c")) == ["RAW:guard MODE #c +o gamebot"]
    for src in ("x!user@example.org", "x!y@evilexample.org"):
        w, gd = setup()
        assert run(w, gd, L(src, "JOIN #c")) == []


def test_grappa_chat_lookalikes_are_outsiders():
    for src in ("vjt!disagio@evilexample.org",
                "vjt!user@example.org.evil.example"):
        w, gd = setup()
        assert run(w, gd, L(src, "JOIN #c")) == []


def test_bitch_outsider_opping_vjt_keeps_vjt_loses_own_op(monkeypatch):
    # An outsider holding @ on a bitch channel should not have it, whatever
    # he does with it.
    w, gd = bitch_setup(monkeypatch)
    run(w, gd, L(VJT, "JOIN #c"))
    assert run(w, gd, L(EVIL, "MODE #c +o vjt")) == ["RAW:guard MODE #c -o pippo"]


def test_bitch_server_op_reverted(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    assert run(w, gd, L("irc.example", "MODE #c +o tizio")) == ["RAW:guard MODE #c -o tizio"]


def test_bitch_server_op_of_vjt_stays(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    run(w, gd, L(VJT, "JOIN #c"))
    assert run(w, gd, L("irc.example", "MODE #c +o vjt")) == []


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


def test_bitch_r_edit_by_vjt_stays(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    run(w, gd, L(VJT, "JOIN #c"))
    assert run(w, gd, L(VJT, "MODE #c +R *!*@amico")) == []


def test_bitch_guardian_own_deop_does_not_loop(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    run(w, gd, L(EVIL, "MODE #c +o tizio"))
    assert run(w, gd, L(AMB, "MODE #c -oo tizio pippo")) == []


# Mask fresche (vjt 2026-12-08): un nick visto solo nel NAMES non porta con se'
# la mask di chi lo usava prima; la WHO al join la rimpara.

IMPOSTOR_TOM = "tom!~tom@evil.example"


def rejoin(w, gd, names):
    """The bot reconnects and finds `names` in #c; returns what it sends."""
    out = []
    for line in [
        L("irc.example", "001 gamebot :Welcome"),
        L(AMB, "JOIN #c"),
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
    run(w, gd, L(TOM, "JOIN #c"))
    run(w, gd, L(TOM, "QUIT :bye"))
    # Someone else holds the nick "tom" when the bot comes back.
    assert rejoin(w, gd, "@gamebot tom") == ["RAW:guard WHO #c"]
    assert not w.trusted("tom")


def test_who_reply_decides_trust():
    w, gd = setup()
    run(w, gd, L(TOM, "JOIN #c"))
    rejoin(w, gd, "@gamebot tom")
    run(w, gd, who("tom", "~tom@evil.example"))
    assert run(w, gd, L("irc.example", "315 gamebot #c :End")) == []
    run(w, gd, who("tom", "user@example.org"))
    assert run(w, gd, L("irc.example", "315 gamebot #c :End")) == ["RAW:guard MODE #c +o tom"]


def test_names_keeps_masks_of_nicks_seen_all_along():
    w, gd = setup(names="@gamebot")
    run(w, gd, L(TOM, "JOIN #c"))
    g.feed(w, gd, L("irc.example", "353 gamebot = #c :@gamebot tom"), None)
    assert w.trusted("tom")


def test_impostor_on_names_not_opped_by_bitch_either(monkeypatch):
    w, gd = bitch_setup(monkeypatch, names="@gamebot")
    run(w, gd, L(TOM, "JOIN #c"))
    run(w, gd, L(TOM, "QUIT :bye"))
    rejoin(w, gd, "@gamebot tom pippo")
    out = run(w, gd, L(EVIL, "MODE #c +o tom"))
    assert out[0] == "RAW:guard MODE #c -oo tom pippo"


# Op trovati gia' li': nei canali bitch, dopo la WHO, chi non e' protetto lo perde.

def test_bitch_sweep_after_who(monkeypatch):
    w, gd = bitch_setup(monkeypatch, names="@gamebot")
    rejoin(w, gd, "@gamebot @tom @pippo @caio vjt")
    for nick, mask, flags in [("gamebot", "user@example.org", "H@"),
                              ("tom", "user@example.org", "H@"),
                              ("pippo", "~pippo@evil.example", "H@"),
                              ("caio", "~caio@altro.example", "G@"),
                              ("vjt", "user@example.org", "H")]:
        run(w, gd, who(nick, mask, flags))
    out = run(w, gd, L("irc.example", "315 gamebot #c :End"))
    assert sorted(out) == sorted(["RAW:guard MODE #c +o vjt", "RAW:guard MODE #c -oo pippo caio"])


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


def test_bitch_ban_on_vjt_gone_from_channel_reverted(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    run(w, gd, L(VJT, "JOIN #c"))
    run(w, gd, L(EVIL, "KICK #c vjt :via"))
    out = run(w, gd, L(EVIL, "MODE #c +b vjt!*@*"))
    assert "RAW:guard MODE #c -b vjt!*@*" in out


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
    w, gd = bitch_setup(monkeypatch, names="@gamebot @tom")
    g.feed(w, gd, L(TOM, "PRIVMSG #c :x"), None)
    assert run(w, gd, L(TOM, "MODE #c +ik chiave")) == []


def test_bitch_deop_of_vjt_kicks_once(monkeypatch):
    w, gd = bitch_setup(monkeypatch)
    run(w, gd, L(VJT, "JOIN #c"))
    run(w, gd, L(AMB, "MODE #c +o vjt"))
    out = run(w, gd, L(EVIL, "MODE #c -o vjt"))
    assert sum(c.startswith("RAW:guard KICK") for c in out) == 1
    assert "RAW:guard MODE #c -o pippo" in out and "RAW:guard MODE #c +o vjt" in out
