"""presepe — `!presepe`: a nativity scene in mIRC colours, drawn fresh at
every call, then one greeting from a hand-written deck. No model and no
network: a random.Random, a library of small sprites and a layout pass.

The scene is a grid of W columns by ART_H rows, painted in layers:

  foreground  the stable with something in the manger, Mary and Joseph,
              then whatever else fits: ox, donkey, sheep, shepherd, the
              magi, a pig, a fire, a palm... Left to right on one
              baseline, with at least one free column between two pieces.
  background  a horizon of hills, in the cells the foreground left empty,
              and on it a church or a village, only where they show whole.
  overlays    the comet, an angel with a banner, the moon, speech bubbles:
              only on cells nothing else took, with a free column around.
  sky         stars in what is still empty above the horizon, at least one
              per row so no line of the scene goes out blank; sometimes
              falling snow too.
  ground      one row of snow under everything.

A sprite is opaque from the first to the last glyph of each of its rows, so
a star never shows through the stable. Each glyph has a colour from the
sprite's mask (one letter per glyph, a blank = the sprite's own colour);
`.` is the client's own text colour, the only one readable on any theme.
White and black are never used, for the same reason.

A rendered row spends one colour code per change of colour and none on
spaces (they look the same in any colour), always with two digits so a digit
glyph after it stays a glyph, with a `\\x02\\x02` guard before a comma glyph
(`\\x0303,5` would read as a background), and ends with `\\x0f`. The art is
ASCII: one byte and one column per glyph in any client.

CLI, to look at it:  presepe.py [SEED] [--ansi] [--to NICK]
"""

import random
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

W = 70                  # columns
ART_H = 12              # rows of art; the greeting is one more line
GROUND = ART_H - 1      # the snow row
BASE = GROUND - 1       # the row the foreground stands on
HORIZON = BASE - 4      # just over the heads of the four-row figures

# mask letter -> mIRC colour. `.` (or None) = no colour code at all.
PALETTE = {
    "b": 2, "g": 3, "r": 4, "n": 5, "p": 6, "o": 7, "y": 8, "l": 9,
    "t": 10, "c": 11, "B": 12, "P": 13, "G": 14, "L": 15, ".": None,
}

HERE = Path(__file__).resolve().parent
AUGURI_FILE = HERE / "presepe_auguri.txt"


@dataclass
class Sprite:
    name: str
    rows: list
    mask: list
    color: str = "."
    faces: str = ""          # "l"/"r": where it looks; "" = either way

    @property
    def w(self):
        return max(len(r) for r in self.rows)

    @property
    def h(self):
        return len(self.rows)

    def color_at(self, x, y):
        m = self.mask[y] if y < len(self.mask) else ""
        c = m[x] if x < len(m) and m[x] != " " else self.color
        return PALETTE[c]


def sprite(name, art, mask="", color=".", faces=""):
    """Art and mask as triple-quoted blocks: the first and the last newline
    are dropped, every space kept."""
    rows = art.strip("\n").split("\n")
    masks = mask.strip("\n").split("\n") if mask else []
    return Sprite(name, rows, masks, color, faces)


MIRROR = str.maketrans("/\\()[]{}<>", "\\/)(][}{><")


def mirror(sp):
    """The sprite looking the other way."""
    w = sp.w
    rows = [r.ljust(w)[::-1].translate(MIRROR) for r in sp.rows]
    mask = [m.ljust(w)[::-1] for m in sp.mask]
    faces = {"l": "r", "r": "l"}.get(sp.faces, "")
    return Sprite(sp.name, rows, mask, sp.color, faces)


# ---------------------------------------------------------------- sprites
# The stable. Row 3 is the eave with the sign; row 4 and 5 hold whatever is
# in the manger (MANGER_X..+6). Both are filled in by `capanna`.
CAPANNA = sprite("capanna", r"""
       .-'^^'-.
    .-'///||\\\'-.
 .-'//////||\\\\\\'-.
'=[                ]='
  ||              ||
  ||  \_      _/  ||
  ||___/______\___||
""", r"""
       nnnnnnnn
    nnnoooyyooonnn
 nnnooooooyyoooooonnn
nnn                nnn
  nn              nn
  nn  nn      nn  nn
  nnnnnnnnnnnnnnnnnn
""")
SIGN_X, SIGN_W, SIGN_ROW = 3, 16, 3
MANGER_X = 8

# What lies in the manger: two rows of six, above it and in it.
OCCUPANTS = {
    "gesu":     (("  ()  ", "  yy  "), (" (\"\") ", " y..y ")),
    "maialino": ((" ^  ^ ", " PPPP "), (" (oo) ", " PPPP ")),
    "vuoto":    (("      ", "      "), (" ,,,, ", " yyyy ")),
    "fiasco":   (("  ||  ", "  gg  "), (" (__) ", " gggg ")),
    "agnello":  (("  __  ", "  LL  "), (" (@@) ", " LLLL ")),
}

SIGNS = {
    "gesu": ["PORCILE", "B&B BETLEMME", "SOLO CONTANTI", "AFFITTO NERO",
             "STALLA ABUSIVA", "STALLA DI DIO", "NON SI PREGA",
             "OSTERIA DA DIO", "DIO C'E'"],
    "maialino": ["CASA DEL PORCO", "PORCILE", "DIO C'E'", "STALLA DI DIO",
                 "IL TITOLARE"],
    "vuoto": ["TORNO SUBITO", "CHIUSO PER DIO", "GESU' AL BAR"],
    "fiasco": ["OSTERIA DA DIO", "VINO E GESU'", "MESCITA"],
    "agnello": ["AGNELLO DI DIO", "MENU' PASQUA"],
}

MARIA = sprite("maria", r"""
 .-.
/(")\
 /|\
/___\
""", r"""
 BBB
BB.BB
 BBB
BBBBB
""")

GIUSEPPE = sprite("giuseppe", r"""
 .-.  |
/(")\ |
 /w\--|
/___\ |
""", r"""
 ooo  n
oo.oo n
 o.ooon
ooooo n
""", faces="l")

MAGO_1 = sprite("mago", r"""
 www
 (")
/[#]\[]
 /_\
""", r"""
 yyy
 ...
rryrryy
 rrr
""", faces="r")
MAGO_2 = sprite("mago", r"""
 \^/
 (")
/[#]\o
 /_\
""", r"""
 yyy
 ...
ppyppo
 ppp
""", faces="r")
MAGO_3 = sprite("mago", r"""
 (@)
 (")
/[#]\U
 /_\
""", r"""
 ccc
 ...
ggyggy
 ggg
""", faces="r")

PASTORE = sprite("pastore", r"""
 ___ ?
 (") |
/|=|\|
 / \ |
""", r"""
 nnn n
 ... n
llllln
 ... n
""", faces="r")

PECORA = sprite("pecora", r"""
 ,@@@@,
@@@@@@@('>
 "    "
""", r"""
 LLLLLL
LLLLLLL...
 GG   G
""", faces="r")

BUE = sprite("bue", r"""
^__^
(oo)\_____
(__)\     )~
   ||---||
""", r"""
L..L
....nnnnnn
....n     nn
   nnnnnnn
""", faces="l")
BUE_UBRIACO = sprite("bue_ubriaco", r"""
^__^
(xx)\_____
(__)\     )~
 U ||---||
""", r"""
L..L
.rr.nnnnnn
....n     nn
 g nnnnnnn
""", faces="l")

ASINO = sprite("asino", r"""
\\ //
 (..)\____
  \/ \    )~
     |--|
""", r"""
GG GG
 G..GGGGGG
  GG G    GG
     GGGG
""", faces="l")

MAIALE = sprite("maiale", r"""
 ^..^___
 (oo)   )~
  "" ""
""", color="P", faces="l")

FUOCO = sprite("fuoco", r"""
  (
 ) )\
(,'(.)
`-==-'
""", r"""
  r
 o ro
royoro
nnnnnn
""")

PALMA = sprite("palma", r"""
 \\|//
--\|/--
   (
   )
""", r"""
 lllll
gglllgg
   n
   n
""")

ZAMPOGNARO = sprite("zampognaro", r"""
 _n_
 (")__
/(#)~(@)
 / \
""", r"""
 ...
 ...nn
rrrrnnnn
 GGG
""", faces="r")

CAGANER = sprite("caganer", r"""
 _n_
 (")
 /|\
 /'\ @
""", r"""
 rrr
 ...
 ooo
 ooo n
""", faces="r")

ANGELO = sprite("angelo", r"""
  o
}(")
 /_\
""", r"""
  y
c...
 LLL
""", faces="r")

LUNA = sprite("luna", r"""
 ,-.
(  (
 `-'
""", color="y")

CHIESA = sprite("chiesa", r"""
    +
   /^\
  |[o]|
 _/___\_
 |[] []|
""", r"""
    y
   nnn
  GGyGG
 nnnnnnn
 GyyGyyG
""")

CASETTA = sprite("casetta", r"""
 /\
/__\
|[]|
""", r"""
 nn
nnnn
GyyG
""")

SPRITES = [CAPANNA, MARIA, GIUSEPPE, MAGO_1, MAGO_2, MAGO_3, PASTORE, PECORA,
           BUE, BUE_UBRIACO, ASINO, MAIALE, FUOCO, PALMA, ZAMPOGNARO,
           CAGANER, ANGELO, LUNA, CHIESA, CASETTA]

# What the pieces say, in bubbles over their heads. ASCII only: the art is
# one byte, one column per glyph.
BUBBLES = {
    "giuseppe": ["non e' mio", "porco dio", "chi e' il padre?",
                 "io pago l'affitto", "spirito santo un corno"],
    "maria": ["era una colomba", "madonna che freddo", "la madonna sono io",
              "giuseppe, la grappa", "dio che parto"],
    "bue": ["muuu porco dio", "chi ha visto la mirra?", "io scaldo e basta"],
    "bue_ubriaco": ["hic!", "la mirra era corretta", "muuu... hic"],
    "asino": ["IA IA porcoddio", "io portavo lei", "e io sto qua"],
    "maiale": ["io ero qui prima", "il porco e' lui", "oink dio"],
    "pastore": ["e' nato chi?", "le pecore son mie", "dio pastore"],
    "pecora": ["beeestemmia", "bee porco dio"],
    "mago": ["oro, incenso, grappa", "la mirra era finita",
             "dov'e' il cammello?", "abbiamo seguito un lampione"],
    "zampognaro": ["pfuuu dio", "a richiesta: Tu scendi dio porco"],
    "caganer": ["non guardate", "dio cane, la carta"],
}
BANNERS = ["GLORIA IN EXCELSIS PORCO", "OSANNA NEL PORCILE",
           "PACE IN TERRA AI MAIALI", "E' NATO IL PORCO",
           "DIO C'E' E HA SETE", "GLORIA A DIO CANE", "AVE MARIA MAIALA"]
COMET_LABELS = ["DIO CANE", "PORCO DIO", "DIO STELLA", "DIO LAMPIONE",
                "MADONNA COMETA", "DIO SATELLITE"]


def capanna(rng, occupant):
    """The stable with its sign and the occupant of the manger."""
    sign = rng.choice(SIGNS[occupant])
    rows = list(CAPANNA.rows)
    mask = list(CAPANNA.mask)
    text = sign.center(SIGN_W)
    rows[SIGN_ROW] = rows[SIGN_ROW][:SIGN_X] + text + rows[SIGN_ROW][SIGN_X + SIGN_W:]
    mask[SIGN_ROW] = mask[SIGN_ROW][:SIGN_X] + "r" * SIGN_W + mask[SIGN_ROW][SIGN_X + SIGN_W:]
    (top, topm), (low, lowm) = OCCUPANTS[occupant]
    for y, s, m in ((4, top, topm), (5, low, lowm)):
        rows[y] = rows[y][:MANGER_X] + s + rows[y][MANGER_X + 6:]
        mask[y] = mask[y][:MANGER_X] + m + mask[y][MANGER_X + 6:]
    return Sprite("capanna", rows, mask), sign


@dataclass
class Placed:
    name: str
    x: int
    y: int
    w: int
    h: int
    layer: str           # foreground, background, overlay
    faces: str = ""
    cells: frozenset = frozenset()   # the (x, y) it drew


@dataclass
class Scene:
    lines: list                                  # the IRC lines
    grid: list = field(default_factory=list)     # per row (chars, colours)
    placed: list = field(default_factory=list)
    occupant: str = ""
    sign: str = ""


class Canvas:
    def __init__(self, w=W, h=ART_H):
        self.w, self.h = w, h
        self.ch = [[" "] * w for _ in range(h)]
        self.col = [[None] * w for _ in range(h)]
        self.owner = [[""] * w for _ in range(h)]   # layer of whoever drew

    def put(self, x, y, c, col, layer):
        if 0 <= x < self.w and 0 <= y < self.h:
            self.ch[y][x], self.col[y][x], self.owner[y][x] = c, col, layer

    def blit(self, sp, x, y, layer):
        """Opaque between the first and last glyph of each row. Returns
        the cells it drew."""
        cells = set()
        for dy, row in enumerate(sp.rows):
            glyphs = [i for i, c in enumerate(row) if c != " "]
            if not glyphs:
                continue
            for dx in range(glyphs[0], glyphs[-1] + 1):
                c = row[dx]
                self.put(x + dx, y + dy, c,
                         sp.color_at(dx, dy) if c != " " else None, layer)
                cells.add((x + dx, y + dy))
        return cells

    def owner_at(self, x, y):
        if 0 <= x < self.w and 0 <= y < self.h:
            return self.owner[y][x]
        return "out"

    def paint(self, x, y, cells, layer):
        """A row of (glyph, colour letter) from x. Returns the cells."""
        for i, (c, col) in enumerate(cells):
            self.put(x + i, y, c, PALETTE[col] if c != " " else None, layer)
        return {(x + i, y) for i in range(len(cells))}

    def free(self, x, y, w, h, allow=()):
        """The box and one column around it, inside the grid, empty of
        everything but the layers in `allow`."""
        if x < 0 or y < 0 or x + w > self.w or y + h > self.h:
            return False
        for yy in range(y, y + h):
            for xx in range(max(0, x - 1), min(self.w, x + w + 1)):
                o = self.owner[yy][xx]
                if o and o not in allow:
                    return False
        return True

    def render(self):
        return [render_row(self.ch[y], self.col[y]) for y in range(self.h)]


def render_row(chars, cols):
    """One row as an IRC line: a colour code at each change of colour on a
    glyph, nothing on spaces, no trailing spaces, `\\x0f` at the end."""
    last = max((i for i, c in enumerate(chars) if c != " "), default=-1)
    out, cur = [], None
    for x in range(last + 1):
        c, col = chars[x], cols[x]
        if c != " " and col != cur:
            if col is None:
                out.append("\x0f")
            else:
                out.append(f"\x03{col:02d}")
                if c == ",":
                    out.append("\x02\x02")
            cur = col
        out.append(c)
    return "".join(out) + "\x0f"


# ------------------------------------------------------------- composing
# The extras: name, weight, how to build the group. A group stands together.
EXTRAS = [
    ("bue", 5, lambda r: [BUE_UBRIACO if r.random() < 0.35 else BUE]),
    ("asino", 5, lambda r: [ASINO]),
    ("pecore", 4, lambda r: [PECORA] * r.randint(1, 2)),
    ("pastore", 3, lambda r: [PASTORE]),
    ("magi", 3, lambda r: r.sample([MAGO_1, MAGO_2, MAGO_3], r.randint(2, 3))),
    ("maiale", 3, lambda r: [MAIALE]),
    ("fuoco", 2, lambda r: [FUOCO]),
    ("palma", 2, lambda r: [PALMA]),
    ("zampognaro", 2, lambda r: [ZAMPOGNARO]),
    ("caganer", 2, lambda r: [CAGANER]),
]
# These stand by the manger; the others go further out.
BY_THE_MANGER = {"bue", "asino"}


def pick_foreground(rng):
    """The pieces, left to right, each one facing the stable."""
    occupant = rng.choices(list(OCCUPANTS), weights=[4, 4, 1, 1, 1])[0]
    stable, sign = capanna(rng, occupant)
    core = [GIUSEPPE, stable, MARIA]
    if rng.random() < 0.5:
        core.reverse()
    width = sum(s.w for s in core) + len(core) - 1
    pool = list(EXTRAS)
    left, right = [], []        # index 0 = next to the core
    while pool:
        i = rng.choices(range(len(pool)), weights=[w for _, w, _ in pool])[0]
        name, _, build = pool.pop(i)
        group = build(rng)
        gw = sum(s.w for s in group) + len(group)
        if width + gw > W:
            continue
        width += gw
        side = left if rng.random() < 0.5 else right
        if name in BY_THE_MANGER:
            side.insert(0, group)
        else:
            side.append(group)
    order = [s for g in reversed(left) for s in reversed(g)]
    stable_i = len(order) + core.index(stable)
    order += core + [s for g in right for s in g]
    faced = []
    for i, s in enumerate(order):
        want = "r" if i < stable_i else "l"
        faced.append(mirror(s) if s.faces and s.faces != want else s)
    return faced, occupant, sign


def layout(rng, pieces):
    """x of each piece: one free column at least between two of them, the
    rest of the width spread at random over the gaps and the margins."""
    total = sum(s.w for s in pieces) + len(pieces) - 1
    spare = W - total
    slots = [0] * (len(pieces) + 1)
    for _ in range(spare):
        slots[rng.randrange(len(slots))] += 1
    xs, x = [], slots[0]
    for i, s in enumerate(pieces):
        xs.append(x)
        x += s.w + 1 + slots[i + 1]
    return xs


def hills(rng, cv, row):
    """A horizon of soft hills on `row`: flat runs and bumps, behind."""
    bumps = ["_.-'-._", "_.-~~-._", ".-'''-.", "_,.-~-.,_", "_.-''-._", ".-."]
    s = ""
    while len(s) < W:
        s += "_" * rng.randint(0, 4) + rng.choice(bumps)
    s = s[:W]
    for x, c in enumerate(s):
        if not cv.owner_at(x, row):
            cv.put(x, row, c, PALETTE["g"], "hills")


def background(rng, cv, placed):
    """Hills on the horizon, and on them a church, a village, both or
    neither, only where the foreground leaves them whole."""
    hills(rng, cv, HORIZON)
    what = rng.choices(["chiesa", "paese", "tutto", "niente"],
                       weights=[3, 3, 2, 1])[0]
    items = []
    if what in ("chiesa", "tutto"):
        items.append(CHIESA)
    if what in ("paese", "tutto"):
        items += [CASETTA] * rng.randint(2, 3)
    for sp in items:
        y = HORIZON - sp.h + 1
        spot = free_spot(rng, cv, sp.w, sp.h, [y])
        if spot:
            drawn = cv.blit(sp, spot[0], y, "background")
            placed.append(Placed(sp.name, spot[0], y, sp.w, sp.h, "background",
                                 cells=frozenset(drawn)))


def free_spot(rng, cv, w, h, rows, near=None):
    """A spot for a w*h box with its top in `rows`, free of everything but
    the hills, or None. `near` = (offset, column): the box's column
    `offset` rather close to `column`, give or take."""
    spots = [(x, y) for y in rows for x in range(W - w + 1)
             if cv.free(x, y, w, h, allow=("hills",))]
    if not spots:
        return None
    if near is None:
        return rng.choice(spots)
    off, col = near
    return min(spots, key=lambda s: abs(s[0] + off - col) + rng.uniform(0, 16))


def comet(rng, cv, placed, over):
    """The comet with its tail, sometimes a label, the head over the
    column `over` (the stable), give or take."""
    tail = rng.choice(["..--~~==", ". .-~=~==", "  .-~~-==", ".,-~~===", "-~~--==="])
    label = rng.choice(COMET_LABELS) if rng.random() < 0.7 else ""
    body = [(c, "c") for c in tail] + [("*", "y")]
    if rng.random() < 0.5:                       # flying left
        body = [(c.translate(MIRROR), col) for c, col in reversed(body)]
        cells = body + ([(" ", "."), (" ", ".")] + [(c, "o") for c in label] if label else [])
        head = 0
    else:
        cells = ([(c, "o") for c in label] + [(" ", "."), (" ", ".")] if label else []) + body
        head = len(cells) - 1
    spot = free_spot(rng, cv, len(cells), 1, range(0, 3), near=(head, over))
    if spot:
        drawn = cv.paint(spot[0], spot[1], cells, "overlay")
        placed.append(Placed("cometa", spot[0], spot[1], len(cells), 1, "overlay",
                             cells=frozenset(drawn)))


def angel(rng, cv, placed):
    """An angel holding a banner, in the sky."""
    flag = [(c, "r" if c.isalnum() or c == "'" else "y")
            for c in "~{ " + rng.choice(BANNERS) + " }~"]
    w = ANGELO.w + len(flag)
    spot = free_spot(rng, cv, w, ANGELO.h, range(0, 2))
    if not spot:
        return
    x, y = spot
    if rng.random() < 0.5:                       # banner on the right
        drawn = cv.blit(ANGELO, x, y, "overlay")
        drawn |= cv.paint(x + ANGELO.w, y + 1, flag, "overlay")
    else:
        drawn = cv.blit(mirror(ANGELO), x + len(flag), y, "overlay")
        drawn |= cv.paint(x, y + 1, flag, "overlay")
    placed.append(Placed("angelo", x, y, w, ANGELO.h, "overlay",
                         cells=frozenset(drawn)))


def moon(rng, cv, placed):
    spot = free_spot(rng, cv, LUNA.w, LUNA.h, range(0, 2))
    if spot:
        drawn = cv.blit(LUNA, spot[0], spot[1], "overlay")
        placed.append(Placed("luna", spot[0], spot[1], LUNA.w, LUNA.h, "overlay",
                             cells=frozenset(drawn)))


def bubbles(rng, cv, placed, pieces):
    """One or two speech bubbles: the text two rows over a head, and a tail
    down to it, on the end of the piece that it looks towards."""
    talkers = [p for p in pieces if BUBBLES.get(p.name)]
    rng.shuffle(talkers)
    want, said = rng.choice([1, 2, 2]), 0
    for p in talkers:
        if said == want:
            break
        text = "(" + rng.choice(BUBBLES[p.name]) + ")"
        head = {"l": p.x + 1, "r": p.x + p.w - 2}.get(p.faces, p.x + p.w // 2)
        y = p.y - 2
        if y < 0 or not cv.free(head, y + 1, 1, 1, allow=("hills",)):
            continue
        xs = [x for x in range(head - len(text) + 2, head)
              if cv.free(x, y, len(text), 1, allow=("hills",))]
        if not xs:
            continue
        x = rng.choice(xs)
        drawn = cv.paint(x, y, [(c, "G" if c in "()" else ".") for c in text], "overlay")
        drawn |= cv.paint(head, y + 1, [("\\" if head > x + len(text) // 2 else "/", "G")],
                          "overlay")
        placed.append(Placed("bubble", x, y, len(text), 2, "overlay",
                             cells=frozenset(drawn)))
        said += 1


def sky(rng, cv, snow):
    """Stars in the empty cells above the horizon, one per row at least,
    never glued to something else; with `snow`, flakes all over it too."""
    def lonely(x, y):
        return not any(cv.owner_at(x + d, y) not in ("", "out") for d in (-1, 0, 1))

    for y in range(HORIZON):
        empty = [x for x in range(W) if lonely(x, y)]
        if not empty:
            continue
        n = max(1, min(len(empty), rng.randint(0, 4)))
        for x in rng.sample(empty, n):
            c = rng.choice(".....''*+`")
            col = rng.choice("yLcG")
            cv.put(x, y, c, PALETTE[col], "sky")
    if snow:
        for y in range(HORIZON):
            for x in range(W):
                if lonely(x, y) and rng.random() < 0.06:
                    cv.put(x, y, rng.choice(".*.,'"), PALETTE[rng.choice("LcL")], "sky")


def ground(rng, cv):
    drifts = ["_.-~-._", ".-'-.", "_,.-~~-.,_", "__", "___", "_.~._", "-~-"]
    s = ""
    while len(s) < W:
        s += rng.choice(drifts)
    s = s[:W]
    for x, c in enumerate(s):
        col = "L"
        if c in ",." and rng.random() < 0.3:
            col = "g"
        cv.put(x, GROUND, c, PALETTE[col], "ground")


def compose(rng):
    cv = Canvas()
    placed = []
    pieces, occupant, sign = pick_foreground(rng)
    xs = layout(rng, pieces)
    fg = []
    for sp, x in zip(pieces, xs):
        y = BASE - sp.h + 1
        drawn = cv.blit(sp, x, y, "foreground")
        fg.append(Placed(sp.name, x, y, sp.w, sp.h, "foreground", sp.faces,
                         frozenset(drawn)))
    placed += fg
    stable = next(p for p in fg if p.name == "capanna")
    background(rng, cv, placed)
    if rng.random() < 0.75:
        comet(rng, cv, placed, stable.x + stable.w // 2)
    if rng.random() < 0.5:
        angel(rng, cv, placed)
    if rng.random() < 0.25:
        moon(rng, cv, placed)
    bubbles(rng, cv, placed, fg)
    sky(rng, cv, snow=rng.random() < 0.3)
    ground(rng, cv)
    grid = [(list(cv.ch[y]), list(cv.col[y])) for y in range(cv.h)]
    return Scene(cv.render(), grid, placed, occupant, sign)


def scene(rng):
    """The art rows of one scene, as IRC lines."""
    return compose(rng).lines


# -------------------------------------------------------------- greetings
def load_auguri(path=AUGURI_FILE):
    """One greeting per line; blank lines and `#` comments skipped."""
    out = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        s = raw.strip()
        if s and not s.startswith("#"):
            out.append(s)
    return out


AUGURI = load_auguri()

# The cooldown answer, once per cooldown in a channel. `{fra}` = how long.
CHIUSO = [
    "il presepe riapre fra {fra}: il bue sta ancora smaltendo",
    "presepe chiuso per {fra}, la Madonna allatta e non vuole gente",
    "fra {fra}: i pastori stanno ricomprando le pecore",
    "{fra} di pazienza, porco dio, il muschio va annaffiato",
    "il bambinello e' in pausa sigaretta, torna fra {fra}",
]


def chiuso(rng, seconds):
    """The line of a closed presepe that reopens in `seconds`."""
    m = -(-int(seconds) // 60)
    return rng.choice(CHIUSO).format(fra="un minuto" if m <= 1 else f"{m} minuti")


def greeting(template, to):
    """The greeting line: the target in bold, the rest in red and green by
    word, festive and cheap (one code per word)."""
    words = template.split(" ")
    out = []
    for i, w in enumerate(words):
        col = "04" if i % 2 == 0 else "03"
        w = w.replace("{to}", f"\x02{to}\x02")
        out.append(f"\x03{col}{w}")
    return " ".join(out) + "\x0f"


# ------------------------------------------------------------------- CLI
ANSI = {None: "\x1b[39m", 2: "\x1b[34m", 3: "\x1b[32m", 4: "\x1b[91m",
        5: "\x1b[33m", 6: "\x1b[35m", 7: "\x1b[38;5;208m", 8: "\x1b[93m",
        9: "\x1b[92m", 10: "\x1b[36m", 11: "\x1b[96m", 12: "\x1b[94m",
        13: "\x1b[95m", 14: "\x1b[90m", 15: "\x1b[37m", 0: "\x1b[97m",
        1: "\x1b[30m"}
CODE = re.compile(r"\x03(\d{1,2})(?:,(\d{1,2}))?|\x03|\x02|\x0f|\x1d|\x1f|\x16")


def to_ansi(line):
    """mIRC codes -> ANSI, for a terminal."""
    bold = False

    def sub(m):
        nonlocal bold
        t = m.group(0)
        if t == "\x02":
            bold = not bold
            return "\x1b[1m" if bold else "\x1b[22m"
        if t == "\x0f":
            bold = False
            return "\x1b[0m"
        if m.group(1):
            return ANSI.get(int(m.group(1)), "")
        return ANSI[None] if t == "\x03" else ""
    return CODE.sub(sub, line) + "\x1b[0m"


def strip_codes(line):
    return CODE.sub("", line)


def main(argv):
    seed, ansi, to = None, False, "tutti"
    args = list(argv)
    while args:
        a = args.pop(0)
        if a == "--ansi":
            ansi = True
        elif a == "--to" and args:
            to = args.pop(0)
        else:
            seed = int(a)
    rng = random.Random(seed)
    lines = scene(rng) + [greeting(rng.choice(AUGURI), to)]
    for ln in lines:
        print(to_ansi(ln) if ansi else ln)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
