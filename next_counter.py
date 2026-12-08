#!/usr/bin/env python3
"""next_counter — a "what ships next" poll sidecar.

Same shape as cena_counter.py: tail bot.log, match a chan command, keep
state, re-render a public json that a static page can poll.

Semantics:

  * `!next <slug>` casts a vote. One nick holds ONE vote and the LAST vote
    replaces the previous one, exactly like !cena.
  * The ballot is a CLOSED list (NEXT_BALLOT): a slug outside the list is not
    a write-in, it gets the ballot back and changes nothing. Renamed slugs
    keep their old spelling as ALIASES, so a voter who types the term the
    issue itself uses is not silently dropped.
  * Bare `!next` asks for the standings and gets ONE line back in channel.
    A cast vote is SILENT — same reasoning as !cena: the page is the
    feedback surface, and an ack per vote spams the channel.
  * `!wat <slug>`: what an option is, and the link to its issue.
  * Not a poll command, but lives here: `!list` / `!lista` in NEXT_LIST_CHAN
    gets one throttled line, NEXT_LIST_LINE (see LIST_PAT).

Two files, split by write pattern (same reasoning as cena_counter):

  * PRIVATE state (STATE)  — canonical.
  * PUBLIC json  (OUT_JSON) — projection, for a static page.

Nick is the only identifier stored. NEVER host/ident/ip.

CLI:
  next_counter.py            run the daemon (tail + append)
  next_counter.py list       print current standings (from public json)
  next_counter.py backfill   (re)build state from bot.log history, no daemon

Env (the daemon and backfill need all but the last four):
  NEXT_BALLOT  json: {"title", "issues_url", "options": {slug: [issue, label]},
               "aliases": {alias: slug}}
  NEXT_LOG     bot logs, comma separated
  NEXT_FIFO    bot FIFOs, comma separated, paired with NEXT_LOG by position
               ('' disables talking): one ballot fed by several networks,
               each answered on its own bot
  NEXT_STATE   path of the private state json
  NEXT_OUT     path of the public next.json
  NEXT_CHANS   comma-separated channels the poll listens on
  NEXT_NICK_ALIASES  `alias=nick,...`: one vote per person, not per nick
  NEXT_LIST_CHAN     the channel where `!list` gets a pointer (default none)
  NEXT_LIST_LINE     the pointer, `{nick}` filled in (default none: no pointer)
  NEXT_LIST_IGNORE   nicks (other bots) that never get it, comma separated
"""
import json, os, re, subprocess, sys, time
from pathlib import Path

import ircgame


def _path(name):
    value = os.environ.get(name, "").strip()
    return Path(value) if value else None


LOGS = [x for x in os.environ.get("NEXT_LOG", "").split(",") if x.strip()]
STATE = _path("NEXT_STATE")
OUT_JSON = _path("NEXT_OUT")
# '' disables the channel reply entirely (dry runs must stay mute).
FIFOS = os.environ.get("NEXT_FIFO", "").split(",")
# The FIFO of the log the current line came from; the daemon switches it.
FIFO = FIFOS[0]
POLL_CHANS = set(filter(None, os.environ.get("NEXT_CHANS", "").split(",")))


def load_ballot(path):
    """(title, issues_url, {slug: (issue, label)}, {alias: slug}) from the
    NEXT_BALLOT json. Every alias resolves INTO the closed list."""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        options = {k.casefold(): (int(n), str(lbl)) for k, (n, lbl) in d["options"].items()}
        aliases = {k.casefold(): v.casefold() for k, v in d.get("aliases", {}).items()}
    except (OSError, ValueError, KeyError, TypeError) as e:
        sys.exit(f"NEXT_BALLOT {path}: {e}")
    bad = sorted(a for a, slug in aliases.items() if slug not in options)
    if bad:
        sys.exit(f"NEXT_BALLOT {path}: aliases outside the ballot: {bad}")
    return d.get("title", ""), d.get("issues_url", ""), options, aliases


_BALLOT = os.environ.get("NEXT_BALLOT", "").strip()
TITLE, REPO_URL, OPTIONS, ALIASES = load_ballot(_BALLOT) if _BALLOT else ("", "", {}, {})

# Line must START with the command so meta-chatter mentioning it can't vote.
# A space after the bang is tolerated: phone keyboards autocorrect "!next" to
# "! Next", same fix cena_counter needed.
NEXT_PAT = re.compile(r'^!\s*next(?:\s+(?P<args>.*\S))?\s*$', re.IGNORECASE)
# `!nextsearch` — the command run into its argument. Dying silent here reads
# as "the bot ate my vote", so answer with the syntax instead.
TYPO_PAT = re.compile(r'^!\s*next\S', re.IGNORECASE)
# `!wat <opzione>` — read-only lookup, never touches the tally. Someone asking
# what an option IS is not casting a vote for it.
WAT_PAT = re.compile(r'^!\s*wat(?:\s+(?P<args>.*\S))?\s*$', re.IGNORECASE)
WAT_TYPO_PAT = re.compile(r'^!\s*wat\S', re.IGNORECASE)

# `!list` / `!lista` in NEXT_LIST_CHAN: people walk in asking for a gag that
# lives elsewhere, and get pointed there, in channel, one line. This sidecar
# because it already listens on that channel. Read-only like `!wat`, and
# throttled per nick AND per channel, so neither one lister nor several can
# turn the pointer into a flood. No channel or no line: no pointer.
LIST_PAT = re.compile(r'^!\s*lista?(?:\s.*)?$', re.IGNORECASE)
LIST_CHAN = os.environ.get("NEXT_LIST_CHAN", "").strip()
LIST_LINE = os.environ.get("NEXT_LIST_LINE", "").strip()
LIST_NICK_SEC = 600
LIST_CHAN_SEC = 60
# The other bots: a bot firing `!list` must not get an answer from another bot.
LIST_IGNORE = {n.strip().casefold() for n in os.environ.get("NEXT_LIST_IGNORE", "").split(",")
               if n.strip()}
_list_by_nick = {}
_list_by_chan = {}

SLUG_MAX = 24

PRIVMSG_PAT = re.compile(
    r'< :(?P<nick>[^!@\s]+)!(?P<ident>[^@\s]+)@(?P<host>\S+)\s+'
    r'PRIVMSG\s+(?P<chan>#\S+)\s+:(?P<text>.*?)$',
    re.MULTILINE,
)

NICK_ALIASES = ircgame.nick_aliases("NEXT_NICK_ALIASES")


def canon_nick(n):
    return NICK_ALIASES.get(n.casefold(), n)


def resolve(slug):
    """Slug (or alias) -> canonical slug, or None if off the ballot."""
    s = re.sub(r'[\x00-\x1f]', '', slug).strip().casefold()[:SLUG_MAX]
    s = ALIASES.get(s, s)
    return s if s in OPTIONS else None


def empty():
    return {"votes": {}}


def load():
    if STATE.exists():
        try:
            d = json.loads(STATE.read_text())
            votes = d.get("votes", {})
            if isinstance(votes, dict):
                # A slug renamed on the ballot must not silently void the
                # votes cast under the old spelling: resolve() knows the old
                # name as an alias, so migrate them on the way in.
                for v in votes.values():
                    s = resolve(v.get("slug", ""))
                    if s:
                        v["slug"] = s
                return {"votes": votes}
        except Exception:
            pass
    return empty()


def _atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def tally(votes):
    """Standings, most-voted first, ties broken by slug.

    Every ballot option is present even at zero, so the page shows the whole
    slate instead of hiding what nobody picked yet — a zero row is a fact.

    Counting heads: `votes` is keyed by canonical nick, so a nick that voted
    five times contributes once by construction.
    """
    rows = {s: {"slug": s, "issue": n, "label": lbl, "count": 0, "nicks": []}
            for s, (n, lbl) in OPTIONS.items()}
    for v in votes.values():
        e = rows.get(v["slug"])
        if e is None:      # slug retired from the ballot after the vote landed
            continue
        e["count"] += 1
        e["nicks"].append(v["nick"])
    return sorted(rows.values(), key=lambda e: (-e["count"], e["slug"]))


def save(data):
    _atomic_write(STATE, json.dumps(data, indent=2, ensure_ascii=False))
    votes = data["votes"]
    public = sorted(
        ({"nick": v["nick"], "slug": v["slug"], "ts": v["ts"]}
         for v in votes.values()),
        key=lambda v: v["ts"],
    )
    doc = {
        "title": TITLE,
        "issues_url": REPO_URL,
        "count": len(votes),
        "options": tally(votes),
        "votes": public,
    }
    _atomic_write(OUT_JSON, json.dumps(doc, indent=2, ensure_ascii=False))


def ballot_line():
    return "Opzioni: " + " ".join(sorted(OPTIONS))


def standings_line(votes):
    """One line: who is winning, and the whole rest of the slate.

    The unvoted options are always named. A standings line that only lists
    what has votes hides the ballot from whoever arrives late, and an option
    nobody can see is an option nobody can pick.
    """
    if not votes:
        return (f"Nessun voto ancora. `!next <opzione>` per aprire, "
                f"`!wat <opzione>` per la issue. {ballot_line()}")
    rows = tally(votes)
    voted = [e for e in rows if e["count"]]
    zero = [e["slug"] for e in rows if not e["count"]]
    body = ", ".join(f"{e['slug']} {e['count']}" for e in voted)
    n = len(votes)
    line = f"🗳 {n} {'voto' if n == 1 else 'voti'} — {body}"
    if zero:
        line += f" · a zero: {', '.join(zero)}"
    return line + " · `!wat <opzione>` per la issue"


def issue_line(slug):
    """`!wat voice` -> what it is and where to read the whole thing."""
    num, label = OPTIONS[slug]
    return f"{slug} — {label} — {REPO_URL}{num}"


def say(chan, text):
    """One line to the bot FIFO. Non-blocking open: with no reader we get
    ENXIO and skip, instead of hanging the daemon forever on a dead bot."""
    if not FIFO:
        return
    try:
        fd = os.open(FIFO, os.O_WRONLY | os.O_NONBLOCK)
    except OSError:
        return
    try:
        # SAY:next — origin tag, log-only; see bot.py process_cmd.
        os.write(fd, f"SAY:next {chan} {text}\n".encode())
    except OSError:
        pass
    finally:
        os.close(fd)


def list_pointer(nick, chan, now):
    """Point a `!list` elsewhere (NEXT_LIST_LINE), unless the nick is a bot
    or a throttle window is still open."""
    key = nick.casefold()
    if key in LIST_IGNORE:
        return
    if (now - _list_by_chan.get(chan, float("-inf")) < LIST_CHAN_SEC
            or now - _list_by_nick.get(key, float("-inf")) < LIST_NICK_SEC):
        return
    _list_by_chan[chan] = _list_by_nick[key] = now
    say(chan, LIST_LINE.format(nick=nick))


def process(line, data, ts=None, talk=False):
    """Returns True when state changed (caller saves). Channel replies are
    only emitted with talk=True, so backfill over history stays mute."""
    m = PRIVMSG_PAT.search(line)
    if not m:
        return False
    nick, chan, text = m.group("nick"), m.group("chan"), m.group("text")
    if chan not in POLL_CHANS:
        return False
    text = text.strip()

    if LIST_CHAN and LIST_LINE and chan == LIST_CHAN and LIST_PAT.match(text):
        if talk:
            list_pointer(nick, chan, ts if ts is not None else time.time())
        return False

    # `!wat` is read-only: it answers and returns False, so no path through it
    # can ever write a vote.
    wm = WAT_PAT.match(text)
    if wm:
        if talk:
            wargs = (wm.group("args") or "").strip()
            wslug = resolve(wargs.split()[0]) if wargs else None
            if wslug:
                say(chan, issue_line(wslug))
            else:
                say(chan, f"`!wat <opzione>` per la issue. {ballot_line()}")
        return False

    nm = NEXT_PAT.match(text)
    if not nm:
        if talk and TYPO_PAT.match(text):
            say(chan, f"Ci vuole lo spazio: `!next <opzione>`. {ballot_line()}")
        elif talk and WAT_TYPO_PAT.match(text):
            say(chan, f"Ci vuole lo spazio: `!wat <opzione>`. {ballot_line()}")
        return False

    args = (nm.group("args") or "").strip()
    if not args:
        if talk:
            say(chan, standings_line(data["votes"]))
        return False

    # One slug per vote: extra words are the voter explaining themselves, not
    # a second choice. One vote each — take the first token only.
    slug = resolve(args.split()[0])
    if slug is None:
        if talk:
            say(chan, f"Non e' in scheda. {ballot_line()}")
        return False

    head = canon_nick(nick)
    ts_i = int(ts if ts is not None else time.time())
    prev = data["votes"].get(head.casefold())
    # Last vote wins, and an identical re-vote is not a change: skipping it
    # avoids rewriting ts and re-rendering for nothing.
    if prev and prev["slug"] == slug:
        return False
    data["votes"][head.casefold()] = {"nick": head, "slug": slug, "ts": ts_i}
    return True


def backfill(data):
    try:
        for log in LOGS:
            with open(log, errors="replace") as f:
                for raw in f:
                    process(raw, data, ts=None)
    except FileNotFoundError:
        pass
    save(data)


def list_cmd():
    if not OUT_JSON.exists():
        print("(no votes yet)")
        return
    doc = json.loads(OUT_JSON.read_text())
    print(f"🗳 {doc.get('title')} — {doc.get('count', 0)} voti")
    for e in doc.get("options", []):
        nicks = f" ({', '.join(e['nicks'])})" if e["nicks"] else ""
        print(f"  {e['slug']:<12} #{e['issue']:<5} {e['count']}{nicks}")


def daemon():
    data = load()
    if not data["votes"]:
        backfill(data)
    global FIFO
    p = subprocess.Popen(["tail", "-F", "-n", "0", *LOGS],
                         stdout=subprocess.PIPE, text=True, errors="replace")
    for line in p.stdout:
        # With several files tail -F marks each switch as "==> path <==".
        m = re.fullmatch(r"==> (.*) <==\n?", line)
        if m and m.group(1) in LOGS:
            FIFO = FIFOS[LOGS.index(m.group(1))] if len(FIFOS) == len(LOGS) else FIFOS[0]
            continue
        if process(line, data, ts=time.time(), talk=True):
            save(data)


def require():
    """The daemon and backfill have no defaults: every path and the ballot
    belong to the deployment."""
    for name, value in (("NEXT_BALLOT", OPTIONS), ("NEXT_LOG", LOGS),
                        ("NEXT_STATE", STATE), ("NEXT_OUT", OUT_JSON),
                        ("NEXT_CHANS", POLL_CHANS)):
        if not value:
            sys.exit(f"{name} is required")
    if "NEXT_FIFO" not in os.environ:
        sys.exit("NEXT_FIFO is required ('' to stay mute)")


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else None
    if arg == "list":
        if not OUT_JSON:
            sys.exit("NEXT_OUT is required")
        list_cmd()
    elif arg == "backfill":
        require()
        backfill(load())
    else:
        require()
        daemon()


if __name__ == "__main__":
    main()
