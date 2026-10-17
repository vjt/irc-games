#!/usr/bin/env python3
"""suore — caccia alle suore, il DuckHunt di rex con un'altra fauna.

Ordine di vjt (#example 2026-09-06 02:06): «prendi dal log di #example su efnet il
comportamento del bot "rex" e ricostruisci il gioco delle papere con le stesse
semantiche. fai un nuovo sidecar e però accetti anche !bang e !bef oltre a
.bang e .bef. i messaggi in italiano, abilitalo solo su #example». Emendamento
alle 02:10, su proposta di peluche: «SI SI LA SUORA» / «SI SI SUORE».

La spec completa, con le righe di rex verbatim da cui è misurata ogni
semantica, sta in docs/suore_spec.md. Qui il riassunto operativo:

  * Ogni tanto compare una suora: una riga di arte ASCII con testa e richiamo
    variabili e spazi a larghezza zero piazzati a caso dentro. Gli U+200B non
    sono decorazione: rompono il copia-incolla, che è il modo in cui un umano
    baro rimanderebbe la riga per fingere di aver visto la suora.
  * La suora NON scappa. È la differenza fra rex e il DuckHunt di Rizon che
    vjt ha tenuto a segnalare (#example 01:56): «rex aspetta», e il tempo
    annunciato è tutto il tempo passato dalla comparsa (misurate uccisioni a
    923 secondi).
  * `.bang` / `!bang` spara, `.bef` / `!bef` fa amicizia. Il primo che arriva
    si prende la suora; chi arriva dopo trova il canale vuoto. `.take` /
    `!take` raccoglie l'RPG trovato per terra (vedi `find_rpg()`).
  * Sparare o fare amicizia può fallire: fucile inceppato, suora schizzinosa.
    Il fallimento NON consuma la suora e costa 7 secondi di penalità, durante
    i quali i tentativi di quel nick sono ignorati IN SILENZIO — misurato su
    rex, ed è la scelta giusta comunque: rispondere a ogni tentativo dentro la
    penalità trasformerebbe il gioco in un flood.

Stessa forma degli altri sidecar (next_counter.py, cena_counter.py): tail del
bot.log, match dei PRIVMSG in canale, stato su json, risposte scritte sulla
FIFO del bot. `bot.py` NON viene toccato.

Nello stato finisce SOLO il nick. Mai host, mai ident, mai IP.

MULTI-RETE E MULTI-CANALE (refactor, ordine di vjt #example 2026-09-09 23:34:
«rendilo multi rete e multi canale»). Un solo processo copre N reti × N canali:

  * ogni RETE è una coppia log+FIFO, cioè un `bot.py` diverso. Il daemon tiene
    un `tail -F` per rete e risponde sulla FIFO da cui è arrivato il colpo —
    leggere i colpi di una rete e rispondere su un'altra era il modo più facile
    di sbagliare, e ora non è più esprimibile;
  * ogni CANALE ha la SUA suora e il SUO timer. Prima erano globali e `spawn()`
    sceglieva `sorted(CHANS)[0]`: i canali oltre il primo non vedevano mai una
    comparsa e prendevano solo `.bang` a vuoto. Il workaround era un processo
    per canale (tre unit systemd per tre canali);
  * la chiave di tutto — punteggi, suora, timer, penalità — è lo SCOPE
    `rete/canale`. Due `#example` su due reti sono due partite fra due gruppi di
    persone diversi, e i punteggi non si mescolano.

CLI:
  suore.py                 esegue il daemon
  suore.py list            stampa le classifiche di tutti gli scope e esce
  suore.py spawn [scope]   forza una comparsa subito (per provarlo a mano)
  suore.py scopes          stampa la configurazione risolta e esce

Env:
  SUORE_NETS    reti e canali, la forma nuova. Record separati da ';':
                  nome|path/bot.log|path/bot.send|#chan[:min-max],#chan2[:min-max]
                Il `min-max` è in minuti e vale per quel canale; se manca valgono
                SUORE_MIN_MIN/SUORE_MAX_MIN. FIFO vuota = muto (prova a secco).
                Esempio:
                  azzurra|/opt/x/bot.log|/opt/x/bot.send|#example:90-240,#example:60-180;
                  ircnet|/opt/x/bot.ircnet.log|/opt/x/bot.ircnet.send|#example
  SUORE_NET     nome della rete nella forma vecchia (default 'azzurra'). È anche
                la rete a cui load() attribuisce uno stato in formato vecchio
  SUORE_CHANS   forma vecchia: canali di quella rete, separati da virgola
  SUORE_LOG     forma vecchia: bot.log da seguire (default bot.log, cioè Azzurra)
  SUORE_FIFO    forma vecchia: FIFO del bot ('' = muto)
  SUORE_STATE   path dello stato json
  SUORE_EVENTS  path del log eventi NDJSON append-only ('' = non scriverlo)
  SUORE_MIN_MIN minuti minimi fra due comparse (default 45)
  SUORE_MAX_MIN minuti massimi fra due comparse (default 180)
  SUORE_JAM     probabilità di inceppamento del fucile (default 0.15)
  SUORE_NOPE    probabilità di rifiuto della suora (default 0.30)
"""
import json, os, random, re, select, subprocess, sys, time
from pathlib import Path

import suore_events
import suore_stats

# La casa del gioco: dove stanno stato e default. Era hardcoded sul checkout del
# bot su questo Pi; ora il codice vive in un repo suo (irc-games) e gira in una
# jail su host, quindi il default è la directory del file e SUORE_HOME la sposta.
REPO = Path(os.environ.get("SUORE_HOME", os.path.dirname(os.path.abspath(__file__))))

STATE = Path(os.environ.get("SUORE_STATE", str(REPO / "suore_state.json")))

# Log eventi: una riga NDJSON per ogni comparsa risolta, accanto allo stato.
# Serve a non precludersi le statistiche a fette di tempo (richiesta di peluche,
# #example 2026-09-10, via di vjt: «ok ad avere un altro state file per i
# timestamp se serve»): i contatori aggregati sono una porta a senso unico, una
# volta che il colpo finisce dentro `kills` l'anno, il canale e il tempo di
# reazione non si riprendono piu'.
#
# NON viene mai riletto dal gioco: le classifiche continuano a uscire da STATE,
# quindi un log troncato o corrotto non puo' rompere una partita. Metterlo a ''
# lo spegne.
_events_default = str(Path(STATE).with_name("suore_events.ndjson"))
_events_env = os.environ.get("SUORE_EVENTS", _events_default)
EVENTS = _events_env or None

# Statistiche derivate, per la pagina web (ordine di vjt, #example 2026-09-10:
# «Convento dovrebbe tenere aggiornati i dati, che vengon poi pubblicati sul
# json consumato dalla webpage»). Riscritto per intero a ogni comparsa risolta:
# a un colpo ogni tanti minuti e poche migliaia di righe di storico costa meno
# di quanto costerebbe tenere aggiornati dei contatori incrementali e poi
# scoprire che sono andati a puttane. '' lo spegne.
_stats_default = str(Path(STATE).with_name("suore_stats.json"))
_stats_env = os.environ.get("SUORE_STATS", _stats_default)
STATS = _stats_env or None

MIN_GAP = float(os.environ.get("SUORE_MIN_MIN", "45")) * 60
MAX_GAP = float(os.environ.get("SUORE_MAX_MIN", "180")) * 60
P_JAM = float(os.environ.get("SUORE_JAM", "0.15"))
P_NOPE = float(os.environ.get("SUORE_NOPE", "0.30"))


class Net:
    """Una rete: il log da cui arrivano i colpi, la FIFO su cui si risponde, e i
    canali abilitati con la loro cadenza.

    Log e FIFO devono essere quelli dello STESSO `bot.py`. Tenerli in un oggetto
    solo, invece che in due variabili globali indipendenti, è metà del punto del
    refactor: prima erano due env separate e puntarne una al bot sbagliato non
    dava errore, dava un sidecar che leggeva i colpi di una rete e rispondeva
    su un'altra."""

    def __init__(self, name, log, fifo, chans):
        self.name = name
        self.log = log
        self.fifo = fifo
        self.chans = chans          # {'#chan': (min_gap, max_gap)} in secondi

    def scope(self, chan):
        return f"{self.name}/{chan}"

    def __repr__(self):
        return f"<Net {self.name} {sorted(self.chans)}>"


def _parse_chan(spec):
    """`#chan` oppure `#chan:90-240` (minuti). Torna (nome, (min, max))."""
    chan, _, gaps = spec.strip().partition(":")
    chan = chan.strip().lower()
    if not gaps.strip():
        return chan, (MIN_GAP, MAX_GAP)
    lo, _, hi = gaps.partition("-")
    return chan, (float(lo) * 60, float(hi) * 60)


def load_nets():
    """SUORE_NETS se c'è, altrimenti la forma vecchia a rete singola.

    La retrocompatibilità non è cortesia: le tre unit che girano adesso
    (#example, #example, #example) sono scritte nella forma vecchia e devono
    continuare a partire mentre il deployment nuovo viene provato."""
    raw = os.environ.get("SUORE_NETS", "").strip()
    if not raw:
        chans = dict(_parse_chan(c) for c in
                     os.environ.get("SUORE_CHANS", "#example").split(",") if c.strip())
        return [Net(os.environ.get("SUORE_NET", "azzurra"),
                    os.environ.get("SUORE_LOG", str(REPO / "bot.log")),
                    os.environ.get("SUORE_FIFO", str(REPO / "bot.send")),
                    chans)]
    nets = []
    for record in raw.split(";"):
        record = record.strip()
        if not record:
            continue
        parts = record.split("|")
        if len(parts) != 4:
            raise SystemExit(f"suore: record malformato in SUORE_NETS: {record!r} "
                             "— serve nome|log|fifo|canali")
        name, log, fifo, chanspec = (p.strip() for p in parts)
        chans = dict(_parse_chan(c) for c in chanspec.split(",") if c.strip())
        if not chans:
            raise SystemExit(f"suore: la rete {name!r} non ha canali")
        nets.append(Net(name, log, fifo, chans))
    return nets


NETS = load_nets()
# Scope -> (Net, canale). È l'indice su cui gira tutto il resto: il gioco
# ragiona per scope e non per canale, così due `#example` su due reti restano
# due partite distinte.
SCOPES = {net.scope(chan): (net, chan) for net in NETS for chan in net.chans}
# Il nome della rete a cui attribuire uno stato salvato nel formato vecchio,
# che i canali li teneva nudi (`#example`) perché di rete ce n'era una sola.
LEGACY_NET = os.environ.get("SUORE_NET", NETS[0].name)

# Penalità dopo un fallimento, in secondi. Il numero è di rex e compare nel
# testo del messaggio: cambiarlo qui senza cambiarlo là sarebbe una bugia.
PENALTY = 7

# Ban dal gioco: `nick canonico -> epoch di scadenza`. Sta qui e non nello
# stato perche' e' una decisione, non un contatore: lo stato si puo' perdere,
# la decisione no (ordine di vjt, #example 2026-09-09 02:27: «bannalo dal gioco
# per 72 ore e diglielo. ban in config»).
#
# player: beccato con lo script. Su ordine di vjt ho postato a mano su
# #example (02:26:16) una riga di comparsa identica a quella del sidecar ma
# scritta da me — il gioco non ha mai visto nessuna suora. Cinque secondi dopo
# e' arrivato il suo `.bef`, poi `!bang`, contro una suora inesistente.
#
# 2026-09-10 09:15 UTC: allungato a 72h da adesso su ordine di vjt (#example
# 11:14 Rome, «allunga il ban di player a 72h da adesso, sta ancora
# scriptando»).
#
# `player` NON va bannato, e non e' una svista: vjt (#example 11:18) dice che
# quello e' il suo client grappa, dove non scripta. Quindi la separazione dei
# nick, che per la classifica e' un difetto, qui e' esattamente cio' che serve:
# `canon()` deve continuare a NON normalizzare l'underscore, o il ban del
# client scriptato si porterebbe dietro anche l'altro.
# 2026-09-11 23:23 Rome: stessa trappola, secondo pesce. Su ordine di vjt
# (#example 23:21 «spara una suora finta da convento ora», poi «su example / da
# convento / scrivi sulla sua fifo») ho emesso a mano su #example una riga di
# comparsa generata da `spawn_line()` — formato e ZWSP identici, ma il gioco
# non ha mai creato nessuna suora. Un secondo dopo, `t` (tsk, rinominato da
# `tsk` alle 21:39) ha tirato `!bang`. Ban 96h + punto e record tolti, ordine
# di vjt #example 23:24 («togli il punto a t e bannalo per 96 ore», «leva il
# record»).
#
# 2026-09-11 23:38 Rome: vjt estende il ban anche a `tsk` («anche tsk va
# bannato», «che e' lo stesso client»). `canon()` non unisce i due nick, quindi
# il secondo va scritto a mano qui: stessa scadenza di `t`, e via anche i suoi
# due eventi su `azzurra/#example` (la presa da 1.043s e il 109s backfillato) piu'
# la riga in `scores`. Il nick di una lettera pero' e' di chiunque lo prenda per
# primo — se un altro ci finisce dentro, il ban e' sul NICK, non sulla persona.
BANS = {
    "player": 1789290917,   # fino al 2026-09-13 09:15 UTC (11:15 Rome)
    "t": 1789507514,          # fino al 2026-09-15 21:25 UTC (23:25 Rome)
    "tsk": 1789507514,        # stesso client di `t`, stessa scadenza
    # 2026-09-27 22:51 Rome, vjt #example: «banna vertex dallo sparasuore su
    # ircnet», «e levagli i punti». Nessuna scadenza data: per sempre. Tolti
    # anche la riga in `scores` di ircnet/#example e i suoi due `.bef`.
    "vertex": float("inf"),
}

ZWSP = "​"

# Le teste, come rex le varia a ogni comparsa. La croce è la suora.
HEADS = ["†", "✝", "☨", "†", "✞"]
CALLS = ["AVE MARIA!", "ave maria!", "ORA PRO NOBIS!", "SANTA SUBITO!", "SIA LODATO!"]

# La suora dorata. NON è di rex: nel log di #example non compare mai, e la spec
# lo dice. È un'aggiunta chiesta da peluche e approvata da vjt (#example
# 2026-09-06 02:21-02:22, «ma si dai»). Regge più di un colpo: ogni tentativo
# riuscito le toglie una vita, e solo l'ultimo la conta come presa. Vale sia
# per il fucile che per l'amicizia — altrimenti `.bef` sarebbe la scorciatoia
# che azzera il senso di averla messa.
P_GOLDEN = float(os.environ.get("SUORE_GOLDEN", "0.08"))
GOLDEN_HP = (3, 6)
GOLDEN_HEADS = ["☩", "✠", "✟"]
GOLDEN_CALLS = ["AVE MARIA GRATIA PLENA!", "ALLELUIA!", "GLORIA IN EXCELSIS!"]

# La coda di fondo. In rex erano `・゜゜・。。・゜ ゜`, cioè l'acqua dello stagno
# sotto le papere: sotto una suora non ha senso, segnalato da peluche (#example
# 2026-09-06 14:10). Al suo posto i grani del rosario che le pendono davanti.
TRAIL = "◦◦•◦◦•◦◦"


def sprinkle(s, n=3):
    """Infila n spazi a larghezza zero in posizioni casuali.

    Non è un vezzo: è il motivo per cui la riga di rex non si può copiare e
    rimandare per finta. Le posizioni sono interne (mai in testa o in coda),
    così la riga resta identica all'occhio."""
    out = list(s)
    for _ in range(n):
        if len(out) < 2:
            break
        out.insert(random.randrange(1, len(out)), ZWSP)
    return "".join(out)


def spawn_line(golden=False):
    trail = sprinkle(TRAIL, n=6)
    if golden:
        head, call = random.choice(GOLDEN_HEADS), random.choice(GOLDEN_CALLS)
        # SOLO grassetto, niente colore: ordine di vjt (#example 02:22
        # «togliamo il colore»), e comunque misurato che non passerebbe —
        # `MODE #example` risponde `+tnrcCl`, e quel `c` fa cadere le righe
        # colorate. Il `\x0F` finale chiude, o il grassetto cola nello
        # scrollback di chi legge.
        body = sprinkle(f"{trail}\\_{head}< {call}", n=random.randint(2, 4))
        return f"\x02{body}\x0F"
    head = random.choice(HEADS)
    call = random.choice(CALLS)
    return sprinkle(f"{trail}\\_{head}< {call}", n=random.randint(2, 4))


# NON ancorata a inizio riga: in bot.log ogni riga porta davanti l'orario e il
# marcatore di direzione (`02:15:43 < :vjt!...`). Un `^:` qui non matcherebbe
# mai — costato una comparsa sprecata su #example alla prima prova.
PRIVMSG_PAT = re.compile(
    r':(?P<nick>[^!\s]+)!\S+\s+'
    r'PRIVMSG\s+(?P<chan>#\S+)\s+:(?P<text>.*?)$',
)

# `.bang` / `!bang` / `.bef` / `!bef`, e le statistiche. Niente argomenti:
# rex non ne accetta, e un argomento è quasi sempre un typo di qualcun altro.
#
# L'eccezione è `classifica`, che il canale condivide con l'impiccato: due
# sidecar rispondevano allo stesso `!classifica` e sembrava una classifica
# mischiata (morph, #example 20:16). Schema deciso da vjt: nudo rispondono
# tutti, con l'argomento risponde solo il gioco nominato. Nessun sidecar sa
# degli altri, quindi ognuno riconosce solo il PROPRIO nome e tace sugli
# altri — coordinamento zero, che è l'unica cosa che regge a processi separati.
# La coda dopo il comando si ignora, non fa cadere la riga (ordine di vjt in DM
# 2026-09-09 16:59: «va bene accettare .bang qualsiasi cose»). L'ancora a fine
# riga di prima faceva sparire in silenzio ogni `.bang suora di merda`: misurato
# su peluche (#example 12:07:22 con la coda, nessuna risposta; 12:07:27 nudo,
# risposta), e spiega anche i `!bef` di player e player finiti nel vuoto il 2/9.
# Il separatore resta obbligatorio: `.bangalore` non e' `.bang`.
# `chiesato` e' un alias di `chiestato`, non un comando nuovo: player ha chiesto
# di cambiare il nome (#example 2026-09-11 23:25) e vjt ha deciso «mettiamo
# alias» (23:30) — il vecchio continua a rispondere, chi l'ha nelle dita non
# resta a bocca asciutta. L'alias piu' lungo va PRIMA nell'alternanza: `re` non
# e' greedy fra i rami, e con `chiesato|chiestato` un `.chiestato` matcherebbe
# `chiesato` fermandosi alla `t`, che poi il separatore obbligatorio scarta.
# `pew` e `pewpew` sono alias di `bang` (vjt, #example 2026-09-17 11:10): stesso
# comando, normalizzato in ALIAS prima di arrivare a handle(), cosi' il resto
# del file continua a vedere solo `bang` e non c'e' un secondo ramo da tenere
# allineato. `pewpew` sta prima di `pew` nell'alternanza solo per leggibilita':
# il separatore obbligato fa gia' fallire `pew` su `.pewpew`.
CMD_PAT = re.compile(
    r'^\s*[.!](?P<cmd>bang|pewpew|pew|bef|take|suore|killers|chiestato|chiesato)'
    r'(?:\s.*)?$',
    re.IGNORECASE)
ALIAS = {"pew": "bang", "pewpew": "bang"}
CLASSIFICA_PAT = re.compile(
    r'^\s*[.!]\s*classifica(?:\s+(?P<game>\S+))?\s*$', re.IGNORECASE)
MY_GAME = ("suore", "suora", "sparasuore")
MEDAGLIE = ("🥇", "🥈", "🥉")


def empty():
    # Tutto è indicizzato per SCOPE (`rete/canale`), non per canale:
    #   scores      punteggi, l'unica cosa che non si può perdere
    #   nuns        la suora in giro in quello scope (None = nessuna)
    #   next_spawn  quando esce la prossima, per scope
    #   penalty     i 7 secondi dopo un fallimento, per scope e per nick
    #   last_taken  chi ha preso l'ultima e quando. Serve solo a dire di quanto
    #               sei arrivato tardi (RFE di player, #example 9/9 02:17, via di
    #               vjt in DM alle 16:59) — non è punteggio, perderlo non rompe.
    return {"scores": {}, "nuns": {}, "next_spawn": {}, "penalty": {},
            "last_taken": {}}


def migrate(data):
    """Stato del formato a canale nudo -> formato a scope.

    Il vecchio teneva UNA suora, UN timer e i punteggi per canale nudo, perché
    di rete ce n'era una sola per processo. Le chiavi `#chan` diventano
    `LEGACY_NET/#chan`; quelle che hanno già uno slash si lasciano stare, così
    la migrazione è idempotente e girare due volte non raddoppia il prefisso.

    Cosa NON si porta dietro, per scelta: il `next_spawn` globale (il daemon ne
    rifà uno per scope al primo giro, e un timer perso costa al massimo una
    comparsa) e le penalità (durano 7 secondi: migrarle è lavoro per niente).
    I punteggi invece si portano tutti — quelli sono la partita."""
    def rekey(d):
        return {(k if "/" in k else f"{LEGACY_NET}/{k}"): v for k, v in d.items()}

    if "nun" in data:                       # marcatore del formato vecchio
        nun = data.pop("nun")
        nuns = data.setdefault("nuns", {})
        if nun and nun.get("chan"):
            chan = nun["chan"]
            nuns[chan if "/" in chan else f"{LEGACY_NET}/{chan}"] = nun
    if not isinstance(data.get("next_spawn"), dict):
        data["next_spawn"] = {}
    if data.get("penalty") and not all(isinstance(v, dict)
                                       for v in data["penalty"].values()):
        data["penalty"] = {}
    data["scores"] = rekey(data.get("scores", {}))
    data["last_taken"] = rekey(data.get("last_taken", {}))
    data["nuns"] = rekey(data.get("nuns", {}))
    return data


def load():
    try:
        data = json.loads(STATE.read_text())
    except (OSError, ValueError):
        return empty()
    data = migrate(data)
    for k, v in empty().items():
        data.setdefault(k, v)
    return data


def save(data):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True))
    tmp.replace(STATE)


def canon(nick):
    return nick.strip().lower()


def score_for(data, scope, nick):
    chan_scores = data["scores"].setdefault(scope, {})
    return chan_scores.setdefault(canon(nick), {"kills": 0, "friends": 0, "nick": nick})


# Il podio si vede anche nel messaggio del singolo colpo, non solo su
# `.classifica` (ordine di vjt, #example 2026-09-10 13:13).
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def dorate(s, field):
    """Le dorate di UNA delle due partite. Lo stato tiene `golden` come totale
    e `golden_friends` a parte: le stese dorate sono la differenza."""
    amiche = s.get("golden_friends", 0)
    return amiche if field == "friends" else s.get("golden", 0) - amiche


def board(data, scope, field="kills"):
    """Una delle due classifiche, ordinata come la riga che la stampa: killer
    su `kills`, marpioni su `friends`, e l'altro campo come spareggio. Chi ha
    zero non c'è — sono due partite diverse, non due colonne della stessa.

    È la SOLA fonte d'ordinamento: `leaderboard()`, `marpioni()` e la coda del
    messaggio del colpo passano tutte di qui, o la posizione annunciata subito
    dopo il tiro non combacia con quella che si legge su `.classifica`."""
    other = "friends" if field == "kills" else "kills"
    scores = data["scores"].get(scope, {})
    rank = sorted(scores.values(), key=lambda s: (-s[field], -s[other], s["nick"]))
    return [s for s in rank if s[field]]


def above(data, scope, nick, field="kills"):
    """Chi sta STRETTAMENTE sopra `nick`, per canon. Chiamata prima e dopo il
    colpo, la differenza dei due insiemi è esattamente chi è stato scavalcato:
    non serve ricostruire l'ordine vecchio. Chi non è ancora in classifica non
    fa `break` e si ritrova sotto tutti, che è la verità."""
    me = canon(nick)
    out = []
    for s in board(data, scope, field):
        if canon(s["nick"]) == me:
            break
        out.append(s)
    return out


def join_nicks(nicks):
    if len(nicks) < 2:
        return "".join(nicks)
    return ", ".join(nicks[:-1]) + " e " + nicks[-1]


def standing(data, scope, nick, passed, field="kills"):
    """La coda del messaggio: medaglia se sei sul podio, posizione, e chi hai
    scavalcato con QUESTO colpo. Stringa vuota se non sei in classifica, così
    il chiamante la concatena senza controlli.

    `field` sceglie la classifica: il `.bang` scala i killer, il `.bef` i
    marpioni — ognuno vede la propria, mai quella dell'altro gioco."""
    me = canon(nick)
    rank = board(data, scope, field)
    pos = next((i + 1 for i, s in enumerate(rank) if canon(s["nick"]) == me), None)
    if pos is None:
        return ""
    medal = MEDALS.get(pos)
    out = f" {medal} {pos}º" if medal else f" {pos}º"
    if passed:
        out += f", supera {join_nicks([s['nick'] for s in passed])}"
    return out + "."


def say(net, chan, text):
    """Una riga sulla FIFO di QUELLA rete. Apertura non bloccante: senza lettore
    si prende ENXIO e si salta, invece di piantare il daemon su un bot morto.

    La FIFO arriva dall'oggetto Net, non da una globale: la risposta esce per
    forza dal bot da cui è arrivato il colpo."""
    if not net.fifo:
        return
    try:
        fd = os.open(net.fifo, os.O_WRONLY | os.O_NONBLOCK)
    except OSError:
        return
    try:
        # SAY:suore — tag di origine, solo per il log; vedi bot.py process_cmd.
        os.write(fd, f"SAY:suore {chan} {text}\n".encode())
    except OSError:
        pass
    finally:
        os.close(fd)


def plural(n, one, many):
    return one if n == 1 else many


SUBSECOND_WINDOW = 5.0   # sotto questa soglia il tempo esce con un decimo


def human_time(secs):
    """Il tempo di presa in forma leggibile. Ordine di peluche (#example
    2026-09-07 13:17-13:18), via di vjt («toca toca» / «fallo el mejor»):
    «i secondi non sono leggibili sopra i 60, e i millisecondi sono inutili».

    I millesimi erano il canone di rex (`you shot a duck in 4.417 seconds!`) e
    il tiebreak fra due che sparano subito, ma «i millisecondi sono inutili»
    non aveva eccezioni: peluche l'ha ribadito su #example il 2026-09-07 21:59
    («togli i millisecondi sotto al minuto», implicito nell'ordine di prima).
    Quindi via ovunque: interi sotto il minuto, h/m/s sopra.

    Ore e minuti a zero spariscono, come chiesto: mai un `0h` davanti.

    Un decimo torna sotto i 5 secondi, e solo li': peluche (#example 2026-09-17
    00:53) si e' lamentato del suo stesso ordine perche' un colpo mancato per
    0.4s stampava «0 secondi», via di vjt alle 00:56 («si metti i decimi di
    secondo»). Sopra la soglia resta tutto intero: i millesimi restano morti,
    qui si sta solo distinguendo lo zero dal quasi-zero."""
    if secs < SUBSECOND_WINDOW:
        return f"{secs:.1f} secondi"
    if round(secs) < 60:         # sull'intero: 59.6 e' gia' un minuto
        return f"{round(secs)} secondi"
    secs = int(round(secs))
    h, rest = divmod(secs, 3600)
    m, s = divmod(rest, 60)
    if h:
        return f"{h}h {m:02d}m {s:02d}s"
    return f"{m}m {s:02d}s"


BUCKET = 1800.0   # mezz'ora, la grana con cui si dice "la prossima quando"


def next_window(data, scope):
    """La finestra di mezz'ora in cui cade la prossima comparsa di UNO scope.

    Ordine di vjt (#example 2026-09-10 19:17): «piu o meno a scarti di mezz'ora
    quando arriva la prossima». Il «piu o meno» non e' pigrizia mia: in
    `next_spawn` c'e' il secondo esatto, e pubblicarlo nudo vuol dire regalare
    il cronometro a chi scripta — che e' esattamente la gente che l'honeypot
    esiste per beccare. Mezz'ora dice quando conviene stare in canale senza
    dire quando premere invio.

    Torna `None` in due casi diversi che il chiamante deve distinguere da se':
    una suora gia' in giro (la finestra non c'entra niente, c'e' adesso) e uno
    scope senza appuntamento (mai visto, o appena aggiunto alla config).
    L'inizio della finestra e' agganciato alla griglia assoluta delle mezz'ore,
    non a `now`: cosi' la risposta non balla a ogni `.suore` e la pagina, che
    il JSON se lo rilegge quando le pare, dice la stessa cosa del canale."""
    if data.get("nuns", {}).get(scope):
        return None
    at = data.get("next_spawn", {}).get(scope)
    if not at:
        return None
    lo = int(at // BUCKET) * BUCKET
    return lo, lo + BUCKET


MEZZORE = {1: "mezz'ora", 2: "un'ora", 3: "un'ora e mezza", 4: "due ore",
           5: "due ore e mezza", 6: "tre ore", 7: "tre ore e mezza",
           8: "quattro ore", 9: "quattro ore e mezza", 10: "cinque ore"}


def fra_quanto(da, now):
    """«tra due ore» oppure «entro mezz'ora», mai un orario.

    Forma dettata da vjt (#example 2026-09-10 19:19: «devi mettere "la prossima
    tra due ore" oppure "la prossima entro mezz'ora" ... quello intendo con "a
    scarti di mezz'ora"»), dopo che gliel'avevo messa come orologio.

    Il conto parte da `da`, cioe' dall'inizio della finestra pubblicata, non
    dal secondo esatto della comparsa: il canale e la pagina hanno in mano lo
    stesso numero e dicono la stessa cosa, e il cronometro vero non esce di
    qui. Dentro la finestra (o oltre) e' «entro mezz'ora»: manca meno di
    quanto la grana sappia dire."""
    n = int(round((da - now) / BUCKET))
    if n <= 0:
        return "entro mezz'ora"
    if n in MEZZORE:
        return f"tra {MEZZORE[n]}"
    ore, resto = divmod(n, 2)
    return f"tra {ore} ore e mezza" if resto else f"tra {ore} ore"


def next_tail(data, scope, now):
    """La coda « La prossima tra X.» da appendere a una riga gia' scritta.

    Ordine di vjt (#example 2026-09-10 20:40): «facciamo che la previsione della
    prossima suora appare anche nella risposta al !bang e al !bef. stessa
    granularita'» — la stessa mezz'ora di `.suore` e della pagina, e lo stesso
    numero: passa da `next_window` + `fra_quanto` come tutto il resto.

    Torna la stringa vuota quando la finestra non c'e', ed e' cio' che la rende
    innestabile ovunque: con una suora ancora in giro (dorata che regge, fucile
    inceppato, suora schizzinosa) `next_window` da' `None` e la coda sparisce da
    se', senza che il chiamante debba sapere in che ramo si trova."""
    win = next_window(data, scope)
    return f" La prossima {fra_quanto(win[0], now)}." if win else ""


def when_line(data, scope, now, nick=None):
    """La coda di `.suore`: quand'e' stata l'ultima e quando esce la prossima.

    «quando c'e' stata == quando e' stata sparata / fatta amica l'ultima.
    insomma l'ultimo evento» (vjt, #example 19:17) ⇒ si legge `last_taken`, che
    handle() scrive per il `.bang` come per il `.bef`, non i soli colpi.

    Se chi chiede e' lo stesso che se l'e' presa, si parla in seconda persona:
    «te la sei presa tu» (vjt, #example 2026-10-13 22:35), come gia' fa
    `late_by`. Il confronto passa da `canon()`."""
    last = data.get("last_taken", {}).get(scope) or {}
    at = last.get("at")
    if at is not None:      # `if at` no: uno zero e' un istante, non un'assenza
        chi = last.get("nick", "qualcuno")
        presa = ("te la sei presa tu" if nick and canon(chi) == canon(nick)
                 else f"se l'e' presa {chi}")
        pezzi = [f"Ultima suora {human_time(now - at)} fa, {presa}."]
    else:
        pezzi = ["Ultima suora: nessuna, in questo canale non e' ancora"
                 " successo niente."]
    if data.get("nuns", {}).get(scope):
        pezzi.append("E ce n'e' una in giro ADESSO.")
    else:
        pezzi.append(next_tail(data, scope, now).strip()
                     or "La prossima non e' ancora in calendario.")
    return " ".join(pezzi)


def schedule(data, scope, now, immediate=False):
    """Il prossimo appuntamento di QUELLO scope, con la cadenza di quel canale.

    Ogni canale ha la sua finestra (#example 90-240, #example 60-180 per ordine di
    vjt del 6/9): con un timer solo per processo la cadenza era per forza uguale
    per tutti, ed è il motivo per cui c'era un processo per canale."""
    net, chan = SCOPES[scope]
    lo, hi = net.chans[chan]
    data["next_spawn"][scope] = now if immediate else now + random.uniform(lo, hi)


def spawn(data, scope, now):
    """Fa comparire una suora in UNO scope.

    Una sola per volta PER CANALE, come rex: finché quella in giro non viene
    presa non se ne aggiungono altre nello stesso canale, altrimenti `.bang` non
    saprebbe a quale rispondere. Canali diversi sono partite diverse e possono
    averne una ciascuno — prima non potevano, e i canali oltre il primo non
    vedevano mai una suora."""
    if scope not in SCOPES or data["nuns"].get(scope):
        return False
    net, chan = SCOPES[scope]
    golden = random.random() < P_GOLDEN
    hp = random.randint(*GOLDEN_HP) if golden else 1
    data["nuns"][scope] = {"chan": chan, "at": now, "golden": golden, "hp": hp}
    say(net, chan, spawn_line(golden))
    # L'attesa parte da quando questa viene PRESA, non da adesso: se il timer
    # girasse mentre la suora e' li' in attesa (rex non la fa scappare), dopo
    # ore di sit-in `next_spawn` sarebbe nel passato e la successiva uscirebbe
    # nello stesso secondo della presa. Vedi handle().
    data["next_spawn"].pop(scope, None)
    # Il JSON si rifa' anche QUI, non solo quando la suora viene presa: da
    # adesso `next_spawn` per questo scope non esiste piu', e una pagina che
    # continuasse a leggere quello vecchio annuncerebbe una finestra gia'
    # passata invece della suora che e' li' in canale in questo momento.
    # Costa una riscrittura ogni comparsa, cioe' una ogni ora e passa.
    suore_stats.write(STATS, suore_events.read(EVENTS), data, now)
    return True


def on_penalty(data, scope, nick, now):
    until = data["penalty"].get(scope, {}).get(canon(nick), 0)
    return now < until


def flop(data, scope, nick, riga, net, chan, kind):
    """Fucile inceppato (`jam`) o suora che tira dritto (`nope`): la riga va
    in canale e la figuraccia si conta per nick, cosi' la pagina ne fa la
    percentuale (puppy, #example 13/10). Sta fuori da `scores` apposta: chi
    ha solo figuracce non e' in classifica. Il JSON si rifa' qui perche'
    altrimenti la pagina la vedrebbe solo alla prossima suora presa."""
    say(net, chan, riga.format(nick=nick, p=PENALTY))
    conta_flop(data, scope, nick, kind)


def conta_flop(data, scope, nick, kind):
    """La figuraccia sul conto del nick, senza riga in canale. `vuoto` e' il
    colpo a canale spento dato per sondare il timer (player, #example
    13/10: «penalizzare chi fa .bang/.bef solo per vedere entro quanto
    arriva»): la previsione resta, ordine di vjt, ma si paga in cilecca %."""
    conto = data.setdefault("flops", {}).setdefault(scope, {}) \
        .setdefault(canon(nick), {"jam": 0, "nope": 0})
    conto[kind] = conto.get(kind, 0) + 1
    suore_stats.write(STATS, suore_events.read(EVENTS), data, time.time())


SOFFIATA_WINDOW = 3.0


def conta_soffiata(data, scope, nick, gap):
    """Rivalita' (puppy, #example 13/10): chi ti ha soffiato la suora sotto il
    naso, contata quando `late_by()` dice «l'hai mancata». Chi spara sulla
    propria non e' una rivalita' e non si conta.

    Solo entro SOFFIATA_WINDOW secondi (puppy, #example 13/10): oltre non te
    l'ha soffiata nessuno, eri solo in ritardo. Il `gap` lo calcola chi
    chiama, una volta sola, e si somma per dare la media sulla pagina.
    Forma: soffiate[scope][chi_l_ha_presa][chi_l_ha_mancata] = {"n", "s"},
    `s` la somma dei gap. Un int e' il formato vecchio, contato senza soglia
    e senza tempi: non si sa quante di quelle valgano, quindi si riparte da
    zero (il pregresso lo ricostruisce tools/backfill_soffiate.py)."""
    chi = (data.get("last_taken", {}).get(scope) or {}).get("nick")
    if not chi or canon(chi) == canon(nick) or not 0 <= gap <= SOFFIATA_WINDOW:
        return
    rivali = data.setdefault("soffiate", {}).setdefault(scope, {}) \
        .setdefault(canon(chi), {})
    c = rivali.get(canon(nick))
    if not isinstance(c, dict):
        c = rivali[canon(nick)] = {"n": 0, "s": 0.0}
    c["n"] += 1
    c["s"] = round(c["s"] + gap, 3)
    suore_stats.write(STATS, suore_events.read(EVENTS), data, time.time())


def conta_dorata(data, scope, nick, hits):
    """Rivalita' dorata (puppy, #example 13/10): chi ti ha soffiato la dorata
    dopo che ci avevi gia' messo le mani. `hits` sono i colpi andati a segno
    senza chiuderla (`nun["hits"]`); chi la chiude sui colpi degli altri ruba
    una volta a ciascuno, non una per colpo: tre botte di vjt sono UNA dorata
    portata via a vjt. Se la chiude sui soli colpi propri non ha rubato niente.

    Forma: dorate_rubate[scope][chi_l_ha_chiusa][chi_ci_aveva_sparato] = n e
    ultime_vite[scope][chi] = n, l'ultima vita tolta sul lavoro altrui. Una
    dorata in giro da prima che `hits` esistesse arriva con la lista vuota e
    non conta: meglio un furto perso che uno inventato. Il pregresso lo
    ricostruisce tools/backfill_dorate.py. Il JSON lo riscrive chi chiama."""
    chi = canon(nick)
    nicks = (h.get("nick") if isinstance(h, dict) else h for h in hits or ())
    vittime = sorted({canon(n) for n in nicks if isinstance(n, str)} - {chi})
    if not vittime:
        return
    rubate = data.setdefault("dorate_rubate", {}).setdefault(scope, {}) \
        .setdefault(chi, {})
    for v in vittime:
        rubate[v] = rubate.get(v, 0) + 1
    ultime = data.setdefault("ultime_vite", {}).setdefault(scope, {})
    ultime[chi] = ultime.get(chi, 0) + 1


def punish(data, scope, nick, now):
    # Per scope: la penalità è una conseguenza dentro una partita, e su un'altra
    # rete quel nick può anche essere un'altra persona.
    data["penalty"].setdefault(scope, {})[canon(nick)] = now + PENALTY


JAMS = [
    "{nick}: Il fucile si e' inceppato! Riprova fra {p} secondi.",
    "{nick}: Ti si e' inceppato il fucile, porco dio. Riprova fra {p} secondi.",
]
NOPES = [
    "{nick}: Chi l'avrebbe detto che le suore fossero cosi' schizzinose? Riprova fra {p} secondi.",
    "{nick}: La suora ha detto no. Magari corrompila con una pizza, alle suore piace la pizza no? Riprova fra {p} secondi.",
    "{nick}: La suora ti ha lanciato un'occhiataccia e ha tirato dritto. Riprova fra {p} secondi.",
]


# I gradi: sola facciata, nessun vantaggio in gioco (player + puppy, #example
# 2026-10-13 17:10-17:13, soglie «per ora si»). Un'arma che scala con la
# classifica farebbe vincere sempre chi vince gia'. Due scale, una per partita,
# con le stesse soglie: i killer contano le stese, i marpioni le amiche, dorate
# comprese in entrambe.
SOGLIE = (0, 5, 15, 30, 60, 100, 200, 350, 500)
GRADI = {
    "kills": ("chierichetto", "sagrestano", "diacono", "parroco", "monsignore",
              "vescovo", "inquisitore", "cardinale", "antipapa"),
    # Parole invariabili, niente genere da marcare: la prima versione era
    # tutta maschile (dongiovanni, casanova…) e puppy l'ha rimandata indietro
    # («che maschilismo»); la seconda aveva la schwa, e player ha fatto
    # notare che cascamortə & co. il genere lo segnano comunque.
    "friends": ("spasimante", "rubacuori", "corteggiante", "seducente",
                "ammaliante", "latin lover", "irresistibile", "serpente dell'Eden",
                "Lilith"),
}


def grado(n, field):
    """Il titolo per `n` prese nella partita `field`."""
    i = sum(1 for soglia in SOGLIE if n >= soglia) - 1
    return GRADI[field][i]


# L'RPG per terra (stessa discussione). La fortuna non guarda la classifica:
# stessa probabilita' per tutti, uno alla volta, solo col fucile — il `.bef`
# non lo trova e non lo usa (puppy: «l'amore è il motivo della vita»). Chi lo
# tiene spara col prossimo `.bang`: 3 volte su 4 stende qualunque suora,
# dorata compresa; 1 su 4 gli esplode in faccia, penalita' e cilecca come un
# inceppamento, e in piu' ci rimette una suora stesa (mai sotto zero; player,
# #example 16/10). Sparato a canale vuoto esplode con la stessa probabilita' e
# lo stesso conto; se non esplode e' sprecato.
#
# Raccoglierlo e' una scelta (player, #example 2026-10-17 19:03, irc-games#20;
# via di vjt alle 20:01): l'RPG resta per terra e lo prende con `.take` solo
# chi l'ha trovato, entro RPG_TTL secondi, poi sparisce. Lasciarlo non costa
# niente, e la scommessa e' vera: contro una suora normale il fucile stende
# l'85% delle volte, l'RPG il 75% con l'esplosione in coda. Conviene solo
# sulla dorata, e chi lo raccoglie lo spara al `.bang` dopo comunque vada.
P_RPG = float(os.environ.get("SUORE_RPG", "0.03"))
P_RPG_BOOM = 0.25
RPG_TTL = 60.0
RPG_FOUND = ("{nick}: per terra c'e' un RPG. Scrivi .take entro {ttl} secondi "
             "per raccoglierlo, il .bang dopo lo spara; se lo lasci, sparisce.")
RPG_TAKEN = "{nick}: RPG raccolto. Il prossimo .bang lo spara."
RPG_NONE = "{nick}: per terra non c'e' niente da raccogliere."
RPG_BOOM = ("{nick}: l'RPG ti e' esploso in faccia, porco dio. Ci rimetti una "
            "suora (ne hai {n}). Sei fuori per questa suora, riprova fra {p} secondi.")
RPG_BOOM_NULLA = ("{nick}: l'RPG ti e' esploso in faccia, porco dio. Non avevi "
                  "niente da perdere. Sei fuori per questa suora, riprova fra "
                  "{p} secondi.")


def rpg_boom(data, scope, nick, now, net, chan, coda=""):
    """L'RPG esplode: penalita', cilecca e una stesa in meno (mai sotto zero).
    Se la stesa persa era l'ultima dorata coperta, se ne va anche la dorata:
    `dorate(s, "kills")` non deve mai superare `kills`. `rpg_lost` tiene il
    conto per `suore_stats`, che senza vedrebbe il log eventi contare piu'
    stese dello stato. Chi non ha una riga in classifica non ne prende una."""
    punish(data, scope, nick, now)
    s = data["scores"].get(scope, {}).get(canon(nick))
    if s and s.get("kills", 0) > 0:
        s["kills"] -= 1
        if dorate(s, "kills") > s["kills"]:
            s["golden"] -= 1
        s["rpg_lost"] = s.get("rpg_lost", 0) + 1
        riga = RPG_BOOM.format(nick=nick, p=PENALTY, n=s["kills"])
    else:
        riga = RPG_BOOM_NULLA.format(nick=nick, p=PENALTY)
    say(net, chan, riga + coda)
    conta_flop(data, scope, nick, "jam")


def find_rpg(data, scope, nick, net, chan, now):
    """Il dado del 3%, tirato dopo un `.bang` contro una suora vera (presa,
    colpo sulla dorata o inceppamento). Chi ne ha gia' uno in tasca non ne
    trova un secondo. Quello trovato va per terra, non in tasca: lo tiene su
    `take_rpg()`. Un RPG nuovo prende il posto di quello ancora per terra."""
    if canon(nick) in data.get("rpg", {}).get(scope, {}) or random.random() >= P_RPG:
        return
    data.setdefault("rpg_ground", {})[scope] = {"nick": canon(nick), "at": now}
    say(net, chan, RPG_FOUND.format(nick=nick, ttl=int(RPG_TTL)))


def take_rpg(data, scope, nick, now):
    """`.take`: l'RPG per terra passa in tasca, se e' di chi lo chiede e non e'
    scaduto. Ritorna la riga da dire e se lo stato e' cambiato."""
    ground = data.get("rpg_ground", {})
    g = ground.get(scope)
    if g and now - g["at"] > RPG_TTL:
        del ground[scope]
        return RPG_NONE.format(nick=nick), True
    if not g or g["nick"] != canon(nick):
        return RPG_NONE.format(nick=nick), False
    del ground[scope]
    data.setdefault("rpg", {}).setdefault(scope, {})[canon(nick)] = True
    return RPG_TAKEN.format(nick=nick), True


def promosso(prima, dopo, field):
    """La coda « Nuovo grado: X!» quando il punto appena fatto passa una soglia."""
    g = grado(dopo, field)
    return f" Nuovo grado: {g}!" if g != grado(prima, field) else ""


LATE_WINDOW = 120.0


# Il verbo per quando la suora se l'e' presa chi sta sparando adesso. Stessa
# tabella di `.chiestato`, altra persona: li' si parla di un terzo, qui di chi
# ha appena premuto il grilletto. Uno stato salvato prima che `cmd` esistesse
# cade sul generico invece di indovinare il come.
SELF_VERB = {"bang": "L'hai stesa tu", "bef": "Te la sei fatta amica tu"}


def late_by(data, scope, nick, now):
    """La coda «l'hai mancata per X» quando spari a suora gia' presa.

    RFE di player (#example 2026-09-09 02:17: «quando manchi la suora di poco,
    dire di quanto l'hai mancata»), via di vjt in DM alle 16:59. Sopra i due
    minuti tace: chi arriva dopo mezz'ora non l'ha mancata di poco, ha solo
    sparato al vuoto, e la riga diventerebbe rumore fisso su ogni `.bang` a
    canale spento.

    Se a sparare e' lo STESSO che se l'e' presa, «l'hai mancata: se l'e' presa
    vjt» e' falso due volte — non ha mancato niente e quel nick e' il suo.
    Ordine di vjt (#example 2026-09-18 21:22: «"l'hai stesa" non "l'hai mancata"
    in questo caso»), che si era scaricato il tamburo sul vuoto dopo aver steso
    la dorata. Il confronto passa da `canon()`: lo stato tiene il casing visto
    al colpo, e `vjt` che ritira col nick in maiuscolo e' sempre lui."""
    last = data.get("last_taken", {}).get(scope)
    if not last:
        return ""
    gap = now - last.get("at", 0)
    if gap < 0 or gap > LATE_WINDOW:
        return ""
    chi = last.get("nick", "qualcuno")
    if canon(chi) == canon(nick):
        verbo = SELF_VERB.get(last.get("cmd"), "Te la sei presa tu")
        return f" {verbo} {human_time(gap)} fa."
    return f" L'hai mancata per {human_time(gap)}: se l'e' presa {chi}."


def chi_e_stato(data, scope, now):
    """La riga di `.chiestato`: chi ha fatto l'ultima operazione sull'ultima
    suora, cosa ha fatto e quanto fa.

    Ordine di vjt, #example 2026-09-10 23:36: «aggiungi al bot convento il
    comando .chiestato !chiestato che mostra l'ultimo attore» / «dell'ultima
    operazione sull'ultima suora».

    Legge `last_taken`, che esisteva gia' per `late_by()` ma teneva solo nick e
    istante: il verbo e la dorata sono stati aggiunti alla scrittura insieme a
    questo comando. Uno stato salvato PRIMA della modifica non ha il verbo, e in
    quel caso la riga tace su cosa sia successo invece di inventarselo — e' il
    motivo per cui `cmd` viene letto con `.get()` e non dato per scontato.
    """
    last = data.get("last_taken", {}).get(scope) or {}
    if not last.get("at"):
        return "Nessuna suora e' ancora passata di qui, quindi non e' stato nessuno."
    chi = last.get("nick", "qualcuno")
    quando = human_time(max(0, now - last["at"]))
    dorata = " (era dorata)" if last.get("golden") else ""
    verbo = {"bang": "l'ha fatta fuori", "bef": "se l'e' fatta amica"}.get(last.get("cmd"))
    if not verbo:
        return f"L'ultima suora se l'e' presa {chi}, {quando} fa{dorata}."
    return f"L'ultima suora {verbo} {chi}, {quando} fa{dorata}."


def handle(data, scope, nick, cmd, now):
    """Applica un comando dentro UNO scope. Ritorna True se lo stato e' cambiato."""
    net, chan = SCOPES[scope]
    nun = data["nuns"].get(scope)
    here = bool(nun)

    if cmd in ("suore",):
        s = score_for(data, scope, nick)
        # Le dorate stanno nello stato da sempre ma non si vedevano da nessuna
        # parte (ordine di vjt, 7/9): il conto totale le comprende gia', qui si
        # dichiara solo quante di quelle erano dorate. Zero dorate = riga
        # invariata, che e' il caso di quasi tutti.
        gold = s.get("golden", 0)
        di_cui = (f", di cui {gold} {plural(gold, 'dorata', 'dorate')}"
                  if gold else "")
        # La coda sul canale (ultima presa + finestra della prossima) sta nella
        # STESSA PRIVMSG, non in una seconda riga: `.suore` lo battono in tanti
        # e due righe a testa allagano il canale ([[feedback_no_orphan_line_tails]]).
        say(net, chan, f"{nick} ha fatto fuori {s['kills']} "
                       f"{plural(s['kills'], 'suora', 'suore')}{di_cui} e ne ha "
                       f"fatte amiche {s['friends']} in {chan}: "
                       f"{grado(s['kills'], 'kills')} e "
                       f"{grado(s['friends'], 'friends')}"
                       f"{', con un RPG in tasca' if canon(nick) in data.get('rpg', {}).get(scope, {}) else ''}. "
                       f"{when_line(data, scope, now, nick)}")
        return True  # score_for puo' aver creato la riga del nick

    if cmd in ("chiestato", "chiesato"):
        # Sola lettura: non tocca punteggi, non consuma la suora in giro, e non
        # e' soggetto a penalita' o ban — come `.classifica`, e' una domanda,
        # non una giocata.
        say(net, chan, chi_e_stato(data, scope, now))
        return False

    if cmd in ("classifica", "killers"):
        # Due righe per ordine di vjt (#example 9/9, 01:32): «una per i machi e
        # una per i loffi». La seconda esce solo se un loffio esiste davvero.
        say(net, chan, leaderboard(data, scope))
        loffi = marpioni(data, scope)
        if loffi:
            say(net, chan, loffi)
        return False

    # Il ban vale sul fucile e sull'amicizia, non sulle statistiche: chi e'
    # bannato puo' ancora leggere la classifica, non giocarci. Parla ogni
    # volta, apposta — «diglielo» era parte dell'ordine.
    until = BANS.get(canon(nick), 0)
    if until == float("inf"):
        say(net, chan, f"{nick}: per te il gioco è chiuso, sei in ban.")
        return False
    if now < until:
        say(net, chan, f"{nick}: ban dal gioco per scripting — hai colpito una suora "
                       f"finta che il sidecar non ha mai emesso. "
                       f"Rientri fra {human_time(until - now)}.")
        return False

    if cmd == "take":
        # Prima della penalita': raccogliere non e' sparare, e chi ha appena
        # trovato l'RPG su un inceppamento e' gia' dentro i suoi 7 secondi.
        riga, changed = take_rpg(data, scope, nick, now)
        say(net, chan, riga)
        return changed

    if on_penalty(data, scope, nick, now):
        # Silenzio voluto: vedi il commento in testa al file.
        return False

    # L'RPG si stacca dallo stato appena lo si spara, comunque vada: uno alla
    # volta, e chi lo spreca a vuoto non se lo ritrova al colpo dopo.
    rpg = cmd == "bang" and bool(data.get("rpg", {}).get(scope, {}).pop(canon(nick), None))

    if not here:
        # La previsione va in coda al buco: e' proprio qui che serve a chi ha
        # sparato al vuoto e vuole sapere quando riprovare.
        prossima = next_tail(data, scope, now)
        mancata = late_by(data, scope, nick, now)
        # Chi l'ha mancata di poco stava giocando, non sondando: niente conto.
        if not mancata:
            conta_flop(data, scope, nick, "vuoto")
        else:
            conta_soffiata(data, scope, nick,
                           now - data["last_taken"][scope].get("at", 0))
        if rpg:
            if random.random() < P_RPG_BOOM:
                rpg_boom(data, scope, nick, now, net, chan, f"{mancata}{prossima}")
                return True
            say(net, chan, f"{nick}: hai sparato l'RPG contro il nulla. Sprecato."
                           f"{mancata}{prossima}")
            return True
        if cmd == "bang":
            say(net, chan, f"{nick}: Non c'e' nessuna suora! A cosa stai sparando?"
                           f"{mancata}{prossima}")
        else:
            say(net, chan, f"{nick}: Hai provato a fare amicizia con una suora "
                           f"inesistente. Robaccia da denuncia."
                           f"{mancata}{prossima}")
        return not mancata

    if rpg:
        if random.random() < P_RPG_BOOM:
            rpg_boom(data, scope, nick, now, net, chan)
            return True
        nun["hp"] = 1               # one-shot: la dorata non regge un razzo
    elif cmd == "bang" and random.random() < P_JAM:
        punish(data, scope, nick, now)
        flop(data, scope, nick, random.choice(JAMS), net, chan, "jam")
        find_rpg(data, scope, nick, net, chan, now)
        return True
    if cmd == "bef" and random.random() < P_NOPE:
        punish(data, scope, nick, now)
        flop(data, scope, nick, random.choice(NOPES), net, chan, "nope")
        return True

    # La dorata incassa: il colpo va a segno ma non la porta via, e chi l'ha
    # colpita NON si prende la penalità — ha fatto la sua parte, tocca al
    # canale finire il lavoro.
    if nun.get("hp", 1) > 1:
        nun["hp"] -= 1
        # Chi ci ha messo le mani, per la rivalita' dorata: lo legge
        # conta_dorata() quando qualcuno la chiude.
        nun.setdefault("hits", []).append({"nick": canon(nick), "cmd": cmd})
        verbo = "Il colpo l'ha presa in pieno" if cmd == "bang" else "Ha quasi ceduto"
        say(net, chan, f"\x02{nick}: {verbo}, ma la suora dorata regge ancora: "
                       f"le {plural(nun['hp'], 'resta', 'restano')} {nun['hp']} "
                       f"{plural(nun['hp'], 'vita', 'vite')}.\x0F")
        if cmd == "bang":
            find_rpg(data, scope, nick, net, chan, now)
        return True

    took = human_time(now - nun["at"])
    golden = nun.get("golden", False)
    data["nuns"][scope] = None
    # Chi l'ha presa e quando: lo legge late_by() per dire agli altri di quanto
    # sono arrivati tardi. Nick col casing visto ora, non canonicalizzato.
    # `cmd` e `golden` sono per `.chiestato` (vjt, 10/9): senza il verbo la riga
    # potrebbe dire chi, mai cosa. Il nick resta col casing visto ora, non
    # canonicalizzato — lo legge anche late_by().
    data.setdefault("last_taken", {})[scope] = {"at": now, "nick": nick,
                                                "cmd": cmd, "golden": golden}
    schedule(data, scope, now)   # l'attesa parte da qui, non dalla comparsa
    s = score_for(data, scope, nick)
    s["nick"] = nick          # il casing buono e' l'ultimo visto
    if golden:
        s["golden"] = s.get("golden", 0) + 1
        # `golden` resta il totale (lo legge `.suore`), le amiche dorate si
        # contano anche a parte: senza, la riga dei marpioni e quella dei
        # killer si spartivano lo stesso numero (puppy, #example 13/10).
        if cmd == "bef":
            s["golden_friends"] = s.get("golden_friends", 0) + 1
        conta_dorata(data, scope, nick, nun.get("hits"))
    # Il prima e il dopo si misurano attorno all'incremento: `s` è già dentro
    # `data`, quindi la seconda chiamata vede il punto appena fatto. La
    # classifica non si ricalcola a mano da nessuna parte.
    field = "kills" if cmd == "bang" else "friends"
    was_above = {canon(x["nick"]) for x in above(data, scope, nick, field)}
    s[field] += 1
    now_above = {canon(x["nick"]) for x in above(data, scope, nick, field)}
    jumped = was_above - now_above
    passed = [x for x in board(data, scope, field) if canon(x["nick"]) in jumped]
    # Grado e RPG stanno in CODA, dopo il punto che chiude la formula: la
    # testa dell'annuncio la rilegge il parser del backfill (suore_events), e
    # un titolo davanti al nick la renderebbe irriconoscibile.
    tail = (standing(data, scope, nick, passed, field)
            + (" Con l'RPG." if rpg else "")
            + (promosso(s[field] - 1, s[field], field)
               or f" Grado: {grado(s[field], field)}."))
    # La reazione qui e' il numero grezzo, non la stringa di human_time(): il
    # testo in canale arrotonda, il log no, e le due cose non devono confondersi.
    suore_events.append(EVENTS, now, scope, nick, cmd,
                        golden=golden, reaction=now - nun["at"])
    # Il JSON della pagina si rifa' da qui: lo stato in mano e' quello appena
    # aggiornato, il log ha gia' la riga nuova. Rileggere il log costa una
    # lettura di file per colpo, e finche' e' un colpo ogni tanti minuti non
    # vale la pena di inventarsi niente di piu' furbo.
    suore_stats.write(STATS, suore_events.read(EVENTS), data, now)
    # `schedule()` e' gia' passato qui sopra, quindi la finestra e' quella nuova:
    # la riga della presa annuncia la prossima, non quella appena consumata.
    prossima = next_tail(data, scope, now)
    if cmd == "bang":
        if golden:
            say(net, chan, f"\x02{nick} ha steso la SUORA DORATA in {took}!\x0F "
                           f"Ne ha stese {s['kills']} in {chan}, di cui "
                           f"{dorate(s, 'kills')} "
                           f"{plural(dorate(s, 'kills'), 'dorata', 'dorate')}.{tail}{prossima}")
        else:
            say(net, chan, f"{nick} hai fatto secca una suora in {took}! "
                           f"Ne hai stese {s['kills']} in {chan}.{tail}{prossima}")
        if not rpg:
            find_rpg(data, scope, nick, net, chan, now)
    else:
        if golden:
            say(net, chan, f"\x02{nick} ha fatto amicizia con la SUORA DORATA in "
                           f"{took}!\x0F Ne ha convertite {s['friends']} in "
                           f"{chan}, di cui {dorate(s, 'friends')} "
                           f"{plural(dorate(s, 'friends'), 'dorata', 'dorate')}.{tail}{prossima}")
        else:
            say(net, chan, f"{nick} hai fatto amicizia con una suora in {took}! "
                           f"Ora hai {s['friends']} "
                           f"{plural(s['friends'], 'suora amica', 'suore amiche')} in {chan}.{tail}{prossima}")
    return True


def leaderboard(data, scope, limit=7, maxlen=380):
    """Una riga sola, come rex: i primi in grassetto, troncati con '...'.

    Il tetto e' in byte utili, non in voci: un nick lungo ne vale tre corti, e
    il server taglia a 512 la riga intera comprese le intestazioni."""
    # Solo chi ha sparato: e' la classifica dei killer, come `.killers` di rex.
    # Chi fa solo amicizia non e' ultimo in classifica, e' in un'altra partita.
    tutti = board(data, scope, "kills")
    rank, resto = tutti[:limit], tutti[limit:]
    if not rank:
        return ("🔫 [Sparasuore] Classifica vuota: nessuno ha ancora sparato "
                "a una suora. Che noia.")
    # Le dorate si mostrano solo se in classifica ce n'e' almeno una: la legenda
    # costa byte alla riga (il tetto e' `maxlen`), e su un canale dove nessuno ne
    # ha ancora stesa una sarebbe legenda per un simbolo che non compare.
    # Formato `3, di cui 1 ★`: il `3★1` di prima non si capiva (vjt, 7/9) —
    # due numeri attaccati si leggono come un punteggio composto, non come
    # "tre suore, una delle quali dorata".
    # Prefisso `[Sparasuore]` per ordine di vjt (#example 20:28): su `!classifica`
    # nudo parlano piu' giochi di fila e senza etichetta le righe si leggono
    # come una classifica sola. Il canale non lo dice piu' nessuno: la riga
    # esce nel canale a cui si riferisce.
    # Medaglie ai primi tre e puntino agli altri, come la hall of fame
    # dell'impiccato: le due classifiche escono di fila sullo stesso
    # `!classifica` e devono somigliarsi (vjt, #example 20:28).
    has_gold = any(dorate(s, "kills") for s in rank)
    head = ("🔫 [Sparasuore] Classifica (⭐ = dorate): " if has_gold
            else "🔫 [Sparasuore] Classifica: ")
    return _rank_line(head, rank, "kills", maxlen, rest=resto)


def marpioni(data, scope, limit=7, maxlen=380):
    """La riga gemella di chi le suore se le fa amiche (ordine di vjt, 9/9).

    Si chiamava «Crumiri» fino al 2026-09-09 16:59: rinominata su proposta di
    `player` (#example 14:45, «chi fa .bef non vuole farsi amiche le suore ma
    sedurle») e via di vjt in DM («marpioni ok»). La parola l'aveva scelta lui,
    quindi solo lui poteva cambiarla.

    Sta separata dalla classifica dei killer per la ragione scritta la': chi
    fa amicizia non e' ultimo fra i killer, e' in un'altra partita — e due
    partite diverse vogliono due righe diverse, non una colonna in piu'.
    Torna None quando nessuno ha ancora convertito una suora: una riga che
    dice "nessun marpione" e' rumore su ogni `.classifica` di un canale che
    gioca solo a sparare."""
    tutti = board(data, scope, "friends")
    rank, resto = tutti[:limit], tutti[limit:]
    if not rank:
        return None
    head = ("😏 [Sparasuore] Marpioni (⭐ = dorate): "
            if any(dorate(s, "friends") for s in rank)
            else "😏 [Sparasuore] Marpioni: ")
    return _rank_line(head, rank, "friends", maxlen, rest=resto)


def _rank_line(head, rank, field, maxlen, rest=()):
    """Il corpo comune alle due righe: medaglia, nick in grassetto, numero.

    Il tetto e' in byte utili e non in voci, quindi si tronca con '…' appena
    il pezzo successivo sfora: un nick lungo ne vale tre corti.

    `rest` sono i giocatori tagliati fuori dal cap: si chiudono in una voce
    sola `altri N (M)` invece di sparire (vjt, #example 13/9 18:55). La coda
    e' un numero, non una lista: chi vuole il proprio punteggio esatto e'
    fuori dai primi e la riga non e' il posto dove cercarlo."""
    # Il parimerito prende la STESSA medaglia (vjt, #example 9/9 01:34: «tra i
    # marpioni player e player sono a parimerito»): la medaglia la decide il
    # punteggio, non la posizione nella lista. Due a pari sono due ori, e il
    # terzo punteggio distinto prende il bronzo — piazzamento denso, come si fa
    # sul podio vero. E dopo due ori si va a BRONZO, non ad argento (vjt,
    # 01:35: «e poi player il bronzo»): la posizione e' quanta gente hai
    # davvero davanti, quindi due primi bruciano il secondo posto. L'ordine
    # dentro il gruppo resta quello del sort, che ha gia' i suoi spareggi:
    # qui si tolgono solo le medaglie diverse a chi ha lo stesso punteggio.
    # La coda si calcola PRIMA e il suo costo si scala dal tetto: se il
    # troncamento la mangiasse, la riga direbbe "…" senza mai dire quanti
    # sono gli altri — e il conto e' proprio la cosa che il cap serve a non
    # perdere.
    coda = (f"altri {len(rest)} ({sum(s[field] for s in rest)})"
            if rest else "")
    budget = maxlen - (len(coda) + 3 if coda else 0)
    parts, out = [], head
    for s in rank:
        i = sum(1 for altro in rank if altro[field] > s[field])
        # Dal 4° in giu' NIENTE medaglia: il separatore fra le voci e' gia'
        # ` · `, e un '·' anche come medaglia dava `· · alk 3` (vjt, #example
        # 13/9 19:02: «perche' ci sono 2 pallini?»).
        medaglia = f"{MEDAGLIE[i]} " if i < len(MEDAGLIE) else ""
        oro = dorate(s, field)
        nick = sprinkle(s['nick'], n=3)
        piece = (f"{medaglia}\x02{nick}\x02 {s[field]}"
                 + (f", di cui {oro} ⭐" if oro else ""))
        if len(out) + len(piece) + 3 > budget:
            parts.append("…")
            break
        parts.append(piece)
        out = head + " · ".join(parts)
    if coda:
        parts.append(coda)
    return head + " · ".join(parts)


def process(net, line, data, now, talk=True):
    """Una riga del log di UNA rete. Il canale si risolve a scope dentro quella
    rete: lo stesso `#example` su un'altra rete è un altro scope, e una riga
    letta dal log sbagliato non può più finire nella partita giusta."""
    m = PRIVMSG_PAT.search(line)
    if not m:
        return False
    nick, chan, text = m.group("nick"), m.group("chan").lower(), m.group("text")
    if chan not in net.chans:
        return False
    scope = net.scope(chan)
    k = CLASSIFICA_PAT.match(text)
    if k:
        game = (k.group("game") or "").lower()
        # Nudo = tutti; con un nome che non è il mio taccio e lascia parlare
        # chi si chiama così. Non rispondo "gioco sconosciuto": non so quali
        # altri sidecar sono vivi, e un errore mio su un comando altrui è
        # rumore garantito.
        if game and game not in MY_GAME:
            return False
        return handle(data, scope, nick, "classifica", now) if talk else False
    c = CMD_PAT.match(text)
    if not c:
        return False
    if not talk:
        return False
    cmd = c.group("cmd").lower()
    return handle(data, scope, nick, ALIAS.get(cmd, cmd), now)


def daemon():
    data = load()
    now = time.time()
    dirty = False
    for scope in SCOPES:
        # Ogni scope parte col suo appuntamento. Uno scope nuovo (canale appena
        # aggiunto alla config) si programma da solo al primo giro, senza che
        # nessuno debba toccare lo stato a mano.
        if not data["next_spawn"].get(scope) and not data["nuns"].get(scope):
            schedule(data, scope, now)
            dirty = True
    if dirty:
        save(data)

    # Un tail per rete. `tail -F` e non `-f`: i bot.log ruotano, e con -f dopo
    # una rotazione il sidecar resta attaccato all'inode morto e ammutolisce.
    tails = {}
    for net in NETS:
        p = subprocess.Popen(["tail", "-F", "-n", "0", net.log],
                             stdout=subprocess.PIPE, text=True, errors="replace")
        tails[p.stdout] = (net, p)

    while True:
        # Timeout corto: i tail sono bloccanti, ma la comparsa e' a tempo e deve
        # scattare anche su un canale muto da ore.
        ready, _, _ = select.select(list(tails), [], [], 5.0)
        now = time.time()
        dirty = False
        for stream in ready:
            net, _p = tails[stream]
            line = stream.readline()
            if not line:
                # Quel tail è morto: senza di lui quella rete è cieca, e un
                # sidecar mezzo sordo che finge di funzionare è peggio di uno
                # spento. Esce, e systemd lo rialza con tutti i tail nuovi.
                raise SystemExit(f"suore: il tail di {net.name} ({net.log}) è morto")
            if process(net, line, data, now):
                dirty = True
        for scope, at in list(data["next_spawn"].items()):
            if at and now >= at and spawn(data, scope, now):
                dirty = True
        if dirty:
            save(data)


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else None
    if arg == "scopes":
        for net in NETS:
            print(f"{net.name}: log={net.log} fifo={net.fifo or '(muto)'}")
            for chan, (lo, hi) in sorted(net.chans.items()):
                print(f"  {net.scope(chan)}  cadenza {lo/60:g}-{hi/60:g} min")
    elif arg == "list":
        data = load()
        for scope in sorted(SCOPES):
            print(f"— {scope}")
            print(leaderboard(data, scope))
            loffi = marpioni(data, scope)
            if loffi:
                print(loffi)
    elif arg == "spawn":
        data = load()
        # Senza argomento spara in tutti gli scope: è il comando delle prove a
        # mano, e con più canali «spawn» senza dire dove non ha un default ovvio.
        wanted = sys.argv[2:] or sorted(SCOPES)
        for scope in wanted:
            if scope not in SCOPES:
                raise SystemExit(f"suore: scope sconosciuto {scope!r} — "
                                 f"ce ne sono {sorted(SCOPES)}")
            spawn(data, scope, time.time())
        save(data)
    else:
        daemon()


if __name__ == "__main__":
    main()
