#!/usr/bin/env python3
"""love — the `!love` command of an older IRC bot, rebuilt as a sidecar.

Its phrases plus new ones. What the old bot does, measured on a channel
scrollback (175 invocations, 173 bot lines in the 15 s after them):

  * `!love <nick>` -> ONE line in channel, a phrase drawn at random from a
    fixed pool, with the caller and the target substituted in. Uniform draw,
    repeats included (the same "sogna ... ogni notte" came out three times in
    a row for the same pair, days apart).
  * The target is the FIRST word after the command, verbatim, whatever it is:
    `!love inverno nucleare` loved `inverno`, `!love pizza fredda` loved `pizza`.
    It does not have to be a nick in the channel (`tutto_il_canale`, the
    bot itself, `amore_saffico_tra_...` all went through), and loving yourself
    works (`alice` -> `alice`).
  * Bare `!love` gets nothing back.
  * The command is case-insensitive (`!LOVE bob` answered).
  * Some phrases name only the target ("°o.O {to} sei il mio tesoro"), some
    flip the order ("♥ {to} sei il mio dolce sogno {from} ♥"). Templates
    below keep each one exactly as the old bot printed it.

Two things on top, both cheap: a short per-channel cooldown against floods,
and no immediate repeat of the phrase just said in that channel (the old bot
did repeat — that was the part nobody would miss).

`!slap` and `!pernacchio` are the same command with another pool: same
target rule, same cooldown, same no-repeat. One daemon serves them all;
`!sculaccia` joined later, a `/me` pool like `!slap`.

`!gay [nick]` is one more pool, said in the colours of the rainbow flag; bare,
it is for whoever asked.

Shape is the house sidecar shape (yt_preview.py, next_counter.py): tail
bot.log, match, write verbs into the bot.send FIFO, non-blocking, so a dead
bot costs a skipped line and not a wedged daemon. Stateless: nothing on disk.

Usage:
  love.py                        # daemon (tail bot.log)
  love.py --once FROM TO [CMD]   # print one line (CMD default love), send nothing

Env:
  LOVE_LOG       bot.log to tail       (required for the daemon)
  LOVE_FIFO      bot.send to write     (required for the daemon; '' disables
                 talking — dry runs mute)
  LOVE_CHANS     comma separated list  (required for the daemon)
  LOVE_COOLDOWN  seconds between two lines in the same channel (default 2)
  LOVE_NICK      the bot's own nick, also what `{bot}` says in the phrases
                 (default: gamebot)
  LOVE_SKIP      commands off per channel, `#chan:cmd,cmd;#chan2:cmd`
                 (default none; useful where another bot answers them)
  LOVE_ONLY      commands confined to some channels, `cmd:#chan,#chan2;cmd2:#c`
                 (default none)
  LOVE_STATE     json with the round of each deck, so a restart does not
                 reshuffle (default unset: RAM only)
  LOVE_ONJOIN    channels where whoever JOINs gets a !disagio line aimed at
                 them (default none). The channel must be in LOVE_CHANS too,
                 and !disagio must be allowed there by LOVE_SKIP/LOVE_ONLY.
  LOVE_JOIN_SKIP nicks that never get it, collision suffixes included
                 (`Nick-123`, `Nick_`); comma separated, default none (put
                 the other bots of the channel here)
  LOVE_JOIN_EVERY seconds before the same nick gets it again in the same
                 channel (default 1800, half an hour)
  LOVE_PRESEPE_SPARE comma separated nicks a `!presepe` never names: its
                 greeting is blasphemous, and some people asked to be left out
                 of that. Aimed at one of them it goes to whoever asked;
                 asked by one of them, nothing (default none)
  LOVE_PRESEPE_COOLDOWN seconds between two `!presepe` in the same channel
                 (default 600)

Disagio on join: whoever joins gets a disagio, minding join floods. Same
deck and round as `!disagio` in that channel, same
cooldown. On top: at most 3 a minute per channel; nothing in the first 60 s
after the bot's own JOIN; nothing for whoever comes back from a netsplit (a
`QUIT :server server` seen in the last LOVE_JOIN_EVERY). More than 4 JOINs in
10 s is a split or a botnet: the channel gets ONE «troppo disagio» line (at
most one per 10 min) and then 120 s of silence on JOINs.
Anti-flood memory is RAM only.

`!presepe [nick]`: a nativity scene in colours, 12 lines of ASCII composed
at random by presepe.py, and one greeting from its deck, aimed at the nick
(or at whoever asked). One per channel every LOVE_PRESEPE_COOLDOWN; inside
it, one line says when it reopens, once, then silence.

Every line goes out through one queue paced by ircpace.py, at the rate the
ircd parses: a scene written in one go is an Excess Flood.
"""

import itertools
import json
import os
import queue
import random
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import ircpace
import presepe

LOG = os.environ.get("LOVE_LOG", "").strip()
FIFO = os.environ.get("LOVE_FIFO")          # None: not set; '': mute
CHANNELS = {c.strip().lower() for c in os.environ.get(
    "LOVE_CHANS", "").split(",") if c.strip()}
# The old bot answered three `!love` 3 s apart, so the cooldown has to stay under
# that or it stops being the same command. It exists for paste floods.
COOLDOWN_SEC = float(os.environ.get("LOVE_COOLDOWN", "2"))
# The bot never targets itself (no self-slap): `!slap <bot>` bounces back on
# whoever typed it.
BOT_NICK = os.environ.get("LOVE_NICK", "").strip() or "gamebot"
STATE = os.environ.get("LOVE_STATE") or None
PRESEPE_COOLDOWN = float(os.environ.get("LOVE_PRESEPE_COOLDOWN", "600"))
PRESEPE_SPARE = [n.strip() for n in os.environ.get("LOVE_PRESEPE_SPARE", "").split(",") if n.strip()]


def parse_skip(spec):
    """`#a:love,slap;#b:love` -> {"#a": {"love", "slap"}, "#b": {"love"}}."""
    out = {}
    for part in filter(None, (p.strip() for p in spec.split(";"))):
        chan, _, cmds = part.partition(":")
        out[chan.strip().lower()] = {c.strip().lower() for c in cmds.split(",") if c.strip()}
    return out


# Where another bot already answers some of these commands, the sidecar keeps
# only the ones that bot lacks there.
SKIP = parse_skip(os.environ.get("LOVE_SKIP", ""))
# The other way round: commands that live ONLY on some channels,
# `cmd:#a,#b;cmd2:#c`.
ONLY = parse_skip(os.environ.get("LOVE_ONLY", ""))


def parse_set(spec):
    """`#a, #B` -> {"#a", "#b"}."""
    return {x.strip().lower() for x in spec.split(",") if x.strip()}


ONJOIN = parse_set(os.environ.get("LOVE_ONJOIN", ""))
# The other bots of the channel: a bot joining is not a newcomer to welcome.
JOIN_SKIP = parse_set(os.environ.get("LOVE_JOIN_SKIP", ""))
JOIN_EVERY = float(os.environ.get("LOVE_JOIN_EVERY", "1800"))
JOIN_RATE, JOIN_RATE_SEC = 3, 60       # lines per channel per minute
BURST_JOINS, BURST_SEC = 4, 10         # more than 4 JOINs in 10 s = a burst
BURST_QUIET_SEC = 120                  # then no JOIN gets anything for 2 min
TROPPO_EVERY = 600                     # one «troppo disagio» per 10 min
SETTLE_SEC = 60                        # after the bot's own JOIN

# A target is echoed back into the channel: cap it so a 400-byte "nick" does
# not wrap the line into two.
TARGET_MAX = 64

# The pool the old bot draws from, every distinct template it printed in the
# scrollback, verbatim. `{from}` = who typed the command, `{to}` = the target,
# `{bot}` = LOVE_NICK.
CLASSIC_PHRASES = [
    "╰☆╮ {from} ti manda la luna e le stelle {to} ╰☆╮",
    "♡ {from} ti pensa 24h su 24 {to} ♡",
    "~*:.｡o○ {from} sogna {to} ogni notte ○o｡.:*~ ♥",
    "((((( {from} ti abbraccia forte {to} ))))) ⊂(◕‿◕)⊃",
    "♪ {from} canta sottovoce: ti voglio bene {to} ♪ ღღღ",
    "♡♡♡ {from} pensa a {to} 24/7 ♡♡♡ <333",
    "°˖✧ {from} ti manda un arcobaleno d’amore {to} ✧˖°",
    "♥ {to} sei il mio dolce sogno {from} ♥",
    "*-.,_,.-* {from} ti dedica baci infiniti {to} *-,_,.-* :* :* :*",
    "~<3~ {from} ti bacia ovunque {to} ~<3~ :*:*:*",
    "*:・ﾟ✧ {from} ti coccola {to} ✧ﾟ・:*",
    "♥ {from} x {to} = amore eterno forever ♥ <3<3<3",
    "(h) {from} ti tiene per mano {to} (h)",
    "°¤.¸¸.•´¯`» {from} ama tanto {to} «`¯´•.¸¸.¤°",
    "*:・ﾟ✧ {from} ti coccola piano piano {to} ✧ﾟ・:* (｡♥‿♥｡)",
    "<3<3<3 {to} = la persona più speciale per {from} <3<3<3",
    "♥♥♥♥♥ {to} fai sciogliere {from} ♥♥♥♥♥",
    "✿ {to} è il mio angioletto {from} ✿",
    "✿ღ {from} bacia sul nasino {to} ღ✿",
    "((¯`v´¯)) {from} abbraccia forte forte {to} ((¯`v´¯))",
    "^_^ {from} sorride solo pensando a te {to} ^_^ <333",
    "°¤.¸¸.•´¯`» {from} ti ama alla follia {to} «`¯´•.¸¸.¤°",
    "♪ღ♪ {from} sussurra: sei speciale {to} ♪ღ♪",
    "~<3~ {from} + {to} = amore eterno ~<3~",
    "^_^ {from} sorride solo per {to} ^_^",
    "☆ {from} ti regala la luna {to} ☆",
    "°o.O {from} ti bacia dolcemente {to} O.o°",
    "((¯`v´¯)) {from} ti stringe forte e non ti molla {to} ((¯`v´¯))",
    "☆ {from} ti regala un arcobaleno di baci {to} ☆ ♡♡♡",
    "✿ღ {from} ti bacia sul nasino gelido {to} ღ✿ :*",
    "{from} ti manda un diluvio di cuoricini {to} <333333333333 <3 <3 <3",
    "*-.,_,.-* {from} ti dedica un bacio volante {to} *-,_,.-*",
    "♥♥♥♥♥ {to} fai sciogliere il cuore di {from} ♥♥♥♥♥",
    "♥ {from} x {to} forever & ever ♥",
    "♪ {from} canta per {to}: ti voglio beneeee ♪",
    "♪ღ♪ {from} sussurra: ti amo tanto {to} ♪ღ♪",
    "♥ {to} sei il mio dolce pensiero {from} ♥ ^_^ ♥",
    "~*:.｡o○ {to} fai battere il cuoricino di {from} ○o｡.:*~",
    "°˖✧ {from} ti copre di coccole {to} ✧˖° (づ｡◕‿‿◕｡)づ",
    "{from} ti manda un mare di cuoricini {to} <333333333333333",
    "°o.O {to} sei il mio tesoro O.o° ♥♥♥",
]

# New ones, same frames and same sugar, with the IRC of the house mixed in.
NEW_PHRASES = [
    "@>-->-- {from} ti da' l'op sul suo cuore {to} --<--<@",
    "♥ {from} ha messo {to} in autojoin, per sempre ♥",
    "(h) {from} ti ha messo nella notify list del cuore {to} (h)",
    "✿ {from} ha fatto /ignore a tutto il canale tranne che a {to} ✿",
    "*:・ﾟ✧ {from} ti fa DCC SEND di un file di baci da 4 giga {to} ✧ﾟ・:*",
    "°o.O netsplit o no, {from} resta sempre sul server di {to} O.o°",
    "♡♡♡ {to} sei l'unica query che {from} non chiude mai ♡♡♡",
    "~<3~ {from} ti da' il +v perenne {to}, cosi' parli anche nel suo +m ~<3~",
    "╰☆╮ {from} ha registrato {to} su NickServ col suo cuore come password ╰☆╮",
    "☆ {from} e {to}: ping? pong! ping? pong! per sempre ☆ ♡♡♡",
    "((((( {from} non va mai in ping timeout quando ci sei tu {to} ))))) ⊂(◕‿◕)⊃",
    "♪ {from} ti dedica il motd del suo cuore {to} ♪ ღღღ",
    "°˖✧ {from} ha cambiato il topic in: {to} <3 ✧˖°",
    "^_^ {from} fa /away solo quando pensa a {to} ^_^ <333",
    "♥♥♥♥♥ {to} hai fatto andare in flood il cuore di {from} ♥♥♥♥♥",
    "*-.,_,.-* {from} ti manda un CTCP BACIO {to} *-,_,.-* :* :* :*",
    "°¤.¸¸.•´¯`» {from} ti mette il +b a tutti i pretendenti {to} «`¯´•.¸¸.¤°",
    "✿ღ {from} ti cede il suo founder sul canale del cuore {to} ღ✿",
    "~*:.｡o○ {from} sogna di fare /join #{to} ogni notte ○o｡.:*~ ♥",
    "♡ {from} ha scritto {to} nel cuore con i colori mIRC ♡",
    "(h) {from} ti tiene per mano anche durante i netsplit {to} (h)",
    "♥ {to} sei il mio vhost preferito {from} ♥",
    "<3<3<3 {to} = l'unico ChanServ che {from} ascolta <3<3<3",
    "((¯`v´¯)) {from} ti fa /whois ogni cinque minuti, giusto per sapere come stai {to} ((¯`v´¯))",
    "°o.O {from} ti scrive in query alle 3 di notte {to} O.o°",
    "*:・ﾟ✧ {from} ti mette in bot.trust senza nemmeno chiedere {to} ✧ﾟ・:* (｡♥‿♥｡)",
    "☆ {from} ti offre un caffe' corretto sambuca {to} ☆ ♡♡♡",
    "~<3~ {from} ti porta la grappa a letto {to} ~<3~ :*:*:*",
    "♪ღ♪ {from} sussurra: senza di te sono un canale vuoto {to} ♪ღ♪",
    "╰☆╮ {from} ti regala un vhost tutto tuo {to} ╰☆╮",
    "♥ {from} x {to} = amore eterno, anche dopo il /quit ♥ <3<3<3",
    "°˖✧ {from} ti ha fatto il backup nel cuore, RAID 1 {to} ✧˖°",
    "{from} ti manda un flood di cuoricini {to} <3<3<3<3<3<3<3<3<3<3 (excess flood)",
    "✿ {from} ha messo {to} come ultima riga del suo bot.startup ✿",
    "(｡♥‿♥｡) {from} ha scaricato {to} via XDCC, pack #1 (｡♥‿♥｡)",
    "°¤.¸¸.•´¯`» {from} rifarebbe tutto dal 1997 solo per conoscere {to} «`¯´•.¸¸.¤°",
    "♡♡♡ {from} legge il backlog solo per vedere cosa ha scritto {to} ♡♡♡ <333",
    "~*:.｡o○ {to} sei il kline che {from} non vuole mai togliere ○o｡.:*~",
    "^_^ {from} ti ha scritto un bot solo per dirti <3 {to} ^_^",
    "((((( {from} ti abbraccia piu' forte di un /kill {to} ))))) ⊂(◕‿◕)⊃",
    "☆ {from} ti dedica una supercazzola d'amore con scappellamento a destra {to} ☆",
    "♥♥♥♥♥ {to} fai crashare il cuore di {from}, core dumped ♥♥♥♥♥",
    "*-.,_,.-* {from} ti manda un bacio in base64 {to}: PDM= *-,_,.-*",
    "°o.O {from} ti vuole bene come irssi vuole bene a screen {to} O.o°",
    "✿ღ {from} ti mette +o, +v e +h, cosi' non ti manca niente {to} ღ✿",
    # Pool to 100+, adult register: at least 100 lines each, nothing
    # kindergarten.
    "@>-->-- {from} canta sotto il balcone di {to} finche' dal piano di sopra non piove un vaso di gerani --<--<@",
    "♥ {from} ha trovato {to} dentro un Bacio Perugina: «l'amore e' cieco», e infatti ♥",
    "♪ {from} dedica a {to} «Perdere l'amore» a squarciagola, stonato/a come Ranieri dopo il terzo amaro ♪",
    "°˖✧ {from} porta {to} a cena al lume di candela, poi salta la luce e paga lo stesso ✧˖°",
    "(h) {from} vuole invecchiare con {to}, possibilmente sullo stesso divano, col telecomando condiviso (h)",
    "╰☆╮ {from} ha inciso {to} sul lucchetto di Ponte Milvio e ha buttato la chiave nel Tevere ╰☆╮",
    "♡♡♡ {from} ti dedica una canzone a Sanremo {to}: ultimo posto, ma col cuore ♡♡♡",
    "~<3~ {from} ti ama piu' della nonna ama i santini {to} ~<3~ :*:*:*",
    "*:・ﾟ✧ {from} ti scrive una lettera d'amore con la penna profumata delle medie {to} ✧ﾟ・:*",
    "((((( {from} ti abbraccia come si abbraccia la Moka la mattina {to} ))))) ⊂(◕‿◕)⊃",
    "♥♥♥♥♥ {to} hai rubato il cuore di {from}, e pure il posto lato finestrino ♥♥♥♥♥",
    "°o.O {from} fa una serenata a {to} col mandolino, ma il mandolino e' rotto e il cane ulula O.o°",
    "☆ {from} ti porta a vedere il tramonto in Vespa {to}, e la Vespa si pianta in salita ☆ ♡♡♡",
    "°¤.¸¸.•´¯`» {from} sposerebbe {to} anche in un ristorante con la musica dal vivo e il trenino «`¯´•.¸¸.¤°",
    "✿ {from} ti regala dodici rose rosse {to}, prese al semaforo, ma col cuore ✿",
    "♪ღ♪ {from} sussurra a {to}: «sei la ricotta del mio cannolo» ♪ღ♪",
    "^_^ {from} ha fatto la dieta per {to}: tre giorni, poi la carbonara ^_^ <333",
    "✿ღ {from} ti dedica una poesia da Bacio Perugina {to}: «tu sei il sole, io sto gia' sudando» ღ✿",
    "~*:.｡o○ {from} sogna {to} in un matrimonio con 400 invitati e la torta a sette piani ○o｡.:*~ ♥",
    "(｡♥‿♥｡) {from} ti presenta a mamma {to}: e' il gesto d'amore piu' coraggioso che esista (｡♥‿♥｡)",
    # Cute ones with Italian and internet pop culture on top; the old ones
    # stay, cringe by definition.
    "♥ {from} ha messo {to} come preferito su Spotify, e il blend dice 100% di affinita' ♥",
    "♪ {from} e {to}: una playlist condivisa che si chiama solo \"noi\" ♪ ღღღ",
    "✿ {from} ha dato la password di Netflix a {to}, e non la cambiera' mai ✿",
    "*:・ﾟ✧ {to}, sei il Wordle di {from}: cinque lettere, primo tentativo, tutto verde ✧ﾟ・:*",
    "(h) il gufo di Duolingo minaccia {from}, che ripassa solo per dire \"ti amo\" a {to} in 40 lingue (h)",
    "╰☆╮ {from} ti farebbe una carbonara perfetta {to}: guanciale, pecorino, zero panna ╰☆╮",
    "~<3~ {from} divide l'ultima piadina con {to}, e questo e' amore vero ~<3~",
    "♡♡♡ {to} e' l'unico BeReal che {from} non scatta mai in ritardo ♡♡♡",
    "☆ {from} ti dedica Zitti e buoni {to}, ma poi ti dice parole dolcissime ☆",
    "♪ {from} canta Tuta gold sotto la finestra di {to} ♪ (◕‿◕✿)",
    "♥ {from} ha votato {to} al televoto di Sanremo, mille volte ♥",
    "°˖✧ {from} fa la coreografia di Tuca tuca di Angelina Mango solo per {to} ✧˖°",
    "*-.,_,.-* {to}, per {from} sei meglio di una vittoria al fantasanremo *-,_,.-* :*",
    "((((( {from} ti abbraccia come Annalisa abbraccia il ritornello {to} ))))) ⊂(◕‿◕)⊃",
    "♡ {from} e {to}: piu' coppia di Mahmood e Blanco a Brividi ♡ <333",
    "@>-->-- {from} a {to}: \"si', ma a me mi piace\" --<--<@",
    "✧ {to} manda brividi a {from} come una nota alta all'Ariston ✧ ♥♥♥",
    "♪ {from} ti scrive una barra di Geolier in napoletano stretto {to}: \"si' tu\" ♪ ღღღ",
    "~*:.｡o○ {from} sogna {to} come Elodie sogna un palco tutto rosa ○o｡.:*~ ♥",
    "╰☆╮ {from} disegna {to} come un personaggio di Zerocalcare, con un armadillo che approva ╰☆╮",
    "♥ l'armadillo di Zerocalcare dice a {from}: \"dichiarati a {to}, daje\" ♥",
    "☆ {from} ti ama a cazzo di cane {to}, ma con tutto il cuore ☆ (cit. Boris)",
    "*:・ﾟ✧ {from} a {to}: \"dai dai dai!\" come Rene', ma con gli occhi a cuore ✧ﾟ・:*",
    "(h) per {from}, {to} batte una diretta di Mare Fuori (h)",
    "♡♡♡ {from} canta \"o mar for\" a {to}, stonando con amore ♡♡♡",
    "✿ {from} scapperebbe dal Collegio solo per incontrare {to} ✿",
    "♥ Cannavacciuolo guarda {from} e {to} e dice: \"questo piatto ha l'amore dentro\" ♥",
    "~<3~ {from} ti porta un dolce da Bake Off {to}, cuore di pan di spagna e glassa rosa ~<3~",
    "°o.O {to}, al falo' di confronto {from} sceglierebbe sempre te O.o°",
    "♪ {from} a Temptation Island urlerebbe solo il nome di {to} ♪ ღღღ",
    "☆ {from} accende la luce rossa per {to}: e' la risposta definitiva? si', e' amore ☆",
    "*:・ﾟ✧ Gerry Scotti chiede a {from}: \"accendiamo?\" -- si', il cuore per {to} ✧ﾟ・:*",
    "♥ Borghese conferma: {to} prende 10 da {from}, e niente bonus per nessun altro ♥",
    "((((( {from} e {to}: la location, il menu', il conto... tutto 10 ))))) ⊂(◕‿◕)⊃",
    "♡ {from} fa a {to} piu' imitazioni di Fiorello pur di vederti ridere ♡ <3<3",
    "✧ {from} ti dedica una canzone alla Checco Zalone {to}: stonata, ma vera ✧",
    "╰☆╮ {to} e' il posto fisso nel cuore di {from}, quo vado? da nessuna parte ╰☆╮",
    "*-.,_,.-* {from} smette quando vuole, ma con {to} non vuole smettere mai *-,_,.-* :*:*",
    "~*:.｡o○ {from} e {to} che volano sul Gatto Bus di Totoro ○o｡.:*~ ♥",
    "♥ {from} cucinerebbe per {to} come in un film Ghibli, con l'uovo che brilla ♥",
    "(h) {from} si fa spirito senza volto pur di seguire {to} (h) ✿",
    "♪ {from} regala a {to} un fiore raro dall'isola di Animal Crossing ♪ ღღღ",
    "☆ Tom Nook fa uno sconto a {from}, che ci compra una casetta per {to} ☆",
    "♡♡♡ {from} ha scelto {to}: super efficace! ♡♡♡ ʕ•ᴥ•ʔ",
    "@>-->-- appare {to}, allo stato brado... {from} lancia una Poke Ball fatta di cuori --<--<@",
    "°˖✧ {from} e {to}: Pikachu e Ash, inseparabili dal primo episodio ✧˖°",
    "~<3~ {from} lascia vincere {to} a Mario Kart, e non e' poco ~<3~",
    "♥ {from} tira una stella a {to} a Mario Kart, invece del guscio blu ♥",
    "*:・ﾟ✧ {from} e {to}: era il loro love story, Taylor's Version ✧ﾟ・:*",
    "✿ {to}, sei l'era preferita di {from}, quella che dura per sempre ✿ ♡",
    "♪ {from} scambia braccialetti dell'amicizia con {to}, ma ci scrive \"amore\" ♪ ღღღ",
    "((((( {from} ha visto il trend TikTok e l'ha rifatto con {to}, malissimo ma felici ))))) ⊂(◕‿◕)⊃",
    "☆ {from} manda a {to} un TikTok di gattini ogni cinque minuti ☆ =^.^=",
    "♥ Bombardiro Crocodilo sgancia cuori su {to}, pilotato da {from} ♥",
    "♡ tung tung tung sahur: e' il cuore di {from} che batte per {to} ♡ <333",
    "*-.,_,.-* {from} a {to}: \"Ballerina Cappuccina e' bella, ma tu di piu'\" *-,_,.-* :*",
    "(h) {from} scrive a {to} un messaggio tutto cuoricini: cringe, ma ok (h)",
    "✧ {from} e {to}: ce la faremo, insieme, anche al lunedi' mattina ✧",
    "╰☆╮ il gatto di casa ha scelto {to}, e {from} ha capito che era la scelta giusta ╰☆╮",
    "=^.^= {from} e {to} si contendono il gatto sul divano, ma alla fine dormono in tre =^.^= ♥",
    "♪ {from} manda a {to} un vocale di 4 minuti che dice solo \"mi manchi\" ♪ ღღღ",
    "~*:.｡o○ {from} ha messo {to} nei preferiti delle storie Instagram ○o｡.:*~ ♥",
    "♥ {from} mette like a una foto di {to} del 2015, apposta ♥",
    "☆ {from} ha dedicato a {to} il primo posto nello Spotify Wrapped ☆ ♡♡♡",
    "*:・ﾟ✧ {to} e' in cima agli ascolti di {from}, con 87.000 minuti di cuore ✧ﾟ・:*",
    "♡♡♡ {from} risponde alle storie di {to} con il fuoco, sempre ♡♡♡ 🔥",
    "✿ {from} e {to}: due spunte blu e un \"anche io\" ✿ ♥",
    "@>-->-- {from} ha fatto lo screenshot del primo messaggio di {to}, e lo tiene ancora --<--<@",
    "°o.O {from} sta scrivendo... cancella... riscrive... e alla fine manda a {to} un cuore O.o°",
    "♥ {from} e {to} hanno visto Boris tutto insieme, e ora si dicono \"smarmellato\" con amore ♥",
    "((((( {from} ti fa trovare {to} una puntata di Masterchef e un tiramisu' ))))) ⊂(◕‿◕)⊃",
    "((((( {from} prepara a {to} una serata Masterchef e un tiramisu' ))))) ⊂(◕‿◕)⊃",
    "~<3~ {from} preferisce {to} anche alla seconda stagione di qualsiasi serie Netflix ~<3~",
    "☆ {from} aspetta {to} per guardare l'ultima puntata: nessuno spoiler, solo amore ☆",
    "*-.,_,.-* {to}, {from} non skippa mai la tua intro *-,_,.-* :*:*:*",
    "✧ {from} porta {to} a mangiare il gelato al pistacchio, quello vero, verde scuro ✧",
    "(h) {from} fa le storie col filtro cuoricini, ma la protagonista e' sempre {to} (h)",
    "✧ {from} ti porta {to} a mangiare il gelato al pistacchio, quello vero, verde scuro ✧",
    "╰☆╮ {from} cede a {to} l'ultimo arancino, o arancina, basta che sia amore ╰☆╮",
    "♥ {from} e {to}: lo spritz al tramonto, e il resto non conta ♥",
    "*:・ﾟ✧ {from} ha prenotato per {to} un tavolo dove non serve la panna nella carbonara ✧ﾟ・:*",
    "♪ {from} e {to} cantano a squarciagola in macchina l'ultimo tormentone estivo ♪ ღღღ",
    "✿ {to} e' il tormentone estivo di {from}, ma dura tutto l'anno ✿",
    "~*:.｡o○ {from} e {to} al concerto dei Maneskin, con le mani a forma di cuore ○o｡.:*~ ♥",
    "♡♡♡ {from} ti dedica Coraline {to}, ma con il lieto fine ♡♡♡",
    "☆ {from} si mette lo smalto alla Damiano solo per far ridere {to} ☆ (◕‿◕✿)",
    "((((( {from} e {to}: due Funko Pop sullo stesso scaffale, per sempre ))))) ⊂(◕‿◕)⊃",
    "@>-->-- {from} a {to}: \"sei il mio comfort show\" --<--<@",
    "♥ {from} ha fatto a {to} la classifica delle serie: al primo posto ci sei tu ♥",
    "°˖✧ {from} fa il quiz di Buzzfeed per scoprire che personaggio Ghibli e' {to}: sempre Kiki ✧˖°",
    "*-.,_,.-* {from} manda a {to} un meme alle 3 di notte: e' una dichiarazione *-,_,.-* :*",
    "(h) {from} e {to} hanno il loro meme privato che nessun altro capisce (h)",
    "♪ \"quanto ti amo?\" chiede {to}. {from}: \"piu' dell'aperitivo del venerdi'\" ♪ ღღღ",
    "✧ {from} ti tagga {to} in ogni reel di coppie carine ✧ ♡♡",
    "*:・ﾟ✧ {from} ha messo {to} nella squadra Pokemon, slot numero uno ✧ﾟ・:*",
    "♡ per {from}, {to} e' la puntata speciale di Natale di ogni serie ♡ <333",
    "~<3~ {from} guarda le stelle cadenti con {to} e chiede sempre la stessa cosa ~<3~",
    "☆ {from} e {to} giocano a Mario Party, e niente litigi: miracolo d'amore ☆",
    "♥ {from} ha scritto il nome di {to} con le pietre su Animal Crossing ♥",
    "*:・ﾟ✧ {from} ti ha messo {to} nella squadra Pokemon, slot numero uno ✧ﾟ・:*",
]

PHRASES = CLASSIC_PHRASES + NEW_PHRASES

SLAP_PHRASES = [
    # Rewritten whole, contemporary and kinkier: the old set read as «battute
    # da RSA».
    "/me slaps {to} around a bit with a large trout",
    "/me prende il salmone del sushi all you can eat e lo stampa in faccia a {to}, wasabi compreso",
    "/me schiaffeggia {to} con un Labubu, quello falso, il Lafufu",
    "/me molla una sberla a {to} col cavo USB-C sbagliato, quello che carica ma non trasferisce",
    "/me rifila un ceffone a {to}, colpevole di un vocale da sette minuti per dire «si'»",
    "/me piazza in faccia a {to} il boccale del Monsieur Cuisine, programma impasto, velocita' 10",
    "/me schiaffeggia {to} col Kindle aperto su un manuale di crescita personale",
    "/me tira una Switch 2 in faccia a {to}, e i Joy-Con si staccano magneticamente sul colpo",
    "/me spiaccica una pinsa romana sulla guancia di {to}, bordo croccante, idratazione 80%",
    "/me sfila il cestello dell'airfryer e lo stampa sulla guancia di {to}: 200 gradi, 12 minuti",
    "/me tira un papagno a {to}, che ha spoilerato il finale di Severance nei commenti",
    "/me da' un ceffone a {to}, che ha la Lambo come sfondo e il portafoglio crypto a -94%",
    "/me stampa cinque dita in faccia a {to}, che dice «ti mando il link» e poi il link non arriva mai",
    "/me molla a {to} uno schiaffo in reply-all, cosi' lo vede tutta l'azienda",
    "/me rifila una sberla a {to} per le dodici storie del brunch: avocado, mimosa, avocado, mimosa",
    "/me sgancia una sventola su {to}, che sfreccia col monopattino sul marciapiede",
    "/me schiaffeggia {to} che guarda i reel in treno senza cuffie, volume al massimo",
    "/me tira uno sganassone a {to}, che inizia ogni mail con «piccolo appunto»",
    "/me slaps {to} with a large trout, then posts it on BeReal with the front camera",
    "/me prende la borraccia Stanley da 1,2 litri, piena di ghiaccio, e la sbatte in faccia a {to}",
    "/me schiaffeggia {to} con una tavoletta di Dubai chocolate da 18 euro, pistacchio ovunque",
    "/me sventaglia l'astuccio degli AirPods in faccia a {to}, e gli auricolari spariscono per sempre sotto il divano",
    "/me molla un manrovescio a {to}, che nel 2026 scrive ancora «ok boomer»",
    "/me da' un ceffone a {to} col pannello solare del balcone, ancora fissato con le fascette",
    "/me tira uno sganassone a {to}, che chiede in #general su Slack «chi ha preso il mio yogurt dal frigo?»",
    "/me assesta una sberla a {to}, che risponde alle mail di lavoro alle 23 con «no rush»",
    "/me usa gli occhiali smart per filmare in verticale lo schiaffo che rifila a {to}",
    "/me tira una cinquina a {to}, che fa le call in vivavoce al supermercato",
    "/me rifila a {to} un ceffone con una carta Pokemon gradata PSA 10, custodia rigida compresa",
    "/me molla una sberla a {to}, che giura di non usare l'IA e scrive tutto con i trattini lunghi",
    "/me sbatte in fronte a {to} un Tamagotchi rimesso in vendita, morto di fame da mesi",
    "/me rovescia un poke bowl in faccia a {to}: salsa teriyaki sul naso, edamame nei capelli",
    "/me schiaffeggia {to} per l'invito all'aperitivo con «dress code: total white»",
    "/me rifila uno schiaffo a {to} col tablet delle ordinazioni del ristorante giapponese",
    "/me tira una sberla a {to}, che fa domande alla fine del meeting delle 17:58",
    "/me da' a {to} uno schiaffo cosi' forte che Strava lo registra come uscita in bici",
    "/me schiaffeggia {to} col manico del Dyson, modalita' boost",
    "/me molla un manrovescio a {to}, che scrive «Ehi» e poi sparisce per tre giorni",
    "/me rifila una sberla a {to}, che gira il telefono a meta' video perche' era verticale",
    "/me lancia il Roomba come un frisbee contro {to}",
    "/me spalma in faccia a {to} una tazza di ramen istantaneo gusto «spicy challenge»",
    "/me schiaffeggia {to}, che nel 2026 mostra ancora con orgoglio l'NFT della scimmia annoiata",
    "/me tira un ceffone a {to}, che ha chiamato il Wi-Fi di casa «FBI Surveillance Van 3»",
    "/me spiaccica sulla guancia di {to} la vaschetta del Ninja Creami, piena di gelato proteico",
    "/me prende a sberle {to}, che racconta «la mia routine mattutina» e comincia alle 4:30",
    "/me da' uno schiaffo a {to} col caricatore MagSafe, che si attacca alla guancia e non si stacca piu'",
    "/me schiaffeggia {to} che commenta «primo!» sotto i video di YouTube",
    "/me srotola il tappetino da yoga sulla faccia di {to}. Namaste",
    "/me rifila un ceffone a {to}, che incolla in PR il codice di ChatGPT senza leggerlo",
    "/me schiaffeggia {to} con la tessera della palestra mai usata, ancora nel cellophane",
    "/me tira addosso a {to} il Lego Millennium Falcon, 7541 pezzi, tutti finiti sul pavimento",
    "/me molla una sventola a {to}, che visualizza e risponde sei ore dopo con «ahah»",
    "/me schiaffeggia {to} con lo Stitch gigante pescato alla gru del centro commerciale",
    "/me rifila una sberla a {to}, che scrive «buongiorno a tutti» su Teams e aspetta le risposte",
    "/me schiaffeggia {to} con un deck di Magic, sideboard compresa",
    "/me tira un ceffone a {to} con la tastiera meccanica a switch blu, cosi' lo sentono anche i vicini",
    "/me da' uno schiaffo a {to}, che parla dei suoi side project e non ne ha mai finito uno",
    "/me schiaffeggia {to} con una Polaroid istantanea: lo sviluppo avviene direttamente sulla guancia",
    "/me sventola il pass del Comicon, cordino compreso, sulla faccia di {to}",
    "/me schiaffeggia {to}, che ascolta i podcast a 2x e ora parla a 2x pure dal vivo",
    "/me tira una sberla a {to}, che parcheggia la Tesla su due posti per paura dei graffi",
    "/me schiaffeggia {to} con una baguette del Lidl ancora calda, crosta sonora",
    "/me molla un ceffone a {to}, che manda 40 foto del gatto nel gruppo del calcetto",
    "/me rifila un manrovescio a {to}, che ha messo il paywall sulla newsletter dopo il secondo numero",
    "/me schiaffeggia {to} con un pacco Amazon vuoto, dentro solo aria e cuscinetti",
    "/me da' una sberla a {to}, che posta la corsa col Garmin: 3 km, 47 hashtag",
    "/me slaps {to} around with a large trout, the Discord edition, with a reaction emoji on top",
    "/me molla un papagno a {to}, che ha comprato la lampadina smart e ora per accendere la luce serve un aggiornamento firmware",
    "/me tira un papagno a {to}, che ha lasciato una stella su Google perche' il cameriere non ha sorriso",
    "/me rifila un ceffone a {to} con la PS5 Pro in verticale, supporto venduto a parte",
    "/me schiaffeggia {to} col telecomando della smart TV, quello col tasto Netflix che parte da solo",
    "/me molla una sberla a {to}, che convoca trenta persone per decidere la data della prossima riunione",
    "/me schiaffeggia {to} che dice «ti giro la mail» e inoltra un thread da 84 messaggi",
    "/me tira addosso a {to} un cubo di Rubik smart che si risolve da solo via Bluetooth",
    "/me da' un ceffone a {to}, che registra i vocali tenendo il telefono davanti alla bocca come un gelato",
    "/me rifila una sberla a {to}, che mette i piedi sul sedile del Frecciarossa",
    "/me schiaffeggia {to} col bastone da selfie, telescopico, estensione massima",
    "/me molla in faccia a {to} la caraffa filtrante, filtro scaduto da marzo",
    "/me stampa cinque dita in faccia a {to}, che scrive solo «hai un minuto?» e poi non dice per cosa",
    "/me tira una cinquina a {to}, che non salta mai l'intro su Netflix",
    "/me schiaffeggia {to} con un taco al pastor gocciolante, salsa verde compresa",
    "/me rifila uno schiaffo a {to}, che ha il calendario pieno di «focus time» e poi sta tutto il giorno su Reddit",
    "/me ruota il monitor ultrawide da 49 pollici e lo usa come racchetta su {to}",
    "/me schiaffeggia {to}, che ha chiamato il gatto «Kubernetes». Il gatto approva lo schiaffo",
    "/me prende a schiaffi {to} con un sacchetto di capsule Nespresso compatibili",
    "/me prende a sberle {to} con la scatola di un iPhone nuovo, che si stacca dal coperchio in quattordici secondi di suspense",
    "/me schiaffeggia {to}, che risponde a un audio con un audio che risponde a un audio",
    "/me tira un ceffone a {to} col controller dell'Xbox, vibrazione al massimo",
    "/me molla un manrovescio a {to}, che su LinkedIn si definisce «visionary, disruptor, storyteller»",
    "/me schiaffeggia {to} che fa la fila al drive-thru del McDonald's a piedi",
    "/me tira in faccia a {to} un bubble tea da un litro: perle di tapioca nelle orecchie",
    "/me schiaffeggia {to}, che scrive «LOL» senza ridere, «XD» senza scherzare e «k» senza vergogna",
    "/me rifila una sberla a {to} col tappetino del mouse XXL, quello che copre mezza scrivania",
    "/me schiaffeggia {to}, che fa partire il robot aspirapolvere durante la call",
    "/me da' una sventola a {to}, che posta citazioni motivazionali su sfondo tramonto alle 6 del mattino",
    "/me schiaffeggia {to} con un tubo di Pringles, ultimo strato irraggiungibile",
    "/me tira un ceffone a {to}, che disdice il padel delle 21:30 alle 21:25",
    "/me schiaffeggia {to} con lo smartwatch al polso, che intanto misura i battiti di tutti e due",
    "/me molla una sberla a {to}, che risponde «dipende» a tutto, perfino a «che ore sono?»",
    "/me schiaffeggia {to} con un sacchetto di caffe' specialty, tostatura chiara, note di frutti rossi",
    "/me rifila un ceffone a {to}, che nella bio di Tinder scrive «cerco gente vera»",
    "/me infila il Vision Pro e guarda in 3D lo schiaffo che parte verso {to}",
    "/me schiaffeggia {to}, che usa «sinergia» due volte nella stessa frase",
    "/me tira un papagno a {to}, che fa le storie Instagram del panorama col dito davanti all'obiettivo",
    "/me molla una sberla a {to} con la sella del bike sharing, ancora bagnata di pioggia",
]

PERNACCHIO_PHRASES = [
    # Rewritten whole, contemporary and kinkier: the old set read as «battute
    # da RSA».
    "{from} guarda il portafoglio crypto di {to}, -94% da aprile, e risponde: PRRRRRRRRT",
    "{from} legge l'hot take di {to} su X, 4 milioni di views e zero ragioni, e spara un PFFFFRRRRRT in quote tweet",
    "{from} sente {to} dire «mi sveglio alle 5 per la mia routine» e replica: BRRRRAAAAP, io alle 5 scoreggio nel sonno",
    "{from} riceve da {to} «ho aperto una partita IVA!» e fa PTHBBBBBT, l'F24 di giugno ride gia'",
    "{from} assaggia il sourdough di {to}, lievito madre di nome Gertrude, e sputa una pernacchia piena di briciole: PFRRRT",
    "{from} mette like al gym selfie di {to} e poi in commento scrive solo: PRRRRRRRRRRT 💪",
    "{from} fa uno screenshot dell'NFT di {to} e glielo rimanda con una pernacchia sopra: tecnicamente adesso e' suo. PTHBBT",
    "{from} ascolta il primo episodio del podcast di {to}, 2 ore e 40 di «no ma infatti», e risponde in mono: BRRRRRAAAP",
    "{from} legge il pitch deck della startup AI di {to}, wrapper di ChatGPT con logo viola, e fa PFFFRRRRRT da 40 milioni di valuation",
    "{from} sente {to} nominare l'ex per la nona volta stasera e lancia un PRRRRRT con eco, come la storia che si ripete",
    "{from} apre lo Spotify Wrapped di {to}: top artist lo-fi beats to cry to. Pernacchia: PTHHHHBBBBBT",
    "{from} guarda {to} che si mette la fascia da padel per il terzo set della settimana e soffia: PRRT PRRT PRRRRRT, punto al vetro",
    "{from} riceve da {to} un vocale da 6 minuti e 12 secondi, lo ascolta a 2x e risponde con un vocale da 3 secondi: PFFFRRRRT",
    "{from} commenta il post LinkedIn di {to} «sono felice di annunciare» con una pernacchia professionale: BRRRAAAP #opentowork",
    "{from} vede {to} che fa reverse di un video del barbecue e lo mette in story con la musica epica: PRRRRRT in loop",
    "{from} ascolta {to} giurare che il cold plunge «cambia la vita» e fa una pernacchia tiepida: PFRRRT",
    "{from} legge la bio di {to}: «founder | speaker | dreamer». Sotto aggiunge: «pernacchiato». PTHBBBT",
    "{from} riceve da {to} il link al suo corso «diventa libero finanziariamente in 30 giorni» e paga in pernacchie: PRRRRRRRRT x 30",
    "{from} guarda {to} fare unboxing di un mouse da 180 euro e soffia nel microfono: BRRRRRRAAAAP, ASMR edition",
    "{from} risponde all'ennesimo «ti mando il calendly» di {to} con uno slot libero per la sua pernacchia: PFFFFRRRRT, ore 15:00-15:01",
    "{from} trova {to} che fa la coda per il cornetto virale da TikTok e da' fiato: PRRRRRT, gusto pistacchio ovviamente",
    "{from} si becca da {to} un thread di 47 tweet «perche' nessuno parla di questo 🧵» e risponde al tweet 1/47: PTHBBBBBT",
    "{from} scopre che {to} ha comprato il dominio .ai per un'idea che non esiste ancora e pernacchia: PRRT.ai",
    "{from} legge la recensione da 1 stella di {to} al ristorante «servizio lento, ero di fretta» e risponde con un BRRRAAAP da 5 stelle",
    "{from} ascolta {to} vantarsi del suo setup home office con 3 monitor per fare 2 call al giorno: PFFFRRRRRRRRT in surround",
    "{from} ascolta {to} dire «io il caffe' lo bevo solo specialty» e fa una pernacchia nel V60: PRRRRRT, note di frutti rossi",
    "{from} riceve da {to} un «ti va un caffe' per fare networking?» e risponde: PTHBBBT, ecco il mio networking",
    "{from} vede {to} con l'Apple Vision Pro in metro e soffia una pernacchia in realta' aumentata: BRRRRRAAAAP",
    "{from} legge il piano di {to} «mollo tutto e apro un chiringuito a Fuerteventura» e fa PRRRRT, ci rivediamo a settembre",
    "{from} guarda {to} postare la foto dell'avocado toast con #mindfuleating e commenta con una pernacchia al guacamole: PFRRRRT",
    "{from} sente {to} dire «io faccio digital detox» mentre posta la story del digital detox e lancia un PTHHBBBT offline",
    "{from} sbircia la watchlist di {to}: 300 film salvati, visto zero. Pernacchia in streaming: PRRRRR... buffering... RRRT",
    "{from} scopre che {to} ha 14 abbonamenti attivi e ne usa uno: BRRRRRAAAP, rinnovo automatico",
    "{from} legge l'email di {to} che comincia con «come da mia precedente» e fa una pernacchia passivo-aggressiva: PFFRRT, cordiali saluti",
    "{from} ascolta {to} spiegare il suo second brain su Notion con 400 pagine vuote e pernacchia: PRRRRRT, template gratis",
    "{from} becca {to} che risponde «sto in call» da 3 ore mentre e' su Reddit e soffia: PTHBBBBT, sei in mute?",
    "{from} riceve da {to} il referral code per l'app di fitness e manda indietro il proprio: PRRRRRRRRT, 10% di sconto",
    "{from} vede {to} che compra un monopattino elettrico per fare 400 metri e da' gas: BRRRRRRRAAAAP, 25 km/h di pernacchia",
    "{from} sente {to} pronunciare «sinergia» in una call alle 9 e risponde a microfono aperto: PFFFRRRRRRT",
    "{from} guarda {to} fare la smorfia con le labbra a culo di gallina nel selfie e risponde con la stessa bocca: PRRRRT",
    "{from} legge il commento di {to} sotto un post a caso: «Interessante, cosa ne pensate?». Ecco cosa ne penso: PTHBBBBBBT",
    "{from} trova {to} che dorme col nastro sulla bocca perche' lo dice un biohacker e glielo stacca con una pernacchia: PFFRRRT",
    "{from} guarda {to} misurare il glucosio col sensore sul braccio dopo un grissino e fa BRRRAAAP, picco glicemico di pernacchia",
    "{from} riceve da {to} «ci sentiamo dopo le feste» a febbraio e risponde con la pernacchia di Capodanno: PRRRRRRRRRRT 🎆",
    "{from} sente {to} dire «non guardo serie, solo documentari» e pernacchia in 4K HDR: PTHHHHHBBBBT",
    "{from} vede {to} che prenota il ristorante solo dopo aver controllato se c'e' l'angolo instagrammabile e fa PFRRRT col flash",
    "{from} ascolta {to} parlare di dropshipping a cena e spedisce in risposta una pernacchia dalla Cina: PRRRRRT, arriva in 45 giorni",
    "{from} scopre che {to} ha messo una frase di Seneca nella bio di Tinder e risponde col suo stoicismo: BRRRRRAAAAP",
    "{from} guarda {to} montare la standing desk e poi usarla con lo sgabello sopra: PFFFRRRRT ergonomico",
    "{from} dedica a {to} una pernacchia in diretta Twitch, con donazione e sintesi vocale: «PRRRRRRRRRT» - 5 euro",
    "{from} legge il post di {to} «oggi il mio bambino interiore ha bisogno di coccole» e risponde: PRRRT, coccola acustica",
    "{from} ascolta {to} spiegare il trading di opzioni su un'app con i coriandoli e fa BRRRRAAAP, coriandoli liquidati",
    "{from} becca {to} che fa una call di lavoro dalla spiaggia e si sente solo il vento, poi la pernacchia: PFFFFRRRRRRT",
    "{from} legge il «non sono razzista ma» di {to} e interrompe la frase a meta' con una pernacchia: PRRRRRRRRRRRRT",
    "{from} vede {to} che fa la foto alla carbonara con la panna e manda la pernacchia ai carabinieri: PTHBBBT",
    "{from} guarda {to} parcheggiare la Tesla su due posti per non graffiarla e fa una pernacchia in autopilot: BRRRRRAAAP",
    "{from} riceve un «ma l'hai letto il mio messaggio?» da {to} e risponde con la spunta blu e una pernacchia: PRRRT ✓✓",
    "{from} vede {to} in fila alle 4 di notte per l'iPhone nuovo, identico al vecchio, e fa PFFFRRRRRT a 120Hz",
    "{from} sente {to} definirsi «early adopter» del metaverso e pernacchia nel suo terreno virtuale vuoto: PRRRRRRT, eco infinita",
    "{from} legge la story motivazionale di {to} alle 6 del mattino e risponde alle 6:01: BRRRRRRAAAAP, grind",
    "{from} ascolta {to} recensire un vino naturale che sa di stalla e risponde con una pernacchia biodinamica: PTHBBBT",
    "{from} scopre {to} a fare un bootcamp di 12 settimane per diventare senior developer e fa PRRRRRT, junior pernacchia",
    "{from} guarda {to} lamentarsi del caro affitti dal suo Airbnb a Lisbona e soffia: PFFFRRRRRT, nomade digitale",
    "{from} vede {to} che si fa fare il ritratto dall'AI con sei dita e risponde con una pernacchia generata: PRRRRRRRRRT (v2)",
    "{from} sente {to} dire «io non ho la TV» e lancia la pernacchia che ha sempre sognato: BRRRRRRRRRAAAAAAP",
    "{from} risponde al PR di {to} da 4000 righe intitolato «small fix» con una review: PTHBBBBBBT, changes requested",
    "{from} vede {to} fare push --force su main il venerdi' alle 18 e soffia: PRRRRRRRRRRRT, rebase questo",
    "{from} legge il README di {to}: «Blazingly fast 🚀» e fa una pernacchia benchmark: PFRRT in 0.3ms",
    "{from} becca {to} che scrive «LGTM» senza aprire la diff e firma con una pernacchia: PTHBBT, approved",
    "{from} risponde alla riunione di {to} che poteva essere una email con una pernacchia che poteva essere una scoreggia: PRRRRT",
    "{from} guarda {to} riscrivere tutto in Rust un'app che legge un CSV e fa BRRRRAAAAP memory safe",
    "{from} riceve da {to} «ma tu hai provato a spegnere e riaccendere?» e spegne la pernacchia e la riaccende: PRRT... PRRRRRRT",
    "{from} legge la cover letter di {to} scritta da ChatGPT con «delve» tre volte e risponde: PFFFRRRRT, let's delve",
    "{from} vede {to} con l'anello Oura che controlla il punteggio del sonno al bar e pernacchia: PRRRT, readiness 12",
    "{from} assiste al gender reveal di {to} con fumogeno e incendio boschivo e contribuisce: BRRRRRAAAAP rosa, celeste e ə",
    "{from} ascolta {to} che dice «io sono empatia pura» e soffia una pernacchia piena di compassione: PTHHHBBBT",
    "{from} riceve da {to} la foto della sua colazione proteica: 4 albumi e tristezza. Risposta: PRRRRRRT al cornetto",
    "{from} guarda {to} comprare Labubu falsi a 80 euro e pernacchia in edizione limitata: PFFFRRRRRRT",
    "{from} scopre {to} a chiedere a ChatGPT come rispondere a un messaggio della madre e la risposta parte da sola: PRRRRT",
    "{from} legge «sto lavorando su me stesso» sul profilo di {to} da tre anni e chiede lo stato avanzamento lavori: BRRRAAAP",
    "{from} soffia in faccia a {to} una pernacchia talmente umida che il dermatologo la chiamerebbe skincare: PTHBBBBBBT",
    "{from} prende la rincorsa e scarica su {to} una pernacchia col culo, senza mani, senza vergogna: BRRRRRRRRRRAAAAAP",
    "{from} si cala i pantaloni a meta' e fa a {to} la pernacchia d'autore, quella che esce dal basso: PFFFFFFFFRRRRRT",
    "{from} chiude la call con {to} dicendo «grazie a tutti» e dimentica di mutarsi: PTHBBBBT, sentito da 40 persone",
    "{from} sente {to} dire «io ho investito in me stesso» e controlla il rendimento: PRRRRRRRRRT, -100%",
    "{from} risponde allo sfogo di {to} su BeReal con un BeReal della propria pernacchia: PFRRRRT, 2 min late",
    "{from} sorprende {to} a farsi il pre-workout per andare al supermercato e pernacchia caffeinata: BRRRRRRRRAAAAP",
    "{from} legge il messaggio di {to} nel gruppo condominiale scritto TUTTO IN MAIUSCOLO e risponde: PRRRRRRRRT (minuscolo)",
    "{from} vede {to} scrivere «Buongiornissimo» ironico ma non troppo, e pernacchia senza ironia: PTHBBBBBT",
    "{from} guarda {to} che a ogni aperitivo ordina lo spritz «ma non Aperol, Select» e fa PFFFRRRT, con l'oliva",
    "{from} trova {to} che dice di fare intermittent fasting e intanto mangia taralli: PRRRRRRRRT, finestra chiusa",
    "{from} riceve da {to} il manifesto della sua newsletter su Substack e si iscrive solo per disiscriversi: BRRRAAAP, unsubscribe",
    "{from} spara a {to} una pernacchia in Dolby Atmos, coi bassi che fanno vibrare la cassa del vicino: BRRRRRRRRAAAAAAP",
    "{from} si attacca al microfono del karaoke e dedica a {to} una pernacchia stonata in Re minore: PRRR-PRRR-PRRRRRRT",
    "{from} legge il «me lo sentivo» di {to} dopo che e' successa la cosa e risponde: PTHBBT, me lo sentivo anch'io",
    "{from} ascolta {to} spiegare che l'astrologia «in realta' e' psicologia» e fa una pernacchia con Mercurio retrogrado: PRRRRRT",
    "{from} vede {to} che si fa la foto in cucina coi muscoli e il cartone della pizza dietro e pernacchia: PFFRRRT, bulk season",
    "{from} scopre {to} che chiama «side hustle» rivendere roba su Vinted e fa una pernacchia senza spese di spedizione: PRRRT",
    "{from} guarda {to} che non sa piu' cucinare senza la friggitrice ad aria e soffia: PFFFFFFFRRRRRRT a 180 gradi",
    "{from} sente {to} dire «io nelle relazioni do il 110%» e calcola la pernacchia restante: PRRRRT, -10%",
    "{from} legge la mail «circling back» di {to} e fa girare in tondo una pernacchia: PRRRT... PRRRT... PRRRRRRT",
    "{from} si gira, alza una chiappa e dedica a {to} il suo miglior pezzo di musica concreta: BRRRRRRRRRAAAAAAAAP",
    "{from} legge l'opinione di {to} sull'IA che ci rubera' il lavoro e fa fare la pernacchia a Claude: PTHBBBBBT, generato in 0.4s",
    "{from} ascolta {to} che si definisce «imprenditore seriale» con 7 startup fallite e risponde con la pernacchia seriale: PRRT PRRT PRRT PRRT PRRT PRRT PRRT",
    "{from} vede {to} che esce dalla palestra e si fa la doccia di profumo invece dell'acqua: PFFFRRRRRT, si sente da qui",
]

SCULACCIA_PHRASES = [
    # Rewritten whole, contemporary and kinkier: the old set read as «battute
    # da RSA».
    "/me ripassa la safeword con {to}, poi parte il paddle: «conta ad alta voce, e se sbagli si ricomincia da uno»",
    "/me sculaccia {to} col frustino del sex shop, scontrino ancora attaccato al manico",
    "/me lascia sulle chiappe di {to} un livido a forma di emoji con gli occhi a cuore",
    "/me rifila a {to} una sculacciata per aver risposto «ok.» col punto. Il punto si paga",
    "/me rifila a {to} una sculacciata per aver lasciato la chat su visualizzato da martedi' alle 14:32",
    "/me apre lo Spotify Wrapped di {to}, legge «top 0,1% ascoltatori di Ultimo» e prende il paddle",
    "/me assesta a {to} una sculacciata per ogni vocale da quattro minuti che inizia con «allora, niente, ascolta»",
    "/me usa su {to} il paddle intagliato BRAT al contrario: l'impronta sulla chiappa si legge dritta",
    "/me addomestica {to} in modalita' brat: tre sculacciate, una per ogni «e se no?»",
    "/me sculaccia {to} e poi aftercare d'ordinanza: coperta, acqua, crema lenitiva e una puntata di Bake Off",
    "/me sculaccia {to} con praise kink incluso: «brav... ehm, ottimo lavoro, persona meravigliosa»",
    "/me stampa una manata sul culo di {to}, colpevole di aver spoilerato il finale di stagione nel gruppo WhatsApp",
    "/me conta le tab aperte di {to}: 47. Una sculacciata per tab, mentre Chrome si mangia 9 giga",
    "/me legge il post LinkedIn di {to} «cosa mi ha insegnato un bambino di 3 anni sulla leadership» e sfila la cintura",
    "/me stampa cinque dita sul culo di {to} per il ghosting, ma con preavviso via calendario condiviso, perche' qui si ha rispetto",
    "/me mette a {to} un collare con la medaglietta «se mi trovi, sculacciami»",
    "/me sculaccia {to} a tempo su una traccia techno: 140 BPM, nessuna pieta'",
    "/me sottopone {to} a cinquanta sfumature di sculacciate, versione budget: cinquanta sfumature di Decathlon",
    "/me concorda la safeword con {to}: «Jira». Nessuno la dira' mai volentieri",
    "/me molla a {to} una sculacciata cosi' nitida che con l'impronta si sblocca il Touch ID",
    "/me sculaccia {to} perche' manda le foto dello schermo del PC fatte col telefono, storte e col riflesso",
    "/me prende {to} sulle ginocchia per ogni «ci sentiamo» a cui non e' mai seguito niente",
    "/me sculaccia {to} per un like a una storia del 2019 messo alle 3 di notte",
    "/me sfodera un paddle in silicone alimentare, lavabile in lavastoviglie, e lo collauda sulle chiappe di {to}",
    "/me ordina dal sex shop online il primo paddle «consegna in 24h» e lo inaugura su {to}",
    "/me fa assaggiare il paddle a {to} per ogni «ahahah» scritto con la faccia seria",
    "/me fa assaggiare il frustino a {to}, che ha condiviso la posizione in tempo reale e poi ha spento il telefono",
    "/me fa contare a {to} le sculacciate in binario: arrivati a 1010 nessuno sa piu' a che punto si era",
    "/me attacca un gioco di ruolo con {to}: «io sono le HR, tu hai fatto reply-all». Segue sanzione disciplinare",
    "/me assaggia col frustino la chiappa di {to} come un sommelier: «note di ciliegia, finale persistente, ottima struttura»",
    "/me lega {to} con le corde da shibari prese su Temu, che si sciolgono al terzo colpo",
    "/me sculaccia {to} per ogni mail che comincia con «come da mia precedente»",
    "/me molla una chiappata a {to} per ogni notifica Duolingo ignorata; il gufo verde guarda e approva",
    "/me raccoglie il consenso di {to} firmato con SPID, protocollato, e solo allora parte la sculacciata",
    "/me sculaccia {to} con la ring light accesa, perche' l'illuminazione e' tutto",
    "/me arrossa le chiappe di {to} per «io non guardo serie», detto il giorno dopo aver finito Squid Game in una notte",
    "/me usa sulle chiappe di {to} un mouse verticale ergonomico: male al culo, benissimo al polso",
    "/me sculaccia {to} e poi lascia la recensione: «chiappa reattiva, ottimo rimbalzo, cinque stelle»",
    "/me sculaccia {to} che filma il concerto in verticale per tutta la serata invece di guardarlo",
    "/me sculaccia {to} in loop come un TikTok, finche' l'algoritmo non comincia a suggerire paddle",
    "/me punisce {to}, che chiude ogni vocale con «vabbe' poi ti scrivo» e non scrive mai",
    "/me tira fuori il paddle borchiato e chiede a {to}: «verde, giallo o rosso?». Risposta: «verdissimo»",
    "/me prende a sculacciate {to} per «e' solo un gioco», detto subito dopo aver lanciato il controller contro il muro",
    "/me sculaccia {to} e poi passa il cuscino a forma di avocado, perche' l'aftercare e' sacro",
    "/me sistema {to} sul tappetino da yoga in posizione del cane a testa in giu' e sculaccia con spirito zen",
    "/me sculaccia {to}, che ha comprato i biglietti del concerto e ha scordato di prenderne uno in piu'",
    "/me rifila a {to} una sculacciata per il pigiama con le renne indossato a Ferragosto",
    "/me sculaccia {to} e mette tutto in nota spese aziendale: «attivita' di team building»",
    "/me abbassa le luci, mette su «Spanking Lo-fi Beats to Relax To» e si dedica alle chiappe di {to}",
    "/me sculaccia {to} in diretta Twitch: sub-goal raggiunto, una chiappata per ogni donazione",
    "/me sculaccia {to}, colpevole di tenere la Nutella in frigo",
    "/me arrotola il foglio di istruzioni IKEA del letto, quello che nessuno ha mai letto, e sculaccia {to}",
    "/me sculaccia {to} che ha rinominato la rete Wi-Fi di casa e ora non si collega piu' niente",
    "/me collauda sul culo di {to} la borraccia Stanley da 1,2 litri, piena, perche' l'idratazione e' importante",
    "/me stampa cinque dita sul culo di {to} per ogni «facciamo una call veloce» durata un'ora e quaranta",
    "/me chiede a {to} la safeword; risposta «ananas». Pausa, acqua, coccole, e si riparte",
    "/me fa assaggiare il paddle a {to} per i meme mandati nel gruppo di lavoro alle 23:47",
    "/me sculaccia {to} su una playlist chiamata «sexy» che in realta' e' tutta Coldplay",
    "/me usa su {to} un paddle a forma di cuore, cosi' la chiappa dice «ti amo» per tre giorni",
    "/me passa la frusta di velluto sulle chiappe di {to} e poi chiede le cinque stelle come un rider di Deliveroo",
    "/me sculaccia {to}, che giura «zero gelosia» e poi controlla le storie dell'ex su tre piattaforme",
    "/me sculaccia {to} per il terzo caricatore lasciato in hotel quest'anno",
    "/me sculaccia {to} e prende appunti su Notion: «sessione 14, chiappa sinistra piu' collaborativa»",
    "/me molla una chiappata a {to} per l'abbonamento in palestra fatto a gennaio, badge ancora intonso",
    "/me schiocca il frustino da equitazione e sussurra a {to} con accento british: «you've been a very naughty brat»",
    "/me stampa una manata sulle chiappe di {to}, che ha chiesto a ChatGPT come rispondere al messaggio di San Valentino",
    "/me apre il Wrapped di {to}: 23.000 minuti di podcast motivazionali. Sculacciata motivazionale in arrivo",
    "/me sculaccia {to} per il selfie allo specchio della palestra, luce sbagliata, addominali immaginari",
    "/me sculaccia {to} a tempo su «Espresso» di Sabrina Carpenter, colpo secco su ogni «that's that me espresso»",
    "/me tira fuori il paddle per {to}, che si definisce «una persona molto diretta» e poi scrive solo in passivo-aggressivo",
    "/me infila i guanti di pelle, schiocca le dita e sculaccia {to} come in un romance spicy di BookTok",
    "/me arrossa le chiappe di {to} per ogni «cit.» appiccicato a caso dopo una frase banale",
    "/me sculaccia {to} che al primo appuntamento di Tinder ha parlato di crypto per due ore",
    "/me porge a {to} il menu' degustazione: paddle, frustino, spatola di silicone o mano nuda. Si sceglie e si assaggia",
    "/me sculaccia {to} a mano aperta, poi soffia sulla chiappa come su un caffe' troppo caldo",
    "/me sculaccia {to} perche' la bio di Hinge dice «amo viaggiare e ridere»",
    "/me sculaccia {to} e a fine sessione consegna l'attestato: «addomesticamento brat, livello 3 su 5»",
    "/me becca {to} online dopo un «sono in modalita' aereo» e prepara il paddle",
    "/me fa assaggiare il frustino a {to}, che ha spoilerato chi muore in House of the Dragon guardando solo il trailer",
    "/me sculaccia {to}, che ordina «quello che prendi tu» e poi mangia dal piatto altrui",
    "/me prende a sculacciate {to} per gli occhiali da sole indossati in discoteca",
    "/me sculaccia {to} per la frase di Bukowski nella bio di Instagram",
    "/me prende la spatola di silicone lilla dell'IKEA e la usa su {to}, perche' anche il kink ha un budget",
    "/me stampa una manata sulle chiappe di {to}, che ha condiviso la password di Netflix con l'ex",
    "/me sculaccia {to} e poi manda un sondaggio di gradimento da 1 a 10, come Trenitalia",
    "/me sculaccia {to} con un frustino tempestato di strass, reparto addio al nubilato",
    "/me tiene {to} per il collare e sculaccia tre volte, una per ogni like messo al profilo dell'ex",
    "/me rifila a {to} una sculacciata per la cartella «Varie» con dentro 4.000 screenshot",
    "/me sculaccia {to} perche' nel sexting usa i congiuntivi giusti e la punteggiatura corretta, che freddezza",
    "/me sculaccia {to} che scrive «sto arrivando» ancora sotto la doccia",
    "/me stampa cinque dita sul culo di {to} per lo stato di WhatsApp «solo emergenze»",
    "/me sculaccia {to} con la racchetta da padel, perche' tanto ormai ce l'hanno tutti",
    "/me sculaccia {to} con metodo: riscaldamento, intensita' crescente, defaticamento e stretching",
    "/me sculaccia {to}, che tiene tutti i gruppi silenziati e poi chiede «ma quando si esce?»",
    "/me sculaccia {to} con un'agenda Moleskine, una botta per ogni buon proposito di gennaio mai iniziato",
    "/me tira fuori il paddle per {to}, che scrive i messaggi in sette righe da tre parole, notifica dopo notifica",
    "/me sculaccia {to} finche' lo smartwatch registra «allenamento HIIT, 400 kcal»",
    "/me sculaccia {to} che ha rivenduto su Vinted il regalo di compleanno",
    "/me fa assaggiare il frustino a {to}, che parla di «energie» e «vibes» come se fosse fisica quantistica",
    "/me sculaccia {to} a mano aperta: «di chi e' questa chiappa?». Risposta corretta: «tua, per i prossimi cinque minuti»",
    "/me stampa una manata sulle chiappe di {to}, che fotografa il cibo finche' si fredda per tutto il tavolo",
    "/me sculaccia {to}, che durante la cena romantica ha messo Olly a volume massimo",
    "/me sculaccia {to} e poi: «Alexa, metti un timer di dieci minuti per l'aftercare»",
    "/me sfodera un paddle in edizione limitata, autografato da una domme di OnlyFans, e lo dedica a {to}",
    "/me sculaccia {to} che risponde alle storie solo con l'emoji del fuoco, senza mai una parola",
    "/me fa assaggiare il paddle a {to} per il «ti amo» mandato nel gruppo sbagliato",
    "/me sculaccia {to} finche' la chiappa vira al rosso Netflix, logo compreso",
    "/me schiocca le dita: {to} si mette in posizione, conta ad alta voce fino a dieci e alla fine riceve un «brava persona»",
    "/me tira fuori il paddle per {to}, che manda la nota vocale e poi la trascrizione, «per comodita'»",
    "/me lascia sul culo di {to} un'impronta cosi' perfetta che ci si potrebbe fare un NFT",
]

DOCCIA_PHRASES = [
    # Rewritten whole, contemporary and kinkier: the old set read as «battute
    # da RSA».
    "/me ricicla l'ice bucket challenge del 2014 e la rovescia su {to}, nomina tre amici e scappa",
    "/me trascina {to} sotto la doccia emozionale dell'hotel: luci viola, cromoterapia, e nessuno sa come cazzo si spegne",
    "/me infila {to} sotto il rain shower da 40 cm, che a quanto pare esce solo a 4 gradi",
    "/me regala a {to} la Spa da 19 euro di Groupon: doccia fredda, accappatoio di carta, e un tizio che tossisce in sauna",
    "/me ruba l'idropulitrice al vicino in smart working e lava {to} come il dehors di un kebabbaro",
    "/me prenota a {to} un Airbnb con lo scaldabagno da 30 litri e si fa la doccia prima, tutta, con calma",
    "/me versa su {to} una caraffa di kombucha fatta in casa, e la madre del kombucha finisce dritta nei capelli",
    "/me tiene la testa di {to} sott'acqua nella vasca del cold plunge del guru finche' non salta fuori lo scopo della vita",
    "/me rovescia su {to} il secchio del ghiaccio dell'after, con dentro tre cicche e un Ceres morto",
    "/me spinge {to} nel fango al festival, al terzo giorno, quando il fango non e' piu' solo fango",
    "/me lascia {to} a Bali in pieno monsone, col cartello «vibes» e l'infradito che galleggia via",
    "/me mette {to} in prima fila allo spettacolo dei delfini a Gardaland: zona splash, sacchetto della spesa come impermeabile",
    "/me fa scendere {to} dal Kamikaze dell'Aquafan senza costume, solo con l'ansia",
    "/me versa addosso a {to} la vaschetta di ghiaccio del brunch, quello da 38 euro con un uovo benedict",
    "/me attacca {to} al soffione dell'Ikea montato al contrario: getto a 90 gradi diretto nelle orecchie",
    "/me accende la doccia smart di {to} da remoto via app: «Alexa, acqua gelata, livello Siberia»",
    "/me spruzza {to} col nebulizzatore da pianta del coworking, perche' ha l'aria secca e lo sguardo da monstera",
    "/me inzuppa {to} con la borraccia da due litri di acqua alcalina, quella con le frasi motivazionali a ogni tacca",
    "/me apre l'irrigatore automatico del condominio mentre {to} e' in call col cliente americano sul prato",
    "/me rovescia sulla testa di {to} un oat flat white extra caldo, poi chiede scusa al latte d'avena",
    "/me centra {to} con un gavettone pieno di Gatorade blu, come al Super Bowl, ma per aver vinto niente",
    "/me getta {to} nella piscina a sfioro del resort, quella con la vista mare e il cloro che ti scioglie le ciglia",
    "/me mette {to} sotto la doccia della palestra low cost: 3 minuti a gettone, acqua tiepida a tratti, un pelo non suo nel piatto",
    "/me fa provare a {to} il bidet giapponese dell'hotel di Tokyo, tutte le funzioni insieme, alla massima pressione",
    "/me rovescia su {to} il secchio delle bottiglie di champagne del prive', con bottiglie e sparkler inclusi",
    "/me trasforma {to} in contenuto con l'idrante della challenge di TikTok: zuppa totale, 3 milioni di views",
    "/me versa su {to} la tisana detox fredda e spiega che e' wellness, che pure la stitichezza adesso e' un brand",
    "/me sciacqua {to} con l'idropulitrice self-service dell'autolavaggio, programma 4: cera calda e risciacquo osmotico",
    "/me lascia {to} sotto il condizionatore che gocciola sul balcone del vicino, goccia dopo goccia, tutta l'estate",
    "/me sbatte {to} sotto il rubinetto della fontanella pubblica col tappo del dito, getto da idrante dritto in faccia",
    "/me organizza a {to} una «doccia di gong» con bagno sonoro, gran finale col secchio d'acqua del gong rovesciato addosso",
    "/me costringe {to} a fare la doccia al campeggio: ciabatte, gettone, ragno sul soffione e la fila dietro che bussa",
    "/me infila {to} in lavatrice con i calzini spaiati: ciclo eco 2 ore e 59, centrifuga a sorpresa alla fine",
    "/me rovescia su {to} la cassetta degli spritz dimenticati al sole al rooftop, con le fette d'arancia che si attaccano",
    "/me fa lo shampoo a {to} con lo shampoo solido zero waste, che non fa schiuma e lascia i capelli come un tappeto",
    "/me tira addosso a {to} il secchio d'acqua di mare del beach club, quello con la sabbia, i mozziconi e un granchio",
    "/me scarica su {to} la tanica della doccia solare da campeggio, che dopo 8 ore al sole sembra brodo",
    "/me spruzza {to} con la pistola ad acqua elettrica da 60 euro comprata «per i nipoti»",
    "/me manda {to} sotto il nebulizzatore del bar all'aperto ad agosto, quello che bagna solo te e mai il tavolo accanto",
    "/me lancia {to} nella fontana durante la festa di laurea, con la corona d'alloro e i genitori che filmano",
    "/me lava {to} nel lavello del monolocale da 900 euro al mese, perche' la doccia e' nel soppalco",
    "/me attiva gli sprinkler del capannone durante la demo della startup di {to}: «e' un pivot, ragazzi»",
    "/me versa su {to} la sangria della festa in Erasmus, quella fatta col vino in brick e frutta di tre giorni fa",
    "/me lascia cadere {to} nell'infinity pool del rooftop di Milano, tra un aperitivo da 22 euro e un DJ set di nessuno",
    "/me trova a {to} un appartamento Airbnb a Londra con doccia elettrica: getto di saliva, calda 12 secondi",
    "/me apre la cascata della doccia a cassone sopra {to} come nei video «ASMR shower routine», ma con acqua di pozzo",
    "/me schiaffa {to} sotto la cascata del sentiero di trekking da 3 ore, per la foto profilo, ghiacciata",
    "/me spara su {to} il cannone ad acqua dell'Holi Festival con dentro tutti i colori e un pezzo di plastica",
    "/me infila {to} nella vasca dei pesci che mangiano la pelle morta, e i pesci si rifiutano",
    "/me rovescia su {to} il secchio di ghiaccio al rave, in pieno drop, e la folla pensa sia parte dello show",
    "/me mette {to} sotto il getto della doccia emozionale «tempesta tropicale» della spa e poi rompe la manopola",
    "/me regala a {to} un abbonamento al cold plunge del quartiere: 9 euro a seduta, ghiaccio della pescheria",
    "/me versa su {to} il frullato proteico al gusto cookies and cream, sbattuto bene, grumi compresi",
    "/me imbocca {to} con la canna del giardino come al Fyre Festival, tende umide e panino al formaggio",
    "/me rovescia addosso a {to} la vaschetta d'acqua del cane del co-working, con dentro un tennis ball bavoso",
    "/me centra {to} con la caraffa d'acqua della call di team building, in videocamera, con 40 testimoni",
    "/me spruzza {to} col tubo del barbecue di quartiere, per spegnere anche i bollenti spiriti oltre alla griglia",
    "/me bagna {to} con il water del treno Frecciarossa, quello col pulsante che non si sa mai cosa fa",
    "/me lascia {to} fuori dalla tenda al festival dopo il temporale: lo zaino galleggia, la dignita' pure",
    "/me versa su {to} il bicchiere di ghiaccio dell'iced matcha da 7 euro, il matcha se lo tiene per se'",
    "/me usa {to} come test per il nuovo tubo estensibile visto su Instagram, che si estende soprattutto in faccia",
    "/me sottopone {to} alla doccia di contrasto del biohacker: 30 secondi caldo, 30 gelido, 30 urla",
    "/me inonda {to} con lo scarico del portatile caduto nel lavandino, per solidarieta' ai dati persi",
    "/me tira la catenella della doccia da campo dell'escursione in Islanda sopra {to}: acqua glaciale certificata",
    "/me mette {to} sotto l'arrosatore del campo da padel mentre aspetta il quarto, e il quarto non arriva",
    "/me versa su {to} la cassa di birra artigianale IPA tiepida, note agrumate e retrogusto di vendetta",
    "/me rovescia su {to} il secchio del lavapavimenti del locale alle 3 di notte, con lo straccio e le uova del brunch",
    "/me spinge {to} nella piscina della festa in villa in abito da cerimonia, mentre la sposa urla",
    "/me fa la doccia a {to} con lo spray del sushi bar, quello per tenere fresco il salmone",
    "/me abbassa la leva del secchio rovesciato del parco acquatico e lascia {to} sotto 1000 litri di schiaffo",
    "/me sigilla {to} nella doccia a vapore dell'hotel e la imposta su «hammam turco» per 45 minuti",
    "/me fa provare a {to} la Smart Shower a cartuccia di vitamina C: odora di arance e sa di sconfitta",
    "/me usa la canna dei pompieri della festa della schiuma e copre {to} fino alle orecchie",
    "/me riempie di schiuma {to} al foam party di Ibiza e poi scopre che non era schiuma",
    "/me spinge {to} nel Naviglio durante la Design Week, tra un'installazione e una sedia da 4000 euro",
    "/me apre il rubinetto della doccia dello studentato su {to}: due fili d'acqua, uno caldo e uno marrone",
    "/me lascia {to} nella doccia dell'ostello con la porta che non chiude, sei backpacker e un australiano senza vestiti",
    "/me spruzza {to} col vaporizzatore per stirare della startup tessile, «perche' non e' abbastanza smooth»",
    "/me versa su {to} un bicchiere dell'open bar, poi un altro, poi capisce che e' un modo di finire l'open bar",
    "/me fa cadere su {to} la tanica d'acqua del frigorifero dell'ufficio, quella da 18 litri, bloop bloop bloop",
    "/me sciacqua {to} col getto di cola zero della challenge Mentos, versione deluxe con 12 Mentos",
    "/me getta {to} nel lago di montagna dopo la sauna finlandese, senza costume, con la webcam del rifugio che riprende",
    "/me mette {to} sotto la doccia d'emergenza del laboratorio, quella gialla, e la tira per 15 minuti",
    "/me usa l'idropulitrice del lavaggio camion sull'auto a noleggio con {to} ancora dentro col finestrino abbassato",
    "/me rovescia su {to} un mestolo di brodo di ossa da 14 euro, perche' tanto e' skincare anche quello",
    "/me apre i rubinetti della vasca idromassaggio dell'Airbnb e ci butta {to} con 4 bombe da bagno glitterate",
    "/me fa la doccia a {to} con l'innaffiatoio dei bonsai del CEO, goccia per goccia, in silenzio, per un'ora",
    "/me pianta {to} sotto la grondaia rotta della villetta in affitto per tutta la durata di un temporale estivo",
    "/me intinge {to} nella fontana del centro commerciale con le monetine, e ne riemerge con 3 euro e 40 in tasca",
    "/me lascia {to} sotto il doccino del lavandino del parrucchiere hipster: acqua bollente e playlist indie",
    "/me inaffia {to} con gli spruzzatori del giardino verticale del bistrot fusion, insieme alla menta",
    "/me fa la doccia a {to} con un vaso di cold brew, dopo averne versato la prima meta' sul MacBook, per coerenza",
    "/me scarica su {to} la cassetta del water che perdeva da tre mesi, che il padrone di casa non ha mai riparato",
    "/me inzuppa {to} col fango della Spartan Race, prima pozza, poi filo spinato, poi medaglia di partecipazione",
    "/me organizza a {to} un battesimo nel cold plunge col guru, che legge Marco Aurelio mentre l'ipotermia avanza",
    "/me prende la bottiglia magnum del podio della gara di kart e la spruzza tutta su {to}, ultima posizione in classifica",
    "/me lava {to} nel lavandino del bagno del treno regionale, quello col sapone che e' solo acqua blu",
    "/me getta {to} sotto la cascata artificiale dell'outlet, quella con le monete e i bambini che fanno pipi'",
    "/me riempie a {to} le scarpe da running in carbonio con l'acqua del laghetto, chilometro 32 della maratona",
    "/me versa su {to} il secchiello di ghiaccio del bar dell'hotel, cubetti dello spessore di un'opinione su X",
    "/me ribalta su {to} la piscina gonfiabile di Decathlon del balcone, insieme al vicino che ci stava dentro",
    "/me mette {to} nel water flussometro dell'autogrill e tira, a mano, tre volte, per sicurezza",
    "/me spara su {to} l'acqua della macchinetta di caffe' dell'ufficio, perche' tanto e' acqua calda con la speranza",
    "/me consegna {to} al monsone di Bangkok con l'ombrello del tuk-tuk, che e' fatto di un sacchetto",
    "/me annaffia {to} con la doccia aerea dell'irrigazione dei vigneti in Franciacorta, insieme al Pinot nero",
]

# !sessua (alias !sessualizza): its own pool, separate and spicier. Crude,
# not graphic.
SESSUA_PHRASES = [
    # Rewritten whole, contemporary and kinkier: the old set read as «battute
    # da RSA».
    "/me lega i polsi di {to} alla testiera e sussurra: «la safeword e' \"kubernetes\", tanto nessuno la dice mai volentieri»",
    "/me manda a {to} un vocale di quattro minuti alle 2 di notte: tre di respiro affannato, uno di «dormi?»",
    "/me tira fuori il frustino davanti a {to}: «prima regola del club: si ringrazia dopo ogni colpo»",
    "/me mette il collare a {to}, aggancia il guinzaglio e ordina: «a cuccia, e niente scodinzolare finche' non lo dico io»",
    "/me benda {to} e mormora: «adesso indovina con cosa ti tocco. suggerimento: non e' il telecomando»",
    "/me fa colare cera di candela sulla schiena di {to}: «e' quella al biscotto, cosi' il dolore profuma di Natale»",
    "/me guarda {to} con un ghigno: «modalita' brat attiva? perfetto, faccio il domatore e ho tutta la notte»",
    "/me dopo la sessione avvolge {to} in una coperta con acqua e cioccolato: «aftercare incluso, la recensione a cinque stelle pure»",
    "/me sussurra a {to}: «ottimo lavoro, sei la cosa piu' obbediente che abbia mai legato a un letto»",
    "/me sculaccia {to} con consenso firmato in triplice copia: «una per te, una per me, una per il commercialista»",
    "/me propone a {to} un gioco di ruolo: «io il sistemista, tu il server in produzione, e stanotte niente change freeze»",
    "/me accende da remoto il giocattolo di {to} durante la call su Teams, come d'accordo: «hai il microfono acceso, eh»",
    "/me fa swipe a destra su {to} con tutte e due le mani: «la tua bio dice \"amo viaggiare\". io viaggio tra le tue cosce»",
    "/me risponde al prompt Hinge di {to}: «il modo piu' veloce per conquistarmi? legami al letto e fammi aspettare»",
    "/me apre Grindr, vede {to} a 200 metri e scrive: «ciao. foto? posizione? safeword?»",
    "/me si abbona all'OnlyFans di {to}: «mi rovino, ma il tier da 50 euro col frustino lo voglio»",
    "/me manda a {to} un nude con la luce giusta, l'angolo giusto e la pancia trattenuta da quaranta minuti",
    "/me riceve un nude da {to} e lo salva in una cartella cifrata AES-256 chiamata \"fatture 2019\"",
    "/me spiega a {to}: «non siamo una coppia, non siamo amici, siamo una situationship con una gran collezione di manette»",
    "/me ghosta {to} per tre settimane e poi riappare con: «ehi, ho trovato il tuo plug sotto il mio divano»",
    "/me scrive a {to} alle 2:47: «dormi? io no, e ho le mani libere»",
    "/me elenca le red flag di {to}: «dorme senza niente addosso, ha un cassetto di giocattoli, sa dieci nodi shibari. ah no, sono green flag»",
    "/me si prende l'ick perche' {to} dice \"le parti basse\", poi se lo fa passare a colpi di lingua",
    "/me confessa a {to}: «sono delulu, lo so. ma nella mia testa ti sto gia' sculacciando in quattro posizioni diverse»",
    "/me fissa il culo di {to} e dichiara: «main character energy. il resto del cast e' comparsa»",
    "/me tira fuori le manette pelose rosa: «lo so che fanno cringe, {to}, ma reggono fino a 80 chili»",
    "/me lega {to} e ci attacca un post-it: «aggiornamento in corso, non spegnere, non disturbare»",
    "/me fa sesso telefonico con {to} ma il 5G cade sul piu' bello: «...vengo... vengo... mi senti?... vengo...»",
    "/me ricapitola i ruoli a {to}: «io dom, tu sub, e il vicino del piano di sotto spettatore involontario»",
    "/me negozia con {to} un contratto di dominazione di 14 pagine, poi non trova piu' la chiave delle manette",
    "/me chiede a {to}: «semaforo: verde, giallo o rosso?» e la risposta e' «verde, e accelera»",
    "/me mostra a {to} la cronologia Amazon: «il \"spesso comprati insieme\" ormai e' un manuale BDSM»",
    "/me si schiarisce la voce davanti a {to}: «Alexa, luci basse, Nine Inch Nails, e prenota l'aftercare per le 3»",
    "/me si inginocchia davanti a {to}: «permesso di parlare? no? va bene, la bocca la uso per altro»",
    "/me valuta il culo di {to}: «merita un thread su Reddit, con award e moderatori in lacrime»",
    "/me offre a {to} un pompino con recensione Google: cinque stelle, risposta del titolare e foto del locale",
    "/me sfila la cintura davanti a {to}, la piega in due e la fa schioccare: «no, non sto uscendo»",
    "/me spiega a {to}: «il mio love language e' \"ginocchia sbucciate sul parquet\"»",
    "/me legge la bio di {to}: «\"no ONS\"? tranquillita', ti lascio in manette per due notti»",
    "/me manda a {to} un sexting cosi' spinto che l'autocorrettore chiede la safeword",
    "/me tiene {to} sul bordo per mezz'ora e poi scuote la testa: «no. non ancora. chiedilo meglio»",
    "/me promette a {to}: «edging per quaranta minuti, poi vieni come un deploy di venerdi' alle 18: tutto insieme e senza rollback»",
    "/me sculaccia {to} a ritmo di metronomo: «120 bpm, techno berlinese, e niente pause per bere»",
    "/me ringhia a {to}: «ti scopo cosi' bene che il tuo ex lo vede su Strava»",
    "/me guarda {to} e scrive su Notion: «To do: 1) cena 2) manette 3) aftercare 4) cancellare la cronologia»",
    "/me scrive a {to} «ti sto pensando», poi manda la foto del frustino con la didascalia «anche lui»",
    "/me chiarisce con {to}: «non cerco niente di serio, cerco qualcosa di legato. letteralmente, al letto»",
    "/me prende {to} per il collare e sussurra: «dimmi chi comanda. piu' forte. il vicino non ha sentito»",
    "/me si fa legare da {to} e dopo trenta secondi chiede: «possiamo mettere in pausa? mi prude il naso»",
    "/me fa il brat con {to}: «non lo faccio» «sculacciata» «non lo faccio» «sculacciata» «...continuo a non farlo, eh»",
    "/me apre a {to} il cassetto dei giocattoli: «e' ordinato per misura, colore e senso di colpa»",
    "/me annuncia a {to}: «ho comprato una sex swing su Temu. se cede, il ricovero lo facciamo in camera doppia»",
    "/me fa un giro di shibari su {to} seguendo un tutorial su YouTube: «aspetta, metto a 0.75x»",
    "/me si presenta a {to}: «sono switch: comando io, poi comandi tu, poi comanda chi ha ancora fiato»",
    "/me tiene {to} sulle ginocchia: «hai fatto tutto quello che ho detto, quindi ti meriti il premio. il premio sono io, senza vestiti»",
    "/me rivela a {to}: «i tuoi nudes li ho stampati in A3 e appesi in camera, la mia psicologa dice che e' un progresso»",
    "/me regala a {to} un plug con la coda da volpe: «adesso scodinzola e chiedi per favore»",
    "/me scrive a {to} «WYD?» e alla risposta «niente» manda la foto delle manette: «adesso qualcosa»",
    "/me si siede di fronte a {to}: «parliamo di consenso, limiti e safeword. poi parliamo di quanto forte»",
    "/me lega {to} con le cravatte da ufficio: «finalmente servono a qualcosa»",
    "/me confronta i profili con {to}: «tu foto in montagna col cane, io foto col frustino e il gatto che giudica»",
    "/me giura a {to}: «stanotte vieni piu' volte di quante notifiche Slack ricevo il lunedi' mattina»",
    "/me lascia a {to} una recensione su Glassdoor: «ottimo ambiente, dirigenza esigente, sculacciate puntuali, aftercare eccellente»",
    "/me benda {to}, toglie le manette, le rimette: «scusa, stavo controllando il carrello»",
    "/me fa notare a {to}: «sono le 2 di notte, quindi questo messaggio non conta, e nemmeno la foto delle mie tette»",
    "/me spiega a {to}: «la terapeuta dice basta persone emotivamente indisponibili. tu infatti sei solo fisicamente disponibile, perfetto»",
    "/me spinge {to} contro la porta della doccia: «il box e' in garanzia, i tuoi gemiti no»",
    "/me afferra {to} per i capelli, chiede «troppo?», sente «di piu'» e va a prendere la frusta",
    "/me offre il menu a {to}: «versione sub: regole, punizioni, premi. versione coccole: colazione a letto. niente brunch, mai»",
    "/me mostra a {to} l'app del sonno: «guarda, quel picco alle 3:12 sei tu»",
    "/me rassicura {to}: «non ho red flag, ho una red room. luce soffusa e tappetino lavabile»",
    "/me consegna a {to} l'ovetto vibrante per la cena aziendale, come pattuito: «il telecomando resta a me. buon appetito»",
    "/me avverte {to}: «quando dico \"ci prendiamo un caffe'\" intendo \"ci prendiamo le manette\"»",
    "/me riempie {to} di cosi' tanta praise che a fine sessione arriva la promozione a senior",
    "/me lecca la cera dal petto di {to}: «era cera alimentare, vero? VERO?»",
    "/me propone a {to} un gioco di ruolo: «tu fai l'auditor ISO, io la non conformita' da punire severamente»",
    "/me guarda {to} negli occhi: «voglio sapere tutto di te. tipo la taglia del collare»",
    "/me dichiara a {to}: «sei la mia red flag preferita, rossa come il tuo culo dopo dieci sculacciate»",
    "/me ammette con {to}: «il tuo OnlyFans ha piu' iscritti del mio canale YouTube, ma il frustino vero ce l'ho io»",
    "/me fa colare la cera su {to} e parte il rilevatore di fumo: «ok, questo non era nel contratto»",
    "/me condivide con {to} il calendario: «martedi' scopata, mercoledi' scopata, giovedi' aftercare, venerdi' recupero»",
    "/me porta {to} al guinzaglio con lo smartwatch al polso: «stasera diecimila passi, a quattro zampe»",
    "/me ordina a {to}: «in ginocchio. no, non a cercare il caricatore»",
    "/me chiede a {to}, nell'ordine: consenso, limiti, safeword e password del wifi",
    "/me usa il culo di {to} come sfondo del desktop e spegne la condivisione schermo con riflessi da ninja",
    "/me si mette il collare e porge il guinzaglio a {to}: «stasera mi porti a spasso tu. ma niente parchetto, si vede tutto»",
    "/me fa notare a {to}: «sei cosi' hot che Tinder mi ha passato al Platinum da solo, per pieta'»",
    "/me riscrive a {to} dopo sei mesi di silenzio: «sono una persona emotivamente matura. comunque: dormi?»",
    "/me guarda {to} impugnare il frustino: «slay. adesso usalo, che la posa per Instagram l'hai gia' fatta»",
    "/me propone a {to}: «io ti scopo, tu mi scopi, nessuno pubblica una storia, nessuno cambia la bio»",
    "/me insegna a {to}: «il bondage e' come cablare un rack: nodi ordinati, niente tensione eccessiva, un'etichetta su ogni cosa»",
    "/me promette a {to}: «domattina ti sveglio con la lingua. e non per parlare»",
    "/me manda a {to} il link di un sexy shop: «ho messo due cose nel carrello: una per te, una per me, una per tutti e due. si', sono tre»",
    "/me controlla lo smartwatch di {to}: «140 battiti. bene, adesso ti tolgo tutto il resto»",
    "/me spiega a {to}: «niente sesso tantrico. sesso tecnico: lo facciamo, lo documentiamo, lo rifacciamo perche' la doc era sbagliata»",
    "/me tira fuori un paddle di legno con le iniziali di {to}: «personalizzato su Etsy, tre settimane di attesa, ne valeva la pena»",
    "/me osserva il culo di {to}: «e' il tipo di culo che ti fa firmare un NDA prima di toccarlo»",
    "/me premia {to}: «obbedisci cosi' bene che ti meriti la ricompensa: la mia faccia tra le tue cosce»",
    "/me mette in scena per {to} un dramma erotico: luci basse, manette, e un monologo di dieci minuti su quanto fa impazzire",
    "/me scuote la testa davanti a {to}: «situationship? no grazie. voglio una sub-ationship»",
    "/me fa trovare a {to} il letto con quattro corde ai quattro angoli e un biglietto: «hai detto \"sorprendimi\"»",
    "/me tira il guinzaglio di {to}: «la gelosia non mi interessa. l'unica cosa che voglio possedere e' questo»",
    "/me organizza la serata con {to}: «io porto le corde, tu porti il culo, il vino lo porta chi perde a sasso-carta-forbice»",
    "/me avvisa {to}: «i miei preliminari durano quanto un aggiornamento di Windows: lunghi, imprevedibili, e a un certo punto riavvio tutto»",
    "/me apre un ticket su Jira per {to}: «PRIORITY: blocker. DESCRIZIONE: non ti ho ancora sculacciato oggi»",
    "/me scrive a {to}: «sei la mia notifica preferita. infatti in ufficio ti tengo in silenzioso, per sicurezza»",
    "/me sibila a {to}: «baciami. poi mordimi. poi chiedimi scusa. poi rifallo»",
    "/me annuncia a {to}: «venire insieme e' sopravvalutato. venire a turno col cronometro e' il futuro»",
    "/me rilascia per {to} la patch notes della serata: «aggiunto supporto manette, risolto bug del reggiseno che non si slaccia»",
    "/me prenota per {to} una stanza con lo specchio sul soffitto: «voglio vederti dall'alto, come un drone con le cattive intenzioni»",
]

PROT_PHRASES = [
    # The bot narrates «{sender} scorreggia in testa a {target}», 100 lines.
    # Short and dry: the first draft read as logorrhoeic.
    # Second pass: too many «scorreggia in testa a», vary the shapes, keep
    # them punchy, some macabre.
    "{from} scorreggia in testa a {to}. PROT.",
    "{from} fa una scoreggia nel citofono di {to}: «chi e'?» PROT. «ah sei tu, sali»",
    "{from} fa una scoreggia nella mascherina di {to} e gliela riallaccia con dolcezza",
    "{from} libera l'ozono in faccia a {to}: «fa bene ai polmoni»",
    "Ascensore. {from}, {to}, una scoreggia. Undici piani",
    "{from} rimbocca le coperte a {to}. Dopo averci sganciato dentro",
    "Minuto di silenzio. {from} lo rompe in faccia a {to}",
    "Alla consacrazione {from} fa PROT su {to}. Il prete annuisce",
    "{to} ritrova la sciarpa. Ci aveva scorreggiato dentro {from}",
    "Pizza affumicata per {to}. Il forno era {from}",
    "Il Roomba torna alla base. {from} ha appena scorreggiato su {to}",
    "Parte l'antifurto di una Panda: {from} ha sganciato su {to}",
    "{from} pianta una bandierina sulla scorreggia appena fatta su {to}",
    "PROT, PROT, prottino di cortesia. {from} saluta {to}",
    "{from} scorreggia col vibrato. {to} prende appunti",
    "L'eco torna dopo quattro secondi. {to} non perdonera' {from}",
    "Call con microfono aperto: {from} scoreggia, {to} condivide lo schermo",
    "{to} si rimette le cuffie. Ci aveva scorreggiato dentro {from}",
    "{from} chiude {to} in tenda e sgancia dalla zanzariera",
    "Bassi potenziati: {from} scorreggia nella cassa bluetooth di {to}",
    "{from} scarica la scorreggia su {to} nel 730. Spesa medica",
    "{from} deposita la scorreggia fatta su {to} in SIAE",
    "Shazam sulla scorreggia di {from}: Barry White. {to} piange",
    "Alexa sente la scorreggia di {from} e ordina un esorcista per {to}",
    "Si spegne la fiamma del gas. {to} sa chi e' stato: {from}",
    "{from} sgancia, la lacca di {to} prende fuoco",
    "Il canarino di {to} non ce l'ha fatta. {from} fischietta",
    "Padre Pio smette di sanguinare: {from} ha scorreggiato su {to}",
    "Allerta gialla della Protezione Civile sulla casa di {to}. Causa: {from}",
    "L'ARPA apre un fascicolo su {from}. Parte lesa: {to}",
    "Greta Thunberg piange. {from} ha appena sganciato su {to}",
    "Mestre pensa sia il Petrolchimico. E' {from} su {to}",
    "Taranto chiede la cassa integrazione: {from} ha fatto meglio dell'Ilva su {to}",
    "Kebab con tutto, cipolla extra. {to} lo sa per via di {from}",
    "{from} sgancia la 'nduja su {to}. Brucia due volte",
    "Uovo sodo di Pasqua conservato. {from}. Su {to}. Ottobre",
    "Aglio, olio e rimorso. {from} lo condivide con {to}",
    "{from} trattiene per tre fermate e sgancia su {to} al capolinea",
    "Silenziosa. Letale. {to} ne parla ancora. {from} nega",
    "{from} col silenziatore. {to} capisce lo stesso",
    "TA-TA-TA-PROT. {from} mitraglia {to}",
    "PRRRT. PROT. BRAAAP. {from} dedica la trilogia a {to}",
    "PROOOOOOT. {from} benedice {to}. Amen",
    "{from} suona Morricone su {to}. Una nota sola, lunga",
    "L'inno di Mameli di {from}, in testa a {to}. Tutti in piedi",
    "Dal loggione: «bis!». {to} no. {from} si'",
    "{from} sgancia su {to}. Si sveglia il nonno, morto nel '98",
    "{from} sgancia su {to}. Il Wi-Fi cambia canale",
    "{from} sgancia su {to}. Windows parte con gli aggiornamenti",
    "Duolingo passa al tedesco: ha sentito la scoreggia di {from} su {to}",
    "Parte l'airbag di {to}. {from} sul sedile del passeggero sorride",
    "Crolla un pezzo d'intonaco su {to}. Colpa della scoreggia di {from}",
    "Sismografo di Catania: 2.3. INGV: «non e' l'Etna, e' {from} su {to}»",
    "«Scusa, la sedia». {from} e' in piedi. {to} no",
    "«A chi tocca?» chiede {from}, con {to} ancora in apnea",
    "«Era un sospiro» giura {from}. {to} ha le lacrime",
    "«Tranquillo, e' bio» dice {from}. {to} chiama il 118",
    "{from} chiede il voto a {to}. 7 e mezzo, ma di stima",
    "Applausi. {to} applaude per non svenire. {from} si inchina",
    "{from} si toglie il cappello, poi i pantaloni, poi sgancia su {to}",
    "Poste, fila. {from} sgancia, {to} non perde il posto. Nessuno vuole quello dopo",
    "Frecciarossa, carrozza silenzio. {from} la rompe in faccia a {to}",
    "Scendono le mascherine dell'ossigeno. {from}, posto 12B. {to}, 12C",
    "Funerale. {from} sgancia accanto a {to}. Il morto si gira",
    "Cena coi suoceri di {to}. {from} porta l'antipasto. Sotto il tavolo",
    "Yoga. Ommm... PROT. {to} perde l'equilibrio, {from} il karma",
    "Sauna. {from}. {to}. Il termometro si scioglie",
    "Chiesa. Acustica perfetta. {from} in testa a {to}. Cinque secondi di riverbero",
    "Colloquio di lavoro: {from} sgancia sulla sedia di {to}. Assunto il gatto",
    "{from} sgancia su {to}: la nuvola fa un cuore. Marrone",
    "{from} sgancia su {to}, due volte. La seconda per sicurezza",
    "Il gatto di {to} cambia casa. Va da uno che non conosce {from}",
    "{to} riconosce {from} al buio. Dall'odore",
    "{from} scorreggia sulla bara di {to}. Ultimo saluto",
    "{to} muore. Autopsia: {from}",
    "{from} chiude la porta. {to} rimane dentro. Sigillato",
    "{to} vede una luce bianca. E' la scorreggia di {from}",
    "Il prete benedice {to}. Poi annusa. Poi l'estrema unzione. {from} esce",
    "{from} sgancia su {to}. I corvi si alzano dal cimitero",
    "I Ghostbusters per {to}: la casa e' infestata da {from}",
    "Esorcismo fallito su {to}. Il demone era {from}, ed era aria",
    "{from} sgancia su {to}. Il medico legale firma: «cause naturali»",
    "{to} dona i polmoni. {from} li ha gia' usati",
    "Cento anni di solitudine: {to}, dopo la scorreggia di {from}",
    "{from} lascia un vento nella cripta. {to} ci dorme da allora",
    "Ascensore panoramico: vista mare per {to}, aria no. {from} sorride",
    "Ventun colpi di cannone: {from} saluta {to}",
    "Il Papa affacciato benedice {to}. {from} risponde dal basso. PROT",
    "{from} scorreggia su {to}. Satana chiede il copyright",
    "Necrologio: «{to}, all'improvviso. Ne danno il triste annuncio i polmoni». Firmato {from}",
    "{to} chiede l'ultima sigaretta. {from} gliela accende. Esplosione",
    "{from} sgancia nella Panda di {to} ad agosto, finestrini chiusi",
    "{from} infila la scorreggia nella busta paga di {to}. E' un aumento",
    "Anche i bersaglieri corrono piu' piano di {to} da {from}",
    "{from} sgancia su {to}. L'IA di {bot} va in safe mode",
    "{from} sgancia su {to} in metro. Linea gialla. Molto gialla",
    "{to} chiede un parere legale. {from} ha l'immunita' diplomatica",
    "{from} sgancia su {to} e gli fa una carezza. Dittatura dolce",
    "{from} soffia le candeline di {to}. Dal lato sbagliato",
    "{from} scorreggia nel presepe di {to}. Il bue chiede il trasferimento",
]

VOMITO_PHRASES = [
    # A hundred very vomitous lines, chunky and rancid. Short and dry like
    # !prot.
    "{from} vomita in testa a {to}. Con i pezzettoni.",
    "{from} rigurgita la carbonara di ieri sulle scarpe di {to}",
    "BLEAAARGH. {from} su {to}. Si riconosce ancora il mais",
    "{from} vomita liquido rancido nel caffe' di {to}. {to} lo zucchera",
    "{to} apre il cappuccio della felpa. Dentro c'e' il vomito di {from}",
    "{from} rimette sul cuscino di {to}. Poi lo gira dall'altra parte",
    "Ascensore. {from}, {to}, un kebab di troppo. Undici piani",
    "{from} vomita nel casco di {to}. Il motorino parte lo stesso",
    "{to} cerca il telecomando. E' sotto il vomito di {from}",
    "{from} restituisce la cena a {to}. Scontrino non incluso",
    "Pezzettoni di carota su {to}. {from} giura di non averne mangiate",
    "{from} fa il getto a idrante su {to}. Tre metri, record di sezione",
    "{from} vomita nel tupperware di {to}. Domani e' il pranzo",
    "{to} si gira di scatto. Troppo tardi: {from} ha gia' rigurgitato",
    "{from} vomita bile verde su {to}. L'esorcista chiede i diritti",
    "Rancido, tiepido, con grumi. {from} lo dedica a {to}",
    "{from} vomita nella borsa di {to}. Cerniera chiusa, con cura",
    "{from} sboccia sul tappeto persiano di {to}. Ora e' un tappeto afghano",
    "{to} si lecca le labbra. Errore: c'era il vomito di {from}",
    "{from} rimette in faccia a {to} il pranzo di Natale. E' marzo",
    "BLORF. {from} su {to}. Il cane si avvicina interessato",
    "{from} vomita nell'acquario di {to}. I pesci mangiano",
    "{from} vomita sulla tastiera di {to}. Il tasto Invio non torna su",
    "{from} offre a {to} uno smoothie. Fatto in casa. Fatto dentro {from}",
    "Grumi di ragu' sui capelli di {to}. {from} si scusa senza convinzione",
    "{from} vomita nel finestrino aperto della Panda di {to}. Ad agosto",
    "{to} trova un fagiolo nell'orecchio. {from} sa perche'",
    "{from} vomita sullo sposo. Lo sposo e' {to}",
    "{from} si sporge dal balcone. {to} passa sotto. Tempismo perfetto",
    "Il vomito di {from} su {to} ha la consistenza dello yogurt scaduto",
    "{from} vomita in bocca e lo sputa su {to}. Doppio servizio",
    "{to} dice «che odore e'?». {from} risponde vomitandogli addosso",
    "{from} vomita sul bavaglino di {to}. {to} ha 43 anni",
    "Pezzi di wurstel nel colletto di {to}. Firma: {from}",
    "{from} vomita nella fontana di Trevi. {to} ci aveva appena tirato la moneta",
    "{from} rigurgita su {to} il pranzo intero. Acido, non digerito, si legge ancora il menu'",
    "{from} rimette su {to} il menu' completo: antipasto, primo, secondo",
    "{to} si sveglia sul divano coperto dal vomito di {from}. Non era una coperta",
    "{from} vomita su {to} in metro. Linea gialla. Ora anche marrone",
    "{from} vomita nel calice di {to}. Il sommelier: «note di tonno»",
    "Il rigurgito di {from} su {to} fa i fili. Come la mozzarella",
    "{from} vomita sul presepe di {to}. Il bambinello chiede asilo",
    "{to} bacia {from}. {from} ricambia. Con la cena",
    "{from} vomita nelle ciabatte di {to}. {to} se ne accorge al secondo passo",
    "{from} vomita sul cane di {to}. Il cane si pulisce. Con la lingua",
    "Sei birre e una piadina dopo, {from} riporta tutto a {to}",
    "{from} fa un rutto umido su {to}. Poi arriva il resto",
    "{from} vomita nello zaino di {to}. Gita scolastica, primo giorno",
    "{from} vomita liquido rancido su {to}. Sa di latte del 2019",
    "{to} pesca il cetriolino dal panino. Era di {from}, gia' masticato",
    "{from} vomita sul parabrezza di {to}. I tergicristalli peggiorano tutto",
    "{from} vomita nella tasca del giubbotto di {to}. Scoperto a dicembre",
    "Il vomito di {from} cola lento lungo la schiena di {to}",
    "{from} vomita su {to} durante il bacio della pace",
    "{from} vomita nella vasca di {to}. {to} ci fa il bagno comunque",
    "Spaghetti interi dal naso di {from}. Dritti su {to}",
    "{from} vomita nel frullatore di {to}. {to} preme ON",
    "{from} vomita sul gatto di {to}. Il gatto non lo perdonera' mai",
    "{to} ordina il passato di verdure. Lo serve {from}. Direttamente",
    "{from} rimette sulla tesi di laurea di {to}. Centodieci e conato",
    "{from} vomita sul cornetto di {to}. Ora e' ripieno",
    "{to} sente un plop sulla spalla. E' un gnocco. Di {from}",
    "{from} vomita in faccia a {to} con la bocca piena di mortadella",
    "{from} vomita nel lavandino di {to}. Si intasa. Coi pezzettoni",
    "{from} vomita sulla PlayStation di {to}. La ventola lo spalma",
    "{from} sbocca a fontana. {to} era in prima fila",
    "{from} vomita il cenone su {to}. Le lenticchie portano soldi, dicono",
    "{to} apre la lavastoviglie. {from} ci aveva vomitato ieri",
    "{from} vomita la grappa su {to}. Si sente anche il pecorino",
    "{from} vomita nelle mani a coppa di {to}. «tienilo un attimo»",
    "Odore di acido gastrico e cipolla. {to} capisce subito: {from}",
    "{from} vomita nella cassetta della posta di {to}. Raccomandata",
    "{from} vomita al karaoke. Il microfono lo tiene {to}",
    "{from} vomita sulle scarpe nuove di {to}. Scamosciate",
    "Il vomito di {from} entra nel taschino di {to}. Preciso come un dardo",
    "{from} vomita addosso a {to}. Poi chiede un tovagliolo a {to}",
    "{from} vomita dentro la bocca di {to}. Mamma uccellina",
    "{to} trova un pezzettone di wurstel nel reggiseno. {from} non commenta",
    "{from} vomita dal trenino delle giostre. Nel vagone dietro c'e' {to}",
    "{from} vomita sul sellino della bici di {to}. Si asciuga col sole",
    "Il bolo mezzo masticato torna su in bocca a {from}. {from} lo passa a {to}",
    "{from} vomita sulla torta di compleanno di {to}. Le candeline resistono",
    "{from} rimette brodo di pollo su {to}. Senza il pollo. Col brodo vecchio",
    "{from} vomita sulle lenzuola di {to}. Il materasso beve tutto",
    "Sciacquone rotto. {from} vomita lo stesso. {to} e' il prossimo in fila",
    "Pezzettoni gialli colano dal mento di {from}. Direzione: {to}",
    "{to} sente caldo sul collo. Non e' l'amore. E' {from} che rigurgita",
    "{from} vomita nella pentola di {to}. {to} aggiunge sale",
    "Sbocco liquido rancido: risale, brucia la gola di {from}, finisce su {to}",
    "{from} vomita sul vestito da sposa. L'ha affittato {to}",
    "{from} vomita sul divano in pelle di {to}. Scivola in mezzo ai cuscini",
    "Vomito a fontana, caldo e puzzolente. {from} innaffia {to}",
    "{from} vomita liquido giallo su {to}. Il colore e' quello di una volta",
    "{from} rimette ostriche scadute su {to}. Le perle sono vere",
    "{from} vomita nel thermos di {to}. In montagna, a 2000 metri",
    "{from} vomita in riunione. {to} aveva lo schermo condiviso",
    "{to} si chiede perche' il risotto e' tiepido. {from} lo sa",
    "{from} vomita sul gelato di {to}. Stracciatella, ora coi pezzi",
    "{from} vomita su {to} dalle montagne russe. Giro della morte",
    "{from} vomita su {to}. Poi su se stesso. Poi di nuovo su {to}",
]

# `!disagio [target]`, a hundred awkward lines. Only the disagiato is on
# stage: a bare `!disagio` aims at
# whoever typed it, so a {from} would print the same nick twice.
DISAGIO_PHRASES = [
    "{to} scalda la pizza di ieri e la mangia in piedi, alla luce del frigo aperto",
    "{to} ha 34 schede aperte nel browser e una e' un tutorial su come chiudere le schede",
    "{to} si fa i complimenti allo specchio. Lo specchio si appanna per non rispondere",
    "{to} mette like alle proprie story dal profilo secondario",
    "{to} ha la playlist «motivazione palestra» con zero ascolti e l'abbonamento che scade domani",
    "{to} risponde «anche a te» al cameriere che dice buon appetito, poi cambia ristorante per sempre",
    "{to} cena coi cereali alle 23:40, nella ciotola del gatto perche' le altre sono sporche",
    "{to} ha il backup del backup e non ricorda la password di nessuno dei due",
    "{to} risponde al saluto di uno che salutava quello dietro, e finge di sistemarsi i capelli",
    "{to} spinge la porta con scritto TIRARE, tre volte, davanti a tutta la fila",
    "{to} ha la tessera fedelta' del kebab sotto casa: 47 timbri su 10",
    "{to} mangia le patatine col cucchiaio per non ungere la tastiera",
    "{to} ha comprato un tapis roulant: ora ci stende i calzini",
    "{to} dice «inizio lunedi'» dal 2019",
    "{to} ha un gruppo WhatsApp con se stesso per ricordarsi le cose. Silenziato",
    "{to} ascolta i vocali degli altri a 2x e risponde con vocali da 9 minuti",
    "{to} passa 40 minuti a scegliere cosa guardare su Netflix e poi riguarda The Office",
    "{to} fa la doccia, si rimette il pigiama, ed e' martedi' alle quattro del pomeriggio",
    "{to} ha la sedia piena di vestiti: la sedia-armadio e' ormai l'unico mobile di casa",
    "{to} chiama la mamma per sapere quanto deve cuocere la pasta. Ha 38 anni",
    "{to} ha 1.247 mail non lette e un'unica cartella chiamata «dopo»",
    "{to} mette la sveglia alle 7:00, 7:05, 7:07, 7:09, 7:10, 7:11 e si alza alle 8:40",
    "{to} parla al gatto del suo stipendio. Il gatto se ne va",
    "{to} va al sushi all-you-can-eat e prende solo riso in bianco",
    "{to} va in palestra solo per la doccia calda: a casa hanno staccato il gas",
    "{to} risponde al citofono «chi e'?» e poi non apre, nemmeno al corriere col suo pacco",
    "{to} ha installato Duolingo nel 2021. Il gufo ha mandato le condoglianze",
    "{to} prepara in doccia il discorso per litigare e vince sempre. Fuori dalla doccia perde",
    "{to} rilegge il messaggio quattordici volte prima di inviarlo, poi lo manda nella chat sbagliata",
    "{to} dice «poi ti scrivo» dal 2016",
    "{to} prenota un tavolo per uno e il cameriere toglie l'altra sedia con pieta'",
    "{to} tiene i cavi di telefoni che non esistono piu'. Non si sa mai",
    "{to} apre Tinder e matcha con l'ex. Due volte",
    "{to} ha la stampante che va solo se le parli con dolcezza. Non succede da mesi",
    "{to} si siede in fondo al bus per stare in pace. Sale una gita delle medie",
    "{to} fa un corso di mindfulness online e lo guarda tutto a 2x",
    "{to} mangia il tonno direttamente dalla scatoletta. Con la linguetta",
    "{to} paga la bolletta della luce col bancomat della mamma",
    "{to} si addormenta su Zoom con la telecamera accesa e russa in riunione col cliente",
    "{to} lascia il microfono aperto in call mentre litiga col router",
    "{to} dice «con l'ex siamo rimasti amici». L'ex ha cambiato numero, citta' e nome",
    "{to} compra il pancarre' e mangia solo le croste",
    "{to} ha visto tutte le stagioni di Masterchef e non sa fare l'uovo sodo",
    "{to} vive col telefono all'1% da tre giorni, in apnea",
    "{to} prenota il medico e poi non ci va perche' e' passato tutto. Tutto tranne il disagio",
    "{to} ha fatto morire di sete le piante grasse. Le piante grasse",
    "{to} ha in frigo solo una senape del 2020 e una birra analcolica",
    "{to} si fa i selfie col filtro cane, la sera in cameretta, a 41 anni",
    "{to} si mette le cuffie senza musica perche' nessuno attacchi bottone",
    "{to} finge di parlare al telefono in ascensore. Il telefono squilla",
    "{to} ruba il Wi-Fi al vicino. La rete si chiama «ti vedo»",
    "{to} si commuove agli spot del Mulino Bianco e poi mangia i biscotti del discount",
    "{to} vince una flame su Reddit alle 4 del mattino e festeggia con una Fanta calda",
    "{to} guarda video di gente che lava tappeti per rilassarsi. Il suo tappeto e' un reperto archeologico",
    "{to} ha la password del Wi-Fi scritta sotto il router e sbaglia comunque a copiarla",
    "{to} sbaglia il PIN tre volte e si blocca la carta mentre paga la pizza al rider",
    "{to} da' del lei al chatbot dell'assistenza e lo ringrazia per la pazienza",
    "{to} chiede scusa alla porta dopo averci sbattuto contro",
    "{to} compra un Kindle per leggere di piu': ci legge i termini e condizioni",
    "{to} mangia l'insalata in macchina nel parcheggio dell'ufficio per non parlare coi colleghi",
    "{to} si allaccia le scarpe quando passa un conoscente. Ha i mocassini",
    "{to} dice «ti amo» al rider di Glovo per sbaglio. Il rider lascia cinque stelle",
    "{to} litiga con Alexa e perde ai punti",
    "{to} ha ancora nel portafoglio la tessera di Blockbuster",
    "{to} conta i passi: 312 oggi, compreso il bagno",
    "{to} paga quattro abbonamenti streaming e guarda video di YouTube da tre minuti",
    "{to} prende il caffe' alla macchinetta dell'ufficio. La macchinetta gli tiene il resto dal 2019",
    "{to} ha prestato un caricatore nel 2017 e ne parla ancora a ogni cena",
    "{to} ha la maglietta al rovescio e se ne accorge alle 18, in riunione",
    "{to} gira mezz'ora il supermercato col carrello e compra un'arancia",
    "{to} ha il curriculum in Word 97 con la foto della comunione",
    "{to} tiene la cyclette in camera dal 2015 come appendiabiti motivazionale",
    "{to} scrive «AHAHAHAH» senza muovere un muscolo della faccia",
    "{to} usa ancora la mail del liceo: xX_darkangel_Xx_84@libero.it",
    "{to} giura «non bevo piu'» e si sveglia abbracciando il water di uno sconosciuto",
    "{to} chiede il conto e il cameriere porta un amaro offerto. «Ne ha bisogno»",
    "{to} tiene un barattolo di monetine da un centesimo per le emergenze",
    "{to} posta la foto dei piedi «al mare». E' il balcone, con la bacinella",
    "{to} riscalda il caffe' del mattino al microonde alle cinque del pomeriggio",
    "{to} ha ricevuto un «ciao» tre giorni fa e sta ancora scrivendo la risposta",
    "{to} al karaoke sceglie Gigi D'Alessio e lo canta sul serio, piangendo",
    "{to} paga ancora a rate l'iPhone 8",
    "{to} ha 12 follower su Instagram: 9 bot, la mamma, l'ex e una panetteria",
    "{to} rimanda la sveglia, poi rimanda la vita",
    "{to} scrive la lista delle cose da fare. Punto uno: scrivere la lista",
    "{to} mangia la Nutella col dito alle 3:12, col frigo aperto che giudica con la lucina",
    "{to} sbaglia il nome di chi ha davanti al primo appuntamento. E al secondo. Il terzo non c'e' stato",
    "{to} ha cambiato casa nel 2018 e vive ancora dentro gli scatoloni",
    "{to} al giapponese chiede forchetta, coltello e se fanno la margherita",
    "{to} manda il curriculum alla ditta che l'anno scorso gli ha dato il benservito. Stesso ruolo",
    "{to} ha 23.000 foto nella cartella «da sistemare»: 11 sono screenshot di ricette mai fatte",
    "{to} ha il conto in rosso e la wishlist di Amazon piena",
    "{to} si lava i denti in doccia per risparmiare tempo, poi passa 40 minuti su TikTok in accappatoio",
    "{to} si regala i fiori a San Valentino e firma pure il biglietto",
    "{to} dice al parrucchiere «faccia lei» e ne esce come Lupin",
    "{to} e' fuoricorso dal 2008. Manca un esame. Quello del primo anno",
    "{to} segue 47 pagine di ricette fit e cena col Big Mac in macchina",
    "{to} scrive al bot dell'assistenza «voglio parlare con un umano». Il bot: «anche io»",
    "{to} sta su IRC alle tre di notte a disagiare con sconosciuti. Come tutti voi",
    "{to} gioca al fantacalcio in otto e arriva nono",
    "{to} perde a briscola contro un bot e dice che il bot bara",
    "{to} vive con tre coinquilini e mette un post-it su ogni yogurt",
    "{to} pubblica la foto della pasta in bianco con #foodporn",
    "{to} aspetta ancora il rimborso del concerto annullato nel 2020",
    "{to} ha il sacchetto dei sacchetti. Dentro, altri sacchetti dei sacchetti",
    "{to} compra il monopattino elettrico per andare al lavoro. Lavora da casa",
    "{to} esce dal gruppo WhatsApp del liceo. Quattro minuti dopo: «Marco ha aggiunto {to}»",
    "{to} usa un monitor da 34 pollici per tenere IRC a schermo intero",
    "{to} stende i panni in casa e la casa sa di cane bagnato. Il cane non c'e'",
    "{to} fa la spesa a stomaco vuoto e torna con sei tipi di patatine e niente cena",
    "{to} si iscrive in palestra a gennaio. A febbraio paga, a marzo non ricorda dov'e'",
    "{to} fa le storie al concerto e non sente una nota",
    "{to} chiede a ChatGPT come rispondere al messaggio della mamma",
    "{to} ha la friggitrice ad aria e ci fa tutto, anche il caffe'",
    "{to} cerca i sintomi su Google e scopre di avere tre giorni di vita. E' raffreddore",
    "{to} non risponde al telefono ma visualizza subito su WhatsApp. Lo sanno tutti",
    "{to} ha lo stendino in salotto da talmente tanto che ormai e' arredamento",
    "{to} salta la fermata del bus guardando le storie di chi e' alle Maldive",
    "{to} ha la suoneria della sveglia del 2009. E il telefono pure",
    "{to} da' cinque stelle all'autista che sbaglia indirizzo, per non creare imbarazzo",
    "{to} va a un matrimonio ma ha sbagliato giorno e non riconosce nessuno",
    # Even more awkward ones.
    "{to} festeggia il compleanno da solo con una candelina sul Buondi', e canta pure la seconda strofa",
    "{to} dorme sul materasso per terra «stile giapponese» dal 2014. Non e' una scelta stilistica",
    "{to} chiama l'idraulico per un lavandino che non perde, solo per avere qualcuno con cui parlare",
    "{to} lava i piatti solo quando finiscono le forchette. Stasera pasta con la spatola",
    "{to} mangia nella padella, col coperchio come vassoio: niente da lavare, niente dignita'",
    "{to} beve il latte dal cartone, scaduto da martedi', e lo chiama yogurt",
    "{to} ha un'unica relazione stabile: col rider di Deliveroo. Si chiamano per nome",
    "{to} riceve piu' messaggi dal corriere BRT che dagli amici. Al corriere risponde con le faccine",
    "{to} risponde alle mail di spam per fare due chiacchiere. Il principe nigeriano l'ha bloccato",
    "{to} piange in doccia per non bagnare il cuscino: ottimizzazione da senior",
    "{to} ha la stessa tuta da sei giorni. La tuta ha chiesto le ferie",
    "{to} mangia il sugo freddo dal barattolo, sul divano, alle undici del mattino di un martedi'",
    "{to} parla da solo al supermercato e si risponde male",
    "{to} dice «c'e' una persona speciale». E' la cassiera della Lidl, che non lo sa",
    "{to} apre tutto il calendario dell'Avvento il 2 dicembre, alle due di notte",
    "{to} dorme abbracciato al cuscino a forma di braccio. Al braccio ha dato un nome",
    "{to} scorre le foto dell'ex alle 3 di notte e mette like per sbaglio a una del 2016",
    "{to} ordina d'asporto e apparecchia per due, per abitudine. Nessuno sa di chi sia l'abitudine",
    "{to} manda il buongiorno nel gruppo di famiglia. Nessuno risponde dal 2022. Nel gruppo c'e' solo la nonna",
    "{to} al pranzo di Natale siede al tavolo dei bambini. Ha 43 anni. I bambini chiedono di cambiare tavolo",
    "{to} si fa bannare dal gruppo Facebook «single over 40 Brianza» per eccesso di buongiorno",
    "{to} si scaccola al semaforo col finestrino abbassato. Nella macchina accanto, il capo",
    "{to} campa sulle briciole di cracker in fondo allo zaino. Annata 2019, ottima",
    "{to} va in bagno al lavoro a piangere dieci minuti, ma timbra l'uscita",
    "{to} chiede un aumento: gli danno una pianta. Gia' morta",
    "{to} cuoce la pasta nel bollitore elettrico e la mangia col cucchiaino del caffe'",
    "{to} fa una lavatrice con dentro solo il pigiama, e se lo rimette umido",
    "{to} annusa le magliette per scegliere quale mettere. Vince la meno peggio, che e' comunque peggio",
    "{to} lascia una recensione da una stella al proprio compleanno",
    "{to} ha come contatto di emergenza il numero della pizzeria",
    "{to} ha la chat piu' lunga del telefono col bot di Poste Italiane",
    "{to} si sveglia sul divano con Netflix che chiede «stai ancora guardando?». Non sa piu' rispondere a niente",
    "{to} rimette in dispensa le patatine «per dopo». Il dopo arriva quaranta secondi dopo",
    "{to} sta in bagno da un'ora, col telefono al 4%, a leggere recensioni di sturalavandini",
    "{to} fa le vocine ai piatti mentre li lava. I piatti non rispondono, il vicino si'",
    "{to} riceve il «ti lascio» via SMS. Con l'emoji del pollice",
    "{to} si e' comprato da solo la tazza «miglior capo del mondo». Partita IVA, unico dipendente",
    "{to} finisce le Pringles e infila tutto il braccio nel tubo per la polvere sul fondo",
    "{to} risponde «bene, tu?» a «come ti chiami?»",
    "{to} guarda video ASMR di gente che mangia, mentre mangia, per avere compagnia a cena",
    "{to} tiene il backup delle chat con l'ex su tre dischi diversi. Uno e' offsite",
    "{to} si sveglia con l'impronta della tastiera in faccia. QWERTY in rilievo sotto l'occhio",
    "{to} ha nove sveglie e un solo motivo per alzarsi: il kebab apre alle 11",
    "{to} ha 3,27 euro sul conto e una Lamborghini come sfondo del telefono",
    "{to} cena col sale dei popcorn rimasto in fondo alla ciotola, col dito bagnato",
    "{to} si manda vocali da solo per sentire una voce in casa",
    "{to} bacia lo schermo quando passa il livello 12 di Candy Crush",
    "{to} «lavora su di se'» da due anni, sul divano, in mutande",
    "{to} va ai funerali di sconosciuti per il rinfresco. Ha gia' una classifica delle agenzie",
    "{to} si lava i capelli col detersivo dei piatti. Profuma di limone e di fine",
    "{to} si fa la barba solo da un lato: in call si vede di profilo",
    "{to} chiama il Telefono Amico. Lo mettono in attesa",
    "{to} paga Spotify Family. I sei account sono tutti suoi",
    "{to} alle feste sta in cucina a parlare col cane del padrone di casa. Il cane si alza e se ne va",
    "{to} prenota un massaggio solo per farsi toccare da qualcuno. Lascia 40 euro di mancia e piange",
    "{to} si mette il profumo per buttare la spazzatura, caso mai. Incontra solo la spazzatura",
    "{to} ha addestrato l'algoritmo di TikTok a mostrargli solo gente che piange",
    "{to} ha dato un nome al Roomba e gli chiede com'e' andata la giornata. Il Roomba si nasconde sotto il letto",
    # Lotto zero of the voting page, approved by the vote (at least 3 votes
    # and a balance of +2).
    "{to} è in copia a 340 mail al giorno e destinatario di nessuna",
    "{to} fa il colloquio di uscita dopo undici anni. Gli chiedono in che reparto stava",
    "In ufficio {to} è «quello che sa riavviare la macchinetta». Dopo nove anni è l'unica voce del suo mansionario",
    "{to} rientra dalle ferie e alla sua scrivania c'è uno stagista, con la sua tazza",
    "{to} fa le call dal letto con lo sfondo «libreria». Ogni tanto, dalla libreria, spunta un piede",
    "{to} in riunione prende appunti per sembrare attento. Riletti: un cubo, un cubo in prospettiva, un cubo con le ombre",
    "{to} ha un cassetto di chiavi che non aprono niente. Ogni tanto ne prova una sulla porta di casa, per scrupolo",
    "Gli asciugamani per gli ospiti di {to} sono piegati a cigno dal 2016. Intatti",
    "Nel freezer di {to} c'è un pacco di piselli del 2017, mai cucinato: è il ghiaccio per le botte",
    "{to} apre l'estratto conto con un occhio chiuso e la mano davanti, come nei film dell'orrore",
    "{to} vende su Vinted il maglione regalato dalla zia. Lo compra la zia",
    "{to} aggiunge al carrello un apribottiglie da 4 euro per non pagare 3,90 di spedizione",
    "{to} paga il parcheggio per tre ore, sbriga tutto in dieci minuti e resta in macchina fino alla scadenza, per non sprecarle",
    "Il gatto di {to} si addormenta sulla tastiera e manda una mail al capo. È più chiara delle sue",
    "{to} ha messo /away «torno subito» nel 2011",
    "{to} ha un server con più uptime della sua ultima relazione: 1.412 giorni",
    "{to} ha sul desktop un NOTE.TXT del 2003: la password di ICQ e un numero di telefono senza nome",
    "{to} scrive in canale «c'è qualcuno?» e gli risponde solo il bot dei quiz, con la domanda 4412",
    "{to} sa ancora a memoria il listato BASIC di una rivista del 1989. Non è mai partito, nemmeno allora",
    "{to} riceve dalla nonna la busta coi 20 euro. Ha 42 anni e li prende",
    "{to} va in vacanza coi suoi a 36 anni. Gli tocca la brandina, accanto al frigobar",
    "Al cenone di Capodanno {to} si siede vicino al nonno, l'unico che non gli chiede niente. Il nonno dorme dalle dieci",
    "{to} prenota la carta d'identità elettronica: primo posto libero a marzo, a Rovigo",
    "{to} trova nella cassetta l'avviso di giacenza. Era in casa. Il citofono funziona",
    "{to} paga 6 euro di fototessere: in tutte e quattro ha gli occhi chiusi. Le usa lo stesso, e il passaporto scade nel 2036",
    "{to} fa la valigia per una settimana: tre caricatori, due power bank, un adattatore universale, una maglietta",
    "{to} tiene al polso il braccialetto dell'all inclusive finché non si stacca da solo. Quest'anno ha retto fino a Natale",
    "{to} fa il corso di sci coi bambini di sei anni. Il più piccolo lo aiuta a rialzarsi e gli dice «bravo»",
    "{to} in riunione annuisce da venti minuti. Il video è congelato dal minuto tre e non se n'è accorto nessuno",
    "{to} chiede le ferie ad agosto. Gliele approvano: dal 4 al 6 novembre",
    "{to} convoca l'assemblea di condominio. Si presenta solo la signora del terzo piano, venuta a lamentarsi di {to}",
    "{to} tiene in freezer un contenitore senza etichetta da prima del trasloco. Ragù o brodo: non lo apre per non perdere la speranza",
    "{to} ordina «il solito» al bar. Il barista: «e lei chi è?»",
    "{to} fa il lievito madre, gli dà un nome, lo dimentica in frigo. Ora ha un lutto e un barattolo",
    "{to} alla sagra fa quaranta minuti di coda per gli arrosticini. Alla cassa: «finiti, c'è la polenta»",
    "{to} presta 50 euro a un amico e, pur di non richiederli, cambia bar",
    "{to} riceve un rimborso dal Fisco: 1,84 euro. Per riscuoterlo serve una raccomandata da 7,50",
    "{to} scrive «sono arrivato» fuori dal locale. Un'ora dopo: «ah, era oggi?»",
    "La mamma di {to} chiede «e la fidanzatina?» dal 1998. {to} risponde «eh» dal 1998",
    "{to} aggiorna il firmware del router, «due minuti». È al bar col portatile da martedì",
    "{to} ha messo le luci smart. Salta il Wi-Fi e cena al buio, accanto a un interruttore che non fa più niente",
    "{to} è in idle su questo canale da nove anni. L'ultima cosa che ha scritto è «ciao a tutti». Nessuno ha risposto",
    "{to} ha ancora il masterizzatore 4x e una torre di cinquanta CD-R. Su tutti e cinquanta, a pennarello: «VARIE»",
    "{to} col 56k era al 97% del download quando la mamma ha alzato la cornetta per chiamare la zia",
    "{to} conserva i floppy di Monkey Island 2. Il disco 7 non si legge dal 1996, e ogni anno ci riprova",
    "{to} ha vinto un flame su Usenet nel 2001 e tiene il thread stampato, in una cartellina trasparente",
    "{to} organizza un LAN party in garage: quattro PC, quattro sedie, un partecipante. Arriva secondo",
    "{to} scopre dalle foto nel gruppo di famiglia che i cugini hanno fatto la grigliata. A trecento metri da casa sua",
    "{to} compra il plantare, il cuscino cervicale e la sedia ergonomica. Poi lavora dal letto, di traverso",
    "{to} si mette gli occhiali per cercare gli occhiali",
    "Se {to} timbra il biglietto, il controllore non passa. Se non lo timbra, passano in due",
    "{to} ha in macchina una spia accesa da quattro tagliandi, coperta con un quadratino di nastro isolante",
    "{to} in autostrada sbaglia uscita e, pur di non ammetterlo, dice al passeggero «ti faccio vedere un posto»",
    "{to} allo sportello prende il numero A147. Stanno servendo A012, e solo la lettera B",
    "{to} va in Comune con tutti i documenti. Manca la marca da bollo da 16 euro, e il tabaccaio di fronte è chiuso per ferie",
    "{to} ha lo SPID bloccato. Per sbloccarlo serve la PEC. Per la PEC serve lo SPID",
    "{to} fa la coda all'ufficio postale dalle 8:20 per ritirare una raccomandata. Allo sportello: «è in giacenza nell'altro ufficio»",
    "{to} al torneo aziendale di padel si presenta con la racchetta da tennis del 1994 e i calzini di spugna al ginocchio",
    "Quando a scuola si facevano le squadre, {to} veniva scelto dopo lo zaino che faceva da palo",
    "Il cane di {to} al parco riporta la pallina a un altro signore. Tutte le volte allo stesso",
    "{to} compra al gatto una cuccia da 80 euro. Il gatto dorme nella scatola; nella cuccia, ogni tanto, ci si siede {to}",
    # Lotto 1 of the voting page, 510 by Fable: the vote stalled (11 votes),
    # so the 120 a Fable judge marked best went out, at most 30% of a theme.
    # The judge did not tell lotto zero's approved from its rejected
    # (AUC 0.47): its taste, not the vote's.
    "Al matrimonio del cugino {to} è al tavolo 14: lui, l'autista del pullman e il prete",
    "L'ex scrive a {to} dopo due anni. {to} si siede prima di aprire. «Ciao, per caso è arrivata lì una mia multa?»",
    "Al matrimonio, accanto a {to}, c'è il segnaposto «+1 di {to}». La sedia è vuota, ma le servono tutte e sei le portate",
    "Dopo il primo appuntamento {to} scrive «arrivata a casa?». Risposta, tre giorni dopo: «sì»",
    "{to} chiede agli amici cosa scriverle. Votano in cinque, due turni, un astenuto. Il messaggio approvato è «ehi»",
    "{to} al primo appuntamento ordina gli spaghetti al nero di seppia. Sorride tutta la sera",
    "Il nuovo ragazzo dell'ex di {to} ha lo stesso nome, la stessa barba e la stessa giacca. È solo dieci centimetri più alto",
    "{to} mostra all'amico il profilo di una che gli piace. L'amico la cerca dal suo telefono. Si sposano a giugno, {to} fa il testimone",
    "{to} guarda le storie dell'ex da un profilo finto, «giardinaggio_brianza». L'ex lo segue, e gli chiede consiglio per le ortensie",
    "Il basilico del supermercato, a casa di {to}, dura nove giorni. Quest'anno ne ha comprati undici. Alla cassiera dice che fa il pesto",
    "Il gatto di {to}: visita, vaccino e pulizia dei denti, 240 euro. {to} ha un molare che balla da marzo e lo tiene fermo con la lingua",
    "{to} paga la PEC 9 euro l'anno da sei anni. Messaggi ricevuti: uno all'anno, l'avviso che la PEC sta per scadere",
    "{to} riceve una PEC alle 23:50 di venerdì. Oggetto: «Comunicazione». Allegato: un .p7m che non si apre. Lunedì è lontano",
    "Sulla carta d'identità nuova {to} è alto 1,71. Su quella vecchia era 1,76. Chiede spiegazioni. «Stavolta l'abbiamo misurata»",
    "Il sito del Comune avvisa {to}: «servizio disponibile dal lunedì al venerdì, dalle 8 alle 18». È un sito",
    "{to} telefona all'ufficio per sapere gli orari. «Per gli orari deve venire qui: sono sul cartello»",
    "La vicina di sopra cammina coi tacchi alle 6:40. {to} ormai si sveglia alle 6:39, per non darle la soddisfazione",
    "In ascensore c'è un cartello dell'amministratore: «si prega di non lasciare i sacchi sul pianerottolo del secondo piano». Al secondo piano abita solo {to}",
    "{to} sente il vicino attraverso il muro da cinque anni. Sa che russa, che tifa Atalanta e che domani ha il dentista. Sul pianerottolo si danno del lei",
    "«È sua la bici nell'androne?» «No.» {to} ha ancora il casco in testa",
    "Per il trasloco {to} chiede una mano a otto amici. Se ne presenta uno, in sandali, con la schiena «un po' così»",
    "La tapparella della camera di {to} è bloccata a metà dal 2020. Il vicino di fronte lo saluta ogni mattina, dalla vita in giù",
    "{to} tiene il diario alimentare per il nutrizionista. Giovedì sera ha scritto «verdure». Era la cipolla del kebab",
    "{to} compra l'insalata in busta ogni sabato, per sentirsi a posto. La butta ogni venerdì, liquida, e ne compra un'altra",
    "Al banco dei salumi {to} chiede un etto di crudo. «Sono due etti e mezzo, lascio?» «Lasci.» Va così dal 2011",
    "{to} sceglie la cassa automatica per non parlare con nessuno. «Oggetto imprevisto nell'area di imbustamento.» Arrivano due commesse e il vigilante",
    "{to} assaggia un acino d'uva al supermercato. Lo vede il direttore. Ora {to} ha in casa un chilo e mezzo di uva che non gli piace",
    "In trattoria {to} chiede l'acqua del rubinetto. Il cameriere lo ripete forte, verso la cucina",
    "{to} compra un'orata intera, per mangiare sano. Non sa pulirla. Guarda due video, poi la mette in freezer, in fondo, con gli occhi aperti",
    "Il cugino di {to} ha la stessa età, due lauree e una barca. A ogni pranzo la zia chiede «e tu, {to}?» e si gira a prendere il pane",
    "La nonna, prima di arrivare al nome di {to}, chiama tutti gli altri nipoti, il cane e uno zio morto nel '74. Certe volte si ferma allo zio",
    "Il figlio di {to}, sei anni, disegna la famiglia per la maestra: la mamma, il gatto, il nonno. {to} c'è: è quello piccolo, in alto, col telefono",
    "{to} manda nella chat di famiglia un vocale che era per un amico. Quarantasei secondi. Risponde per prima la nonna: «chi è Samantha?»",
    "La mamma manda a {to} la foto di un manifesto funebre: «te lo ricordi?». {to} non se lo ricorda. È il terzo questa settimana",
    "{to} porta a pranzo dai suoi la persona con cui sta. Il papà la chiama per tutto il tempo col nome di quella di prima. Al caffè lei risponde",
    "{to} va a vivere da solo e dice «magari torno». Tre giorni dopo la sua cameretta è una stireria. I genitori avevano il preventivo da marzo",
    "{to} riporta alla mamma i contenitori vuoti. Lei li conta: ne manca uno, col coperchio azzurro. Se ne parla per tutto il pranzo, e poi a Pasqua",
    "{to} usa mIRC da 9.400 giorni oltre i trenta di prova. A ogni avvio clicca «continua» e abbassa gli occhi",
    "{to} sa imitare a voce il fischio del 56k, dall'inizio alla fine. Ai matrimoni lo fa, se glielo chiedono. Non glielo chiedono",
    "Nel 2000 {to} apriva sessanta query a sera con «ciao, da dove dgt?». Ha risposto una sola, da Cuneo. Era il suo compagno di banco",
    "{to} conserva i log del canale dal 1998: due giga di testo. Ci ha cercato il suo nick. Quasi sempre era lui che entrava e usciva",
    "{to} ha messo nel topic un annuncio importante nel 2009. È ancora quello: pizzata sabato, chi viene lo dica",
    "In dieci anni di canale {to} era quello simpatico. Al raduno ha detto «ciao, sono {to}» e poi ha letto il menu per un'ora",
    "{to} dava la colpa al ping. Giocavano in LAN, nella stessa stanza, col cavo corto",
    "{to} ha chattato sei mesi con «Giulia82» di Verona. Al raduno «Giulia82» era Piero, 51 anni, ferramenta. Simpaticissimo: si sentono ancora",
    "{to} è invitato a una call ricorrente dal 2021. Nessuno sa chi l'ha creata: ogni lunedì si collegano in quattro e aspettano",
    "{to} saluta con la mano a fine call, poi cerca il tasto rosso per nove secondi, sorridendo fisso",
    "{to} entra in call con dodici minuti di anticipo e resta solo col direttore generale. Parlano del tempo. Due volte",
    "{to} manda 200 candidature. Risponde una sola azienda: «Gentile Federica, siamo spiacenti»",
    "In busta paga {to} ha una trattenuta chiamata «varie»: 23 euro al mese dal 2016. In amministrazione nessuno sa cosa sia, ma la confermano",
    "{to} ha i buoni pasto da 5,29 euro. Il menu del bar sotto l'ufficio costa 5,50: ogni giorno aggiunge ventuno centesimi in monetine",
    "{to} mette in nota spese un panino da 4,50 euro. Respinta tre volte: manca la firma, poi il centro di costo, poi è scaduto il mese",
    "{to} emette fattura a 30 giorni. Al giorno 94 manda un sollecito che comincia con «scusa il disturbo»",
    "Il commercialista di {to} risponde solo con vocali da sei minuti. La cifra dell'F24 è in fondo al terzo",
    "Stage di {to}: 400 euro di rimborso, 138 di treno, 220 di pranzi. Coi 42 che restano ha offerto il caffè al tutor",
    "{to} sussurra al telefono col medico, in open space. In quaranta fingono di non sentire. Il giorno dopo trova una pomata sulla scrivania",
    "La postazione di {to} è tra la stampante e la porta del bagno. In sei anni ha detto più volte «è occupato» che «buongiorno»",
    "Si apre l'ascensore e dentro c'è l'amministratore delegato. {to} dice «prendo le scale». Lavora al nono piano",
    "Il parcheggio aziendale ha 40 posti per 41 dipendenti. {to} parcheggia a 900 metri da sei anni e non ha mai chiesto chi l'ha deciso",
    "{to} si porta da casa la carta igienica buona e la tiene nel cassetto. In ufficio lo sanno tutti: quando la prende, lo salutano",
    "Quando arrivano le pizze in ufficio, {to} è sempre in call. Gli lasciano i bordi, impilati con cura",
    "In mensa {to} si siede per sbaglio al tavolo dei dirigenti. Nessuno lo manda via. Finisce la pasta in quattro minuti, senza alzare gli occhi",
    "{to} è l'addetto antincendio del piano. L'hanno votato all'unanimità, mentre era in bagno",
    "{to} mette 10 euro nella busta per una collega che va in pensione. Non sa chi sia. Sul biglietto scrive «mi mancherai»",
    "{to} saluta ogni mattina un collega di cui non sa il nome. Dopo otto anni è tardi per chiederlo: lo chiama «grande»",
    "La chat dei colleghi si chiama «Ufficio». {to} scopre che ne esiste un'altra, «Ufficio vero», quando uno sbaglia chat",
    "{to} esce in pausa sigaretta coi colleghi per non perdersi i discorsi. Non fuma: tiene in mano una penna",
    "Il capo inoltra a {to} una catena di 43 mail con scritto solo «vedi sotto»",
    "Il capo chiama {to} alle 19:50 di venerdì: «niente di urgente, ne parliamo lunedì». {to} ci pensa per 61 ore",
    "{to} ha cambiato quattro capi in sei anni. A ognuno ha rispiegato cosa fa. L'ultimo: «interessante. E serve?»",
    "{to} prova a richiamare una mail già inviata. Il destinatario riceve la mail, e subito dopo l'avviso che {to} vorrebbe riprendersela",
    "{to} clicca sul finto phishing di prova dell'ufficio sicurezza. È il terzo anno di fila: al corso obbligatorio ormai gli tengono il posto",
    "{to} ha 14,60 euro di credito sulla chiavetta della macchinetta. L'azienda cambia fornitore: ora ha un portachiavi da 14,60 euro",
    "Babbo Natale segreto in ufficio, tetto 10 euro. {to} ne spende 35 per fare bella figura. Riceve una candela, già accesa una volta",
    "Al team building ognuno sceglie l'animale che lo rappresenta. Aquila, leone, lupo, lupo. {to} dice «il criceto» e nessuno chiede perché",
    "{to} riceve l'invito «Aggiornamento organizzativo»: 15 minuti, lui e le Risorse Umane. Accetta, e chiede se deve portare qualcosa",
    "Ultimo giorno di lavoro di {to}: un biglietto «firmato da tutti». Tre firme sono della stessa mano, con penne diverse",
    "{to} fa la simulazione della pensione sul sito della previdenza. Data prevista: 2061. Importo: «sessione scaduta»",
    "A {to} mancano ventotto anni alla pensione. Gliene mancavano ventotto anche undici anni fa",
    "{to} pubblica su LinkedIn una lezione di vita imparata dal suo idraulico. Primo commento, dell'idraulico: «mi devi ancora 80 euro»",
    "Il dentista consegna a {to} il preventivo. {to} legge 4.800, annuisce e chiede se intanto si può fare solo il dente davanti",
    "Il fisioterapista dà a {to} sei esercizi da fare ogni mattina. {to} li fa tutti e sei una volta al mese, in sala d'attesa, prima della seduta",
    "{to} va dall'osteopata, 70 euro. Diagnosi: «lei sta seduto male». Sua madre glielo dice gratis dal 1994",
    "L'ortopedico guarda la lastra di {to} e chiede che sport fa. «Nessuno.» «E come ha fatto?» «Ho dormito»",
    "{to} si iscrive a yoga per la schiena. Alla prima lezione, nella posizione del bambino, si addormenta. L'insegnante lo copre e uscendo spegne la luce",
    "Il medico chiede a {to} quanti alcolici beve a settimana. {to} dice «due o tre». Il medico scrive sei. Erano undici",
    "{to} chiede all'istruttore un programma per gli addominali. L'istruttore gli stampa una dieta",
    "{to} si sveglia alle 3:17 tutte le notti. Ha provato tutto. Stanotte si è svegliato alle 3:16 e ha aspettato",
    "{to} russa. Lo sa perché il vicino di sotto ha fatto sentire la registrazione, in assemblea di condominio",
    "{to} ha mal di schiena e lascia a terra tutto quello che cade. In tre giorni: due penne, il telecomando, una forchetta e 1,20 euro",
    "{to} va in banca a chiedere un prestito. Il consulente guarda lo schermo, poi {to}, poi gira lo schermo perché guardi anche lui",
    "{to} investe 500 euro su consiglio del cognato. Adesso valgono 61. A Natale il cognato gli fa l'occhiolino: «allora, hai visto?»",
    "Al mercatino {to} tratta venti minuti e scende da 15 euro a 12. Paga con un pezzo da 20 e dice «tenga pure»",
    "{to} mette in vendita la chitarra a 150 euro. Unica risposta in un mese: «te ne do 30 e me la porti tu a Bergamo». {to} sta guardando i treni",
    "{to} ha 11.000 punti sulla tessera del supermercato, sei anni di spesa. Li riscatta tutti: una padella da 20 centimetri, con contributo di 9,90 euro",
    "{to} prenota il campo per le 21, dieci confermati. Alle 20:50 sono in sei, e uno è venuto in jeans «per guardare»",
    "{to} non riesce a scendere dalla seggiovia e fa il giro completo. Scendendo incrocia la sua famiglia che sale, e saluta",
    "In piscina {to} sceglie la corsia «lenti». Dopo due vasche il bagnino gli indica con garbo quella accanto, dove si tocca",
    "Scapoli contro ammogliati: {to} gioca con gli scapoli da ventidue edizioni. È il capitano. Gli altri hanno diciannove anni",
    "Nel gruppo del fantacalcio {to} scrive: «ragazzi, ma l'asta quando la facciamo?» Risposta: una foto dell'asta, ieri sera, tutti in posa",
    "Alla partita dei pulcini {to} protesta per un fuorigioco. Nei pulcini il fuorigioco non c'è. L'arbitro ha quattordici anni e gli dà del lei",
    "A {to} finisce il nero. La cartuccia costa 54 euro, la stampante nuova 39. In cantina ne ha già quattro, tutte senza nero",
    "Le tapparelle smart di {to} si alzano da sole alle 6:00, anche la domenica. La regola l'ha scritta lui e non la trova più",
    "{to} fa gli auguri su Facebook a un compagno delle medie. È l'unico a farglieli. Risposta: «grazie Stefano»",
    "Il telefono di {to} dice «memoria piena» da marzo. Per fare una foto ne cancella un'altra, ogni volta, dopo averci pensato",
    "Il telefono di {to} carica solo col cavo piegato in un certo modo, sotto il dizionario di latino. In vacanza porta anche il dizionario",
    "La bilancia smart di {to} manda il peso all'app, e l'app al gruppo di famiglia. L'ha scoperto dalla zia: «dai che ce la fai»",
    "Regionale delle 7:42: ritardo 15 minuti, poi 25, poi 40, poi la riga sparisce dal tabellone. {to} resta sul binario 4, per educazione",
    "{to} prenota la fermata. L'autobus tira dritto. {to} dice «scusi» così piano che scende al capolinea e torna indietro a piedi",
    "{to} cede il posto a una signora sull'autobus. «Guardi che ho cinquantadue anni.» Restano in piedi tutti e due, col posto vuoto, fino al capolinea",
    "{to} trova parcheggio davanti al portone, per la prima volta in sei anni. Non sposta la macchina da tre settimane: la spesa la fa a piedi",
    "L'autoradio di {to} ha dentro una cassetta dal 2004. Non esce più. {to} sa il lato B a memoria, e il lato A non l'ha mai sentito",
    "{to} porta l'auto alla revisione. Il meccanico fa il giro, apre il cofano, lo richiude e chiede: «Ci tiene?»",
    "L'auto di {to} parte solo in discesa. {to} ha scelto la casa, il supermercato e il dentista di conseguenza",
    "{to} trova l'unico posto libero del regionale. Sul sedile c'è un foglietto: «bagnato». Lo legge dopo",
    "{to} in autostrada ha la riserva accesa e l'area di servizio a 38 chilometri. Spegne l'aria, la radio e, per scrupolo, smette di parlare",
    "{to} arriva in aeroporto con tre ore di anticipo e la carta d'identità scaduta da undici giorni. La valigia parte",
    "Per risparmiare {to} prenota l'ostello: camerata da dodici, letto di sopra. Ha 46 anni. Alle 23 gli altri undici escono",
    "{to} prenota il last minute guardando solo il prezzo. È una settimana a Jesolo. A novembre",
    "Sul frigo di {to} c'è una sola calamita: quella del fabbro, che ormai gli dà del tu",
    "{to} ha due spazzolini nel bicchiere: uno è il suo, l'altro è scenografia",
    "{to} tiene le bustine di ketchup in un barattolo: 214, in ordine di scadenza",
    "{to} porta in vacanza il lievito madre, nella borsa frigo, perché non sa a chi lasciarlo",
    "{to} paga il caffè con la carta e poi chiede scusa al barista per la commissione",
    "{to} ha lo schermo crepato proprio sulla Q. Da tre anni scrive «cuando» e «acua»",
    "{to} ha 64 GB sul telefono, 63,8 occupati dai vocali della mamma",
    "{to} è chiuso fuori dall'account: il codice arriva via mail, e la mail chiede il codice",
    "{to} riceve la notifica «tempo davanti allo schermo +40%» e la legge su un altro schermo",
    "{to} chiede l'op in canale da 14 anni. Gli hanno dato il voice per sfinimento",
    "Il medico: «Fa attività fisica?» {to}: «Salgo al secondo piano.» «A piedi?» «In ascensore»",
    "{to} entra in farmacia e la farmacista ha già sul banco collirio, antiacido e melatonina",
    "{to} prende la patente al quinto tentativo. L'esaminatore lo abbraccia",
    "{to} porta tutto in triplice copia. Manca la fotocopia del codice fiscale, fronte e retro",
    "{to} si abbronza solo l'avambraccio destro: quello del mouse, vicino alla finestra",
    "Al calcetto del giovedì {to} non gioca da quattro anni, ma porta le pettorine",
    "{to} ha su Strava un'unica attività: «camminata pomeridiana», 400 metri, 2019",
    "Il gatto di {to} ha un profilo Instagram con più follower di {to}. Gli scrive anche la ex",
    "{to} compra un'agenda nuova ogni gennaio dal 2012. Sono tutte compilate fino all'Epifania",
    "{to} compra l'avocado duro il lunedì. Giovedì alle 15 è maturo. Giovedì alle 19 è marrone",
    "{to} segue la ricetta alla lettera, tranne gli ingredienti che non aveva: sette su nove",
    "{to} al bancomat chiede 20 euro. «Importo non disponibile. Riprovare con 10»",
    "{to} va al matrimonio dell'unica persona che gli sia mai piaciuta. Fa il fotografo. Gratis",
    "{to} dice «ti presento i miei» al terzo appuntamento. I suoi sono già seduti al tavolo",
    "{to} stampa le mail per leggerle con calma. Poi le scansiona per archiviarle",
    "{to} ha il navigatore che ripete «fai inversione appena possibile» da undici chilometri",
    "Nella foto di famiglia sul mobile dei nonni, {to} è quello coperto dalla cornice",
    "{to} si blocca la schiena starnutendo. In giro dice che è stato a calcetto",
    "{to} perde l'ultimo autobus per venti secondi. L'autista lo saluta con la mano",
    "{to} compra scarpe da running da 180 euro. Chilometri percorsi: fino alla cassa",
    "{to} ha un match dopo quattro mesi. Scrive «ciao». L'app: «questo profilo non esiste più»",
    "{to} ha fatto 2.300 swipe a destra in un mese. Match: uno. Era un corso di trading",
    "{to} paga 740 euro per una stanza «luminosa». La finestra dà sul vano ascensore",
    "{to} sente «uh-oh» in un video e cerca la finestra che lampeggia. ICQ non lo apre dal 2004",
    "Riunione di venerdì, ore 17:58. «Domande?» {to} alza la mano. Ne aveva tre",
    "Dopo tre anni di smart working {to} torna in sede e saluta i colleghi con «mi sentite?»",
    "«Le faremo sapere.» {to} aspetta dal 2019, e tiene ancora la suoneria al massimo",
    "Il cliente propone a {to} di pagarlo in visibilità. {to} chiede se è al lordo o al netto",
    "{to} manda il preventivo. Il cliente risponde dopo quattro mesi: «ok, ci serve per domani»",
    "Quando in ufficio salta la corrente, tutti guardano {to}. Aveva appena acceso il bollitore",
    "{to} copre il turno di un collega, «solo per stavolta». È il quarto Natale",
    "Il capo: «Chi si offre volontario?» Silenzio. {to} tossisce. «Grazie, {to}»",
    "{to} mette 50 centesimi nella macchinetta. Prima scende il caffè, poi il bicchiere",
    "Regalo di Natale dell'azienda a {to}: un panettone e l'agenda dell'anno che sta finendo",
    "{to} viene messo in cassa integrazione a rotazione. La rotazione è: lui",
    "LinkedIn fa a {to} gli auguri per i dieci anni in azienda. L'azienda ha chiuso da quattro",
    "Preventivo del meccanico per l'auto di {to}: 1.900 euro. Valore dell'auto: 800, col pieno",
    "{to} compila il modulo online in quaranta minuti. Ultimo passo: inviarlo via fax",
    "{to} chiama il numero verde: è in coda, posizione 38. Un'ora dopo: 37",
    "Per il Fisco {to} è benestante: possiede un sesto di un garage a Rieti",
    "{to} prende ferie per aspettare il tecnico. Il tecnico chiama alle 17:55: viene domani",
    "{to} disdice la palestra. Serve una raccomandata, entro il 31 ottobre dell'anno scorso",
    "La mamma di {to} telefona la domenica alle 7:10. Prima domanda: «dormivi?»",
    "Il papà di {to} scrive un messaggio l'anno. Quello di quest'anno: «ok»",
    "Pranzo di Natale. Al secondo, lo zio mette davanti a {to} il portatile «che va piano»",
    "La nonna dà a {to} il pranzo per il viaggio: sei cotolette. Sono venti minuti di treno",
    "{to} ha 39 anni e porta il bucato dalla mamma. In treno, con due cambi",
    "La zia chiama {to}: è sparito internet. Era l'icona, spostata di due centimetri",
    "Il papà porta {to} in stazione un'ora e venti prima del treno. «Non si sa mai»",
    "La mamma ha {to} in rubrica come «{to} numero nuovo». Dal 2009",
    "Il pacco di {to} risulta consegnato al portiere. Il palazzo non ha portiere",
    "{to} segue il pacco: è fermo a Piacenza da sei giorni. {to} abita a Piacenza",
    "L'aria condizionata dell'ufficio di {to} ha due posizioni: 17 gradi e rotta",
    "{to} chiede un secondo monitor. Arriva dopo otto mesi, senza cavo",
    "{to} apre un ticket per il mouse. Chiuso dopo sei settimane: «non riproducibile»",
    "Il pranzo di {to} sparisce dal frigo dell'ufficio. Il contenitore torna, lavato",
    "La sedia di {to} in ufficio scende da sola. Alle 17 la tastiera è all'altezza del mento",
    "In ufficio squilla un solo telefono. Risponde sempre {to}. Non è mai per {to}",
    "Nel curriculum di {to} l'inglese è fluente. Il colloquio comincia in inglese",
    "Il treno di {to} arriva con 58 minuti di ritardo. Il rimborso scatta a 60",
    "{to} in metro si alza una fermata prima, per prepararsi. Le porte aprono dall'altro lato",
    "{to} lava la macchina due volte l'anno. Piove entro un'ora, con la sabbia",
    "Il bagaglio a mano di {to} sporge di un centimetro dal misuratore. Sono 65 euro",
    "A {to} rubano la bici nuova il secondo giorno. Il lucchetto da 60 euro è ancora al palo",
    "{to} paga le spese dell'ascensore. Abita al piano terra",
    "Conguaglio del riscaldamento di {to}: 312 euro. I termosifoni erano chiusi da ottobre",
    "La caldaia di {to} va in blocco due volte l'anno: a Natale e a Capodanno",
    "{to} monta l'armadio in quattro ore. Avanzano sei viti e un'anta",
    "{to} lava il maglione buono a 60 gradi. Adesso va bene al nipote di quattro anni",
    "{to} sceglie la fila più corta. Davanti ha una signora con 31 buoni sconto",
    "{to} al supermercato prende sempre il carrello che tira a sinistra. Ce n'è uno solo",
    "{to} compra il telefono nuovo e la cover. Il telefono cade oggi. La cover arriva domani",
    "{to} ha quattro auricolari senza fili. Tutti sinistri",
    "{to} fa il backup ogni notte dal 2016. Oggi prova il primo restore: zero byte",
    "{to} lancia il comando sul server di test. Era produzione. Sono le 17:55 di venerdì",
    "{to} spegne un vecchio server che non usa nessuno. Un'ora dopo telefona l'ufficio paghe",
    "{to} è reperibile la notte di Capodanno. Il telefono suona alle 0:03: disco pieno",
    "{to} trova nel codice una pezza provvisoria del 2011. La firma è la sua",
    "{to} cerca l'errore in rete. Un solo risultato, del 2009: la domanda è sua, senza risposta",
    "{to} sbaglia finestra e scrive la password in canale. La cambia, e scrive anche la nuova",
    "{to} riscrive tutto da capo in un weekend. Il weekend è cominciato nel 2017",
    "Il cavo di rete di {to} attraversa il corridoio dal 2012. «È provvisorio»",
    "{to} prende l'op durante un netsplit. Lo tiene quarantuno secondi",
    "Conto alla romana: 52 euro a testa. {to} aveva preso una margherita",
    "{to} mette da parte 50 euro il primo del mese. Li riprende il 23",
    "L'affitto di {to} aumenta di 80 euro. Lo stipendio di 11, lordi",
    "La garanzia del frigo di {to} dura due anni. Il frigo, due anni e nove giorni",
    "{to} prenota una visita. Con la ricetta: fra quattordici mesi. A pagamento: domani alle 9",
    "{to} dal dentista alza la mano perché sente male. «Abbiamo quasi finito»",
    "{to} entra in sala d'attesa e chiede chi è l'ultimo. Rispondono in quattro",
    "{to} dorme sei ore. L'orologio al polso riassume: «sonno profondo: 11 minuti»",
    "{to} propone una cena a due. Risposta: «volentieri, lo dico anche agli altri»",
    "Stasera il ristorante lo sceglie {to}. Sette proposte, sette no",
    "{to} abbassa il termostato a 19. Dopo venti minuti è a 23. Nessuno ha toccato niente",
    "{to} chiede nel gruppo dei genitori l'ora della recita. Arrivano 212 messaggi. L'ora no",
    "Al cinema la sala è vuota. Arriva uno alto due metri e si siede davanti a {to}",
    "Al compleanno di {to} arrivano tre auguri: dall'ottico, dalla banca e dal dentista",
]

# `!gay [nick]`: the bot sees a rainbow over somebody. Everybody comes out of
# it fabulous, nobody mocked. The colours are not in here: rainbow() lays them on.
GAY_PHRASES = [
    "{to} entra in canale e la palla a specchi si accende da sola",
    "Il topic adesso è un arcobaleno. È passato di qui {to}",
    "In fondo all'arcobaleno c'è una pentola d'oro. Dentro c'è {to}, in paillettes",
    "{to} apre l'armadio: dentro ci sono Narnia, una pista da ballo e il DJ che aspettava",
    "Raffaella Carrà aveva ragione su tutto, e soprattutto su {to}",
    "{to} fa il Tuca Tuca e il condominio chiede il bis",
    "A far l'amore comincia tu, dice Raffa. {to} ha già cominciato",
    "{to} prende dodici punti da tutti i paesi dell'Eurovision, San Marino compreso",
    "Douze points a {to}, con la giuria in piedi sulle sedie",
    "Il primo carro del Pride ha un posto riservato: {to}, lato altoparlanti",
    "{to} sventola la bandiera così forte che a Trieste pensano sia la bora",
    "I Village People cercano il settimo. {to} ha già il casco in mano",
    "{to} sa la coreografia di YMCA anche in codice Morse",
    "Gloria Gaynor sopravvive. {to} intanto balla",
    "RuPaul guarda {to} e dice solo: shantay, you stay",
    "{to}, la passerella è tua. Il microfono pure. Anche la macchina del fumo",
    "Category is: {to}",
    "La macchina del fumo parte da sola. È la canzone di {to}",
    "{to} ordina uno spritz: arriva di sei colori, con l'ombrellino",
    "Dizionario, alla voce «favoloso»: vedi {to}",
    "{to} attraversa la strada e il semaforo fa tutti i colori insieme",
    "Newton guardava {to}, poi ha inventato il prisma",
    "La luce passa attraverso {to} ed esce la copertina di The Dark Side of the Moon",
    "{to} ha usato i glitter una volta, nel 2009. Nel tappeto ci sono ancora",
    "I glitter di {to} hanno superato anche l'ultimo netsplit",
    "/mode +favoloso {to}: il server risponde «era già impostato»",
    "WHOIS {to}: connessione via arcobaleno, inattività zero, brilla da sempre",
    "{to} ha un vhost di sei colori e due unicorni",
    "DCC SEND arcobaleno.zip per {to}: sette colori, nessun virus",
    "CTCP VERSION di {to}: «Favolosità 6.9, build arcobaleno»",
    "Ping a {to}: risponde in coriandoli",
    "mIRC ha sedici colori. {to} li usa tutti, anche quelli che non si leggono",
    "{to} ha chiesto di togliere il +c: senza colori non si lavora",
    "{bot} ha lucidato la Rolls: oggi è color arcobaleno, e la guida {to}",
    "«{bot}, avverto un leggero languorino». Di glitter, per {to}",
    "{bot} annuncia {to} con le trombe, i coriandoli e il corpo di ballo",
    "{bot} ha stirato il mantello di paillettes di {to}. Tre ore, e ne valeva la pena",
    "L'unicorno di {to} è in doppia fila. Nessun vigile osa fare la multa",
    "Cher ha chiamato: rivuole la parrucca. {to} ha detto di no",
    "Madonna ha chiesto a {to} come si fa il vogue",
    "{to} fa vogue in fila alle Poste, e la fila applaude",
    "Lady Gaga ha scritto Born This Way. Le note a margine sono di {to}",
    "Mina, Patty Pravo e la Bertè litigano: chi canta stasera per {to}?",
    "{to} ha visto Priscilla la regina del deserto undici volte, e ha rifatto i costumi",
    "Il vizietto, Priscilla, Mine vaganti: stasera maratona da {to}, porta i popcorn",
    "Ozpetek ha già apparecchiato la tavolata lunga. A capotavola c'è {to}",
    "La playlist di {to}: Carrà, Carrà, Abba, Carrà",
    "Parte Dancing Queen e {to} non risponde più alle query",
    "Gli Abba si riuniscono, ma solo se {to} sta in prima fila",
    "{to} va coi tacchi dodici sui sampietrini e non sbaglia un passo",
    "{to} apre il ventaglio: TLAC. Il canale tace",
    "Un TLAC di ventaglio vale più di mille /kick. Firmato: {to}",
    "La crema viso di {to} ha undici passaggi. Al settimo si vede l'arcobaleno",
    "Il boa di piume di {to} ha un nick suo, e pure l'op",
    "{to} toglie il grigio dalle giornate, e anche dal terminale",
    "Arcobaleno doppio sopra casa di {to}. I meteorologi: «lì è normale»",
    "Allerta meteo arcobaleno: in arrivo {to}, con raffiche di coriandoli",
    "Protezione Civile: glitter in aumento, {to} è in zona",
    "Sul modulo, alla voce «colore preferito», {to} ha scritto: sì",
    "Pantone chiede a {to} il colore dell'anno. {to} ne manda sette",
    "{to} divide il bucato così: arcobaleno chiaro, arcobaleno scuro",
    "Love is love. {to} lo dice meglio, e con la coreografia",
    "Qualcuno ha prestato un pennarello a {to}. Adesso il canale è tutto a colori",
    "{to} a Muccassassina non fa la fila. È la fila che segue {to}",
    "A Torre del Lago hanno intitolato un ombrellone a {to}",
    "Gallipoli, Torre del Lago, Mykonos: tre cartoline, un solo mittente, {to}",
    "A Mykonos il vento si è fermato un minuto. Passava {to}",
    "Il gatto di {to} ha il collare arcobaleno e si crede Cher",
    "{to} apre la finestra e i passeri cantano I Will Survive a quattro voci",
    "Il citofono di {to} suona It's Raining Men",
    "Il meteo dice It's Raining Men. {to} esce senza ombrello",
    "La suoneria di {to} è Rumore. Quella della Carrà, non il condominio",
    "Il karaoke chiude quando {to} restituisce il microfono. Quindi non chiude",
    "{to} canta Maledetta primavera con la mano tesa verso il lampadario",
    "Wanda Osiris scendeva le scale tirando rose. {to} tira glitter",
    "Sanremo, quinta serata: {to} scende la scalinata e vince senza cantare",
    "I fiori di Sanremo quest'anno sono tutti per {to}. Anche il palco",
    "Il Festival ha sette superospiti: è {to}, in sette costumi",
    "{to} cambia costume tre volte durante un solo /whois",
    "Il mantello di {to} entra nella stanza cinque minuti dopo {to}",
    "{to} ha un costume diverso per ogni netsplit",
    "{to} al supermercato: il neon fa da stroboscopio e la cassiera fa il coro",
    "Nell'ufficio di {to} il venerdì è casual: solo mezze paillettes",
    "{to} ha messo le paillettes al server. Giura che adesso va più veloce",
    "Il rack di {to} ha i led arcobaleno. Uptime: favoloso",
    "I cavi di rete di {to} sono di sei colori, in ordine di bandiera",
    "Nella fibra di {to} passa un arcobaleno intero, e in upload",
    "Arancio, verde, blu, marrone: {to} crimpa i cavi e intanto sfila",
    "{to} compila con -O3 -ffabulous",
    "Errore 418: {to} è una teiera. Coi glitter",
    "Core dumped: dal core di {to} sono usciti solo coriandoli",
    "sudo make me fabulous. {to}: «già fatto»",
    "Il kernel di {to} va in panico solo se finisce la musica",
    "{to} fa il backup dei glitter: tre copie, due supporti, una a Mykonos",
    "La NASA fotografa un arcobaleno nello spazio. In basso a destra saluta {to}",
    "{to} è patrimonio Unesco, categoria luccicanza",
    "Gli unicorni da piccoli hanno il poster di {to} in camera",
    "Un unicorno su due consiglia {to}. L'altro è geloso",
    "{to} soffia sulla torta e dalle candeline esce un arcobaleno",
    "La nonna fa a {to} la coperta all'uncinetto: sei colori e tanto amore",
    "Somewhere over the rainbow c'è {to} che tiene il posto a tutti",
    "Dorothy segue la strada dorata. {to} l'ha ridipinta stanotte",
    "Le scarpette rosse di Dorothy stavano meglio a {to}",
    "{to} batte i tacchi tre volte e arriva in discoteca",
    "Lucio Dalla l'aveva detto: l'anno che verrà lo organizza {to}, coi carri",
    "Renato Zero cede a {to} una tutina del '79. Con tutto lo strascico",
    "La Statua della Libertà ha chiesto a {to} dove ha preso la corona",
    "{to} mette la fine alla discussione con una giravolta",
]

# The one line a JOIN burst gets instead of a disagio each (mass joins,
# splits or botnets get a cap and one line first). Nobody is named: the line
# is for the crowd. Not a command, so not in POOLS. `{bot}` = LOVE_NICK.
TROPPO_DISAGIO = [
    "troppo disagio tutto insieme, {bot} si rifiuta",
    "entrate in troppi: il disagio si serve uno alla volta, ripassate",
    "{bot} vede arrivare una folla e chiude il portone del disagio",
    "il disagio all'ingrosso non lo facciamo, solo al dettaglio",
    "troppa gente, troppo disagio: {bot} si chiude in dispensa",
    "{bot} conta le teste, perde il conto e si rifiuta di disagiare",
    "tutti dentro insieme? il disagio non basta per tutti, tornate piu' tardi",
]

# command -> phrase pool. All of them share the target rule and the cooldown.
POOLS = {"love": PHRASES, "slap": SLAP_PHRASES, "pernacchio": PERNACCHIO_PHRASES,
         "sculaccia": SCULACCIA_PHRASES,
         "doccia": DOCCIA_PHRASES, "sessua": SESSUA_PHRASES,
         "prot": PROT_PHRASES,
         "vomito": VOMITO_PHRASES,
         "disagio": DISAGIO_PHRASES, "gay": GAY_PHRASES}
# Commands that a bare call aims at the caller (with !disagio the target is
# whoever sends the command). Everything else stays silent when bare.
SELF_TARGET = {"disagio", "presepe", "gay"}
# alias -> command: people type the feminine.
ALIASES = {"pernacchia": "pernacchio", "prrr": "pernacchio",
           "sessualizza": "sessua",
           "scorreggia": "prot", "praaat": "prot", "peto": "prot", "brap": "prot",
           "vomita": "vomito"}

PRIVMSG_PAT = re.compile(
    r'< :(?P<nick>[^!@\s]+)!\S+\s+PRIVMSG\s+(?P<chan>#\S+)\s+:(?P<text>.*?)$')
# `!love` then whitespace or end: `!lovely` is not the command. Only the first
# word is the target, like the old bot ("!love inverno nucleare" -> inverno).
CMD_PAT = re.compile(
    r'^\s*!(?P<cmd>' + '|'.join([*POOLS, *ALIASES, "presepe"]) + r')(?:\s+(?P<to>\S+).*)?\s*$', re.I)
# mIRC colour codes carry their parameters as plain digits: stripping the
# \x03 byte alone turns `!sessua ^C4,20^C13,37` into the nick «4,2013,37»
# Eat the numbers with the byte, and the
# hex form of \x04 too, before the generic control strip.
COLOR = re.compile(r'\x03(?:\d{1,2}(?:,\d{1,2})?)?|\x04(?:[0-9a-fA-F]{6}(?:,[0-9a-fA-F]{6})?)?')
CTRL = re.compile(r'[\x00-\x1f\x7f]')
# Both shapes reach bot.log: `JOIN #chan` and `JOIN :#chan`.
JOIN_PAT = re.compile(r'^\S+ < :(?P<nick>[^!@\s]+)!\S+ JOIN :?(?P<chan>#[^\s,]+)')
# A netsplit QUIT names the two servers (`QUIT :hub.example.net
# leaf.example.net`): whoever leaves that way comes back in the netjoin.
SPLIT_PAT = re.compile(r'^\S+ < :(?P<nick>[^!@\s]+)!\S+ QUIT :\S+\.\S+ \S+\.\S+\s*$')


def same_nick(nick, base):
    """`nick` is `base` or `base` with a collision suffix: bot.py takes
    `Nick-NNN` on a 433 (`Bot` becomes `Bot-991`), clients add `_`, `` ` ``
    or digits."""
    return re.fullmatch(re.escape(base) + r'(?:-\d+|[_`^]*\d*)', nick, re.I) is not None


def expire(d, now, ttl):
    """Drop the entries of `d` (key -> time) older than `ttl`, once it grows."""
    if len(d) > 512:
        for k in [k for k, t in d.items() if now - t >= ttl]:
            del d[k]


def parse(text):
    """`!<cmd> <who> [...]` -> (cmd, who), or None (not a command, or bare).
    A bare SELF_TARGET command -> (cmd, None): the caller is the target."""
    m = CMD_PAT.match(text)
    if not m:
        return None
    cmd = m.group("cmd").lower()
    cmd = ALIASES.get(cmd, cmd)
    to = CTRL.sub("", COLOR.sub("", m.group("to") or ""))[:TARGET_MAX]
    if to:
        return cmd, to
    return (cmd, None) if cmd in SELF_TARGET else None


def target_of(text):
    """`!love <who> [...]` -> who, or None (not the command, or bare)."""
    p = parse(text)
    return p[1] if p else None


def render(phrase, frm, to):
    # str.format substitutes values without re-parsing them, so a `{` in a
    # nick is printed as-is.
    # Nicks in bold; the bot's own name, plain.
    return phrase.format(**{"from": f"\x02{frm}\x02", "to": f"\x02{to}\x02",
                            "bot": BOT_NICK})


# The six stripes of the flag as mIRC colours, always two digits: a digit of
# the text after a one-digit code would be read as part of it.
STRIPES = ("04", "07", "08", "09", "12", "06")
STRIPE_LETTERS = 2                     # one colour every two letters


def rainbow(phrase, to):
    """`phrase` in the colours of the flag, a stripe every STRIPE_LETTERS
    letters. A nick is never cut by a colour code, or its owner's client
    would not see it: one stripe for the whole of it, in bold."""
    out, stripes, left = [], itertools.cycle(STRIPES), 0
    for part in re.split(r'(\{to\})', phrase.replace("{bot}", BOT_NICK)):
        if part == "{to}":
            out.append(f"\x03{next(stripes)}\x02{to}\x02")
            left = 0
            continue
        for c in part:
            if c != " ":
                if not left:
                    out.append(f"\x03{next(stripes)}")
                    left = STRIPE_LETTERS
                left -= 1
            out.append(c)
    return "".join(out) + "\x0f"


def compose(cmd, phrase, frm, to):
    """The line of `cmd` as the channel reads it."""
    return rainbow(phrase, to) if cmd == "gay" else render(phrase, frm, to)


def pick(rng, last=None, pool=PHRASES):
    """A random phrase, never the one said last in that channel."""
    while True:
        p = rng.choice(pool)
        if p != last or len(pool) == 1:
            return p


def deal(rng, pool, said, last=None):
    """A line of `pool` not in `said` (and add it): no phrase comes back until
    the whole pool has been said (the uniform draw repeated a line of 20
    twice in four tries). A new round never opens with the last line.

    The round is the set of lines said, not a shuffled list, so it can live
    on disk and survive a pool edit: a new line is simply not said yet."""
    left = [p for p in pool if p not in said]
    if not left:
        said.clear()
        left = [p for p in pool if p != last] or list(pool)
    p = rng.choice(left)
    said.add(p)
    return p


def wire(text):
    """(verb, text) as the FIFO gets it. A `/me ` phrase (the !slap pool)
    goes out as a CTCP ACTION, like a real slap."""
    if text.startswith("/me "):
        return "ACT", text[4:]
    return "SAY", text


def params(chan, text):
    """What the ircd sees after the command word, for its flood clock."""
    verb, text = wire(text)
    if verb == "ACT":
        text = f"\x01ACTION {text}\x01"
    return f"{chan} :{text}"


def say(chan, text):
    """One line to the bot FIFO. Non-blocking open: no reader means ENXIO and a
    skipped line, not a daemon wedged forever on a dead bot."""
    if not FIFO:
        return
    try:
        fd = os.open(FIFO, os.O_WRONLY | os.O_NONBLOCK)
    except OSError:
        return
    try:
        # SAY:love — origin tag, log-only; see bot.py process_cmd.
        verb, text = wire(text)
        os.write(fd, f"{verb}:love {chan} {text}\n".encode())
    except OSError:
        pass
    finally:
        os.close(fd)


class Love:
    """The per-channel memory: last line time, last phrase, one round per
    command. Rounds and last phrases go to `state` when set: a RAM-only deck
    reshuffled at a host reboot and four lines came back the same morning."""

    def __init__(self, rng=None, cooldown=COOLDOWN_SEC, chans=None, skip=None,
                 only=None, state=STATE, onjoin=None, join_skip=None,
                 join_every=JOIN_EVERY, presepe_cooldown=PRESEPE_COOLDOWN,
                 presepe_spare=PRESEPE_SPARE):
        self.rng = rng or random.Random()
        self.cooldown = cooldown
        self.chans = CHANNELS if chans is None else chans
        self.skip = SKIP if skip is None else skip
        self.only = ONLY if only is None else only
        self.onjoin = ONJOIN if onjoin is None else onjoin
        self.join_skip = JOIN_SKIP if join_skip is None else join_skip
        self.join_every = join_every
        # !presepe, RAM only: per channel the last scene, and whether the
        # «come back later» line was already said since.
        self.presepe_cooldown = presepe_cooldown
        self.presepe_spare = list(presepe_spare)
        self.presepe_at, self.presepe_told = {}, set()
        # On-join anti-flood, RAM only: per channel the recent JOINs, the
        # recent lines, the end of a burst's silence, the last «troppo», the
        # bot's own JOIN; per (channel, nick) the last line; per nick the
        # last netsplit QUIT.
        self.joins, self.welcomed = {}, {}
        self.quiet_until, self.troppo_at, self.arrived = {}, {}, {}
        self.join_last, self.split_at = {}, {}
        self.last_at = {}
        self.state = Path(state) if state else None
        self.said, self.last_phrase = {}, {}
        if self.state:
            try:
                d = json.loads(self.state.read_text())
                self.said = {k: set(v) for k, v in d["said"].items()}
                self.last_phrase = d["last"]
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass

    def save(self):
        if not self.state:
            return
        d = {"said": {k: sorted(v) for k, v in self.said.items()},
             "last": self.last_phrase}
        tmp = self.state.with_name(self.state.name + ".tmp")
        try:
            tmp.write_text(json.dumps(d, ensure_ascii=False))
            tmp.replace(self.state)
        except OSError:
            pass  # a full disk costs the round, never the line

    def handle(self, line, now=None):
        """A bot.log line -> (chan, text) to say, or None."""
        m = PRIVMSG_PAT.search(line)
        if not m:
            return self.arrival(line, now)
        chan = m.group("chan")
        if chan.lower() not in self.chans:
            return None
        cmd = parse(m.group("text"))
        if not cmd:
            return None
        cmd, to = cmd
        if cmd in self.skip.get(chan.lower(), ()):
            return None
        if cmd in self.only and chan.lower() not in self.only[cmd]:
            return None
        frm = m.group("nick")
        if to is None or to.lower() == BOT_NICK.lower():
            to = frm
        key = chan.lower()
        now = time.time() if now is None else now
        if now - self.last_at.get(key, float("-inf")) < self.cooldown:
            return None
        if cmd == "presepe":
            if self.spared(frm):
                return None
            return self.presepe(chan, frm if self.spared(to) else to, now)
        said = self.said.setdefault(f"{key} {cmd}", set())
        phrase = deal(self.rng, POOLS[cmd], said, self.last_phrase.get(key))
        self.last_at[key] = now
        self.last_phrase[key] = phrase
        self.save()
        return chan, compose(cmd, phrase, frm, to)

    def spared(self, nick):
        return any(same_nick(nick, base) for base in self.presepe_spare)

    def presepe(self, chan, to, now):
        """(chan, [the scene's lines + the greeting]), or the one line of
        a closed presepe, or None."""
        key = chan.lower()
        wait = self.presepe_at.get(key, float("-inf")) + self.presepe_cooldown - now
        if wait > 0:
            if key in self.presepe_told:
                return None
            self.presepe_told.add(key)
            self.last_at[key] = now
            return chan, presepe.chiuso(self.rng, wait)
        self.presepe_at[key] = now
        self.presepe_told.discard(key)
        self.last_at[key] = now
        deck = f"{key} presepe"
        said = self.said.setdefault(deck, set())
        greeting = deal(self.rng, presepe.AUGURI, said, self.last_phrase.get(deck))
        self.last_phrase[deck] = greeting
        self.save()
        lines = presepe.scene(random.Random(self.rng.random()))
        return chan, lines + [presepe.greeting(greeting, to)]

    def arrival(self, line, now=None):
        """A JOIN in a LOVE_ONJOIN channel -> (chan, a disagio aimed at whoever
        joined), or the one «troppo disagio» of a burst, or None."""
        never = float("-inf")
        now = time.time() if now is None else now
        m = SPLIT_PAT.match(line)
        if m:
            self.split_at[m.group("nick").lower()] = now
            expire(self.split_at, now, self.join_every)
            return None
        m = JOIN_PAT.match(line)
        if not m:
            return None
        chan, nick = m.group("chan"), m.group("nick")
        key = chan.lower()
        if (key not in self.onjoin or key not in self.chans
                or "disagio" in self.skip.get(key, ())
                or ("disagio" in self.only and key not in self.only["disagio"])):
            return None
        joins = self.joins[key] = [
            t for t in self.joins.get(key, ()) if now - t < BURST_SEC] + [now]
        if same_nick(nick, BOT_NICK):
            self.arrived[key] = now
            return None
        if len(joins) > BURST_JOINS:
            # A split or a botnet: one line for the crowd, then silence. A
            # burst inside the silence stretches it and says nothing.
            quiet = now < self.quiet_until.get(key, never)
            self.quiet_until[key] = now + BURST_QUIET_SEC
            if quiet or now - self.troppo_at.get(key, never) < TROPPO_EVERY:
                return None
            self.troppo_at[key] = now
            # The 2 s cooldown does not hold it back: a netjoin lands in one
            # second, the first joiner's line would swallow it every time.
            said = self.said.setdefault(f"{key} troppo", set())
            phrase = deal(self.rng, TROPPO_DISAGIO, said,
                          self.last_phrase.get(f"{key} troppo"))
            self.last_phrase[f"{key} troppo"] = phrase
            self.last_at[key] = now
            self.save()
            return chan, phrase.format(bot=BOT_NICK)
        who = nick.lower()
        if (now < self.quiet_until.get(key, never)
                or any(same_nick(nick, s) for s in self.join_skip)
                or now - self.arrived.get(key, never) < SETTLE_SEC
                or now - self.split_at.get(who, never) < self.join_every
                or now - self.join_last.get((key, who), never) < self.join_every):
            return None
        welcomed = self.welcomed[key] = [
            t for t in self.welcomed.get(key, ()) if now - t < JOIN_RATE_SEC]
        if len(welcomed) >= JOIN_RATE:
            return None
        if now - self.last_at.get(key, never) < self.cooldown:
            return None
        said = self.said.setdefault(f"{key} disagio", set())
        phrase = deal(self.rng, POOLS["disagio"], said, self.last_phrase.get(key))
        self.last_at[key] = now
        self.last_phrase[key] = phrase
        welcomed.append(now)
        self.join_last[(key, who)] = now
        expire(self.join_last, now, self.join_every)
        self.save()
        return chan, render(phrase, nick, nick)


def speaker(lines, pacer):
    """Drain the queue into the FIFO, each line when the ircd will parse it
    on arrival. One queue for every command, so a line never overtakes the
    scene it would cut in half."""
    while True:
        chan, text = lines.get()
        pacer.wait(params(chan, text))
        say(chan, text)


def daemon():
    if not LOG:
        sys.exit("LOVE_LOG is required")
    if FIFO is None:
        sys.exit("LOVE_FIFO is required ('' to stay mute)")
    if not CHANNELS:
        sys.exit("LOVE_CHANS is required")
    love = Love()
    pacer = ircpace.Pacer("love")
    lines = queue.Queue()
    threading.Thread(target=speaker, args=(lines, pacer), daemon=True).start()
    p = subprocess.Popen(["tail", "-F", "-n", "0", LOG],
                         stdout=subprocess.PIPE, text=True, errors="replace")
    for line in p.stdout:
        pacer.observe(line)
        out = love.handle(line)
        if out:
            chan, text = out
            for t in [text] if isinstance(text, str) else text:
                lines.put((chan, t))


def main():
    argv = sys.argv[1:]
    if argv[:1] == ["--once"] and len(argv) in (3, 4):
        cmd = argv[3].lower() if len(argv) == 4 else "love"
        print(compose(cmd, pick(random.Random(), pool=POOLS[cmd]), argv[1], argv[2]))
        return 0
    daemon()
    return 0


if __name__ == "__main__":
    sys.exit(main())
