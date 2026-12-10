"""ircpace — write to the bot FIFO no faster than the ircd reads.

bot.py has no outbound pacing: a line written to the FIFO is on the socket
at once. The ircd does the pacing, and punishes whoever ignores it. In
ircd2 and its descendants (bahamut among them, numbers from its source):

  * every client message moves a per-client clock, `since`, forward by
    2 + len(params) // 120 seconds (parse.c; `params` is everything after
    the command word, so `#chan :text`);
  * the server parses a client's messages only while that clock is less
    than 10 s ahead of now (do_client_queue, s_bsd.c); the rest waits in the
    client's recvQ;
  * a recvQ over CLIENT_FLOOD bytes (2560 in the stock config.h) kills the
    client: «Excess Flood».

A 13-line ASCII scene with colour codes is 1.5-3 KB: written in one go, two
thirds of it sits in the recvQ, and that is the kill. Pacing does not slow
the scene down either: what the ircd defers it relays at its own rate
anyway, so the channel sees the same lines at the same speed. The only
choice is whether the backlog waits in our process or in the server's
recvQ, and only one of the two can get the bot killed.

The Pacer keeps its own copy of that clock and lets a line go only when the
server will parse it on arrival, so nothing of ours ever waits in the
recvQ. The rest of the bot moves the same clock (other sidecars on the same
FIFO, PONGs, the NickServ dance): every outbound line of bot.log that is not
ours is charged when the log shows it.

The server's clock counts whole seconds and ours does not: its `since -
now` can read up to one second more than ours (a floored now, plus the
trip to the server). So a line goes when ours reads 9 or less, and the
server reads under 10.
"""

import re
import threading
import time

PENALTY_BASE = 2          # seconds every message costs
PENALTY_BYTES = 120       # plus one second for every this many bytes
PARSE_WINDOW = 10         # the server parses while `since - now` < this
WINDOW = PARSE_WINDOW - 1

# bot.log's outbound lines: `HH:MM:SS > [origin] CMD params`, the origin tag
# only on lines a sidecar asked for.
OUT_PAT = re.compile(
    r'^\S+ > (?:\[(?P<tag>[a-z0-9_-]+)\] )?(?P<cmd>\S+)(?: (?P<params>.*))?$')


def cost(params):
    """Seconds the ircd charges for a message whose parameters are `params`
    (`#chan :text`). Every command is charged the same: the few the server
    lets through for free are not worth telling apart."""
    return PENALTY_BASE + len(params.encode("utf-8", "replace")) // PENALTY_BYTES


class Pacer:
    """The ircd's flood clock for one connection, as far as we can see it.
    Thread-safe: the log reader charges foreign lines while the speaker
    waits for its turn."""

    def __init__(self, own_tag, clock=time.monotonic, sleep=time.sleep):
        self.own = own_tag
        self.clock, self.sleep = clock, sleep
        self.since = float("-inf")
        self.lock = threading.Lock()

    def charge(self, seconds):
        with self.lock:
            self.since = max(self.since, self.clock()) + seconds

    def delay(self):
        """Seconds before the server would parse one more line on arrival."""
        with self.lock:
            return max(0.0, self.since - self.clock() - WINDOW)

    def observe(self, log_line):
        """A bot.log line: an outbound one not sent by us is charged now.
        Ours are charged by `wait`, before they are written."""
        m = OUT_PAT.match(log_line.rstrip("\r\n"))
        if m and m.group("tag") != self.own:
            self.charge(cost(m.group("params") or ""))

    def wait(self, params):
        """Block until a message with `params` can go, then charge it: the
        check and the charge under one lock, so a foreign line charged in
        between cannot slip under the same window."""
        c = cost(params)
        while True:
            with self.lock:
                now = self.clock()
                d = self.since - now - WINDOW
                if d <= 0:
                    self.since = max(self.since, now) + c
                    return
            self.sleep(d)
