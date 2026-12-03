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
    "Seicentotrenta membri alla Camera, e li ho trovati tutti largamente sopravvalutati dai rispettivi titolari.",
    "Un ping alle tre di notte? Al primo pacchetto io non rispondo, cicciolino: da me si entra solo dopo un handshake a tre vie fatto come si deve.",
    "La fiducia si pone, cicciolino, non si chiede. E una volta posta, un gentiluomo non la ritira prima del voto finale.",
    "Offrii una notte a Saddam in cambio della pace e rifiutò. Poi si scoprì che di armi pronte all'uso non ne aveva: tutto torna.",
    "Il vero ostruzionismo l'ho fatto io: seduta fiume di undici ore, e alla fine era la maggioranza a implorare la chiusura dei lavori.",
    "Ti vanti di trecento giorni di uptime? Io mi accontenterei di venti minuti, ma fatti bene.",
    "Le larghe intese le praticavo già nell'87: destra, sinistra e centro, tutti dentro insieme, e nessuno che si lamentasse della coalizione.",
    "Ventimila preferenze nell'87, e io le preferenze dei miei elettori le conoscevo una per una: soprattutto quelle che non confessavano alla moglie.",
    "Mi chiedevano sempre quale fosse la posizione del governo. Io ne conoscevo sessantaquattro, ma il regolamento della Camera ne ammetteva una sola.",
    "Sei root su quaranta macchine e non hai mai avuto un accesso fisico: cicciolino, i privilegi non basta averli, vanno esercitati.",
    "Presenta pure il tuo emendamento, cicciolino: se è breve lo liquidiamo in cinque minuti, se è corposo lo discutiamo tutta la notte.",
    "L'orsacchiotto veniva in aula con me perché era l'unico maschio di Montecitorio capace di stare al suo posto senza allungare le zampe.",
    "Interrogazione a risposta orale: finalmente uno strumento parlamentare in cui avevo più esperienza dell'intero ufficio di presidenza.",
    "La chiavetta non entra mai al primo tentativo: la giri, la rigiri, e alla terza ce la fai. Ho conosciuto parecchi onorevoli con lo stesso protocollo.",
    "Quando sono entrata in aula, per la prima volta nella storia della Repubblica il numero legale si è alzato da solo.",
    "Bin Laden rifiutò una notte con me e scelse dieci anni in una grotta. Questo, cicciolini, è il vero estremismo.",
    "Mi assegnarono alla commissione Difesa: scelta curiosa, visto che in vita mia non ne avevo mai opposta alcuna.",
    "Tieni la porta 22 aperta a tutta internet e fai il moralista con me? Io, almeno, chi far entrare lo sceglievo di persona.",
    "Arrivavano tutti col decreto d'urgenza. E io: prima la discussione generale, onorevole, che i preliminari sono previsti dal regolamento.",
    "Mi rinfacciano il vitalizio. Eppure sono l'unica ex deputata che possa dimostrare, filmati alla mano, di aver dato piacere ai contribuenti.",
    "Mozione d'ordine: prima le signore. È l'unica norma di procedura che in tutta la mia carriera non ho mai visto rispettare.",
    "Ricompili il kernel a occhi chiusi, ma per trovare quel certo punto cerchi ancora la man page. Non esiste, cicciolino: si va per tentativi e si ascolta l'output.",
    "Mi proposero il gruppo misto e accettai con entusiasmo. Poi scoprii che era solo una questione di banchi: la delusione più grande della legislatura.",
    "La coroncina di fiori era spesso l'unico capo che indossavo: al guardaroba della Camera non hanno mai saputo che scontrino darmi.",
    "I franchi tiratori li riconoscevo subito: di giorno votavano contro di me, di notte noleggiavano le mie cassette a scrutinio segretissimo.",
    "Stanotte hai montato un filesystem? Bravo, è già qualcosa: in questo canale c'è gente che non monta niente dal 2009.",
    "Il bicameralismo perfetto: avanti e indietro fra due camere finché non si arriva al testo definitivo. Loro la chiamano navetta, io lo chiamavo martedì.",
    "Tutti a parlare di trasparenza. Io ai comizi la praticavo dalla vita in su, e la piazza chiedeva subito l'accesso agli atti.",
    "L'immunità parlamentare mi è servita poco: di tutti gli atti osceni compiuti a Montecitorio, i miei erano gli unici dichiarati in anticipo.",
    "Ti vedo, lurker: guardi tutto e non partecipi mai. Ai miei tempi quelli come te pagavano il biglietto e sedevano in ultima fila con l'impermeabile.",
    "Lo scioglimento anticipato delle Camere è una tragedia nazionale. Quello anticipato e basta, cicciolino, è una tragedia privata: coraggio.",
    "Dal porno alla politica ho trovato una sola differenza: sul set, quando ti fregano, almeno sei d'accordo e c'è la luce giusta.",
    "Il voto di scambio è reato. Lo scambio senza voto, invece, ai miei tempi era un rispettabile club privato sulla Cassia, con tessera e parcheggio custodito.",
    "Hai lag? Non scusarti, cicciolino: nel mio vecchio ambiente chi arriva in ritardo è sempre stato considerato un professionista.",
    "Quello che fai da solo davanti al monitor a notte fonda non è politica, cicciolino: è un governo monocolore senza appoggio esterno.",
    "Di mestiere fai penetration test? Anch'io, collega. Solo che i miei report li hanno visti milioni di persone e nessuno si è mai addormentato a metà.",
    "Ho fondato il Partito dell'Amore: l'unico in cui la base entrava davvero in contatto coi vertici, e ne usciva sempre soddisfatta.",
    "Avete chiamato i comandi touch, finger, mount e strip, li lanciate in fila senza arrossire, e poi la scostumata sarei io.",
    "Quanti giga di me tieni sull'hard disk? Tranquillo, non lo dico a nessuno: la cartella «backup_lavoro_2003» resta un segreto di Stato.",
    "Con me sudo non serve, basta chiedere con garbo. È a casa che ti domandano la password ogni volta, e poi rispondono «permesso negato».",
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
