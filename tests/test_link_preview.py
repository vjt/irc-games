"""Anteprima dei link generici.

Il punto non e' il parser, e' il "safe": niente indirizzi privati, nemmeno
dietro un redirect, redirect contati, solo HTML, niente byte di controllo
nella riga che finisce nella FIFO.
"""
import http.server
import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import yt_preview as yp  # noqa: E402

PAGE = (b'<html><head><meta charset="utf-8"><title>Titolo\r\nPRIVMSG #x :pwn'
        b'</title><meta property="og:description" content="Descrizione &amp; '
        b'basta\x03"><script>alert(1)</script></head><body>x</body></html>')


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/hop/"):
            n = int(self.path.rsplit("/", 1)[1])
            self.send_response(302)
            self.send_header("Location", f"/hop/{n - 1}" if n else "/page")
            self.end_headers()
        elif self.path == "/evil":
            self.send_response(302)
            self.send_header("Location", "http://internal.test/page")
            self.end_headers()
        elif self.path == "/bin":
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()
            self.wfile.write(b"\0" * 10)
        else:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(PAGE)


@pytest.fixture
def server(monkeypatch):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(yp, "LINK_PORTS", {"http": port, "https": 443})

    def resolve(host, p):
        # public.test e' "pubblico" e porta al server di prova; tutto il
        # resto passa dal controllo vero.
        if host == "public.test":
            return ["127.0.0.1"]
        return yp.public_addresses(host, p)
    yield f"http://public.test:{port}", resolve
    srv.shutdown()


def test_title_and_description_with_no_control_bytes(server):
    base, resolve = server
    line = yp.link_preview(base + "/page", resolve=resolve)
    assert "Titolo PRIVMSG #x :pwn" in line
    assert "Descrizione & basta" in line
    tail = line.split(yp.LINK_BADGE, 1)[1]
    assert not any(ord(c) < 32 for c in tail)
    assert "alert" not in line


def test_redirects_are_followed_up_to_the_limit(server):
    base, resolve = server
    assert yp.link_preview(f"{base}/hop/{yp.MAX_REDIRECTS - 1}", resolve=resolve)
    with pytest.raises(yp.LinkRefused):
        yp.link_preview(f"{base}/hop/{yp.MAX_REDIRECTS}", resolve=resolve)


def test_redirect_to_a_private_name_is_refused(server, monkeypatch):
    base, resolve = server
    real = yp.socket.getaddrinfo
    # Solo internal.test e' finto: il connect al server di prova usa il vero.
    monkeypatch.setattr(yp.socket, "getaddrinfo", lambda host, *a, **k: [
        (2, 1, 6, "", ("10.0.0.5", 80))] if host == "internal.test"
        else real(host, *a, **k))
    with pytest.raises(yp.LinkRefused, match="not global"):
        yp.link_preview(base + "/evil", resolve=resolve)


def test_not_html_is_refused(server):
    base, resolve = server
    with pytest.raises(yp.LinkRefused):
        yp.link_preview(base + "/bin", resolve=resolve)


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.1.2.3", "192.168.1.1",
                                "169.254.169.254", "::1", "fd00::1",
                                "::ffff:127.0.0.1", "100.64.0.1"])
def test_private_addresses_are_refused(monkeypatch, ip):
    monkeypatch.setattr(yp.socket, "getaddrinfo", lambda *a, **k: [
        (10 if ":" in ip else 2, 1, 6, "", (ip, 80))])
    with pytest.raises(yp.LinkRefused):
        yp.public_addresses("x.test", 80)


def test_one_private_record_spoils_the_name(monkeypatch):
    monkeypatch.setattr(yp.socket, "getaddrinfo", lambda *a, **k: [
        (2, 1, 6, "", ("8.8.8.8", 80)), (2, 1, 6, "", ("127.0.0.1", 80))])
    with pytest.raises(yp.LinkRefused):
        yp.public_addresses("x.test", 80)


@pytest.mark.parametrize("url", ["ftp://example.com/", "file:///etc/passwd",
                                 "http://example.com:22/", "gopher://x/"])
def test_wrong_scheme_or_port_is_refused_before_any_lookup(monkeypatch, url):
    monkeypatch.setattr(yp.socket, "getaddrinfo", lambda *a, **k: 1 / 0)
    with pytest.raises(yp.LinkRefused):
        yp.page_fetch(url)


def test_crawler_ua_per_host():
    # reddit da' 429 a facebookexternalhit: ognuno il suo.
    assert yp.crawler_ua("www.Reddit.com") == "Twitterbot/1.0"
    assert yp.crawler_ua("instagram.com") == "facebookexternalhit/1.1"
    assert yp.crawler_ua("notreddit.com") is None
    assert yp.crawler_ua("example.com") is None


def test_https_offers_alpn_http11(monkeypatch):
    # Senza ALPN il CDN di WordPress.com da' 403 da un server e 200 da casa;
    # con http/1.1 offerto, 200 anche dal server.
    import ssl
    offered = []

    class Spy(ssl.SSLContext):
        def set_alpn_protocols(self, protos):
            offered.append(protos)
            super().set_alpn_protocols(protos)

    monkeypatch.setattr(yp.ssl, "create_default_context",
                        lambda: Spy(ssl.PROTOCOL_TLS_CLIENT))
    yp._PinnedHTTPS("example.org", "192.0.2.1", 443, 1)
    assert offered == [["http/1.1"]]


def test_first_link_skips_youtube_and_trims_punctuation():
    text = "guarda https://youtu.be/dQw4w9WgXcQ e poi https://example.com/a?b=1)."
    assert yp.first_link(text) == "https://example.com/a?b=1"
    assert yp.first_link("solo https://www.youtube.com/watch?v=dQw4w9WgXcQ") is None
    assert yp.first_link("niente link qui") is None


def test_languorino_matches_the_word_not_its_neighbours():
    assert yp.LANGUORINO_PAT.search("Jeeves, avverto un leggero Languorino")
    assert yp.LANGUORINO_PAT.search("che languorini stasera")
    assert not yp.LANGUORINO_PAT.search("languore")
    assert all(not yp.CONTROL_PAT.search(x) for x in yp.LANGUORINO)


def test_languorino_deck_says_every_line_before_repeating():
    yp._languorino_deck.clear()
    first = [yp.next_languorino() for _ in yp.LANGUORINO]
    assert sorted(first) == sorted(x.format(bot=yp.BOT_NICK) for x in yp.LANGUORINO)
    assert any(yp.BOT_NICK in x for x in first) and not any("{" in x for x in first)


def test_rocher_matches_the_word_and_has_its_own_lines():
    assert yp.ROCHER_PAT.search("passami un Rocher")
    assert yp.ROCHER_PAT.search("ROCHER!")
    assert not yp.ROCHER_PAT.search("rochefort")
    assert all(not yp.CONTROL_PAT.search(x) for x in yp.ROCHER)
    assert not set(yp.ROCHER) & set(yp.LANGUORINO)


def test_rocher_deck_says_every_line_before_repeating():
    yp._rocher_deck.clear()
    first = [yp.next_rocher() for _ in yp.ROCHER]
    assert sorted(first) == sorted(x.format(bot=yp.BOT_NICK) for x in yp.ROCHER)


def test_languorino_wins_over_rocher():
    [line] = [l for pat, l in yp.BUTLER if pat.search("un languorino da Rocher")][:1]
    assert line is yp.next_languorino


# Un messaggio citato («<nick> testo <<
# risposta») non deve ritirare fuori l'anteprima del link che sta nella
# citazione: quella l'ha gia' avuta quando e' stato detto la prima volta.
def test_quoted_link_gets_no_preview():
    line = "<judy> 📸 https://irc.example.com/uploads/x.png (24h) << io non so"
    assert yp.first_link(yp.reply_part(line)) is None


def test_quoted_youtube_link_gets_no_preview():
    line = "<alice> https://youtu.be/dQw4w9WgXcQ << ancora questa"
    assert yp.LINK_PAT.search(yp.reply_part(line)) is None


def test_link_in_the_reply_half_still_previews():
    line = "<bob> guarda qui https://a.example/x << meglio https://b.example/y"
    assert yp.first_link(yp.reply_part(line)) == "https://b.example/y"


def test_unquoted_line_is_untouched():
    line = "guarda https://a.example/x"
    assert yp.reply_part(line) == line


def run_daemon(monkeypatch, tmp_path, lines):
    """Drive daemon() over a fake log: the other bot sits on #quiz, not on #lobby."""
    log = tmp_path / "bot.log"
    log.write_text(
        "00:00:00 < :irc.x 353 gamebot = #quiz :@gamebot OldBot\n"
        "00:00:00 < :irc.x 366 gamebot #quiz :End of /NAMES list.\n")

    class Tail:
        stdout = iter(lines)

    said, previewed = [], []
    monkeypatch.setattr(yp, "LOG", str(log))
    monkeypatch.setattr(yp, "FIFO", "")
    monkeypatch.setattr(yp, "DEFER_TO", "oldbot")
    monkeypatch.setattr(yp, "CHANNELS", {"#quiz", "#lobby"})
    monkeypatch.setattr(yp.subprocess, "Popen", lambda *a, **k: Tail)
    monkeypatch.setattr(yp, "say", lambda chan, text: said.append(chan))
    monkeypatch.setattr(yp, "generic", lambda chan, *a: previewed.append(chan))
    monkeypatch.setattr(yp, "video_info", lambda vid: {"id": vid})
    monkeypatch.setattr(yp, "search_first", lambda q: "dQw4w9WgXcQ")
    monkeypatch.setattr(yp, "render", lambda info, link=False: "yt")
    yp.daemon()
    return said, previewed


def test_youtube_is_left_to_the_other_bot_where_it_sits(monkeypatch, tmp_path):
    """YT_DEFER_TO already does YouTube on #quiz, two lines per link is spam.
    Links and !yt stay quiet there, everything else not."""
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    said, previewed = run_daemon(monkeypatch, tmp_path, [
        f"00:00:01 < :a!u@h PRIVMSG #quiz :{url}\n",
        "00:00:02 < :a!u@h PRIVMSG #quiz :!yt rick\n",
        "00:00:03 < :a!u@h PRIVMSG #quiz :https://example.org/x\n",
        f"00:00:04 < :a!u@h PRIVMSG #lobby :{url}\n",
    ])
    assert said == ["#lobby"]
    assert previewed == ["#quiz"]


def test_daemon_needs_log_fifo_and_channels(monkeypatch):
    monkeypatch.setattr(yp, "LOG", "")
    with pytest.raises(SystemExit, match="YT_LOG"):
        yp.daemon()
    monkeypatch.setattr(yp, "LOG", "/x.log")
    monkeypatch.setattr(yp, "FIFO", None)
    with pytest.raises(SystemExit, match="YT_FIFO"):
        yp.daemon()
    monkeypatch.setattr(yp, "FIFO", "")
    monkeypatch.setattr(yp, "CHANNELS", set())
    with pytest.raises(SystemExit, match="YT_CHANS"):
        yp.daemon()
