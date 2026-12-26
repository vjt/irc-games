"""Invarianti del !love, rifatto su quello di un bot IRC piu' vecchio.

Il comportamento di riferimento e' quello misurato sullo scrollback di un
canale: target = prima parola dopo il comando, `!love` nudo = silenzio, una
riga sola con mittente e target sostituiti, comando case-insensitive.
"""
import os
import random
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import love  # noqa: E402

CHANS = {"#chat", "#games"}


def line(nick, chan, text):
    return f"12:00:00 < :{nick}!~id@host.example PRIVMSG {chan} :{text}"


def fresh(seed=1, cooldown=2):
    return love.Love(rng=random.Random(seed), cooldown=cooldown, chans=CHANS)


def test_every_phrase_renders_with_the_target():
    # Ogni template deve formattare (niente graffe spaiate) e nominare il
    # target; il mittente puo' mancare, il vecchio bot ne aveva uno cosi'.
    for p in love.PHRASES:
        out = love.render(p, "Carol", "dave")
        assert "{" not in out and "}" not in out, p
        assert "dave" in out, p
    tools_from = sum("{from}" in p for p in love.CLASSIC_PHRASES)
    assert tools_from == len(love.CLASSIC_PHRASES) - 1, tools_from
    # le nuove portano sempre entrambi
    for p in love.NEW_PHRASES:
        assert "{from}" in p and "{to}" in p, p


def test_pools_are_distinct_and_sized():
    assert len(love.CLASSIC_PHRASES) == len(set(love.CLASSIC_PHRASES)) == 41
    assert len(set(love.NEW_PHRASES)) == len(love.NEW_PHRASES) >= 40
    assert not set(love.CLASSIC_PHRASES) & set(love.NEW_PHRASES)


def test_target_is_the_first_word():
    assert love.target_of("!love inverno nucleare") == "inverno"
    assert love.target_of("!love dave nudo") == "dave"
    assert love.target_of("!love |Pippo| ") == "|Pippo|"
    assert love.target_of("!LOVE bob") == "bob"
    assert love.target_of("  !love  Pl|ut0") == "Pl|ut0"


def test_not_the_command():
    for t in ("!love", "!love   ", "!lovely dave", "ciao !love dave",
              "love dave", "!lov dave"):
        assert love.target_of(t) is None, t


def test_target_sanitized_and_capped():
    assert love.target_of("!love da\x02ve") == "dave"
    assert love.target_of("!love \x034,20\x0313,37\x0300,00") is None
    assert love.target_of("!love \x0304dave\x03") == "dave"
    assert love.target_of("!love \x04ff0000,00ff00dave") == "dave"
    assert len(love.target_of("!love " + "x" * 500)) == love.TARGET_MAX


def test_handle_answers_in_the_same_channel_with_both_nicks():
    lv = fresh()
    seen = set()
    for i in range(200):
        out = lv.handle(line("erin", "#games", "!love dave"), now=i * 10)
        assert out, i
        chan, text = out
        assert chan == "#games"
        assert "dave" in text
        seen.add(text)
    # estrazione davvero casuale: in 200 colpi escono tante frasi diverse
    assert len(seen) > 50, len(seen)


def test_other_channels_and_lines_are_ignored():
    lv = fresh()
    assert lv.handle(line("erin", "#dev", "!love dave"), now=0) is None
    assert lv.handle(line("erin", "#chat", "!love"), now=0) is None
    assert lv.handle(line("erin", "#chat", "ti amo dave"), now=0) is None
    assert lv.handle("12:00:00 > PRIVMSG #chat :!love dave", now=0) is None
    # il canale si confronta senza badare al case
    assert lv.handle(line("erin", "#CHAT", "!love dave"), now=0)


def test_cooldown_is_per_channel():
    lv = fresh(cooldown=2)
    assert lv.handle(line("a", "#chat", "!love b"), now=100)
    assert lv.handle(line("a", "#chat", "!love b"), now=101) is None
    assert lv.handle(line("a", "#games", "!love b"), now=101)
    # Il vecchio bot rispondeva a colpi distanti 3 s: il cooldown deve lasciarli passare
    assert lv.handle(line("a", "#chat", "!love b"), now=103)


def test_no_immediate_repeat_in_a_channel():
    lv = fresh(cooldown=0)
    prev = None
    for i in range(500):
        _, text = lv.handle(line("a", "#chat", "!love b"), now=i)
        assert text != prev, (i, text)
        prev = text


def test_self_love_and_braces_in_nick():
    lv = fresh(cooldown=0)
    _, text = lv.handle(line("frank", "#chat", "!love frank"), now=0)
    assert "frank" in text
    _, text = lv.handle(line("x", "#chat", "!love {to}{from}"), now=1)
    assert "{to}{from}" in text


def test_no_control_bytes_reach_the_fifo():
    # Le frasi non portano colori ne' a capo: una riga, una PRIVMSG.
    bad = re.compile(r"[\x00-\x1f\x7f]")
    for pool in love.POOLS.values():
        for p in pool:
            assert not bad.search(p), repr(p)


def test_slap_and_pernacchio_pools_render_with_both_nicks():
    # !slap e !pernacchio: pool proprio, target sempre nominato, niente
    # doppioni, niente frasi prese in prestito. Le /me non dicono piu' chi le
    # manda: il comando sta una riga sopra.
    for cmd in ("slap", "pernacchio", "sculaccia"):
        pool = love.POOLS[cmd]
        assert len(pool) == len(set(pool)) >= 20, cmd
        assert not set(pool) & set(love.PHRASES), cmd
        for p in pool:
            assert "{to}" in p, p
            assert p.startswith("/me ") != ("{from}" in p), p
            out = love.render(p, "bob", "alice")
            assert "{" not in out and "}" not in out, p


def test_parse_knows_the_three_commands():
    assert love.parse("!slap dave nudo") == ("slap", "dave")
    assert love.parse("!PERNACCHIO alice") == ("pernacchio", "alice")
    assert love.parse("!love bob") == ("love", "bob")
    for t in ("!slap", "!pernacchio  ", "!slapped dave", "!pernacchione alice",
              "ciao !slap dave"):
        assert love.parse(t) is None, t


def test_each_command_draws_from_its_own_pool():
    lv = fresh(cooldown=0)
    for i, cmd in enumerate(("slap", "pernacchio", "love") * 30):
        _, text = lv.handle(line("bob", "#games", f"!{cmd} alice"), now=i)
        assert text in {love.render(p, "bob", "alice")
                        for p in love.POOLS[cmd]}, (cmd, text)


def test_cooldown_is_shared_across_commands():
    # Un canale, un cooldown: alternare i comandi non aggira l'anti-flood.
    lv = fresh(cooldown=2)
    assert lv.handle(line("a", "#games", "!love b"), now=100)
    assert lv.handle(line("a", "#games", "!slap b"), now=101) is None
    assert lv.handle(line("a", "#games", "!pernacchio b"), now=101) is None
    assert lv.handle(line("a", "#games", "!pernacchio b"), now=102)


if __name__ == "__main__":
    test_every_phrase_renders_with_the_target()
    print("ok: ogni frase si formatta e nomina il target")
    test_pools_are_distinct_and_sized()
    print("ok: 41 frasi classiche + nuove, nessun doppione")
    test_target_is_the_first_word()
    print("ok: target = prima parola, comando case-insensitive")
    test_not_the_command()
    print("ok: !love nudo, !lovely e menzioni in mezzo alla riga -> niente")
    test_target_sanitized_and_capped()
    print("ok: target ripulito e tagliato")
    test_handle_answers_in_the_same_channel_with_both_nicks()
    print("ok: risposta nello stesso canale, estrazione varia")
    test_other_channels_and_lines_are_ignored()
    print("ok: canali fuori lista e righe non-comando ignorate")
    test_cooldown_is_per_channel()
    print("ok: cooldown per canale, i 3 s del vecchio bot passano")
    test_no_immediate_repeat_in_a_channel()
    print("ok: mai la stessa frase due volte di fila nello stesso canale")
    test_self_love_and_braces_in_nick()
    print("ok: autoamore e graffe nel nick")
    test_no_control_bytes_reach_the_fifo()
    print("ok: niente byte di controllo nelle frasi")
    test_slap_and_pernacchio_pools_render_with_both_nicks()
    print("ok: !slap e !pernacchio, pool propri e completi")
    test_parse_knows_the_three_commands()
    print("ok: parse riconosce i tre comandi e basta")
    test_each_command_draws_from_its_own_pool()
    print("ok: ogni comando pesca dal suo pool")
    test_cooldown_is_shared_across_commands()
    print("ok: cooldown condiviso fra i comandi")
    print("\nTUTTO VERDE, porco dio")


def test_pernacchio_aliases():
    for alias in ("!pernacchia alice", "!prrr alice", "!PRRR alice"):
        assert love.parse(alias) == ("pernacchio", "alice")
    assert love.parse("!prrrr alice") is None


def test_slap_is_an_action_and_nicks_are_bold():
    # !slap esce come CTCP ACTION, i nick in grassetto.
    for p in love.POOLS["slap"]:
        assert p.startswith("/me "), p
    out = love.render("{from} -> {to}", "bob", "alice")
    assert out == "\x02bob\x02 -> \x02alice\x02"


def test_sculaccia_is_a_ctcp_action_pool():
    # !sculaccia: every phrase is a /me, like !slap.
    assert love.parse("!sculaccia alice") == ("sculaccia", "alice")
    assert all(p.startswith("/me ") for p in love.POOLS["sculaccia"])


def test_the_bot_never_targets_itself():
    # `!sculaccia <bot>` bounces on the sender.
    lv = fresh()
    for i, cmd in enumerate(("slap", "pernacchio", "sculaccia", "love")):
        _, text = lv.handle(line("alice", "#games", f"!{cmd} GAMEBOT"), now=i * 10)
        assert "gamebot" not in text and "GAMEBOT" not in text
        assert "alice" in text


def test_skip_turns_commands_off_per_channel():
    # where another bot does !love/!slap, keep the rest.
    skip = love.parse_skip("#Quiz:love,slap; #x:love")
    assert skip == {"#quiz": {"love", "slap"}, "#x": {"love"}}
    lv = love.Love(rng=random.Random(1), cooldown=0,
                   chans={"#quiz", "#lobby"}, skip=skip)
    assert lv.handle(line("a", "#quiz", "!love b"), now=0) is None
    assert lv.handle(line("a", "#quiz", "!slap b"), now=1) is None
    assert lv.handle(line("a", "#quiz", "!prrr b"), now=2)
    assert lv.handle(line("a", "#quiz", "!sculaccia b"), now=3)
    assert lv.handle(line("a", "#lobby", "!love b"), now=4)


def test_doccia_and_sessualizza_are_action_pools():
    # !sessua is the short alias.
    assert love.parse("!doccia erin") == ("doccia", "erin")
    assert love.parse("!sessua erin") == ("sessua", "erin")
    assert love.parse("!sessualizza erin") == ("sessua", "erin")
    for cmd in ("doccia", "sessua"):
        assert all(p.startswith("/me ") and "{to}" in p and "{from}" not in p
                   for p in love.POOLS[cmd])


def test_deck_says_the_whole_pool_before_repeating():
    # «sempre le stesse frasi». One deck per
    # (channel, command): N calls say N different lines, then it reshuffles.
    for cmd, pool in love.POOLS.items():
        # !disagio vive solo su #misc; gli altri comandi girano anche li'.
        lv = love.Love(rng=random.Random(1), cooldown=0, chans={"#misc"})
        seen = [lv.handle(line("a", "#misc", f"!{cmd} b"), now=i)[1]
                for i in range(len(pool))]
        assert len(set(seen)) == len(pool), cmd
        nxt = lv.handle(line("a", "#misc", f"!{cmd} b"), now=len(pool))[1]
        assert nxt != seen[-1], cmd


def test_decks_are_per_command():
    # A !slap in the middle does not burn cards of the !sessua deck.
    lv = fresh(cooldown=0)
    pool = love.POOLS["sessua"]
    seen = []
    for i in range(len(pool)):
        seen.append(lv.handle(line("a", "#chat", "!sessua b"), now=2 * i)[1])
        lv.handle(line("a", "#chat", "!slap b"), now=2 * i + 1)
    assert len(set(seen)) == len(pool)


def test_the_round_survives_a_restart(tmp_path):
    # The RAM deck reshuffled at a reboot and four lines came back. A
    # restart keeps the round.
    state = tmp_path / "love.json"
    pool = love.POOLS["disagio"]
    seen = []
    for i in range(len(pool)):
        # A new process every few lines, each one reading the same state.
        if i % 7 == 0:
            lv = love.Love(rng=random.Random(i), cooldown=0,
                           chans={"#misc"}, state=state)
        seen.append(lv.handle(line("a", "#misc", "!disagio b"), now=i)[1])
    assert len(set(seen)) == len(pool)
    lv = love.Love(rng=random.Random(0), cooldown=0, chans={"#misc"},
                   state=state)
    assert lv.handle(line("a", "#misc", "!disagio b"), now=0)[1] != seen[-1]


def test_a_broken_state_is_a_fresh_round(tmp_path):
    state = tmp_path / "love.json"
    for junk in ("", "[]", '{"said": 3}', "{"):
        state.write_text(junk)
        lv = love.Love(cooldown=0, chans={"#misc"}, state=state)
        assert lv.handle(line("a", "#misc", "!disagio b"), now=0)


def test_every_pool_has_at_least_100_lines():
    # almeno 100 frasi ognuno.
    for cmd, pool in love.POOLS.items():
        assert len(set(pool)) == len(pool) >= 100, (cmd, len(pool))


def test_prot_pool_and_aliases():
    # !prot, il bot narra chi scorreggia su chi.
    pool = love.POOLS["prot"]
    assert len(pool) == len(set(pool)) == 100
    assert not set(pool) & set(love.PERNACCHIO_PHRASES)
    for p in pool:
        assert "{from}" in p and "{to}" in p and not p.startswith("/me "), p
        out = love.render(p, "bob", "alice")
        assert "{" not in out and "}" not in out, p
    for alias in ("!prot alice", "!scorreggia alice", "!PRAAAT alice", "!peto alice", "!brap alice"):
        assert love.parse(alias) == ("prot", "alice"), alias
    for t in ("!prot", "!protesta alice", "!petone alice"):
        assert love.parse(t) is None, t


def test_vomito_pool_and_alias():
    # !vomito / !vomita.
    pool = love.POOLS["vomito"]
    assert len(pool) == len(set(pool)) == 100
    for p in pool:
        assert "{from}" in p and "{to}" in p and not p.startswith("/me "), p
        out = love.render(p, "ivan", "alice")
        assert "{" not in out and "}" not in out, p
    for t in ("!vomito alice", "!VOMITA alice"):
        assert love.parse(t) == ("vomito", "alice"), t
    for t in ("!vomito", "!vomitare alice"):
        assert love.parse(t) is None, t


PLAIN = re.compile(r"\x03\d\d|[\x02\x0f]")


def test_gay_pool_is_a_rainbow_with_the_nick_whole():
    # !gay: ogni frase nomina il target e basta, e nei colori resta leggibile.
    pool = love.POOLS["gay"]
    for p in pool:
        assert "{to}" in p and "{from}" not in p and not p.startswith("/me "), p
        out = love.rainbow(p, "9ivan,5")
        assert PLAIN.sub("", out) == p.format(to="9ivan,5", bot=love.BOT_NICK), p
        assert "\x029ivan,5\x02" in out and out.endswith("\x0f"), p
        # dopo il colore una virgola e una cifra sarebbero lo sfondo
        assert not re.search(r"\x03\d\d,\d", out), p
        assert "{" not in out and "}" not in out, p
    everything = love.rainbow("una riga lunga quanto basta", "x")
    assert {c for c in love.STRIPES if f"\x03{c}" in everything} == set(love.STRIPES)


def test_gay_line_fits_in_one_message():
    # 512 byte con prefisso e canale: oltre, l'ircd taglia l'arcobaleno a meta'.
    prefix = ":" + "n" * 30 + "!~" + "u" * 10 + "@" + "h" * 63
    for p in love.POOLS["gay"]:
        raw = f"{prefix} PRIVMSG #{'c' * 31} :{love.rainbow(p, 'n' * 30)}\r\n"
        assert len(raw.encode()) <= 512, (len(raw.encode()), p)


def test_gay_bare_targets_the_caller():
    assert love.parse("!gay") == ("gay", None)
    assert love.parse("!GAY erin pure") == ("gay", "erin")
    for t in ("!gayo erin", "ciao !gay"):
        assert love.parse(t) is None, t
    lv = love.Love(rng=random.Random(1), cooldown=0, chans={"#misc"})
    _, text = lv.handle(line("alice", "#misc", "!gay"), now=0)
    assert "\x02alice\x02" in text and "\x03" in text
    _, text = lv.handle(line("alice", "#misc", "!gay erin"), now=1)
    assert "\x02erin\x02" in text and "alice" not in text


def test_disagio_pool():
    # un centinaio di frasi disagiate.
    # Solo il disagiato in scena: col !disagio nudo mittente e target coincidono.
    pool = love.POOLS["disagio"]
    assert len(pool) == len(set(pool)) >= 100
    for p in pool:
        assert "{to}" in p and "{from}" not in p and not p.startswith("/me "), p
        out = love.render(p, "alice", "erin")
        assert "{" not in out and "}" not in out, p


def test_disagio_bare_targets_the_caller():
    # «con !disagio il target è chi manda il comando».
    assert love.parse("!disagio") == ("disagio", None)
    assert love.parse("!DISAGIO   ") == ("disagio", None)
    assert love.parse("!disagio erin pure") == ("disagio", "erin")
    for t in ("!disagiato erin", "ciao !disagio"):
        assert love.parse(t) is None, t
    lv = love.Love(rng=random.Random(1), cooldown=0, chans={"#misc"})
    _, text = lv.handle(line("alice", "#misc", "!disagio"), now=0)
    assert "\x02alice\x02" in text
    _, text = lv.handle(line("alice", "#misc", "!disagio erin"), now=1)
    assert "\x02erin\x02" in text and "alice" not in text


def test_disagio_only_on_disagio():
    # LOVE_ONLY confina !disagio a #misc: gli altri canali tacciono,
    # e gli altri comandi restano dove sono.
    lv = love.Love(rng=random.Random(1), cooldown=0,
                   chans={"#misc", "#quiz", "#games"},
                   only=love.parse_skip("disagio:#misc"))
    assert lv.handle(line("a", "#quiz", "!disagio b"), now=0) is None
    assert lv.handle(line("a", "#games", "!disagio"), now=1) is None
    assert lv.handle(line("a", "#quiz", "!prrr b"), now=2)
    assert lv.handle(line("a", "#MISC", "!disagio b"), now=3)


def test_bare_stays_silent_for_the_others():
    for cmd in ("love", "slap", "pernacchio", "prot", "vomito"):
        assert love.parse(f"!{cmd}") is None, cmd


# --- disagio on join: chi joina si becca il disagio, occhio al join flood ---

ONJOIN_CHANS = {"#misc", "#games", "#chat"}


def join(nick, chan, colon=False):
    return f"12:00:00 < :{nick}!~id@host.example JOIN {':' if colon else ''}{chan}"


def door(**kw):
    # only={} lascia passare il disagio anche su #games: qui si prova l'ingresso.
    kw.setdefault("cooldown", 0)
    kw.setdefault("onjoin", {"#misc", "#games"})
    kw.setdefault("only", {})
    return love.Love(rng=random.Random(1), chans=ONJOIN_CHANS,
                     join_skip={"quizbot", "otherbot"}, **kw)


# Le righe del «troppo disagio» come escono, col nick del bot al posto di {bot}.
TROPPO = [p.format(bot=love.BOT_NICK) for p in love.TROPPO_DISAGIO]


def disagio_for(nick):
    return {love.render(p, nick, nick) for p in love.POOLS["disagio"]}


def test_join_both_shapes_get_a_disagio_aimed_at_the_newcomer():
    lv = door()
    chan, text = lv.handle(join("erin", "#misc"), now=0)
    assert chan == "#misc" and text in disagio_for("erin")
    chan, text = lv.handle(join("Dave", "#MISC", colon=True), now=10)
    assert chan == "#MISC" and text in disagio_for("Dave")


def test_never_the_bot_itself_nor_the_skip_list():
    lv = door()
    for t, nick in enumerate(("gamebot", "quizbot-123",
                              "OTHERBOT", "otherbot_")):
        assert lv.handle(join(nick, "#misc"), now=t * 10) is None, nick
    # Il bot stesso, anche col suffisso della collisione di bot.py.
    for t, nick in enumerate(("gamebot", "GAMEBOT", "gamebot-991", "gamebot_")):
        lv = door()
        assert lv.handle(join(nick, "#misc", colon=True), now=t) is None, nick
    # Un prefisso non e' un suffisso: gamebotone e' un umano.
    assert door().handle(join("gamebotone", "#misc"), now=0)


def test_own_join_with_collision_suffix_opens_the_quiet_minute():
    # bot.py prende `Nick-NNN` su un 433.
    lv = door()
    own = "12:00:00 < :gamebot-991!~gamebot@bot.example.net JOIN :#misc"
    assert lv.handle(own, now=0) is None
    assert lv.handle(join("erin", "#misc"), now=30) is None
    assert lv.handle(join("bob", "#games"), now=30)  # l'altro canale non tace
    _, text = lv.handle(join("erin", "#misc"), now=61)
    assert text in disagio_for("erin")


def test_one_per_nick_per_channel_every_half_hour():
    lv = door()
    assert lv.handle(join("erin", "#misc"), now=0)
    assert lv.handle(join("erin", "#misc"), now=100) is None
    assert lv.handle(join("ERIN", "#misc"), now=1799) is None
    assert lv.handle(join("erin", "#games"), now=200)  # per canale
    assert lv.handle(join("Erin", "#misc"), now=1800)
    assert love.JOIN_EVERY == 1800 or "LOVE_JOIN_EVERY" in os.environ


def test_three_a_minute_per_channel():
    lv = door()
    outs = [lv.handle(join(f"n{i}", "#misc"), now=i * 11) for i in range(5)]
    assert [o is not None for o in outs] == [True, True, True, False, False]
    assert lv.handle(join("n9", "#games"), now=50)  # l'altro canale ha i suoi 3
    assert lv.handle(join("n5", "#misc"), now=61)  # quello delle 0 e' uscito


def test_burst_says_troppo_disagio_once_then_silence():
    lv = door()
    outs = [lv.handle(join(f"n{i}", "#misc"), now=i) for i in range(5)]
    assert all(outs[i][1] in disagio_for(f"n{i}") for i in range(3))
    assert outs[3] is None  # tre al minuto
    assert outs[4] == ("#misc", outs[4][1]) and outs[4][1] in TROPPO
    # Dentro i 120 s: silenzio, anche una seconda raffica.
    for i in range(5, 15):
        assert lv.handle(join(f"m{i}", "#misc"), now=i) is None, i
    # L'ultima raffica (t=14) ha allungato il silenzio fino a 134.
    assert lv.handle(join("late", "#misc"), now=130) is None
    assert lv.handle(join("calm", "#misc"), now=140)
    # L'altro canale non tace.
    assert lv.handle(join("x", "#games"), now=20)


def test_second_burst_within_ten_minutes_has_no_troppo():
    lv = door()
    outs = [lv.handle(join(f"a{i}", "#misc"), now=i) for i in range(5)]
    assert outs[4][1] in TROPPO
    # Raffica dopo il silenzio ma entro 10 minuti: nessun «troppo disagio».
    outs = [lv.handle(join(f"b{i}", "#misc"), now=300 + i) for i in range(10)]
    assert not any(o and o[1] in love.TROPPO_DISAGIO for o in outs)
    assert all(o is None for o in outs[4:])
    # Passati i 10 minuti la riga torna.
    outs = [lv.handle(join(f"c{i}", "#misc"), now=700 + i) for i in range(5)]
    assert outs[4][1] in TROPPO


def test_netsplit_comeback_is_not_an_arrival():
    lv = door()
    lv.handle("12:00:00 < :erin!~id@host QUIT :irc.example.net hub.example.net", now=0)
    lv.handle("12:00:00 < :bob!~id@host QUIT :Quit: vado a casa.", now=0)
    lv.handle("12:00:00 < :eve!~id@host QUIT :Ping timeout: 240 seconds", now=0)
    assert lv.handle(join("erin", "#misc"), now=100) is None
    assert lv.handle(join("bob", "#misc"), now=110)
    assert lv.handle(join("eve", "#misc"), now=120)


def test_join_outside_onjoin_channels_is_ignored():
    lv = door()
    assert lv.handle(join("erin", "#chat"), now=0) is None   # in chans, non in onjoin
    lv = door(onjoin={"#misc", "#dev"})
    assert lv.handle(join("erin", "#dev"), now=0) is None   # in onjoin, non in chans
    # Senza LOVE_ONJOIN non saluta nessuno.
    assert love.Love(rng=random.Random(1), cooldown=0, chans=ONJOIN_CHANS,
                     onjoin=set()).handle(join("erin", "#misc"), now=0) is None
    # LOVE_ONLY vale anche qui: !disagio confinato a #misc, #games tace.
    lv = door(only={"disagio": {"#misc"}})
    assert lv.handle(join("erin", "#games"), now=0) is None
    assert lv.handle(join("erin", "#misc"), now=10)
    # E LOVE_SKIP.
    lv = door(skip={"#misc": {"disagio"}})
    assert lv.handle(join("erin", "#misc"), now=0) is None


def test_onjoin_shares_deck_and_cooldown_with_the_command():
    lv = door(cooldown=2)
    assert lv.handle(join("erin", "#misc"), now=100)
    assert lv.handle(line("a", "#misc", "!disagio"), now=101) is None  # cooldown
    assert lv.handle(line("a", "#misc", "!disagio"), now=102)
    assert lv.handle(join("bob", "#misc"), now=103) is None            # cooldown
    # Stesso giro: comandi e ingressi pescano dallo stesso mazzo.
    lv = door()
    pool = love.POOLS["disagio"]
    seen = []
    for i in range(len(pool)):
        if i % 3 == 0:
            text = lv.handle(join(f"n{i}", "#misc"), now=i * 30)[1]
            text = text.replace(f"\x02n{i}\x02", "\x02a\x02")
        else:
            text = lv.handle(line("a", "#misc", "!disagio"), now=i * 30)[1]
        seen.append(text)
    assert len(set(seen)) == len(pool)


def test_privmsg_commands_unchanged_by_onjoin():
    lv = door()
    # Una PRIVMSG che contiene una riga di JOIN non e' un ingresso.
    assert lv.handle(line("erin", "#misc", "< :x!y@z JOIN #misc"), now=0) is None
    assert lv.handle(line("erin", "#misc", "x 12:00:00 < :x!y@z JOIN :#misc"), now=1) is None
    _, text = lv.handle(line("alice", "#games", "!love erin"), now=2)
    assert text in {love.render(p, "alice", "erin") for p in love.PHRASES}
    _, text = lv.handle(line("alice", "#games", "!slap GAMEBOT"), now=3)
    assert "alice" in text and "GAMEBOT" not in text
    # Le righe in uscita del bot non sono ingressi.
    assert lv.handle("12:00:00 > JOIN #misc", now=4) is None


def test_troppo_disagio_pool():
    pool = love.TROPPO_DISAGIO
    assert 5 <= len(pool) == len(set(pool)) <= 8
    bad = re.compile(r"[\x00-\x1f\x7f{}]")
    for p in TROPPO:
        assert not bad.search(p) and not p.startswith("/me "), p
    assert any(love.BOT_NICK in p for p in TROPPO)
    assert "troppo" not in love.POOLS and love.parse("!troppo erin") is None


def test_daemon_needs_log_fifo_and_channels(monkeypatch):
    import pytest
    monkeypatch.setattr(love, "LOG", "")
    with pytest.raises(SystemExit, match="LOVE_LOG"):
        love.daemon()
    monkeypatch.setattr(love, "LOG", "/x.log")
    monkeypatch.setattr(love, "FIFO", None)
    with pytest.raises(SystemExit, match="LOVE_FIFO"):
        love.daemon()
    monkeypatch.setattr(love, "FIFO", "")
    monkeypatch.setattr(love, "CHANNELS", set())
    with pytest.raises(SystemExit, match="LOVE_CHANS"):
        love.daemon()


# ------------------------------------------------------------------ presepe
def presepe_love(seed=1, cooldown=600, **kw):
    return love.Love(rng=random.Random(seed), cooldown=2, chans=CHANS,
                     presepe_cooldown=cooldown, **kw)


def test_presepe_is_a_scene_and_a_greeting_for_the_target():
    import presepe
    lv = presepe_love()
    chan, lines = lv.handle(line("erin", "#games", "!presepe dave"), now=0)
    assert chan == "#games" and isinstance(lines, list)
    assert len(lines) == presepe.ART_H + 1
    assert "\x02dave\x02" in lines[-1] and "erin" not in lines[-1]
    # nudo: gli auguri vanno a chi l'ha chiesto; al bot: tornano indietro
    lv = presepe_love()
    assert "\x02erin\x02" in lv.handle(line("erin", "#games", "!presepe"), now=0)[1][-1]
    lv = presepe_love()
    out = lv.handle(line("erin", "#games", f"!PRESEPE {love.BOT_NICK}"), now=0)
    assert "\x02erin\x02" in out[1][-1]


def test_presepe_never_names_a_spared_nick():
    # puntato su un risparmiato: gli auguri vanno a chi l'ha chiesto
    lv = presepe_love(presepe_spare=["dave"])
    chan, lines = lv.handle(line("erin", "#games", "!presepe dave_"), now=0)
    assert "\x02erin\x02" in lines[-1] and "dave" not in "".join(lines).lower()
    # chiesto da un risparmiato: niente, e il cooldown resta libero
    lv = presepe_love(presepe_spare=["dave"])
    assert lv.handle(line("Dave-123", "#games", "!presepe erin"), now=0) is None
    assert lv.handle(line("erin", "#games", "!presepe"), now=1) is not None


def test_presepe_is_deterministic_under_a_seeded_rng():
    a = presepe_love(7).handle(line("erin", "#games", "!presepe"), now=0)
    b = presepe_love(7).handle(line("erin", "#games", "!presepe"), now=0)
    c = presepe_love(8).handle(line("erin", "#games", "!presepe"), now=0)
    assert a == b and a != c


def test_presepe_cooldown_says_it_once_then_silence():
    import presepe
    lv = presepe_love(cooldown=600)
    assert isinstance(lv.handle(line("a", "#games", "!presepe"), now=0)[1], list)
    # dentro il cooldown: una riga sola, che dice quanto manca
    chan, text = lv.handle(line("b", "#games", "!presepe"), now=60)
    assert isinstance(text, str) and "9 minuti" in text
    assert any(text == c.format(fra="9 minuti") for c in presepe.CHIUSO)
    # poi niente, per quanti presepi chiedano
    for t in (70, 200, 599):
        assert lv.handle(line("c", "#games", "!presepe"), now=t) is None
    # gli altri comandi non sono toccati
    assert lv.handle(line("c", "#games", "!love d"), now=300)
    # passato il cooldown, un presepe nuovo, e il giro ricomincia
    assert isinstance(lv.handle(line("a", "#games", "!presepe"), now=600)[1], list)
    assert isinstance(lv.handle(line("a", "#games", "!presepe"), now=605)[1], str)


def test_presepe_cooldown_is_per_channel():
    lv = presepe_love()
    assert isinstance(lv.handle(line("a", "#games", "!presepe"), now=0)[1], list)
    assert isinstance(lv.handle(line("a", "#chat", "!presepe"), now=1)[1], list)


def test_presepe_greetings_go_round_the_deck():
    import presepe
    lv = presepe_love(cooldown=0)
    seen = {lv.handle(line("a", "#games", "!presepe b"), now=i * 10)[1][-1]
            for i in range(len(presepe.AUGURI))}
    assert len(seen) == len(presepe.AUGURI)


def test_presepe_obeys_only_and_skip():
    lv = presepe_love(only=love.parse_skip("presepe:#chat"))
    assert lv.handle(line("a", "#games", "!presepe"), now=0) is None
    assert lv.handle(line("a", "#chat", "!presepe"), now=0)
    lv = presepe_love(skip=love.parse_skip("#chat:presepe"))
    assert lv.handle(line("a", "#chat", "!presepe"), now=0) is None


def test_wire_params_for_the_flood_clock():
    assert love.params("#c", "ciao") == "#c :ciao"
    assert love.params("#c", "/me schiaffeggia x") == "#c :\x01ACTION schiaffeggia x\x01"
    assert love.wire("/me x") == ("ACT", "x")
