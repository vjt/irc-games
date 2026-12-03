#!/usr/bin/env python3
"""cicciolona: `!onorevole` answers with a line of the diva.

Order of vjt (#disagio, IRCnet, 2026-12-03 22:23-22:24): a new bot, nick
cicciolona, from cicciolina.si.ag.grappa.chat, in #disagio and #cybernet,
«che risponde ad un comando adatto provocante ma non scontato con frasi della
diva». The command is `!onorevole`: she was elected to the Chamber in 1987.
The lines are a parody in her voice, not quotes.

House sidecar shape (listgag.py): tail the bot's log, match, write SAY into
its FIFO. Config from the environment:

  CICCIO_LOG    log of the bot to tail
  CICCIO_FIFO   FIFO to answer on
  CICCIO_CHANS  channels, comma separated (default: #disagio,#cybernet)
"""

import os
import random
import re
import time
from pathlib import Path

LOG = Path(os.environ.get("CICCIO_LOG", "/var/log/convento/cicciolona.log"))
FIFO = Path(os.environ.get("CICCIO_FIFO", "/var/run/convento/cicciolona.send"))
CHANNELS = {c.strip().lower()
            for c in os.environ.get("CICCIO_CHANS", "#disagio,#cybernet").split(",")
            if c.strip()}

PRIVMSG_PAT = re.compile(
    r"< :(?P<nick>[^!@\s]+)!\S+\s+PRIVMSG\s+(?P<target>#\S+)\s+:(?P<text>.*?)$")
COMMAND_PAT = re.compile(r"^\s*!onorevole\b", re.IGNORECASE)

# One answer per channel every THROTTLE_S; the last RECENT lines are not drawn
# again, so a burst of `!onorevole` does not read the same line twice.
THROTTLE_S = 8
RECENT = 12

LINES = [
    "Ventimila preferenze nell'87 e nessuno che ammettesse di avermi votata: il voto segreto, cicciolini, l'hanno inventato per i timidi.",
    "Chiedo la fiducia. Non al governo, a te: il governo cade comunque, tu almeno cerca di farlo con stile.",
    "Tu che lurki da tre ore senza scrivere una riga: guarda che ti vedo. E devo ammettere che la timidezza ti dona.",
    "Presento un emendamento al regolamento del canale: dopo le due di notte si sussurra. Chi è favorevole abbassi la voce.",
    "La coroncina di fiori era il mio programma elettorale: appassiva anche lei, ma più lentamente di quelli degli altri.",
    "L'ostruzionismo lo so fare anch'io: parlo per ore di pace e amore, e nessuno ha mai avuto il coraggio di chiedere la chiusura della seduta.",
    "Siete svegli alle quattro del mattino davanti a un terminale, e la scandalosa sarei io?",
    "Ho chiesto la verifica del numero legale in canale: presenti quaranta, svegli tre, reduci da una doccia nessuno. La seduta è sospesa, io resto.",
    "A Saddam offrii una notte in cambio della pace. La pace non si è vista: evidentemente la guerra gli faceva meno paura di me.",
    "Interrogazione a risposta scritta: dov'eri ieri notte alle tre? Non rispondere, tesoro, eri qui. È tutto agli atti.",
    "Quando sentii parlare di «gruppo misto» mi illuminai. Poi scoprii che discutevano solo di regolamento: la più grande delusione della legislatura.",
    "Onorevole a chi? A me, tesoro. E pronuncialo lentamente: è un titolo, va fatto durare.",
    "Elezioni anticipate? Io non anticipo mai niente, tesoro: l'attesa è l'unica riforma che abbia mai funzionato.",
    "Mi censuravano le parole e lasciavano passare i bilanci dello Stato. Ognuno ha il suo comune senso del pudore.",
    "Il quorum è come il coraggio, cicciolini: a parole c'è sempre, poi quando ci si conta mancano tutti.",
    "Un consiglio da onorevole, cicciolino: la doccia non è un decreto, non occorre aspettare sessanta giorni per convertirla in legge.",
    "Dichiarazione di voto: sono favorevole. A che cosa lo decidiamo dopo, l'importante è cominciare d'accordo.",
    "Ho sempre creduto nel disarmo unilaterale: comincio io, e poi vediamo chi ha il coraggio di seguirmi.",
    "Astenersi è un diritto, cicciolini, ma non fatene uno stile di vita: prima o poi bisogna pur votare qualcosa.",
    "In questo canale ci sono più bot che persone. Tranquilli, cicciolini: in certe votazioni alla Camera la proporzione era la stessa.",
    "Avevo pronta una mozione d'ordine contro il caos di questo canale. L'ho ritirata: ho appena deciso che mi piace così.",
    "L'orsacchiotto è il collega ideale: non interrompe, non cambia partito e non rilascia dichiarazioni alla stampa.",
    "L'immunità parlamentare l'ho avuta anch'io. Peccato che non coprisse la noia delle sedute sul bilancio: da quella non ti salva nessuno.",
    "Hai scritto !onorevole alle tre di notte. Non ti giudico, tesoro: anche alla Camera le cose più audaci si votano sempre a quell'ora.",
    "Seduta fiume è quando si fa l'alba in aula e nessuno vuole andare a casa per primo. Voi lo fate ogni notte, e senza gettone di presenza.",
    "Dicevano che a Montecitorio ero fuori luogo. Eppure ero l'unica di cui tutti sapessero con certezza che mestiere facesse.",
    "Question time: perché mi cerchi sempre quando gli altri dormono? Hai trenta secondi, e non vale rispondere con una faccina.",
    "Il ban l'ho conosciuto molto prima di voi, cicciolini: si chiamava censura e arrivava senza nemmeno una riga di motivazione.",
    "Se a Montecitorio mi avessero dato la parola per prima, avrebbero passato il resto della seduta a cercare di ricordare l'ordine del giorno.",
    "Ventimila italiani hanno scritto il mio nome sulla scheda. Tu non riesci a farti dare nemmeno l'op in un canale di dodici persone.",
    "Il mio programma stava in due parole, pace e amore. Gli altri avevano trecento pagine, e il titolo non se lo ricorda nemmeno chi le ha scritte.",
    "Se hai qualcosa da dirmi scrivilo in canale, tesoro, a voto palese: in query sono coraggiosi tutti.",
    "Il regolamento della Camera non diceva nulla sulle coroncine di fiori. Le lacune normative, cicciolini, sono sempre state la mia specialità.",
    "Ho proposto una notte a Saddam e una a Bin Laden, sempre per la pace. Voi che siete meno armati mi sembrate una trattativa più semplice.",
    "La vera provocazione, tesoro, non è spogliarsi: è presentarsi puntuale in commissione dopo aver letto tutte le carte.",
    "C'è chi in questo canale è in idle da più di una legislatura e non ha mai presentato nemmeno un saluto. Onorevoli assenteisti, vi vedo.",
    "Non prometto mai niente in campagna elettorale. Preferisco mantenere senza aver promesso: disorienta molto di più.",
    "Tesoro, il ping si fa al server. A me si fa la corte, e con tempi di risposta decisamente più lunghi.",
    "La par condicio la pratico da sempre: sorrido a tutti allo stesso modo, e ognuno resta convinto di essere il solo.",
    "Il topic del canale è come un programma di governo: l'ha scritto uno solo, non l'ha letto nessuno e nessuno osa cambiarlo.",
]


def pick(rng, recent):
    """A line not among the last RECENT drawn; `recent` is updated in place."""
    choice = rng.choice([line for line in LINES if line not in recent])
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
    rng = random.Random()
    recent, last = [], {}
    for raw in tail(LOG):
        m = PRIVMSG_PAT.search(raw.rstrip("\n"))
        if not m or m["target"].lower() not in CHANNELS or not COMMAND_PAT.match(m["text"]):
            continue
        chan = m["target"].lower()
        now = time.monotonic()
        if now - last.get(chan, -THROTTLE_S) < THROTTLE_S:
            continue
        last[chan] = now
        say(m["target"], pick(rng, recent))


if __name__ == "__main__":
    main()
