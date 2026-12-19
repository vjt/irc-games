"""ircgame — l'idraulica comune dei giochi da canale.

Estratta da impiccato.py e sillabah.py (stesse righe, dove si poteva) per
cah.py, che e' il primo a usarla. Gli altri giochi NON sono migrati: e' un
passo a parte.

Cosa c'e':
  load_nets()      il formato `nome|log|fifo|#chan1,#chan2 ; ...` di *_NETS
  PRIVMSG_PAT      una riga `<` del bot.log con PRIVMSG/NOTICE
  joined_lines()   accorpa parti in righe sotto MAX_LINE byte
  load_json/save_json  stato su disco, scrittura atomica
  strip_codes()    via i codici mIRC (grassetto, colori, reverse, ...)
  Tracker          dal bot.log: chi e' op, i modi di canale (+c), e gli
                   eventi di presenza (JOIN/PART/KICK/QUIT/NICK, netsplit)
  can_control()    chi apre/chiude i giochi sui canali guardati: op, vhost
                   di staff (IRCGAME_STAFF_SUFFIX), o la lista di fiducia
                   (IRCGAME_TRUST / IRCGAME_TRUST_FILE)
  ChannelLock      una partita per canale fra TUTTI i giochi (processi diversi):
                   un file per rete+canale sotto IRCGAME_LOCKS, con flock
  start_refusal()  il controllo prima di aprire una partita: lock libero e
                   nessun bot di giochi esterno (IRCGAME_FOREIGN_BOTS) nel canale
  Outbox           la coda verso la FIFO: freno anti-flood, e sui canali +c
                   le righe escono senza codici (anche a posteriori, sul 404)
  Tail, LineReader il bot.log (`tail -F`) per select(): ogni lettura da' TUTTE
                   le righe arrivate, nessuna resta in un buffer invisibile

Env comuni:
  IRCGAME_MAIN_NET      la rete il cui stato non ha suffisso (`<gioco>_state.json`
                        e non `<gioco>_state.<rete>.json`), e il default di
                        `--net`. Default `main`.
  IRCGAME_STAFF_SUFFIX  suffisso dei vhost di staff che comandano i canali
                        guardati (es. `.staff.example.net`). Vuoto: nessuno.
  IRCGAME_TRUST         `nick host-glob, nick host-glob, ...`
  IRCGAME_TRUST_FILE    le stesse coppie, una per riga (`#` e righe vuote
                        ignorate); si sommano a IRCGAME_TRUST.
  IRCGAME_FOREIGN_BOTS  nick di bot di giochi esterni, separati da virgola:
                        se uno e' nel canale, c'e' una sua partita. Vuoto: nessuno.
  IRCGAME_LOCKS         la directory dei lucchetti per canale. Vuoto: spenti.
"""
import fcntl
import fnmatch
import json
import os
import re
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

# 380 e non 400: il margine copre il prefisso `PRIVMSG <chan> :` che il server
# conta dentro i 512 della riga IRC (vedi impiccato.py).
MAX_LINE = 380

# La rete con lo stato senza suffisso: il nome storico dei file di stato, da
# prima che i giochi fossero multi rete. Rinominarli perderebbe le classifiche.
MAIN_NET = os.environ.get("IRCGAME_MAIN_NET", "").strip() or "main"


def require_env(name, hint=""):
    """Il valore di una variabile senza default sensato, o l'uscita con una
    riga che la nomina."""
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"{name} is required{': ' + hint if hint else ''}")
    return value


def state_suffix(net):
    """`""` per MAIN_NET, `.<rete>` per le altre."""
    return "" if net == MAIN_NET else f".{net}"


def load_nets(env, state_base, home):
    """`env` nel formato di SUORE_NETS/IMPICCATO_NETS/SILLABAH_NETS:

        nome|path/bot.log|path/bot.send|#chan1,#chan2 ; nome2|...

    Obbligatoria. Lo stato di ogni rete e' `<state_base>.<rete>.json` sotto
    `home`, tranne MAIN_NET che non ha suffisso."""
    raw = require_env(env, "nome|log|fifo|#chan1,#chan2 ; nome2|...")
    nets = {}
    for record in filter(None, (r.strip() for r in raw.split(";"))):
        parts = [p.strip() for p in record.split("|")]
        if len(parts) != 4:
            raise SystemExit(f"{env}: record malformato: {record!r} — serve nome|log|fifo|canali")
        name, log, fifo, chanspec = parts
        chans = {c.strip().lower() for c in chanspec.split(",") if c.strip()}
        if not chans:
            raise SystemExit(f"{env}: la rete {name!r} non ha canali")
        nets[name] = {"log": Path(log), "fifo": Path(fifo), "chans": chans,
                      "state": Path(home) / f"{state_base}{state_suffix(name)}.json"}
    return nets


# Il target e' un canale o il bot stesso (query). Le righe '>' sono le nostre e
# non combaciano: il pattern vuole '<'.
PRIVMSG_PAT = re.compile(
    r'< :(?P<nick>[^!@\s]+)!(?P<ident>[^@\s]+)@(?P<host>\S+)\s+'
    r'(?P<verb>PRIVMSG|NOTICE)\s+(?P<target>\S+)\s+:(?P<text>.*?)$')
EVENT_PAT = re.compile(r'< :(?P<src>[^!\s]+)(?:!\S+)?\s+(?P<cmd>\S+)\s*(?P<rest>.*?)\s*$')
# Il QUIT di un netsplit ha per motivo i due server: «irc.a.net irc.b.net».
SPLIT_PAT = re.compile(r'^:?[\w-]+(?:\.[\w-]+)+ [\w-]+(?:\.[\w-]+)+$')
# I modi di canale che si mangiano un argomento sia col + sia col - (bahamut).
# `l` lo prende solo col +.
MODE_ARGS = set("ovhbeIkqa")
# \x02 grassetto, \x03 colore (con fg[,bg]), \x0f reset, \x16 reverse,
# \x1d corsivo, \x1f sottolineato.
CODES_PAT = re.compile(r'\x03(?:\d{1,2}(?:,\d{1,2})?)?|[\x02\x0f\x16\x1d\x1f]')


def is_chan(target):
    return target.startswith(("#", "&"))


def strip_codes(text):
    return CODES_PAT.sub("", text)


def joined_lines(parts, limit=MAX_LINE, sep="  ·  "):
    """Le parti nel minor numero di righe sotto `limit` BYTE, tagliando solo
    fra una parte e l'altra (copia di quella dell'impiccato)."""
    out, cur = [], ""
    for p in parts:
        p = (p or "").strip()
        if not p:
            continue
        cand = f"{cur}{sep}{p}" if cur else p
        if cur and len(cand.encode("utf-8")) > limit:
            out.append(cur)
            cur = p
        else:
            cur = cand
    if cur:
        out.append(cur)
    return out


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path, data):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def fifo_write(fifo, line):
    """Una riga sulla FIFO del bot. Nessun lettore: si salta, non si accoda."""
    if not fifo:
        return
    try:
        fd = os.open(str(fifo), os.O_WRONLY | os.O_NONBLOCK)
    except OSError:
        return
    try:
        os.write(fd, line.encode("utf-8"))
    except OSError:
        pass
    finally:
        os.close(fd)


# Chi comanda i giochi sui canali "guardati da ops": un chanop del canale, un
# vhost di staff della rete (quelli che finiscono in IRCGAME_STAFF_SUFFIX: il
# dominio nudo, di solito dei servizi, no), o una coppia nick + host-glob
# della lista di fiducia. Senza IRCGAME_STAFF_SUFFIX nessun vhost basta.
CONTROL_SUFFIX = os.environ.get("IRCGAME_STAFF_SUFFIX", "").strip().strip(".").casefold()
CONTROL_SUFFIX = f".{CONTROL_SUFFIX}" if CONTROL_SUFFIX else ""


def staff_host(host):
    """Il vhost finisce in CONTROL_SUFFIX, senza distinguere maiuscole: il
    dominio nudo e `evil<dominio>` no. CONTROL_SUFFIX vuoto: mai."""
    if not CONTROL_SUFFIX:
        return False
    return (host or "").casefold().rstrip(".").endswith(CONTROL_SUFFIX)


def parse_trust(raw):
    """`nick host-glob, nick host-glob, ...` -> [(nick, glob)]. Una coppia
    monca ferma il sidecar: una fiducia scritta male non si indovina."""
    out = []
    for item in filter(None, (i.strip() for i in (raw or "").split(","))):
        parts = item.split()
        if len(parts) != 2:
            raise SystemExit(f"IRCGAME_TRUST: coppia malformata {item!r} — serve 'nick host-glob'")
        out.append((parts[0], parts[1]))
    return out


def read_list_file(path):
    """Un file di voci, una per riga: `#` apre un commento, le righe vuote non
    contano. Un file che non si legge ferma il sidecar: una lista persa in
    silenzio e' peggio di un errore all'avvio."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as e:
        sys.exit(f"{path}: {e}")
    return [ln for ln in (raw.split("#", 1)[0].strip() for raw in text.splitlines()) if ln]


def load_trust(env="IRCGAME_TRUST"):
    """Le coppie di IRCGAME_TRUST piu' quelle del file in IRCGAME_TRUST_FILE."""
    items = [os.environ.get(env, "")]
    path = os.environ.get(f"{env}_FILE", "").strip()
    if path:
        items += read_list_file(path)
    return parse_trust(",".join(i for i in items if i.strip()))


def nick_aliases(env):
    """`alias=nick,alias=nick` dall'env `env` -> {alias casefold: nick}: i nick
    alternativi della stessa persona, che contano come quello principale."""
    out = {}
    for item in filter(None, (i.strip() for i in os.environ.get(env, "").split(","))):
        alias, sep, nick = (x.strip() for x in item.partition("="))
        if not sep or not alias or not nick:
            sys.exit(f"{env}: voce malformata {item!r} — serve alias=nick")
        out[alias.casefold()] = nick
    return out


def trusted(nick, host, trust):
    """Nick (senza maiuscole) E host (fnmatch, senza maiuscole) di una coppia.
    Niente 307/NickServ: il Tracker non fa WHOIS, basta la coppia."""
    n, h = nick.casefold(), (host or "").casefold()
    return any(n == tn.casefold() and fnmatch.fnmatchcase(h, tg.casefold())
               for tn, tg in trust)


def can_control(tracker, chan, nick, host, trust=()):
    """Apre/chiude un gioco su un canale guardato: chanop (+o) li', vhost di
    staff, o nick+host in `trust` (l'host dal prefisso del PRIVMSG)."""
    return tracker.is_op(nick, chan) or staff_host(host) or trusted(nick, host, trust)


class Tracker:
    """Quello che un client sa dei suoi canali, ricostruito dal bot.log: chi
    c'e', chi e' op o voce, che modi ha il canale. Mai su disco: all'avvio il
    gioco chiede NAMES e MODE, e la fotografia si rifa'.

    feed(line) ritorna l'evento che interessa ai giochi, o None:
      ("join", chan, nick) ("part", chan, nick) ("kick", chan, nick)
      ("quit", None, nick, split) ("nick", old, new) ("404", chan)
      ("names", chan)  — fine di un NAMES, `members` e' fresco
      ("ison", {nick casefold online})  — risposta 303 a un ISON
    I nick negli eventi sono come scritti; nelle tabelle, casefold.

    Il QUIT da solo non basta: su bahamut +u (MODE_NOSPAM) i QUIT non
    arrivano ai non-oper, e nemmeno quelli di chi non puo' parlare (+m senza
    voce, +M non registrato). PART, KICK e NICK arrivano sempre. Chi gioca,
    quando qualcuno tace, chiede un ISON e guarda l'evento "ison"."""

    def __init__(self):
        self.members = {}       # canale casefold -> nick casefold presenti
        self.ops = {}           # canale casefold -> nick casefold con @
        self.voices = {}        # canale casefold -> nick casefold con +
        self.modes = {}         # canale casefold -> set di lettere di modo
        self._names = set()     # canali con un NAMES a meta' (fra 353 e 366)

    def _tables(self):
        return (self.members, self.ops, self.voices)

    def is_op(self, nick, chan):
        return nick.casefold() in self.ops.get(chan.casefold(), set())

    def has_mode(self, chan, mode):
        return mode in self.modes.get(chan.casefold(), set())

    def can_speak(self, chan, nick):
        """+m o +M (solo i registrati parlano) zittiscono chi non e' op o voce.
        Il nick di un bot senza NickServ non e' mai registrato."""
        key = chan.casefold()
        if not (self.has_mode(key, "m") or self.has_mode(key, "M")):
            return True
        n = nick.casefold()
        return n in self.ops.get(key, set()) or n in self.voices.get(key, set())

    def feed(self, line):
        m = EVENT_PAT.search(line)
        if not m:
            return None
        src_nick, cmd, rest = m.group("src"), m.group("cmd").upper(), m.group("rest")
        src = src_nick.casefold()
        parts = rest.split()
        if cmd == "353":
            # `<me> = #chan :@a +b c` — la fotografia arriva a pezzi, e il
            # primo pezzo dopo un 366 la ricomincia da capo.
            mm = re.match(r'\S+\s+[=*@]\s+(\S+)\s+:(.*)$', rest)
            if mm:
                key = mm.group(1).casefold()
                if key not in self._names:
                    self._names.add(key)
                    for t in self._tables():
                        t[key] = set()
                for n in mm.group(2).split():
                    bare = n.lstrip("@%+").casefold()
                    self.members[key].add(bare)
                    if "@" in n[:len(n) - len(bare)]:
                        self.ops[key].add(bare)
                    if "+" in n[:len(n) - len(bare)]:
                        self.voices[key].add(bare)
        elif cmd == "366" and len(parts) >= 2:
            key = parts[1].casefold()
            self._names.discard(key)
            self.members.setdefault(key, set())
            return ("names", parts[1].lower())
        elif cmd == "303" and parts:
            # RPL_ISON `<me> :a b c`: quelli online fra quelli chiesti.
            return ("ison", {n.casefold() for n in rest.split(":", 1)[-1].split()})
        elif cmd == "324" and len(parts) >= 3:
            # RPL_CHANNELMODEIS `<me> #chan +ntc [args]`: la fotografia dei modi.
            self.modes[parts[1].casefold()] = set(parts[2].lstrip("+"))
        elif cmd == "404" and len(parts) >= 2:
            # ERR_CANNOTSENDTOCHAN: su bahamut di solito e' +c e una riga
            # colorata. Si segna +c; il resto lo fa l'Outbox.
            self.modes.setdefault(parts[1].casefold(), set()).add("c")
            return ("404", parts[1].lower())
        elif cmd == "MODE" and len(parts) >= 2 and is_chan(parts[0]):
            key, args, sign = parts[0].casefold(), parts[2:], "+"
            got_modes = self.modes.setdefault(key, set())
            for c in parts[1].lstrip(":"):
                if c in "+-":
                    sign = c
                elif c in MODE_ARGS or (c == "l" and sign == "+"):
                    arg = args.pop(0) if args else ""
                    if c in "ov" and arg:
                        got = (self.ops if c == "o" else self.voices).setdefault(key, set())
                        (got.add if sign == "+" else got.discard)(arg.casefold())
                    elif c in "lk":
                        (got_modes.add if sign == "+" else got_modes.discard)(c)
                else:
                    (got_modes.add if sign == "+" else got_modes.discard)(c)
        elif cmd == "JOIN" and parts:
            chan = parts[0].lstrip(":").lower()
            self.members.setdefault(chan, set()).add(src)
            return ("join", chan, src_nick)
        elif cmd == "NICK" and parts:
            new_nick = parts[0].lstrip(":")
            for t in self._tables():
                for got in t.values():
                    if src in got:
                        got.discard(src)
                        got.add(new_nick.casefold())
            return ("nick", src_nick, new_nick)
        elif cmd == "QUIT":
            for t in self._tables():
                for got in t.values():
                    got.discard(src)
            return ("quit", None, src_nick, bool(SPLIT_PAT.match(rest)))
        elif cmd in ("PART", "KICK") and parts:
            chan = parts[0].lower()
            gone_nick = src_nick if cmd == "PART" else (parts[1] if len(parts) > 1 else "")
            if not gone_nick:
                return None
            for t in self._tables():
                t.get(chan, set()).discard(gone_nick.casefold())
            return (cmd.lower(), chan, gone_nick)
        return None


# --- una partita per canale, fra giochi diversi -----------------------------------

# Bot di giochi non nostri: se e' nel canale, c'e' una sua partita (un bot del
# genere entra su invito e se ne va a fine partita). nick casefold -> nome da dire.
FOREIGN_GAMEBOTS = {n.strip().casefold(): n.strip()
                    for n in os.environ.get("IRCGAME_FOREIGN_BOTS", "").split(",") if n.strip()}


def busy_line(name):
    return f"C'è già una partita di {name} in corso."


class ChannelLock:
    """Il lucchetto per canale condiviso da tutti i giochi della macchina, che sono
    processi diversi: un file `<rete>.<canale>` sotto `root` (IRCGAME_LOCKS),
    tenuto con flock(LOCK_EX) per tutta la partita. Dentro: gioco, pid, inizio
    (per chi viene rifiutato e per chi guarda a mano).

    flock e non O_EXCL: se il processo muore il kernel molla il lucchetto da
    solo, e il pid morto non va riconosciuto e ripulito a mano (con le corse
    del caso). Il file non si cancella mai: cancellare un file flockato apre la
    corsa in cui due processi tengono due file diversi con lo stesso nome.

    root vuota (IRCGAME_LOCKS non c'e') = lucchetto spento, ogni acquire
    riesce: le prove e lo sviluppo non toccano /var/run. Una root che non si
    puo' scrivere idem, con una riga nel log: un gioco non muore per il
    lucchetto."""

    def __init__(self, net, game, root=None):
        self.net, self.game = net, game
        root = os.environ.get("IRCGAME_LOCKS", "") if root is None else root
        self.root = Path(root) if root else None
        self.held = {}                  # canale casefold -> fd col flock
        if self.root:
            try:
                self.root.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                print(f"{game}: lucchetti spenti, {self.root}: {e}", flush=True)
                self.root = None

    def path(self, chan):
        return self.root / f"{self.net}.{chan.casefold().replace('/', '%2f')}"

    def acquire(self, chan, now=None):
        """None se il canale e' nostro (o lo era gia'); se no il nome del gioco
        che lo tiene."""
        key = chan.casefold()
        if not self.root or key in self.held:
            return None
        try:
            fd = os.open(self.path(chan), os.O_RDWR | os.O_CREAT, 0o644)
        except OSError as e:
            print(f"{self.game}: lucchetto {chan} non apribile: {e}", flush=True)
            return None
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            try:
                d = json.loads(os.pread(fd, 4096, 0) or b"{}")
            except ValueError:
                d = {}
            os.close(fd)
            return d.get("game") or "un altro gioco"
        os.ftruncate(fd, 0)
        os.pwrite(fd, json.dumps({"game": self.game, "pid": os.getpid(),
                                  "since": int(now if now is not None else time.time())}
                                 ).encode(), 0)
        self.held[key] = fd
        return None

    def release(self, chan):
        fd = self.held.pop(chan.casefold(), None)
        if fd is not None:
            os.ftruncate(fd, 0)
            os.close(fd)                # il close molla il flock

    def sync(self, chans):
        """I lucchetti seguono le partite vive: via quelli dei canali senza
        partita (qualunque strada l'abbia chiusa), presi quelli delle partite
        che non l'hanno (riprese da disco dopo un riavvio; se nel frattempo il
        canale l'ha preso un altro gioco, lo si scrive nel log e basta)."""
        live = {c.casefold() for c in chans}
        for key in [k for k in self.held if k not in live]:
            self.release(key)
        for key in live - set(self.held):
            holder = self.acquire(key)
            if holder:
                print(f"{self.game}: {key} ha una partita mia ma il lucchetto e' di "
                      f"{holder}", flush=True)


def start_refusal(lock, tracker, chan, now=None):
    """Prima di aprire una partita in `chan`: None e il lucchetto preso, o la
    riga di rifiuto. Un bot di FOREIGN_GAMEBOTS nel canale e' una partita; si
    guarda prima di prendere il lucchetto, cosi' un rifiuto non lo tiene."""
    here = tracker.members.get(chan.casefold(), set())
    for nick, name in FOREIGN_GAMEBOTS.items():
        if nick in here:
            return busy_line(name)
    holder = lock.acquire(chan, now)
    return busy_line(holder) if holder else None


class LineReader:
    """Le righe di un fd, lette a byte, per un ciclo select().

    MAI select() + readline() su un file di testo di Python: readline() legge
    dal fd un blocco intero, ne restituisce UNA riga e tiene il resto nel suo
    buffer, dove select() non guarda. Due righe arrivate insieme e la seconda
    aspetta la riga dopo, che puo' arrivare fra secondi o fra ore, e viene
    servita col `now` di quel momento (suore, 2026-12-19: un `.bang` sparato
    nello stesso secondo del vincitore servito 4 s dopo, alla parolaccia
    successiva: «l'hai mancata per 4.0 secondi»). Qui una lettura = tutte le
    righe complete arrivate; il pezzo di riga senza `\\n` aspetta il resto."""

    def __init__(self, fd):
        self.fd = fd
        self.buf = b""
        self.eof = False

    def fileno(self):
        return self.fd

    def read(self):
        """Le righe complete arrivate, in ordine, col loro `\\n` come da
        readline(). Blocca se il fd non e' pronto: va chiamata dopo select().
        Fd chiuso: [] ed `eof` vero."""
        chunk = os.read(self.fd, 65536)
        if not chunk:
            self.eof = True
            return []
        *lines, self.buf = (self.buf + chunk).split(b"\n")
        return [ln.decode("utf-8", "replace") + "\n" for ln in lines]


class Tail(LineReader):
    """`tail -F -n 0` sui file dati, letto con LineReader. `-F` e non `-f`: i
    bot.log ruotano, e con -f il tail resta attaccato all'inode morto."""

    def __init__(self, *paths):
        self.proc = subprocess.Popen(["tail", "-F", "-n", "0", *paths],
                                     stdout=subprocess.PIPE)
        super().__init__(self.proc.stdout.fileno())

    def close(self):
        self.proc.terminate()
        self.proc.stdout.close()


class Outbox:
    """La coda verso la FIFO, col freno: bot.py non ha pacing in uscita, e una
    raffica di righe (a CaH: una mano in privato per giocatore) e' un Excess
    Flood che butta giu' il bot per tutti. Al piu' `burst` righe ogni
    `burst*gap` secondi.

    Il +c si decide riga per riga NEL MOMENTO in cui la riga esce, dalla
    tabella viva del Tracker: il modo puo' cambiare mentre la riga e' in coda.
    Le righe con codici uscite su un canale restano in `recent` per RESEND_S
    secondi: se il server risponde 404 escono di nuovo, ripulite, una volta.

    fifo vuota = muto (prove): la coda gira uguale, `sent` dice cosa sarebbe
    uscito."""

    RESEND_S = 15

    def __init__(self, fifo, tag, tracker, burst=4, gap=1.2):
        self.fifo = str(fifo) if fifo else ""
        self.tag = tag
        self.tracker = tracker
        self.burst, self.gap = burst, gap
        self.q = deque()
        self.sent = []                  # (target, testo) come e' uscito
        self._ts = deque()
        self.recent = {}                # canale -> deque di (istante, testo)

    def say(self, target, text):
        self.q.append(("SAY", target, text))

    def raw(self, text):
        self.q.append(("RAW", "", text))

    def on_404(self, chan, now=None):
        """Il canale ha rifiutato una nostra riga: le righe con codici degli
        ultimi RESEND_S secondi tornano in coda, e usciranno pulite (il
        Tracker ha gia' segnato +c). Ritorna quante: zero vuol dire che il
        rifiuto non era per i colori (+m, +M, ban) e ritentare non serve."""
        now = time.time() if now is None else now
        n = 0
        for ts, text in self.recent.pop(chan.lower(), ()):
            if now - ts <= self.RESEND_S:
                self.say(chan, text)
                n += 1
        return n

    def flush(self, now=None, force=False):
        """Manda quello che il freno permette (`force`: tutto, per le prove).
        Ritorna fra quanti secondi riprovare, None a coda vuota."""
        now = time.time() if now is None else now
        while self.q:
            while self._ts and now - self._ts[0] > self.burst * self.gap:
                self._ts.popleft()
            if len(self._ts) >= self.burst and not force:
                return self.gap
            self._ts.append(now)
            verb, target, text = self.q.popleft()
            if verb == "RAW":
                fifo_write(self.fifo, f"RAW:{self.tag} {text}\n")
                continue
            if is_chan(target):
                if self.tracker.has_mode(target, "c"):
                    text = strip_codes(text)
                elif text != strip_codes(text):
                    self.recent.setdefault(target.lower(), deque()).append((now, text))
            self.sent.append((target, text))
            fifo_write(self.fifo, f"SAY:{self.tag} {target} {text}\n")
        return None
