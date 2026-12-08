# Caccia alle suore — spec misurata su `rex` (EFnet)

Il gioco delle papere del bot "rex", ricostruito con le stesse semantiche in un sidecar
nuovo, con i messaggi in italiano, che accetta anche `!bang` e `!bef` oltre a `.bang` e
`.bef`. E con le suore al posto delle papere: la meccanica è quella delle papere di rex,
la fauna è un'altra.

## Provenienza dei dati

Non è dedotto dalla documentazione di nessun plugin: è **misurato** sullo scrollback del
canale di rex, 1034 righe di `rex` in poco più di due settimane. Le righe citate qui sotto
sono verbatim, con i nick dei giocatori sostituiti e il canale scritto `#chan`.

## Meccanica misurata

### Comparsa

Una riga sola, arte ASCII + richiamo:

    ・゜゜・。。・゜ ゜\_O< QUACK!
    ・゜゜ ・。。・゜゜\_0< quack!
    ・゜゜・。 。・゜゜\_ø< FLAP FLAP!

Tre cose, tutte volute:

1. **La testa cambia** a ogni comparsa: `O`, `0`, `o`, `ø`, `ö`, `ó`.
2. **Il richiamo cambia**: `QUACK!`, `quack!`, `FLAP FLAP!`.
3. **Dentro la riga ci sono spazi a larghezza zero** (`U+200B`) piazzati a caso, sia
   nell'arte sia dentro la parola del richiamo (`QU​ACK!` sono due pezzi). Serve a rompere
   il copia-incolla: chi copia la riga e la rimanda si porta dietro i caratteri non
   stampabili.

### Cadenza

131 comparse misurate. Intervallo fra una e l'altra: **mediana 180 minuti**, quartili
59 / 180 / 278, coda fino a 20 ore. Non è un timer fisso: è un'estrazione a caso su una
finestra larga.

### La suora aspetta

La distinzione che conta: il DuckHunt di Rizon fa scappare la
papera dopo due minuti, **rex no** — la sua aspetta che qualcuno spari. Misurato: uccisioni
a `651.941`, `923.825` e `162.149` secondi dalla comparsa. Quindi qui la suora **non se ne
va**, e il tempo che finisce nell'annuncio è tutto il tempo passato dalla comparsa.

### `.bang`

| situazione | risposta di rex |
|---|---|
| c'è la papera | `alice you shot a duck in 4.417 seconds! You have killed 15 ducks in #chan.` |
| non c'è | `(bob) There is no duck! What are you shooting at?` |
| inceppamento | `(alice) Your gun jammed! You can try again in 7 seconds.` |

Il singolare è rispettato: `You have killed 1 duck in #chan.`

### `.bef`

| situazione | risposta di rex |
|---|---|
| c'è la papera | `carol you befriended a duck in 11.574 seconds! You have made friends with 15 ducks in #chan.` |
| non c'è | `(dave) You tried befriending a non-existent duck. That's freaking creepy.` |
| rifiuto | `(carol) Who knew ducks could be so picky? You can try again in 7 seconds.` |
| rifiuto (variante) | `(erin) The duck said no, maybe bribe it with some pizza? Ducks love pizza don't they? You can try again in 7 seconds.` |

### Fallimento e penalità

Inceppamento e rifiuto **non consumano la papera**: resta lì. Chi ha fallito prende
**7 secondi di penalità**, e nella finestra i suoi tentativi sono ignorati in silenzio —
misurato: `.bang` al secondo :24 (inceppato), `.bang` al :28 **nessuna risposta**,
`.bang` al :31 uccisione.

Frequenza dei fallimenti sul campione (piccolo, dichiarato tale): 3 inceppamenti su ~23
colpi con papera presente, 3 rifiuti su ~10 tentativi di amicizia. Implementati come
15% e 30%, parametrici.

### Statistiche

    .ducks    -> frank has killed 37 ducks and befriended 36 ducks in #chan.
    .killers  -> (grace) Duck killer scores in #chan: **grace**: 164 • **heidi**: 76 • ... (troncata con "...")

Il nome nella classifica è in **grassetto** e minuscolo, i punteggi separati da `•`, e la
riga viene troncata: rex non manda mai un muro di testo.

## Cosa cambia da noi

* **Suore, non papere.**
* **Italiano.**
* **`!bang` e `!bef` oltre a `.bang` e `.bef`.** Idem per le statistiche.
* **`pew` e `pewpew` sono alias di `bang`**, col punto come col botto: `.pew`, `!pew`,
  `.pewpew`, `!pewpew`.
* **I canali sono configurazione** (`SUORE_NETS`), ognuno con la sua cadenza.
* Il conteggio è **per nick e per canale**, come rex. Nessun host, nessun ident, nessun
  IP nello stato: solo il nick, come in tutti gli altri sidecar.

## Cosa NON è stato replicato

`.pun`, `.soup`, i titoli delle URL e il resto del repertorio di rex: quello è un altro
bot, non il gioco.

## La suora dorata (aggiunta nostra, NON è di rex)

La papera d'oro è di DuckHunt, non di rex: nel log misurato di rex **non compare mai**.
È dichiaratamente un'aggiunta, non una semantica ricostruita.

* Compare con probabilità `SUORE_GOLDEN` (default 8%), arte e richiamo suoi.
* **Regge da 3 a 6 colpi.** Ogni `.bang`/`.bef` riuscito le toglie una vita e lo annuncia;
  solo l'ultimo la porta via e conta come presa. Vale anche per l'amicizia, altrimenti
  `.bef` sarebbe la scorciatoia che annulla il senso della cosa.
* Chi la colpisce senza finirla **non prende penalità**: ha fatto la sua parte.
* Il punteggio tiene un contatore `golden` a parte, mostrato nella riga finale.

**Colore** (storia): all'inizio il colore era stato tolto, perché un canale aveva `+c` e
le righe colorate cadevano. È tornato, «un po' di colore lamer», con le emoji di Natale,
quando nessun canale delle suore aveva più `+c`. Ora la comparsa ha il rosario a lucine, il
canto rosso e verde (giallo e arancio la dorata, che resta in grassetto) e due emoji in coda;
`\_†< ` resta nudo e contiguo perché lo leggono `suore_stats.py` e il backfill dai log. Se
un canale rimette `+c`, lì il colore va tolto. Il `\x0F` di chiusura è obbligatorio o il
grassetto cola nello scrollback.
