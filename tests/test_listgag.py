"""Invarianti del !list warez-gag dopo il restyle verosimile.

Il gag deve "sembrare vero": nomi scene plausibili, taglie coerenti col
contenuto. Bestemmie tolte del tutto: la gente scappa e non scarica.

Poi il wiring `xdcc send #N` -> DCC del rickroll: gli XDCC
leecher lo mandano in QUERY al bot, gli umani in canale; entrambi ricevono lo
stesso file (mp4), niente exe. Il numero del pack ora CONTA: in canale l'offerta
porta il titolo del pack #N dell'ultimo dump (stato per-canale); in query, dove
non c'e' dump, un titolo a caso. E il catalogo e' solo film recenti, no software.
"""
import os
import random
import re
import sys

# Il deployment finto: due canali serviti, il nick del bot, un altro bot.
os.environ.update(LIST_CHANS="#chat,#games", LIST_NICK="ListBot", LIST_IGNORE="otherbot")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import listgag  # noqa: E402

BEST = re.compile(r"porc[oa]|madonn|cristo|gesu|(?<![a-z])dio", re.I)
PACK = re.compile(r"^#(\d)  (\d+)x \[([0-9.]+[MG])\] (\S+)$")
# la stessa regola di bot.py: il payload deve poter passare come nome DCC.
DCC_NAME = re.compile(r"[A-Za-z0-9._-]{1,80}\Z")

# taglia -> contenuto: nessuna riga deve offrire un ISO a 4 MB o un .nfo a 8 G.
SIZE_BY_TITLE = {t: set(sizes) for t, sizes in listgag.CATALOG + listgag.LEGEND}


def test_catalog_is_films_only():
    # Solo film, no software/giochi. Niente ISO/exe/ROM/keygen
    # nei titoli, e ogni titolo porta un marcatore da film (anno + risoluzione).
    bad = re.compile(r"\b(ISO|OEM|Retail|NoCD|NoSteam|keygen|crack)\b", re.I)
    for title, _sizes in listgag.CATALOG:
        assert not bad.search(title), title
        assert re.search(r"\b(1080p|2160p|720p)\b", title), title
    assert listgag.LEGEND == [], listgag.LEGEND


def test_shape_and_sizes():
    rng = random.Random(1)
    for _ in range(500):
        lines, names = listgag.build_dump(rng)
        packs = [PACK.match(l) for l in lines if l.startswith("#")]
        assert len(packs) == 3 and all(packs), lines
        # i nomi restituiti sono esattamente quelli mostrati, in ordine
        assert [m.group(4) for m in packs] == names, (packs, names)
        for m in packs:
            name, size = m.group(4), m.group(3)
            assert " " not in name, name
            # il nome parte sempre da un titolo del catalogo, taglia dal suo pool
            title = next(t for t in SIZE_BY_TITLE if name.startswith(t))
            assert size in SIZE_BY_TITLE[title], (name, size)


def test_no_bestemmie():
    """Niente bestemmie, la gente scappa e non scarica. Ne' nei nomi dei
    pack, ne' nell'@find, ne' nelle frasi."""
    rng = random.Random(2)
    for _ in range(500):
        lines, _names = listgag.build_dump(rng)
        for l in lines:
            assert not BEST.search(l), l
        name, _size = listgag.build_find(rng, "Matrix.1999")
        assert not BEST.search(name), name
    pools = (listgag.THROTTLE_LINES, listgag.REQUEST_LINES, listgag.DONE_LINES,
             listgag.TIMEOUT_LINES, listgag.ERROR_LINES, [listgag.FIND_EMPTY_LINE],
             listgag.CLEAN_GROUPS)
    for line in (l for pool in pools for l in pool):
        assert not BEST.search(line), line


def test_invite_line():
    rng = random.Random(3)
    lines, _names = listgag.build_dump(rng)
    req = next(l for l in lines if "xdcc send" in l.lower())
    assert "/msg" not in req, req  # niente /msg hard-coded: query e canale ok


def test_find_hint_closes_the_dump():
    rng = random.Random(4)
    lines, _names = listgag.build_dump(rng)
    assert "@find <parola>" in lines[-1], lines[-1]
    # l'hint deve combaciare col trigger vero
    assert listgag.FIND_PAT.match("@find il robot selvaggio")


def test_find_software_gets_software_tags():
    # Un Photoshop in 1080p fa ridere.
    rng = random.Random(5)
    video = re.compile(r"\b(1080p|2160p|720p|BluRay|WEB-DL)\b")
    for query in ("photoshop 2024", "autocad", "Windows 11 pro", "office crack"):
        for _ in range(50):
            name, size = listgag.build_find(rng, listgag.find_title(query))
            assert not video.search(name), name
            assert DCC_NAME.match(name), name
            assert float(size[:-1]) < 7, (name, size)
    for _ in range(50):
        name, _size = listgag.build_find(rng, listgag.find_title("il robot selvaggio"))
        assert video.search(name), name


def test_payload_is_a_valid_dcc_name():
    # se il nome non passa DCC_NAME_PAT, bot.py rifiuta ogni transfer.
    assert listgag.PAYLOAD_FILES
    for name in listgag.PAYLOAD_FILES:
        assert DCC_NAME.match(name), name


def test_privmsg_pat_captures_channel_and_query():
    chan = "< :mario!~m@host PRIVMSG #games :xdcc send #2"
    query = "< :mario!~m@host PRIVMSG ListBot :xdcc send #2"
    mc = listgag.PRIVMSG_PAT.search(chan)
    mq = listgag.PRIVMSG_PAT.search(query)
    assert mc and mc["target"] == "#games" and mc["nick"] == "mario"
    assert mq and mq["target"] == "ListBot" and mq["text"] == "xdcc send #2"


def test_xdcc_pattern():
    assert listgag.XDCC_PAT.match("xdcc send #3").group(1) == "3"
    assert listgag.XDCC_PAT.match("XDCC SEND 12 please").group(1) == "12"
    assert listgag.XDCC_PAT.match("  xdcc  send  #7  ").group(1) == "7"
    assert listgag.XDCC_PAT.match("xdcc list") is None
    assert listgag.XDCC_PAT.match("please xdcc send #1") is None  # anchored
    # `send` opzionale: chi scrive `xdcc 1` ha abboccato uguale
    assert listgag.XDCC_PAT.match("xdcc 1").group(1) == "1"
    assert listgag.XDCC_PAT.match("xdcc #1").group(1) == "1"
    assert listgag.XDCC_PAT.match("XDCC  #42  grazie").group(1) == "42"


def test_list_pattern():
    assert listgag.LIST_PAT.match("!list")
    assert listgag.LIST_PAT.match("! List?!")
    # parole dopo ignorate
    assert listgag.LIST_PAT.match("!list così Judy è contento")
    assert listgag.LIST_PAT.match("!listone") is None
    assert listgag.LIST_PAT.match("!lista")
    assert listgag.LIST_PAT.match("! Lista per favore")
    assert listgag.LIST_PAT.match("!listaccia") is None
    assert listgag.LIST_PAT.match("whitelist !list") is None


# l'offer name: stessa regola di bot.py DCC_OFFER_NAME_PAT, limite 120.
DCC_OFFER = re.compile(r"[A-Za-z0-9._-]{1,120}\Z")


def _recording():
    """Sostituisce say/send_dcc/sleep con registratori."""
    calls = {"say": [], "dcc": []}
    listgag.say = lambda chan, msg: calls["say"].append((chan, msg))
    listgag.send_dcc = lambda nick, fname, offer=None: calls["dcc"].append(
        (nick, fname, offer))
    listgag.time.sleep = lambda _s: None
    return calls


def test_dispatch_channel_offers_under_pack_title():
    calls = _recording()
    rng = random.Random(4)
    lf, ld = {}, {}
    # prima un !list popola lo stato per-canale
    listgag.dispatch("mario", "#games", "!list", rng, lf, ld)
    titles = ld["#games"]
    assert len(titles) == 3, ld
    # xdcc send #2 -> DCC del payload, offerto col TITOLO del pack #2 + .mp4
    listgag.dispatch("mario", "#games", "xdcc send #2", rng, lf, ld)
    assert len(calls["dcc"]) == 1, calls
    nick, fname, offer = calls["dcc"][0]
    assert nick == "mario" and fname in listgag.PAYLOAD_FILES, calls
    assert offer == f"{titles[1]}.mp4", (offer, titles)
    assert DCC_OFFER.match(offer), offer


def test_dispatch_channel_out_of_range_no_dcc():
    calls = _recording()
    rng = random.Random(41)
    lf, ld = {}, {}
    listgag.dispatch("mario", "#games", "!list", rng, lf, ld)
    calls["say"].clear()
    # #9 non esiste: una riga burbera, nessuna DCC
    listgag.dispatch("mario", "#games", "xdcc send #9", rng, lf, ld)
    assert calls["dcc"] == [], calls
    assert len(calls["say"]) == 1 and "#9" in calls["say"][0][1], calls


def test_dispatch_query_offers_random_title():
    calls = _recording()
    rng = random.Random(42)
    lf, ld = {}, {}
    # query privata al bot: nessun dump, titolo a caso ma offerta valida
    listgag.dispatch("mario", "ListBot", "xdcc send #1", rng, lf, ld)
    assert len(calls["dcc"]) == 1, calls
    nick, fname, offer = calls["dcc"][0]
    assert nick == "mario" and fname in listgag.PAYLOAD_FILES, calls
    assert offer.endswith(".mp4") and DCC_OFFER.match(offer), offer


def test_dispatch_list_dumps_only_in_channel():
    calls = _recording()
    rng = random.Random(5)
    lf, ld = {}, {}
    # !list in canale servito -> un dump (piu' righe), niente DCC
    listgag.dispatch("mario", "#games", "!list", rng, lf, ld)
    assert len(calls["say"]) >= 5 and calls["dcc"] == [], calls
    # !list in query NON dumpa (solo xdcc funziona in query)
    calls["say"].clear()
    listgag.dispatch("mario", "ListBot", "!list", rng, lf, ld)
    assert calls["say"] == [] and calls["dcc"] == [], calls


def test_dispatch_ignores_bots_and_unserved_channels():
    calls = _recording()
    rng = random.Random(6)
    lf, ld = {}, {}
    # un altro bot che spara xdcc: niente (o e' flood a due macchine)
    listgag.dispatch("otherbot", "#games", "xdcc send #1", rng, lf, ld)
    listgag.dispatch("listbot", "ListBot", "xdcc send #1", rng, lf, ld)
    # canale non servito: muto
    listgag.dispatch("mario", "#dev", "xdcc send #1", rng, lf, ld)
    assert calls == {"say": [], "dcc": []}, calls


def test_dispatch_channel_addressed_xdcc():
    calls = _recording()
    rng = random.Random(4)
    lf, ld = {}, {}
    listgag.dispatch("mario", "#games", "!list", rng, lf, ld)
    titles = ld["#games"]
    # forma addressed `listbot: xdcc send #2` -> come la forma nuda
    listgag.dispatch("mario", "#games", "listbot: xdcc send #2", rng, lf, ld)
    assert len(calls["dcc"]) == 1, calls
    nick, fname, offer = calls["dcc"][0]
    assert nick == "mario" and offer == f"{titles[1]}.mp4", (offer, titles)
    # virgola invece dei due punti, e casing misto: sempre valido
    listgag.dispatch("mario", "#games", "ListBot, xdcc send #1", rng, lf, ld)
    assert len(calls["dcc"]) == 2, calls


def test_dispatch_addressed_to_other_nick_ignored():
    calls = _recording()
    rng = random.Random(4)
    lf, ld = {}, {}
    listgag.dispatch("mario", "#games", "!list", rng, lf, ld)
    # xdcc indirizzato a UN ALTRO bot: non e' roba nostra, muto
    listgag.dispatch("mario", "#games", "otherbot: xdcc send #2", rng, lf, ld)
    assert calls["dcc"] == [], calls


# ---------------------------------------------------------- broadcast in chan
# Chi chiede roba al bot in query viene annunciato in canale: «nick ha
# richiesto file», e poi «nick ha ricevuto file» se lo scarica. Quindi: la RICHIESTA si
# annuncia solo quando arriva in /msg (in canale l'hanno gia' letta tutti), la
# RICEZIONE sempre, e l'evento di fine transfer lo scrive bot.py in bot.log
# (cosi' il sidecar lo legge).


def test_dcc_done_pat_reads_the_bot_log_line():
    line = ("22:41:03 * DCC_DONE TO=mario "
            "FILE=Dune.Parte.Due.2024.iTA.ENG.2160p.UHD.BluRay.x265-SPARKS.mp4 "
            "BYTES=246254 ACK=246254\n")
    m = listgag.DCC_DONE_PAT.search(line)
    assert m and m["nick"] == "mario" and m["bytes"] == "246254", line
    assert m["file"].endswith(".mp4"), m["file"]
    # una riga PRIVMSG normale non deve mai matchare
    assert listgag.DCC_DONE_PAT.search(
        "22:41:03 < :tizio!~t@host PRIVMSG #games :DCC_DONE TO=mario") is None


def test_query_request_announced_where_the_nick_was_last_seen():
    # Solo sul canale dove e' stata fatta la richiesta, non su tutti. Una
    # richiesta in query un canale non ce l'ha, quindi si usa
    # l'ultimo canale servito in cui quel nick ha parlato.
    calls = _recording()
    rng = random.Random(42)
    lf, ld, pending = {}, {}, {}
    listgag.last_seen.clear()
    listgag.last_dump_chan = None
    listgag.dispatch("mario", "#games", "ciao a tutti", rng, lf, ld, pending)
    listgag.dispatch("mario", "ListBot", "xdcc send #1", rng, lf, ld, pending)
    assert len(calls["dcc"]) == 1, calls
    offer = calls["dcc"][0][2]
    assert len(calls["say"]) == 1, calls
    chan, msg = calls["say"][0]
    assert chan == "#games" and "mario" in msg and offer in msg, calls
    assert pending["mario"][0] == offer and pending["mario"][1] == "#games", pending


def test_query_request_falls_back_to_the_last_dump_channel():
    calls = _recording()
    rng = random.Random(42)
    lf, ld, pending = {}, {}, {}
    listgag.last_seen.clear()
    listgag.last_dump_chan = None
    # `mario` non ha mai parlato: si ripiega sul canale dell'ultimo dump
    listgag.dispatch("tizio", "#chat", "!list", rng, lf, ld, pending)
    calls["say"].clear()
    listgag.dispatch("mario", "ListBot", "xdcc send #1", rng, lf, ld, pending)
    assert [c for c, _ in calls["say"]] == ["#chat"], calls


def test_query_request_with_no_channel_at_all_is_silent():
    calls = _recording()
    rng = random.Random(42)
    lf, ld, pending = {}, {}, {}
    listgag.last_seen.clear()
    listgag.last_dump_chan = None
    # sidecar appena riavviato, nessun contesto: la DCC parte lo stesso, ma non
    # inventiamo un canale in cui annunciarla
    listgag.dispatch("mario", "ListBot", "xdcc send #1", rng, lf, ld, pending)
    assert len(calls["dcc"]) == 1 and calls["say"] == [], calls


def test_channel_request_is_not_announced():
    calls = _recording()
    rng = random.Random(4)
    lf, ld, pending = {}, {}, {}
    listgag.dispatch("mario", "#games", "!list", rng, lf, ld, pending)
    calls["say"].clear()
    listgag.dispatch("mario", "#games", "xdcc send #2", rng, lf, ld, pending)
    # l'hanno letta tutti mentre la scriveva: niente seconda riga
    assert calls["say"] == [], calls
    assert pending["mario"][1] == "#games", pending


def test_done_announced_where_the_pack_was_asked():
    calls = _recording()
    rng = random.Random(4)
    lf, ld, pending = {}, {}, {}
    listgag.dispatch("mario", "#games", "!list", rng, lf, ld, pending)
    listgag.dispatch("mario", "#games", "xdcc send #2", rng, lf, ld, pending)
    offer = calls["dcc"][0][2]
    calls["say"].clear()
    listgag.announce_done("mario", offer, 3 * 1024 * 1024, rng, pending)
    assert len(calls["say"]) == 1, calls
    chan, msg = calls["say"][0]
    assert chan == "#games" and "mario" in msg and offer in msg, calls
    assert "3.0MB" in msg, msg
    # consumata: un secondo DCC_DONE non ha piu' un canale da cui pescare
    assert "mario" not in pending, pending


def test_done_without_pending_still_announces_once():
    calls = _recording()
    rng = random.Random(7)
    lf, ld = {}, {}
    listgag.last_seen.clear()
    listgag.last_dump_chan = None
    # sidecar riavviato a meta' transfer: lo stato pendente non c'e' piu', ma
    # il completamento si annuncia SEMPRE, in un canale solo
    listgag.dispatch("mario", "#chat", "oh", rng, lf, ld, None)
    listgag.announce_done("mario", "Wicked.2024.iTA.mp4", 900, rng, {})
    assert len(calls["say"]) == 1, calls
    chan, msg = calls["say"][0]
    assert chan == "#chat" and "Wicked.2024.iTA.mp4" in msg, calls


def test_pending_entries_expire():
    pending = {}
    listgag.remember_offer(pending, "vecchio", "a.mp4", "#games")
    pending["vecchio"] = ("a.mp4", "#games",
                          pending["vecchio"][2] - listgag.PENDING_TTL_S - 1)
    listgag.remember_offer(pending, "nuovo", "b.mp4", None)
    assert "vecchio" not in pending and "nuovo" in pending, pending


if __name__ == "__main__":
    test_catalog_is_films_only()
    print("ok: catalogo solo film recenti, no software, LEGEND vuota")
    test_shape_and_sizes()
    print("ok: 3 pack a dump, nomi senza spazi, taglie dal pool del titolo")
    test_no_bestemmie()
    print("ok: zero bestemmie, pack, @find e frasi")
    test_invite_line()
    print("ok: riga invito senza /msg hard-coded")
    test_payload_is_a_valid_dcc_name()
    print("ok: PAYLOAD_FILES passano DCC_NAME_PAT di bot.py")
    test_privmsg_pat_captures_channel_and_query()
    print("ok: PRIVMSG_PAT cattura target canale e query")
    test_xdcc_pattern()
    test_list_pattern()
    print("ok: XDCC_PAT ancorato, # opzionale, junk in coda tollerato")
    test_dispatch_channel_offers_under_pack_title()
    print("ok: xdcc #N in canale -> DCC offerto col titolo del pack")
    test_dispatch_channel_out_of_range_no_dcc()
    print("ok: #N fuori range -> riga burbera, nessuna DCC")
    test_dispatch_query_offers_random_title()
    print("ok: xdcc in query -> titolo a caso, offerta valida")
    test_dispatch_list_dumps_only_in_channel()
    print("ok: !list dumpa solo in canale, non in query")
    test_dispatch_ignores_bots_and_unserved_channels()
    print("ok: ignora bot e canali non serviti")
    test_dispatch_channel_addressed_xdcc()
    print("ok: `listbot: xdcc send #N` addressed -> come la forma nuda")
    test_dispatch_addressed_to_other_nick_ignored()
    print("ok: xdcc indirizzato ad altro nick -> muto")
    test_dcc_done_pat_reads_the_bot_log_line()
    print("ok: DCC_DONE_PAT legge la riga di bot.log, non i PRIVMSG")
    test_query_request_announced_where_the_nick_was_last_seen()
    print("ok: richiesta in query -> annuncio dove il nick e' stato visto")
    test_query_request_falls_back_to_the_last_dump_channel()
    print("ok: nick mai visto -> canale dell'ultimo dump")
    test_query_request_with_no_channel_at_all_is_silent()
    print("ok: nessun contesto -> DCC si, annuncio no")
    test_channel_request_is_not_announced()
    print("ok: richiesta in canale -> nessun doppione")
    test_done_announced_where_the_pack_was_asked()
    print("ok: DCC_DONE annunciato nel canale della richiesta, stato consumato")
    test_done_without_pending_still_announces_once()
    print("ok: DCC_DONE orfano -> annuncio comunque, in un canale solo")
    test_pending_entries_expire()
    print("ok: le richieste pendenti scadono")
    print("\nTUTTO VERDE, porco dio")


def test_dcc_fail_pat_reads_timeout_and_error():
    t = listgag.DCC_FAIL_PAT.search(
        "22:41:03 * DCC_TIMEOUT TO=mario FILE=Wicked.2024.iTA.mp4 TimeoutError('timed out')")
    assert t and t["kind"] == "TIMEOUT" and t["nick"] == "mario" and t["sent"] is None, t
    e = listgag.DCC_FAIL_PAT.search(
        "22:41:03 * DCC_ERROR TO=mario FILE=Wicked.2024.iTA.mp4 SENT=2097152 ConnectionResetError()")
    assert e and e["kind"] == "ERROR" and e["sent"] == "2097152", e
    assert listgag.DCC_FAIL_PAT.search(
        "22:41:03 < :tizio!~t@host PRIVMSG #games :DCC_TIMEOUT TO=mario FILE=x") is None


def test_timeout_announced_where_the_pack_was_asked_with_signalos():
    calls = _recording()
    rng = random.Random(4)
    lf, ld, pending = {}, {}, {}
    listgag.dispatch("mario", "#games", "!list", rng, lf, ld, pending)
    listgag.dispatch("mario", "#games", "xdcc send #2", rng, lf, ld, pending)
    offer = calls["dcc"][0][2]
    calls["say"].clear()
    listgag.announce_fail("mario", offer, "TIMEOUT", None, rng, pending)
    assert len(calls["say"]) == 1, calls
    chan, msg = calls["say"][0]
    assert chan == "#games" and "mario" in msg and offer in msg, calls
    assert "SignalOS" in msg, msg
    assert "mario" not in pending, pending


def test_error_announces_bytes_sent_and_signalos():
    calls = _recording()
    rng = random.Random(1)
    listgag.last_seen.clear()
    listgag.last_dump_chan = None
    listgag.dispatch("mario", "#chat", "oh", rng, {}, {}, None)
    listgag.announce_fail("mario", "Wicked.2024.iTA.mp4", "ERROR", 2 * 1024 * 1024, rng, {})
    assert len(calls["say"]) == 1, calls
    chan, msg = calls["say"][0]
    assert chan == "#chat" and "2.0MB" in msg and "SignalOS" in msg, calls


def test_fail_with_no_channel_is_silent():
    calls = _recording()
    listgag.last_seen.clear()
    listgag.last_dump_chan = None
    listgag.announce_fail("nessuno", "x.mp4", "TIMEOUT", None, random.Random(0), {})
    assert calls["say"] == [], calls


def test_main_needs_log_fifo_and_channels(monkeypatch):
    import pytest
    monkeypatch.setattr(listgag, "LOG", None)
    with pytest.raises(SystemExit, match="LIST_LOG"):
        listgag.main()


def test_ignore_list_comes_from_the_environment():
    assert listgag.SELF_NICK == "listbot"
    assert listgag.IGNORE_NICKS == {"listbot", "otherbot"}
