#!/usr/bin/env python3
"""diva: one command, one line of the diva.

Each diva has her command and her set of spicy lines, provocative but not
obvious. The lines are a parody in her voice, written by Fable, not quotes:
one JSON list per diva (the *.json next to this file).

House sidecar shape (listgag.py): tail the bot's log, match, write SAY into
its FIFO. Config from the environment, all required:

  DIVA_LOG    log of the bot to tail
  DIVA_FIFO   FIFO to answer on
  DIVA_CHANS  channels, comma separated
  DIVA_CMD    the command, without the bang
  DIVA_LINES  JSON list of lines
"""

import json
import os
import random
import re
import sys
import time
from pathlib import Path

ENV = ("DIVA_LOG", "DIVA_FIFO", "DIVA_CHANS", "DIVA_CMD", "DIVA_LINES")
LOG = Path(os.environ.get("DIVA_LOG", ""))
FIFO = Path(os.environ.get("DIVA_FIFO", ""))
CHANNELS = {c.strip().lower()
            for c in os.environ.get("DIVA_CHANS", "").split(",")
            if c.strip()}
CMD = os.environ.get("DIVA_CMD", "").strip()
LINES_FILE = Path(os.environ.get("DIVA_LINES", ""))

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
    for name in ENV:
        if not os.environ.get(name, "").strip():
            sys.exit(f"{name} is required")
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
