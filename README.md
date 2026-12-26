# irc-games

Giochi e sidecar da canale IRC: la caccia alle suore, il Trivial a impiccato,
Sillabah, Cards Against Humanity, Briscola, Scopa, il duello a insulti, e un
po' di comandi di contorno (`!love` & co, il `!presepe` in ASCII, anteprima
dei link, `!list`, i sondaggi `!cena` e `!next`, `!chanstats`, i guardiani dei
canali).

Non sono bot IRC: il trasporto e' un bridge a parte (`bot.py`, nel repo
`claude-ircbot`), che tiene il socket verso UNA rete, scrive tutto quello che
vede in un `bot.log` e legge i comandi da una FIFO `bot.send`. I giochi qui
leggono il log e scrivono nella FIFO. `bot.py` non si tocca.

## Architettura

```
bot.py (claude-ircbot)          suore.py / impiccato.py / ... (qui)
  ├── socket TLS su UNA rete      ├── tail -F di N bot.log  (uno per rete)
  ├── bot.<rete>.log   ──────────>│
  └── bot.send.<rete>  <──────────┘   una riga per FIFO, quella giusta
```

Un `bot.py` per **rete**: e' un bridge con un socket solo. Un processo di
gioco copre invece **N reti × N canali**: la chiave di tutto e' lo **scope**
`rete/canale`. Punteggi, partita in corso, timer e penalita' sono per scope:
due `#games` su due reti sono due partite fra due gruppi di persone diversi, e
non si mescolano.

Log e FIFO di una rete viaggiano insieme (un record di `*_NETS`): puntarne
uno al bot sbagliato non e' esprimibile, quindi un sidecar non puo' leggere i
colpi di una rete e rispondere su un'altra.

## Configurazione

Tutta dall'ambiente; nel repo non c'e' niente del deployment (reti, canali,
host, nick, path). Quello che non ha un default sensato e' **obbligatorio**:
senza, il processo esce all'avvio con una riga che nomina la variabile. Le
modalita' di prova (`selftest`, `--once`, `prova`, `carte`, `insulti`, `list`)
girano senza la configurazione del daemon.

### Il formato `*_NETS`

```
nome|path/bot.log|path/bot.send|#chan1,#chan2 ; nome2|...
```

Record separati da `;`, campi da `|`, canali da `,`. FIFO vuota = muto, per
le prove a secco. Dopo il canale alcuni giochi accettano opzioni separate da
`:` (le suore la cadenza `#chan:90-240` in minuti, CaH i pack e `vm18=22-9`,
CaH/Briscola/Scopa `ops`). Lo stato di ogni rete e' `<gioco>_state.<rete>.json`
sotto la home del gioco, tranne `IRCGAME_MAIN_NET` che tiene il nome senza
suffisso.

### Comuni ai giochi (`ircgame.py`)

| variabile | cosa | default |
|---|---|---|
| `IRCGAME_MAIN_NET` | la rete il cui stato non ha suffisso; il default di `--net` | `main` |
| `IRCGAME_LOCKS` | directory dei lucchetti per canale (una partita per canale fra tutti i giochi) | vuota: lucchetti spenti |
| `IRCGAME_FOREIGN_BOTS` | nick di bot di giochi esterni, separati da virgola: se uno e' nel canale, c'e' una sua partita | nessuno |
| `IRCGAME_STAFF_SUFFIX` | suffisso dei vhost di staff che comandano i canali `ops` (es. `.staff.example.net`) | nessuno: nessun vhost basta |
| `IRCGAME_TRUST` | coppie `nick host-glob, nick host-glob` che comandano i canali `ops` | nessuna |
| `IRCGAME_TRUST_FILE` | le stesse coppie, una per riga (`#` commento); si sommano a `IRCGAME_TRUST` | nessuno |

### Giochi

| modulo | variabile | cosa | default |
|---|---|---|---|
| `cah.py` | `CAH_NETS` | reti e canali, con pack e opzioni per canale | **obbligatoria** |
| | `CAH_HOME` | dove sta lo stato | la directory del codice |
| | `CAH_CARTE` | il json delle carte | `cah_carte.json` |
| | `CAH_PACKS` | i pack dei canali che non li dicono | `ita,cah42` |
| | `CAH_NICK` | il nick del bot | `gamebot` |
| `briscola.py` | `BRISCOLA_NETS` | reti e canali (`#chan:ops`) | **obbligatoria** |
| | `BRISCOLA_HOME`, `BRISCOLA_NICK` | stato, nick | codice, `gamebot` |
| `scopa.py` | `SCOPA_NETS` | reti e canali (`#chan:ops`) | **obbligatoria** |
| | `SCOPA_HOME`, `SCOPA_NICK` | stato, nick | codice, `gamebot` |
| `duello.py` | `DUELLO_NETS` | reti e canali | **obbligatoria** |
| | `DUELLO_HOME`, `DUELLO_INSULTI`, `DUELLO_NICK` | stato, coppie, nick | codice, `duello_insulti.json`, `gamebot` |
| `impiccato.py` | `IMPICCATO_NETS` | reti e canali | **obbligatoria** (non per `selftest`) |
| | `IMPICCATO_HOME` | dove sta lo stato | la directory del codice |
| | `IMPICCATO_DOMANDE` | il catalogo | `impiccato_domande.json` sotto la home |
| | `IMPICCATO_DOMANDE_EXTRA` | altri cataloghi, stesso formato, separati da virgola | nessuno |
| | `IMPICCATO_EXCLUDE` | categorie vietate per canale, `#chan:cat1+cat2,#chan2:cat` | nessuna |
| | `IMPICCATO_NICK_ALIASES` | nick alternativi della stessa persona, `alias=nick,...` | nessuno |
| | `IMPICCATO_NICK` | il nick del bot, nell'help | `gamebot` |
| | `IMPICCATO_LOG`, `_FIFO`, `_STATE`, `_CHANS` | override della rete scelta, per le prove | — |
| `sillabah.py` | `SILLABAH_NETS` | reti e canali | **obbligatoria** (non per `selftest`/`prova`) |
| | `SILLABAH_HOME`, `SILLABAH_PAROLE`, `SILLABAH_DB` | stato, dizionario, sqlite del dizionario | codice, `sillabah_parole.txt`, accanto allo stato |
| | `SILLABAH_NICK` | il nick del bot, nell'annuncio | `gamebot` |
| | `SILLABAH_LOG`, `_FIFO`, `_STATE`, `_CHANS` | override, per le prove | — |
| `suore.py` | `SUORE_NETS` | reti e canali, `#chan:min-max` per la cadenza | obbligatoria, o la forma vecchia |
| | `SUORE_NET`, `SUORE_LOG`, `SUORE_FIFO`, `SUORE_CHANS` | la forma vecchia a rete singola: senza `SUORE_NETS` sono obbligatorie (tranne `SUORE_NET`, default `main`) | — |
| | `SUORE_HOME`, `SUORE_STATE` | stato | codice, `suore_state.json` |
| | `SUORE_EVENTS`, `SUORE_STATS` | log NDJSON degli eventi, JSON per la pagina (`''` = spenti) | accanto allo stato |
| | `SUORE_BANS` | file dei ban dal gioco | `suore_bans.json` accanto allo stato |
| | `SUORE_STAT_URL` | la pagina delle classifiche, per `.stat` | nessuna: `.stat` lo dice |
| | `SUORE_MIN_MIN`, `SUORE_MAX_MIN` | cadenza di default, minuti | 45, 180 |
| | `SUORE_JAM`, `SUORE_NOPE`, `SUORE_GOLDEN` | probabilita' di inceppo, rifiuto, dorata | 0.15, 0.30, 0.08 |

### Sidecar

| modulo | variabile | cosa | default |
|---|---|---|---|
| `love.py` | `LOVE_LOG`, `LOVE_FIFO`, `LOVE_CHANS` | log, FIFO (`''` = muto), canali | **obbligatorie** per il daemon |
| | `LOVE_NICK` | il nick del bot; `{bot}` nelle frasi | `gamebot` |
| | `LOVE_SKIP` | comandi spenti per canale, `#chan:cmd,cmd;#chan2:cmd` | nessuno |
| | `LOVE_ONLY` | comandi confinati a certi canali, `cmd:#a,#b;cmd2:#c` | nessuno |
| | `LOVE_ONJOIN` | canali dove chi entra si becca un `!disagio` | nessuno |
| | `LOVE_JOIN_SKIP` | nick (gli altri bot) a cui non tocca | nessuno |
| | `LOVE_JOIN_EVERY`, `LOVE_COOLDOWN` | secondi fra due disagi allo stesso nick, fra due righe nel canale | 1800, 2 |
| | `LOVE_STATE` | json del giro dei mazzi | nessuno: solo RAM |
| | `LOVE_PRESEPE_COOLDOWN` | secondi fra due `!presepe` nello stesso canale | 600 |
| | `LOVE_PRESEPE_SPARE` | nick che `!presepe` non nomina mai (gli auguri bestemmiano): puntato su uno di loro va a chi l'ha chiesto, chiesto da uno di loro tace | vuoto |
| `yt_preview.py` | `YT_LOG`, `YT_FIFO`, `YT_CHANS` | log, FIFO (`''` = muto), canali | **obbligatorie** per il daemon |
| | `YT_API_KEY` / `YT_API_KEY_FILE` | chiave YouTube Data API v3 | `~/.config/youtube-api-key` |
| | `YT_IGNORE` | nick (altri bot) a cui non si risponde | nessuno |
| | `YT_DEFER_TO` | un altro bot che fa gia' YouTube e `!ip`: dove c'e', questo tace | nessuno |
| | `YT_NICK` | il nick del bot, nelle battute del maggiordomo | `gamebot` |
| | `YT_COOLDOWN`, `YT_REPEAT` | secondi | 10, 600 |
| `listgag.py` | `LIST_LOG`, `LIST_FIFO`, `LIST_CHANS` | log, FIFO, canali | **obbligatorie** |
| | `LIST_NICK`, `LIST_IGNORE` | il nick del bot, gli altri bot | `gamebot`, nessuno |
| | `LIST_PAYLOAD` | i file offerti in DCC, basename in `BOT_DCC_DIR` | `rickroll.mp4` (`payload/`) |
| | `LIST_MUTES` | file dei mute (`## Active`) | nessuno |
| `guardiani.py` | `GUARD_LOG`, `GUARD_FIFO` | log e FIFO dei bot guardiani, appaiati per posizione | **obbligatorie** |
| | `GUARD_MASKS` / `GUARD_MASKS_FILE` | mask `user@host` protette (globs); il file una per riga | **almeno una** |
| | `GUARD_BITCH` | canali in bitch mode | nessuno |
| `next_counter.py` | `NEXT_BALLOT` | json della scheda: `title`, `issues_url`, `options` `{slug: [issue, label]}`, `aliases` | **obbligatoria** |
| | `NEXT_LOG`, `NEXT_FIFO` | log e FIFO, appaiati per posizione | **obbligatorie** |
| | `NEXT_STATE`, `NEXT_OUT`, `NEXT_CHANS` | stato privato, json pubblico, canali | **obbligatorie** |
| | `NEXT_NICK_ALIASES` | `alias=nick,...` | nessuno |
| | `NEXT_LIST_CHAN`, `NEXT_LIST_LINE`, `NEXT_LIST_IGNORE` | `!list` in quel canale riceve quella riga (`{nick}`) | nessuno: niente risposta |
| `cena_counter.py` | `CENA_LOG`, `CENA_FIFO`, `CENA_STATE`, `CENA_OUT`, `CENA_CHANS` | log, FIFO, stato, json pubblico, canali | **obbligatorie** |
| | `CENA_TITLE` | titolo della pagina | `Cena` |
| | `CENA_EVENT` | json dell'evento deciso (`date`, `meal`, `city`, `location`, `time`, `url`) | `{}`: si vota ancora |
| | `CENA_PAGE` | la pagina, in coda alle risposte | nessuna |
| | `CENA_LINKS` | link per citta', `{"citta": [["etichetta", "url"]]}` | nessuno |
| | `CENA_BRIDGE_NICKS` | bot ponte che scrivono `<nick> messaggio` | nessuno |
| | `CENA_NICK_ALIASES` | `alias=nick,...` | nessuno |
| `chanstats_sidecar.py` | `CHANSTATS_DB`, `CHANSTATS_NETWORK` | sqlite delle stats (sola lettura), nome della rete nel db | **obbligatorie** |
| | `CHANSTATS_LOG`, `CHANSTATS_FIFO`, `CHANSTATS_CHANS` | log, FIFO, canali | **obbligatorie** per il daemon |
| | `CHANSTATS_ROLLS` | json del contatore dei roll | nessuno |
| `diva.py` | `DIVA_LOG`, `DIVA_FIFO`, `DIVA_CHANS`, `DIVA_CMD`, `DIVA_LINES` | log, FIFO, canali, comando, json delle frasi | **tutte obbligatorie** |
| `disagio_api.py` | `DISAGIO_DB` | sqlite | **obbligatoria** |
| | `DISAGIO_BIND`, `DISAGIO_STREAM_SEC` | `host:porta`, secondi fra due frame SSE | `127.0.0.1:8095`, 5 |
| | `DISAGIO_SITE` | la directory del sito con `<lang>/frasi.js`, per `import-storico` | nessuna: niente traduzioni |

## Prove

```
python3 -m pytest -q tests
```

Niente FIFO e niente IRC: `say()` intercettata, log finti, configurazione
finta (host `example.org`, indirizzi `192.0.2.0/24` e `2001:db8::/32`).

## Suore

```
suore.py scopes    stampa la configurazione risolta — usalo PRIMA di far partire il servizio
suore.py list      le classifiche di tutti gli scope
suore.py spawn [scope ...]   forza una comparsa
```

Lo stato in formato vecchio (canali nudi, una suora sola) viene **migrato** al
primo `load()`: i punteggi si portano tutti, il timer globale e le penalita' da
7 secondi no — costano piu' a migrarli che a rifarli. Regole in
`docs/suore_spec.md`.

## Sillabah

`sillabah.py`, il gioco delle sillabe di un forum del 2008. Stessa forma
dell'impiccato (tail del log, stato json, FIFO).

Ogni manche (60s) il bot annuncia una sillaba e un limite di lettere; si gioca
mandando in **query** al bot una parola che contiene la sillaba e sta nel
limite. Una parola a testa per manche, l'ultima vince, `-delete` la ritira. Le
lettere hanno un valore (`!valori`), la parola vale la somma, e a fine manche
il canale vede le migliori e i punti vanno in classifica (per rete). In canale:
`!sillabah [n]`, `!sillabah stop`, `!sillaba`, `!valori`, `!punti [nick]`,
`!classifica sillabah`. Si chiude da solo dopo due manche senza parole.

Il dizionario e' `sillabah_parole.txt`: derivato da
[Morph-it!](https://docs.sslmit.unibo.it/doku.php?id=resources:morph-it) 0.4.8
(Baroni, Zanchetta — SSLMIT Bologna), licenza **CC BY-SA 2.0** (l'originale e'
doppia CC BY-SA 2.0 / LGPL). Forme flesse fino a 10 lettere, senza nomi propri
ne' verbi tronchi; la ricetta esatta sta in testa al file.

```
python3 -m pytest tests/test_sillabah.py
python3 sillabah.py prova 10     # dieci manche pescate dal dizionario vero
```

## Cards Against Humanity

`cah.py`, in italiano. Carte in `cah_carte.json`, divise in pack; comandi,
regole e casi limite in `docs/cah_spec.md`.

| pack | nere | bianche | da dove |
|---|---|---|---|
| `ita` | 90 | 458 | traduzione non ufficiale di Federico, OCR e correzioni di Ilario |
| `cah42` | 71 | 219 | espansione di [CaH42project](http://cah42project.it) |
| `extra` | 82 | 335 | scritte per questo repo, spento di default |

`ita` e `cah42` vengono da
[ilario/Cards-Against-Humanity-ITA](https://github.com/ilario/Cards-Against-Humanity-ITA)
(`cah-ita-originale-federico.tex`, `cah-ita-espansione-cah42proj.tex`), licenza
**Creative Commons BY-NC-SA 2.0 IT** (cosi' in coda a tutti e due i .tex; il
repo non ha un file LICENSE). Il gioco originale e' di Cards Against Humanity
LLC (cardsagainsthumanity.com), CC BY-NC-SA. Default dei canali: `ita+cah42`.
`!cah` apre il tavolo, `jo` per sedersi, le mani arrivano in privato, si gioca
con `pl N`, lo czar sceglie con `!vince N`. Sui canali `ops` aprono e chiudono
solo op, staff e fiducia (`ircgame.can_control()`), con la fascia vm18
opzionale; vedi `docs/cah_spec.md`.

E' il primo gioco sopra `ircgame.py`, l'idraulica comune (nets, FIFO con freno
anti-flood, tracker di op/modi/presenza, +c).

```
python3 -m pytest tests/test_cah.py tests/test_ircgame.py
python3 cah.py carte
```

## Briscola

`briscola.py`, a 2, 3 o 4 (in 4 a coppie). Regole e casi limite in
`docs/briscola_spec.md`; config in `BRISCOLA_NETS` (formato di `CAH_NETS`,
opzione per canale `:ops`). `!bri` apre il tavolo (`!bri 5`: al meglio di 5),
`jo` per sedersi, la mano arriva in query, si gioca con `pl N` in canale, in
query o in NOTICE. I punti non si vedono fino a fine partita. Su disco solo la
classifica (`briscola_state.json`, partite vinte per rete). `pl N` in query lo
ignora sillabah (stesso pattern di CaH); la nota di CaH sul Trivial e `pl 3` in
canale vale solo a lucchetti spenti, perche' col lucchetto per canale i due non
sono mai aperti insieme.

```
python3 -m pytest tests/test_briscola.py
```

## Scopa

`scopa.py`, a 2, 3 o 4 (in 4 a coppie). Regole in `docs/scopa_spec.md`; config
in `SCOPA_NETS` (formato di `BRISCOLA_NETS`). Stesso mazzo e stesso motore della
briscola: lobby, `jo`, mani in query, timeout, abbandono, cambio nick, netsplit,
lucchetto e classifica stanno in `tavolo.py`, che le due usano; ogni gioco ci
mette solo le regole. `!scopa` apre il tavolo, partita a 11 (`!scopa 21`: a 21),
niente alias corto e niente «al meglio di N». Si gioca con `pl N`; se le prese
possibili sono piu' d'una si sceglie con `pl N a b …` (le carte della tavola,
numerate in canale), e chi non sceglie riceve l'elenco in query. A fine
smazzata il conto voce per voce (carte, denari, settebello, primiera, scope).
Su disco solo la classifica (`scopa_state.json`). `pl N a b` in query o in
NOTICE lo ignora sillabah (stesso pattern di CaH).

```
python3 -m pytest tests/test_scopa.py
```

## Duello

`duello.py`, duello a insulti fra due giocatori, sopra `ircgame.py` come CaH;
config in `DUELLO_NETS` (formato di `SILLABAH_NETS`).

`!duello <nick>` sfida, lo sfidato ha 60s per `!accetto` o `!rifiuto`. Si gioca
a scambi, tutto in canale, con un comando solo: `!i N` (`!r N` resta buono).
Chi attacca tira l'insulto N, chi difende para con la risposta N; le opzioni
numerate le stampa il bot a ogni turno. Risposta giusta: scambio al difensore,
che passa all'attacco; sbagliata o niente entro 60s: scambio all'attaccante.
Chi non attacca entro 60s perde lo scambio. Un insulto tirato vale una volta
per duello: chi deve attaccare e li ha finiti perde lo scambio. Vince chi
arriva a 3. Si impara duellando: l'insulto subito lo impari, la risposta giusta
giocata la imparano tutti e due; un esordiente parte con 3 insulti e 3 risposte
a caso. Chi se ne va (PART, KICK, QUIT) perde il duello. `!repertorio` (in
query) mostra cosa conosci, `!classifica duello` i duelli vinti. Su disco
(`duello_state.json`, per rete e per canale) i repertori, i duelli vinti e
persi, gli ultimi 50 duelli. A ogni salvataggio anche `duello_stats.json`,
accanto: solo numeri, niente battute, da servire a una pagina web.

Le battute stanno in `duello_insulti.json`: scritte apposta, **niente Monkey
Island** (sono di LucasArts). Ogni risposta rigira il suo insulto, cosi' la si
indovina ragionando; gli `id` sono quelli salvati nei repertori, non si
cambiano.

```
python3 -m pytest tests/test_duello.py
python3 duello.py insulti
```

## Presepe

`!presepe [nick]`, dentro `love.py`: una scena di 12 righe in ASCII coi colori
mIRC, composta a caso a ogni chiamata (`presepe.py`: capanna con la
mangiatoia e il cartello, Maria e Giuseppe, e quello che ci sta fra bue,
asino, pecore, pastore, Re Magi, maiale, fuoco, palma, zampognaro e caganer;
dietro colline, chiesa o paese; in cielo cometa, angelo con lo striscione,
luna, nuvolette dei personaggi), poi una riga di auguri dal mazzo
`presepe_auguri.txt`, uno per riga, `{to}` = il nick. Uno per canale ogni
`LOVE_PRESEPE_COOLDOWN`; dentro il cooldown risponde una volta sola.

Le righe escono a passo: `bot.py` non frena niente, e una scena scritta tutta
insieme nella FIFO e' un Excess Flood. `ircpace.py` tiene una copia
dell'orologio anti-flood del server (bahamut: 2 s + 1 s ogni 120 byte a
messaggio, si legge finche' e' meno di 10 s avanti) e manda una riga solo
quando il server la legge subito; conta anche le righe degli altri sidecar,
che vede passare nel `bot.log`. Tutte le righe del love passano da quella
coda, una dietro l'altra.

```
python3 presepe.py [SEME] [--ansi] [--to NICK]
python3 -m pytest -q tests/test_presepe.py tests/test_ircpace.py
```

## Gay

`!gay [nick]`, dentro `love.py`: una frase dal suo mazzo, scritta nei sei colori
della bandiera. Senza nick tocca a chi l'ha chiesto. Le frasi stanno in
`GAY_PHRASES` senza colori, li mette `rainbow()`: una striscia ogni due lettere,
e il nick tutto di una, altrimenti il client del destinatario non lo riconosce.

## Una partita per canale

In un canale gira un gioco per volta, fra tutti i giochi, che sono processi
diversi. CaH, Briscola, Scopa, Duello, Trivial e Sillabah, prima di aprire una
partita, chiamano `ircgame.start_refusal()`:

- un **lucchetto per rete+canale** (`ircgame.ChannelLock`): un file
  `<rete>.<canale>` sotto `IRCGAME_LOCKS`, tenuto con `flock` per tutta la
  partita; dentro gioco, pid, inizio. Si molla a fine partita (dalla sync dopo
  ogni giro del loop, qualunque strada abbia chiuso); un processo morto lo
  molla da solo, il kernel scioglie il flock, quindi il pid morto non si
  ripulisce a mano. Le partite riprese da disco dopo un riavvio (Trivial,
  Sillabah) lo riprendono. Senza `IRCGAME_LOCKS` il lucchetto e' spento;
- un **bot di giochi esterno** (`IRCGAME_FOREIGN_BOTS`: entra su invito, esce
  a fine partita) nel canale, dal NAMES e da JOIN/PART/QUIT, conta come
  partita in corso.

Il rifiuto e' una riga: «C'è già una partita di Trivial in corso.». I giochi
passivi (le suore, il love) non aprono partite e non c'entrano.
