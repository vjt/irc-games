// disagio.sniffo.org: the ⚡ Disagia button and the dataset grid.
// Phrases come from frasi.js (build.py, from love.py DISAGIO_PHRASES).
// Everything goes in with textContent: the nick is whatever the visitor types.
(function () {
  "use strict";
  const FRASI = window.DISAGIO || [];
  const BORDI = ["purple", "cyan", "pink", "emerald", "amber", "indigo"];
  const PAGINA = 12;

  const form = document.getElementById("dis-form");
  const nickIn = document.getElementById("dis-nick");
  const out = document.getElementById("dis-out");
  const conta = document.getElementById("dis-count");
  const grid = document.getElementById("dis-grid");
  const more = document.getElementById("dis-more");
  document.getElementById("dis-total").textContent = FRASI.length;

  // Empty field: the misery lands on "someone", in the page's language; in Italian on gino (vjt).
  const QUALCUNO = {
    it: "gino", en: "someone", es: "alguien", fr: "quelqu'un",
    pt: "alguém", ru: "кто-то", ja: "誰か", zh: "某人",
  }[(document.documentElement.lang || "it").slice(0, 2)] || "gino";

  function nick() {
    return nickIn.value.trim() || QUALCUNO;
  }

  // The visitor's nick, shared with the seggio (ancora-di-piu/voto.js) through
  // this browser's localStorage only, never sent.
  const CHIAVE = "disagio.nick";
  try { nickIn.value = localStorage.getItem(CHIAVE) || ""; } catch (e) { /* no storage */ }
  function salva() {
    try {
      const v = nickIn.value.trim();
      if (v) localStorage.setItem(CHIAVE, v); else localStorage.removeItem(CHIAVE);
    } catch (e) { /* no storage */ }
  }
  nickIn.addEventListener("change", salva);

  // A deck, not a die (vjt): every phrase once before any comes back, across reloads too. What was
  // shown stays in this browser as a hash of its text, so adding or removing phrases keeps the rest
  // seen. All seen: the deck starts over, never with the one shown last.
  const VISTE = "disagio.viste";
  const hash = (s) => { let x = 5381; for (let k = 0; k < s.length; k++) x = (x * 33 ^ s.charCodeAt(k)) >>> 0; return x.toString(36); };
  let viste;
  try { viste = new Set(JSON.parse(localStorage.getItem(VISTE) || "[]")); } catch (e) { viste = new Set(); }
  let ultima = -1;
  function pesca() {
    const tutte = FRASI.map(function (_, i) { return i; });
    let resto = tutte.filter(function (i) { return !viste.has(hash(FRASI[i])); });
    if (!resto.length) {
      viste.clear();
      resto = tutte.filter(function (i) { return i !== ultima; });
      if (!resto.length) resto = tutte;
    }
    const i = resto[Math.floor(Math.random() * resto.length)];
    viste.add(hash(FRASI[i]));
    ultima = i;
    try { localStorage.setItem(VISTE, JSON.stringify(Array.from(viste))); } catch (e) { /* no storage */ }
    return i;
  }

  let timer = null;
  let generati = 0;
  form.addEventListener("submit", function (e) {
    e.preventDefault();
    salva();
    if (!FRASI.length) return;
    const testo = FRASI[pesca()].replace(/\{to\}/g, nick());
    clearInterval(timer);
    out.textContent = "";
    let k = 0;
    // ~42 token/s, the slop canon.
    timer = setInterval(function () {
      k += 2;
      out.textContent = testo.slice(0, k);
      if (k >= testo.length) clearInterval(timer);
    }, 24);
    conta.textContent = ++generati;
    const r = form.getBoundingClientRect();
    if (window.Slopstrap) window.Slopstrap.sparkleBurst(r.right - 60, r.top + 20, 10);
  });

  document.getElementById("dis-copy").addEventListener("click", function () {
    const t = out.textContent;
    if (navigator.clipboard && t) navigator.clipboard.writeText(t).catch(function () {});
  });

  let mostrate = 0;
  function card(i) {
    const a = document.createElement("article");
    a.className = "slop-card dis-card slop-border-l-" + BORDI[i % BORDI.length];
    const n = document.createElement("div");
    n.className = "dis-num";
    n.textContent = "#" + String(i + 1).padStart(3, "0");
    const p = document.createElement("p");
    p.className = "slop-mt-1";
    p.dataset.i = i;
    p.textContent = FRASI[i].replace(/\{to\}/g, nick());
    a.append(n, p);
    return a;
  }
  function carica() {
    const fino = Math.min(FRASI.length, mostrate + (mostrate ? FRASI.length : PAGINA));
    for (; mostrate < fino; mostrate++) grid.append(card(mostrate));
    more.hidden = mostrate >= FRASI.length;
  }
  more.addEventListener("click", carica);
  nickIn.addEventListener("input", function () {
    grid.querySelectorAll("p[data-i]").forEach(function (p) {
      p.textContent = FRASI[+p.dataset.i].replace(/\{to\}/g, nick());
    });
  });
  carica();
})();
