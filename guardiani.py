#!/usr/bin/env python3
"""guardiani — a few bots guard a list of people on a network without services.

Where the bots hold ops they op the protected people, and they kick whoever
deops or kicks one of them or one of the bots, with a kick message in the
register of «ao?!».

Identity is the MASK, never the nick: a person is `nick!ident@host`, and a
nick alone on a network without services is free for anyone to take. Masks
are learned from
every prefixed line in the bot log (JOIN, PRIVMSG, NICK...), so the log is
replayed at startup to know who is who before the first event arrives.

One process, several bots: GUARD_LOG / GUARD_FIFO are comma lists paired by
position, and each bot acts only through its own FIFO on what its own log
shows (its ops, its channels). Both bots seeing the same deop both react;
the second kick finds nobody and the server drops it. Harmless.

Bitch mode (after a channel was taken over): on the channels in GUARD_BITCH,
an op handed to anyone but a protected mask is taken back. Ops are transitive
on a network without services: one outsider with @ gives the channel to
whoever HE trusts, and so on down to a botnet that kicks everybody in the same
second. Kicking back after a mass-kick is too late; refusing the first foreign
op is not. Server-granted ops (netsplit riding) are taken back too.
Who handed it out decides the rest: an outsider is deopped and kicked; a
protected mask keeps its own op, and that includes the owner, since a trusted
person handing @ to an outsider is exactly how a channel is lost. To op
someone new, put their mask in GUARD_MASKS. The +R list (ircd 2.11's
reop-when-opless) can
be changed only by a protected mask: anyone else's edit is reverted, since
the first thing a taker does is wipe it.
Ops found already in place when a bot joins are left alone outside bitch
mode. On a bitch channel they are checked after the WHO (below): whoever
got @ while the guardians were away loses it. A non-protected user who
sets a mode there holds an op he should not have: he is deopped, and the
modes that lock the guardians out (+b on a protected mask, +k, +i, +l)
are reverted.

Masks come from prefixed lines, and a nick that only shows up in NAMES
carries none: whoever holds a nick now may not be who held it when the
bot last saw it. So a NAMES nick the bot has not been watching all along
loses its old mask, and every join is followed by a WHO whose replies say
who is who; the ops and the bitch checks of a join wait for its end.

Env:
  GUARD_LOG    comma list of bot logs (required)
  GUARD_FIFO   comma list of bot FIFOs, paired with GUARD_LOG by position
               (required; an empty entry = mute, for dry runs)
  GUARD_MASKS  comma list of protected user@host globs (the people and the
               guardians themselves)
  GUARD_MASKS_FILE  the same, one per line, `#` comments; adds to GUARD_MASKS.
               At least one mask, from either, is required.
  GUARD_BITCH  comma list of channels where bitch mode is on (default none)
"""
import fnmatch, itertools, os, random, re, subprocess, sys

from ircgame import read_list_file

LOGS = os.environ.get("GUARD_LOG", "").split(",")
FIFOS = os.environ.get("GUARD_FIFO", "").split(",")
def load_masks():
    """GUARD_MASKS plus the lines of GUARD_MASKS_FILE, normalised."""
    path = os.environ.get("GUARD_MASKS_FILE", "").strip()
    items = os.environ.get("GUARD_MASKS", "").split(",") + (read_list_file(path) if path else [])
    return {m.strip().lstrip("~").casefold() for m in items if m.strip()}


MASKS = load_masks()

BITCH = {c.strip().casefold() for c in os.environ.get("GUARD_BITCH", "").split(",")
         if c.strip()}
# ircd 2.11 takes at most three parameterised modes per MODE line.
MODES_PER_LINE = 3
# The defence (deop, kick, undoing +R or a lockout) as FIFO verb. A bot whose
# outbox has a first lane (claude-ircbot's FIRST) sends it ahead of the re-ops
# a netjoin queued; GUARD_FIRST=1 says the bots behind GUARD_FIFO have it.
# Without it, RAW: a bot that does not know FIRST would drop the line.
DEFEND = "FIRST" if os.environ.get("GUARD_FIRST") == "1" else "RAW"

KICK_MSGS = ["ao?!", "ao?! ma che fai", "ao?! giù le mani", "ao?! e mo' esci"]

LINE = re.compile(r'^\S+ < :(?P<src>\S+) (?P<cmd>\S+)(?: (?P<args>.*?))?\s*$')
# Channel modes that take an argument; l only when it is set.
ARG_MODES = set("ovbeIRk")


def norm(mask):
    user, _, host = mask.partition("@")
    return f"{user.lstrip('~')}@{host}".casefold()


def protected(mask):
    """A GUARD_MASKS entry may be a glob (`*@*.example.org`)."""
    return mask is not None and any(fnmatch.fnmatchcase(mask, m) for m in MASKS)


def irc_match(pattern, text):
    """IRC glob: only * and ? are special, `[` is a plain nick character."""
    rx = "".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in pattern)
    return re.fullmatch(rx, text, re.DOTALL) is not None


def split_args(args):
    if args is None:
        return []
    head, sep, trailing = args.partition(" :")
    if args.startswith(":"):
        return [args[1:]]
    out = head.split()
    return out + [trailing] if sep else out


class Guard:
    """What one bot knows: its nick, and who sits where with which ops."""

    def __init__(self, world, fifo):
        self.world, self.fifo = world, fifo
        self.me = None
        self.chans = {}         # chan -> {nick_cf: is_op}
        self.pending = {}       # chan -> {nick_cf}: to op once the server is caught up
        self.sync = None        # the PING token in flight, if any
        self.tokens = itertools.count(1)
        world.guards.append(self)

    def op(self, chan):
        return bool(self.me) and self.chans.get(chan, {}).get(self.me.casefold(), False)

    def send(self, line, out):
        if out is not None:
            out.append((self.fifo, line))

    def op_protected(self, chan, out, only=None):
        """Queue for the next flush every protected nick in `chan` (or just
        `only`) sitting there without ops. Nothing is queued on replay."""
        if out is None or not self.op(chan):
            return
        nicks = self.chans[chan] if only is None else (only,)
        self.pending.setdefault(chan, set()).update(nicks)

    def flush(self, out):
        """Ops wait for the server: a PING goes out, and what is queued is
        opped when its PONG comes back. The server answers a PING after every
        line it sent before reading it, and a netjoin sends its JOINs and its
        own re-ops together: by the PONG, whoever the netjoin opped shows as
        op. Where the log's reads split the burst is no boundary at all: the
        bot writes the log a line at a time (2026-12-21 16:57, nine `+o` for
        nicks the server was re-opping in the same second)."""
        if self.sync is None and any(self.pending.values()):
            self.sync = f"guard{next(self.tokens)}"
            self.send(f"RAW:guard PING :{self.sync}", out)

    def release(self, out):
        """Op what was queued, three per line: once per nick, and only those
        still in the channel without ops."""
        for chan, queued in self.pending.items():
            if not self.op(chan):
                continue
            todo = [self.world.nicks.get(n, n) for n, is_op in self.chans[chan].items()
                    if n in queued and not is_op and self.world.trusted(n)
                    and n != self.me.casefold()]
            self.modes(chan, "+", "o", todo, out)
        self.pending = {}

    def modes(self, chan, sign, letter, args, out, verb="RAW"):
        """Send `sign letter*n args` in batches the server accepts."""
        for i in range(0, len(args), MODES_PER_LINE):
            batch = args[i:i + MODES_PER_LINE]
            self.send(f"{verb}:guard MODE {chan} {sign}{letter * len(batch)} {' '.join(batch)}", out)

    def bitch(self, chan, nick, user_actor, foreign_ops, r_changes, lockout,
              punished, out):
        """Take back every op given to an outsider, the op of an outsider who
        set any mode at all (he should not hold one), +R edits and lockout
        modes that did not come from a protected mask."""
        if chan not in BITCH or not self.op(chan):
            return
        deop = list(dict.fromkeys(foreign_ops))
        if user_actor and nick.casefold() in self.chans.get(chan, {}) \
                and nick not in deop:
            deop.append(nick)
        if deop:
            self.modes(chan, "-", "o", deop, out, DEFEND)
        if user_actor:
            for sign, mask in r_changes:
                self.send(f"{DEFEND}:guard MODE {chan} {'-' if sign == '+' else '+'}R {mask}", out)
            for letter, arg in lockout:
                self.send(f"{DEFEND}:guard MODE {chan} -{letter}{' ' + arg if arg else ''}", out)
        if user_actor and not punished and (foreign_ops or lockout):
            self.punish(chan, nick, out)

    def sweep(self, chan, out):
        """After a WHO on a bitch channel: nobody outside the masks keeps @."""
        if chan not in BITCH or not self.op(chan):
            return
        deop = [self.world.nicks.get(n, n) for n, is_op in self.chans[chan].items()
                if is_op and n != self.me.casefold() and not self.world.trusted(n)]
        self.modes(chan, "-", "o", deop, out, DEFEND)

    def punish(self, chan, actor, out):
        if self.op(chan) and actor.casefold() in self.chans.get(chan, {}):
            self.send(f"{DEFEND}:guard KICK {chan} {actor} :{random.choice(KICK_MSGS)}", out)

    def handle(self, src, cmd, a, out):
        nick, bang, mask = src.partition("!")
        cf = nick.casefold()
        user_actor = bool(bang) and not self.world.trusted_mask(mask)

        if cmd == "001" and a:
            self.me, self.chans, self.pending, self.sync = a[0], {}, {}, None
        elif cmd == "PONG" and a and self.sync is not None and a[-1] == self.sync:
            self.sync = None
            self.release(out)
        elif cmd == "353" and len(a) >= 4:
            chan = a[2].casefold()
            for n in a[3].split():
                bare = n.lstrip("@+")
                if not self.world.watched(bare.casefold()):
                    self.world.masks.pop(bare.casefold(), None)
                self.chans.setdefault(chan, {})[bare.casefold()] = n.startswith("@")
                self.world.nicks.setdefault(bare.casefold(), bare)
        elif cmd == "366" and len(a) >= 2:
            self.send(f"RAW:guard WHO {a[1]}", out)
        elif cmd == "352" and len(a) >= 7:
            chan, n = a[1].casefold(), a[5]
            self.world.masks[n.casefold()] = norm(f"{a[2]}@{a[3]}")
            self.world.nicks[n.casefold()] = n
            if chan in self.chans:
                self.chans[chan][n.casefold()] = "@" in a[6]
        elif cmd == "315" and len(a) >= 2:
            chan = a[1].casefold()
            if chan in self.chans:
                self.op_protected(chan, out)
                self.sweep(chan, out)
        elif cmd == "JOIN" and a:
            chan = a[0].casefold()
            if self.me and cf == self.me.casefold():
                self.chans[chan] = {}
            self.chans.setdefault(chan, {})[cf] = False
            if self.world.trusted(cf):
                self.op_protected(chan, out, only=cf)
        elif cmd == "PART" and a:
            self.chans.get(a[0].casefold(), {}).pop(cf, None)
            if self.me and cf == self.me.casefold():
                self.chans.pop(a[0].casefold(), None)
        elif cmd == "QUIT":
            for members in self.chans.values():
                members.pop(cf, None)
        elif cmd == "NICK" and a:
            new = a[0]
            for members in self.chans.values():
                if cf in members:
                    members[new.casefold()] = members.pop(cf)
            for queued in self.pending.values():
                if cf in queued:
                    queued.discard(cf)
                    queued.add(new.casefold())
            if self.me and cf == self.me.casefold():
                self.me = new
        elif cmd == "KICK" and len(a) >= 2:
            chan, target = a[0].casefold(), a[1].casefold()
            victim_trusted = self.world.trusted(target)
            self.chans.get(chan, {}).pop(target, None)
            if self.me and target == self.me.casefold():
                self.chans.pop(chan, None)
            elif victim_trusted and user_actor:
                self.punish(chan, nick, out)
        elif cmd == "MODE" and len(a) >= 2 and a[0][:1] in "#&!+":
            chan = a[0].casefold()
            members = self.chans.setdefault(chan, {})
            sign, args, deopped, opped_me = "+", a[2:], [], False
            foreign_ops, r_changes, lockout = [], [], []
            for c in a[1]:
                if c in "+-":
                    sign = c
                    continue
                if c == "i" and sign == "+":
                    lockout.append(("i", None))
                if c not in ARG_MODES and not (c == "l" and sign == "+"):
                    continue
                arg = args.pop(0) if args else None
                if c == "R" and arg is not None:
                    r_changes.append((sign, arg))
                    continue
                if sign == "+" and c == "l":
                    lockout.append(("l", None))
                if sign == "+" and c == "k":
                    lockout.append(("k", arg))
                if sign == "+" and c == "b" and arg and self.world.bans_protected(arg):
                    lockout.append(("b", arg))
                if c != "o" or arg is None:
                    continue
                members[arg.casefold()] = sign == "+"
                if sign == "-" and self.world.trusted(arg.casefold()):
                    deopped.append(arg)
                if sign == "+" and self.me and arg.casefold() == self.me.casefold():
                    opped_me = True
                elif sign == "+" and not self.world.trusted(arg.casefold()):
                    foreign_ops.append(arg)
            # A protected person deopping himself (or a guardian doing it) stays deopped.
            punished = bool(deopped and user_actor)
            if punished:
                self.punish(chan, nick, out)
            if punished or opped_me:
                self.op_protected(chan, out)
            self.bitch(chan, nick, user_actor, foreign_ops, r_changes, lockout,
                       punished, out)


class World:
    """What every bot shares: the network's nick -> mask map."""

    def __init__(self):
        self.masks = {}         # nick_cf -> normalized user@host
        self.nicks = {}         # nick_cf -> nick as spelled
        self.guards = []

    def watched(self, nick_cf):
        """Sitting in a channel of some guard: its NICKs and QUITs were seen."""
        return any(nick_cf in members for guard in self.guards
                   for members in guard.chans.values())

    def bans_protected(self, ban):
        """Whether `ban` hits a protected nick the bots know (here or gone)."""
        ban = ban.casefold()
        for n, mask in self.masks.items():
            if protected(mask):
                user, _, host = mask.partition("@")
                if any(irc_match(ban, f"{n}!{u}@{host}") for u in (user, "~" + user)):
                    return True
        return False

    def trusted_mask(self, mask):
        return protected(norm(mask))

    def trusted(self, nick_cf):
        return protected(self.masks.get(nick_cf))

    def learn(self, src, cmd, a):
        nick, bang, mask = src.partition("!")
        if not bang:
            return
        self.masks[nick.casefold()] = norm(mask)
        self.nicks[nick.casefold()] = nick
        if cmd == "NICK" and a:
            self.masks[a[0].casefold()] = self.masks.pop(nick.casefold())
            self.nicks[a[0].casefold()] = a[0]


def feed(world, guard, line, out):
    m = LINE.match(line)
    if not m:
        return
    a = split_args(m.group("args"))
    # The mask is learned BEFORE handling, so a protected JOIN counts as protected;
    # a NICK is learned AFTER, so the handler still finds the old nick.
    if m.group("cmd") != "NICK":
        world.learn(m.group("src"), m.group("cmd"), a)
    guard.handle(m.group("src"), m.group("cmd"), a, out)
    if m.group("cmd") == "NICK":
        world.learn(m.group("src"), m.group("cmd"), a)


def write(fifo, line):
    """Non-blocking: with no reader (bot down) skip instead of hanging."""
    if not fifo:
        return
    try:
        fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
    except OSError:
        return
    try:
        os.write(fd, (line + "\n").encode())
    except OSError:
        pass
    finally:
        os.close(fd)


def main():
    if not any(LOGS):
        sys.exit("GUARD_LOG is required")
    if "GUARD_FIFO" not in os.environ:
        sys.exit("GUARD_FIFO is required ('' entries stay mute)")
    if not MASKS:
        sys.exit("GUARD_MASKS or GUARD_MASKS_FILE is required: nobody to guard")
    world = World()
    guards = {log: Guard(world, fifo) for log, fifo in zip(LOGS, FIFOS)}
    # Replay mute: who is who, and where each bot holds ops, as of now.
    for log, guard in guards.items():
        try:
            with open(log, errors="replace") as f:
                for line in f:
                    feed(world, guard, line, None)
        except FileNotFoundError:
            pass
    # What happened while nobody was watching: ask again, the WHO ends run
    # the same checks as a join.
    for guard in guards.values():
        for chan in guard.chans:
            write(guard.fifo, f"RAW:guard WHO {chan}")
    p = subprocess.Popen(["tail", "-F", "-n", "0", *LOGS], stdout=subprocess.PIPE)
    guard = guards[LOGS[0]]
    fd, rest = p.stdout.fileno(), b""
    # After each read, the ops queued so far wait for the PING (Guard.flush).
    while chunk := os.read(fd, 65536):
        *lines, rest = (rest + chunk).split(b"\n")
        out = []
        for raw in lines:
            line = raw.decode(errors="replace")
            m = re.fullmatch(r"==> (.*) <==", line)
            if m and m.group(1) in guards:
                guard = guards[m.group(1)]
                continue
            feed(world, guard, line, out)
        for gd in guards.values():
            gd.flush(out)
        for fifo, cmd in out:
            write(fifo, cmd)


if __name__ == "__main__":
    main()
