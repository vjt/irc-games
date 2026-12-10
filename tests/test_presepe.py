"""Invarianti del presepe: la scena si compone a caso ma sta nelle sue
misure, i pezzi non si pestano, i codici colore dicono esattamente quello
che c'e' nella griglia, e il mazzo degli auguri e' quello promesso."""
import os
import random
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import presepe  # noqa: E402

# Abbastanza semi da passare per ogni pezzo e ogni variante, pochi abbastanza
# per un Raspberry.
SEEDS = range(300)
SCENES = [presepe.compose(random.Random(s)) for s in SEEDS]

# bot.py spezza in due PRIVMSG le righe oltre i 400 byte: un disegno spezzato
# e' un disegno rotto.
MAX_BODY = 400


def decode(line):
    """Una riga IRC -> [(glifo, colore)] per i glifi non spazio, con i codici
    letti alla lettera come li legge un client: \\x03 + una o due cifre, poi
    `,` + cifre e' uno sfondo. Fallisce su qualunque codice che il presepe
    non deve emettere."""
    out, col, i = [], None, 0
    while i < len(line):
        c = line[i]
        if c == "\x03":
            m = re.match(r"\x03(\d{1,2})(,\d{1,2})?", line[i:])
            assert m, f"\\x03 senza colore: {line!r}"
            assert len(m.group(1)) == 2, f"colore a una cifra: {line!r}"
            assert not m.group(2), f"sfondo involontario: {line!r}"
            col = int(m.group(1))
            i += m.end()
            continue
        if c == "\x0f":
            col = None
        elif c == "\x02":
            pass
        else:
            assert c >= " ", f"controllo inatteso {c!r}"
            if c != " ":
                out.append((c, col))
        i += 1
    return out


def test_deterministic_under_a_seed():
    for s in (0, 7, 99):
        a = presepe.compose(random.Random(s))
        b = presepe.compose(random.Random(s))
        assert a.lines == b.lines
    assert len({tuple(sc.lines) for sc in SCENES}) == len(SCENES)


def test_size_and_bytes():
    for sc in SCENES:
        assert len(sc.lines) == presepe.ART_H
        for ln in sc.lines:
            plain = presepe.strip_codes(ln)
            assert len(plain) <= presepe.W, plain
            assert plain.strip(), "riga vuota: un PRIVMSG che non disegna niente"
            assert plain == plain.rstrip(), "spazi in coda"
            assert len(ln.encode()) <= MAX_BODY
            assert plain.isascii(), plain


def test_colour_codes_match_the_grid():
    for sc in SCENES:
        for ln, (chars, cols) in zip(sc.lines, sc.grid):
            assert ln.endswith("\x0f")
            want = [(c, col) for c, col in zip(chars, cols) if c != " "]
            assert decode(ln) == want
            assert presepe.strip_codes(ln) == "".join(chars).rstrip()


def test_comma_after_a_colour_is_guarded():
    # `\x0303,5` sarebbe verde su sfondo 5: il guard \x02\x02 lo impedisce.
    chars = list(",5 x")
    cols = [3, 3, None, 4]
    ln = presepe.render_row(chars, cols)
    assert ln == "\x0303\x02\x02,5 \x0304x\x0f"
    assert decode(ln) == [(",", 3), ("5", 3), ("x", 4)]


def boxes(sc, layer=None):
    return [p for p in sc.placed if layer is None or p.layer == layer]


def test_foreground_never_overlaps():
    for sc in SCENES:
        fg = sorted(boxes(sc, "foreground"), key=lambda p: p.x)
        for a, b in zip(fg, fg[1:]):
            assert a.x + a.w + 1 <= b.x, (a, b)
        assert fg[0].x >= 0 and fg[-1].x + fg[-1].w <= presepe.W
        for p in fg:
            assert p.y + p.h - 1 == presepe.BASE, "tutti con i piedi a terra"


def test_no_cell_has_two_owners():
    # Ogni pezzo segna le celle che ha disegnato: nessuno ne copre un altro,
    # e quelli in cielo o sullo sfondo hanno una colonna d'aria intorno.
    for sc in SCENES:
        placed = boxes(sc)
        for i, a in enumerate(placed):
            assert a.cells
            for b in placed[i + 1:]:
                assert not a.cells & b.cells, (a.name, b.name)
                if "foreground" == a.layer == b.layer:
                    continue
                near = {(x + d, y) for x, y in a.cells for d in (-1, 1)}
                assert not near & b.cells, (a.name, b.name)


def test_every_scene_has_the_holy_family_and_a_ground():
    for sc in SCENES:
        names = [p.name for p in boxes(sc, "foreground")]
        assert names.count("capanna") == 1
        assert "maria" in names and "giuseppe" in names
        assert presepe.strip_codes(sc.lines[presepe.GROUND]).strip("_.-~',") == ""


def test_variety():
    names = {p.name for sc in SCENES for p in sc.placed}
    for n in ("bue", "bue_ubriaco", "asino", "pecora", "pastore", "mago", "maiale", "fuoco",
              "palma", "zampognaro", "caganer", "angelo", "cometa", "luna",
              "chiesa", "casetta", "bubble"):
        assert n in names, n
    assert {sc.occupant for sc in SCENES} == set(presepe.OCCUPANTS)
    assert len({sc.sign for sc in SCENES}) >= 15


def test_pieces_face_the_stable():
    for sc in SCENES:
        fg = boxes(sc, "foreground")
        stable = next(p for p in fg if p.name == "capanna")
        for p in fg:
            if p.faces:
                assert p.faces == ("r" if p.x < stable.x else "l"), p


def test_sprites_are_clean():
    assert 15 <= len(presepe.SPRITES) <= 25
    for sp in presepe.SPRITES:
        for row in sp.rows:
            assert row.isascii(), sp.name
        for y, m in enumerate(sp.mask):
            assert len(m.rstrip()) <= len(sp.rows[y].rstrip()), (sp.name, y)
            assert set(m) <= set(presepe.PALETTE) | {" "}, sp.name
        twice = presepe.mirror(presepe.mirror(sp))
        assert [r.rstrip() for r in twice.rows] == [r.rstrip() for r in sp.rows]


def test_labels_fit():
    for signs in presepe.SIGNS.values():
        for s in signs:
            assert len(s) <= presepe.SIGN_W - 2 and s.isascii(), s
    for pool in [*presepe.BUBBLES.values(), presepe.BANNERS, presepe.COMET_LABELS]:
        for s in pool:
            assert s.isascii() and len(s) < 40, s
    for occ, ((top, _), (low, _)) in presepe.OCCUPANTS.items():
        assert len(top) == len(low) == 6, occ


def test_auguri_deck():
    deck = presepe.AUGURI
    assert len(deck) >= 60
    assert len(set(deck)) == len(deck)
    for g in deck:
        assert g.count("{to}") == 1, g
        line = presepe.greeting(g, "Pl|ut0")
        assert "\x02Pl|ut0\x02" in line
        assert line.endswith("\x0f")
        assert len(line.encode()) <= MAX_BODY, g
        decode(line)
    # il mittente non c'e': gli auguri sono per il target
    assert not any("{from}" in g for g in deck)


def test_chiuso_says_how_long():
    rng = random.Random(1)
    assert "un minuto" in presepe.chiuso(rng, 30)
    assert "un minuto" in presepe.chiuso(rng, 60)
    assert "2 minuti" in presepe.chiuso(rng, 61)
    assert "10 minuti" in presepe.chiuso(rng, 599.5)
    for c in presepe.CHIUSO:
        assert "{fra}" in c
