#!/usr/bin/env python3
"""diva: one command, one line of the diva.

Orders of vjt (#disagio, IRCnet, 2026-12-03): cicciolona (`!onorevole`,
22:23) and moana (`!pozzi`, 22:46), «provocante ma non scontato», «sempre
set di frasi piccanti». The lines are a parody in their voice, written by
Fable, not quotes: one JSON list per diva (cicciolona.json, moana.json).

House sidecar shape (listgag.py): tail the bot's log, match, write SAY into
its FIFO. Config from the environment:

  DIVA_LOG    log of the bot to tail
  DIVA_FIFO   FIFO to answer on
  DIVA_CHANS  channels, comma separated
  DIVA_CMD    the command, without the bang (onorevole, pozzi)
  DIVA_LINES  JSON list of lines
"""

import json
import os
import random
import re
import time
from pathlib import Path

LOG = Path(os.environ.get("DIVA_LOG", "/var/log/convento/cicciolona.log"))
FIFO = Path(os.environ.get("DIVA_FIFO", "/var/run/convento/cicciolona.send"))
CHANNELS = {c.strip().lower()
            for c in os.environ.get("DIVA_CHANS", "#disagio,#cybernet").split(",")
            if c.strip()}
CMD = os.environ.get("DIVA_CMD", "onorevole")
LINES_FILE = Path(os.environ.get("DIVA_LINES", Path(__file__).with_name("cicciolona.json")))

PRIVMSG_PAT = re.compile(
    r"< :(?P<nick>[^!@\s]+)!\S+\s+PRIVMSG\s+(?P<target>#\S+)\s+:(?P<text>.*?)$")

# One answer per channel every THROTTLE_S; the last RECENT lines are not drawn
# again, so a burst of commands does not read the same line twice.
THROTTLE_S = 8
RECENT = 12


def command_pat(cmd):
    return re.compile(rf"^\s*!{re.escape(cmd)}\b", re.IGNORECASE)


def load_lines(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def pick(rng, lines, recent):
    """A line not among the last RECENT drawn; `recent` is updated in place."""
    choice = rng.choice([line for line in lines if line not in recent])
    recent.append(choice)
    del recent[:-RECENT]
    return choice


def say(chan, message):
    with FIFO.open("w") as fifo:
        fifo.write(f"SAY {chan} {message}\n")


def tail(path):
    """Follow the log across rotation."""
    while True:
        try:
            handle = path.open("r", encoding="utf-8", errors="replace")
        except OSError:
            time.sleep(2)
            continue
        handle.seek(0, os.SEEK_END)
        inode = os.fstat(handle.fileno()).st_ino
        while True:
            line = handle.readline()
            if line:
                yield line
                continue
            time.sleep(0.4)
            try:
                if path.stat().st_ino != inode:
                    break
            except OSError:
                break
        handle.close()


def main():
    lines, command = load_lines(LINES_FILE), command_pat(CMD)
    rng = random.Random()
    recent, last = [], {}
    for raw in tail(LOG):
        m = PRIVMSG_PAT.search(raw.rstrip("\n"))
        if not m or m["target"].lower() not in CHANNELS or not command.match(m["text"]):
            continue
        chan = m["target"].lower()
        now = time.monotonic()
        if now - last.get(chan, -THROTTLE_S) < THROTTLE_S:
            continue
        last[chan] = now
        say(m["target"], pick(rng, lines, recent))


if __name__ == "__main__":
    main()
