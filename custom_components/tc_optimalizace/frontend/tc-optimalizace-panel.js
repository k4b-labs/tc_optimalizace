// Panel „TČ Optimalizace“ (postranní menu HA) a stejná karta do libovolného dashboardu (custom:tc-optimalizace-card).
// Čistý web component bez závislostí.
const DOMAIN = "tc_optimalizace";
const NARROW = 600;      // užší panel má menší okraje

const fmt = (v, d = 1, unit = "") =>
  v === null || v === undefined || Number.isNaN(v) ? "—" : `${(Number(Number(v).toFixed(d)) || 0).toLocaleString("cs-CZ", { minimumFractionDigits: d, maximumFractionDigits: d })}${unit ? " " + unit : ""}`;
const pct = (v, d = 0) => (v === null || v === undefined ? "—" : fmt(v * 100, d, "%"));
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const tm = (iso) => (iso ? new Date(iso).toLocaleString("cs-CZ", { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" }) : "");

// Barvy v celém panelu: jedna barva = jedna věc. Pevné, aby je motiv HA nezměnil na stejné.
const C = {
  an: "#ffa600",      // ohřev akumulační nádrže = topení
  tuv: "#2196f3",     // ohřev TUV
  tank: "#26a69a",    // teplota nádrže
  energy: "#ab47bc",  // spotřeba elektřiny
  cap: "#8d6e63",     // omezení výkonu
  house: "#78909c",   // dům a ostatní
};
const dot = (c) => `<i class="dot" style="background:${c}"></i>`;

// Zvýraznění: spoušť má data-hl="klíč klíč2", značky v grafu a řádky tabulek mají data-s="klíče"; platí v rámci jedné karty
// (data-in = jiná karta, na kterou se po kliknutí přejde). Najetí myší zvýrazní dočasně, kliknutí natrvalo.
const leg = (hl, c, name) => `<button class="leg" data-hl="${hl}">${c ? dot(c) : ""}${name}</button>`;
const kpi = (v, l, hl, into) => `<div class="kpi" ${hl ? `data-hl="${hl}"${into ? ` data-in="${into}"` : ""} role="button" tabindex="0"` : ""}><div class="v">${v}</div><div class="l">${l}${hl && into ? ' <span class="go">v grafu ›</span>' : ""}</div></div>`;
const kset = (name, c, items) => `<div class="set" style="border-color:${c}"><h3>${name}</h3><div class="kpis">${items.join("")}</div></div>`;
// mezera, na které se nesmí zalomit: mezi číslem a jednotkou, uvnitř data
const NOBR = /(\d) (?=(?:°C|%|kWh|kW|min|h)(?![a-zá-ž]))|(\d\.) (?=\d)/gi;
const hm = (t) => new Date(t).toLocaleTimeString("cs-CZ", { hour: "2-digit", minute: "2-digit" });
const dayKey = (t) => new Date(t).toLocaleDateString("sv-SE");
// dělení osy na kulaté hodnoty
const nice = (max, n = 4, min = 0) => {
  const raw = max / n, p = 10 ** Math.floor(Math.log10(raw)), f = raw / p;
  const step = Math.max(min, (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * p);
  return { step, top: Math.ceil(max / step - 1e-9) * step };
};
const HOWTO = `Panel jde vložit do kteréhokoli dashboardu jako karta:

1. Otevřete dashboard (třeba Tepelné čerpadlo) a nahoře zapněte úpravy (tužka).
2. Tlačítkem + přidejte novou záložku, pojmenujte ji a jako typ zobrazení vyberte Panel (jedna karta).
3. V nové záložce dejte Přidat kartu a vyhledejte „TČ Optimalizace“.

Záložku pak jde upravovat i přesunout do jiného panelu jako každou jinou. Když karta v seznamu není, zavřete a znovu otevřete aplikaci.`;

const KIND = {
  safety: ["Pojistka", "var(--error-color, #db4437)"],
  experiment: ["Test", C.house],
  curve: ["Křivka", C.house],
  approved: ["Schváleno", "var(--success-color, #43a047)"],
  rejected: ["Zamítnuto", "var(--secondary-text-color)"],
  auto: ["Automaticky", "var(--success-color, #43a047)"],
  baseline: ["Výchozí stav", C.house],
  info: ["Info", "var(--secondary-text-color)"],
};

// řádky srovnání: [název, klíč ukazatele, desetinná místa, jednotka, směr (−1 méně je lépe, 1 více je lépe, 0 bez hodnocení),
// přepočet na počasí]
const GROUPS = [
  ["Ohřev AN (topení)", C.an, [
    ["Ohřevy AN za den", "an", 0, "×", -1, true],
    ["Délka jednoho ohřevu AN", "an_run", 1, "min", 1, false],
    ["Doba ohřevu AN za den", "an_h", 1, "h", 0, true],
    ["Odhad COP topení", "cop", 2, "", 1, false],
    ["Elektrokotel při topení za den", "biv", 0, "min", -1, true],
  ]],
  ["Ohřev TUV", C.tuv, [
    ["Ohřevy TUV za den", "tuv", 1, "×", -1, false],
    ["Spotřeba na TUV za den", "e_d", 1, "kWh", -1, false],
    ["Běh cirkulace za den", "circ", 1, "h", 0, false],
  ]],
  ["Teplota nádrže", C.tank, [["Průměrná teplota nádrže", "tank", 1, "°C", 0, false]]],
  ["Spotřeba a starty TČ", C.energy, [
    ["Odhad spotřeby za den", "e", 1, "kWh", -1, true],
    ["Spotřeba na topení za den", "e_h", 1, "kWh", -1, true],
    ["Všechny starty TČ za den", "starts", 0, "×", -1, true],
  ]],
  ["Dům a podlaha", C.house, [
    ["Teplota v domě (průměr)", "house", 2, "°C", 0, false],
    ["Čas pod požadovanou teplotou", "below", 1, "%", 0, false],
    ["Starty čerpadla podlahy za den", "pump", 0, "×", -1, true],
    ["Běh čerpadla podlahy za den", "pump_h", 1, "h", 0, true],
    ["Venkovní teplota (průměr)", "out", 1, "°C", 0, false],
  ]],
];
// změna proti výchozímu stavu; teplo a doby se dělí denostupni, počty startů se přepočtou podle toho, jak se v tomto domě
// mění s venkovní teplotou (d.wx, stejně jako score.py)
let WX = null;
const atWeather = (x, o, key) => (WX?.[key] == null || x.out == null || o.out == null ? (x[key] / x.dd) * ((x.dd + o.dd) / 2) : x[key] * Math.exp((WX[key] * (o.out - x.out)) / 2));
const relChange = (m, b, key, weather, step) => {
  if (!m || !b || m[key] == null || !b[key]) return null;
  if (!weather) return m[key] / b[key] - 1;
  if (!(m.dd > 0.5) || !(b.dd > 0.5)) return null;
  // zkoušky topení střídají dny a podlaha si mezi nimi teplo půjčuje: porovnává se stejné množství dodaného tepla
  const heat = (x) => (x.e_h || 0) * (x.cop || 0), test = step && step.kind === "lever" && step.key !== "dhw";
  // jen v jednom období omezený výkon: teplo z výkonu v % odhadnout nejde, bere se stejné, u zkoušek podle ohřevu nádrže
  const blind = !(m.real && b.real) && Math.abs((m.cap || 0) - (b.cap || 0)) > 0.1;
  // skutečné teplo při omezeném výkonu podle rychlosti ohřevu nádrže (score.heat_ratio)
  const said = m.pct / b.pct, seen = m.rate / b.rate, known = said > 0 && seen > 0;
  const fix = !blind ? 1 : known ? Math.max(Math.min(said, 1), Math.min(Math.max(said, 1), seen)) / said : null;
  const r = test && fix && heat(m) && heat(b) ? (heat(m) / m.dd / (heat(b) / b.dd)) * fix : 1;
  if (key === "starts" && m.starts_h != null && b.starts_h != null) {
    const d = test ? 0 : 1;
    return (atWeather(m, b, "starts_h") / r + d * m.starts_d) / (atWeather(b, m, "starts_h") + d * b.starts_d) - 1;
  }
  if (key === "an" || key === "pump") return atWeather(m, b, key) / (key === "an" ? r : 1) / atWeather(b, m, key) - 1;
  if (blind && (key === "e" || key === "e_h")) {
    if (!m.cop || !b.cop) return null;
    const td = (b.e_d || 0) * (!test && m.tuv && b.tuv ? m.tuv / b.tuv : 1);
    return key === "e_h" ? b.cop / m.cop - 1 : (b.e_h * (b.cop / m.cop) + td) / (b.e_h + (b.e_d || 0)) - 1;
  }
  if (test && !blind && key !== "pump_h" && key !== "biv" && heat(m) && heat(b)) {
    if (key === "e_h") return b.cop / m.cop - 1;
    if (key === "e") return (b.e_h * (b.cop / m.cop) + (m.e_d || 0)) / (b.e_h + (b.e_d || 0)) - 1;
    return (m[key] / heat(m)) / (b[key] / heat(b)) - 1;
  }
  if (key === "e") {
    const dd = (m.dd + b.dd) / 2, n = (x) => ((x.e_h || 0) / x.dd) * dd + (x.e_d || 0);
    return n(m) / n(b) - 1;
  }
  return (m[key] / m.dd) / (b[key] / b.dd) - 1;
};
const signPct = (c) => (Math.abs(c) < 0.005 ? "0 %" : `${c > 0 ? "+" : "−"}${Math.abs(c * 100).toFixed(0)} %`);

// nastavení v záloze po skupinách: [název, barva, rozpoznání podle entity_id]
const SETTING_GROUPS = [
  ["Voda do topení (ekvitermní křivka)", C.an, (e) => /ekv_/.test(e)],
  ["TUV a cirkulace", C.tuv, (e) => /tuv|cirkulace/.test(e)],
  ["Omezení výkonu (noční režim)", C.cap, (e) => /nocni/.test(e)],
  ["Dům a podlaha", C.house, (e) => /topeni|komfort|letni/.test(e)],
  ["Ostatní nastavení TČ", C.house, () => true],
];
const showVal = (v, unit) => (v === true ? "zapnuto" : v === false ? "vypnuto" : typeof v === "number" ? `${v.toLocaleString("cs-CZ")}${unit ? " " + unit : ""}` : esc(v ?? "—"));

const CONFIRM = {
  disable: ["Vypnout optimalizaci? Přestane měřit, vyhodnocovat i cokoli měnit. Rozdělaná zkouška se zruší, nastavení v TČ jinak zůstane.", "Vypnout"],
  delete_backup: ["Smazat tuto zálohu? Nejde to vrátit.", "Smazat"],
  restore_backup: ["Obnovit nastavení z této zálohy? Všechny hodnoty včetně požadované teploty TUV se postupně zapíšou do TČ (může to trvat několik minut) a optimalizace přejde na Jen měřit. Současné nastavení se předtím samo zálohuje.", "Obnovit"],
  resp_again: ["Změřit odezvu domu znovu? Podlaha se nechá stát, dokud dům neklesne o 0,2 °C (nejdéle 10 h). Začne to, jakmile to půjde; rozdělaná zkouška se nejdřív dokončí.", "Změřit znovu"],
  restore: ["Vrátit původní nastavení TČ a přepnout na režim Jen měřit?", "Obnovit"],
};

// seznam změn k lepšímu / horšímu: každá položka zvlášť a nikdy se nezalomí uprostřed čísla
const effects = (list, cls) => (list && list.length ? `<div class="eff ${cls}">${list.map((x) => `<span>${esc(x)}</span>`).join("")}</div>` : "");

// ---------------------------------------------------------------- Před a po: grafy, protokol v PDF a data v CSV
// Grafy se kreslí stejnou funkcí do panelu (barvy motivu) i do PDF (černá na bílé).
const R0 = "#78909c", R1 = "#5c6bc0";      // před, po
const INK = { fg: "#212121", mut: "#616161", grid: "#dddddd", bg: "#ffffff", good: "#2e7d32", bad: "#c62828" };
const THEME = { fg: "var(--primary-text-color)", mut: "var(--secondary-text-color)", grid: "var(--divider-color)", bg: "var(--card-background-color)", good: "var(--success-color,#43a047)", bad: "var(--error-color,#db4437)" };
// [klíč, název, jednotka, desetinná místa, směr: −1 méně je lépe, 1 více je lépe]
const RCH = [["e", "Spotřeba elektřiny", "kWh/den", 1, -1], ["an", "Ohřevy AN", "za den", 1, -1], ["starts", "Starty TČ", "za den", 1, -1],
  ["tuv", "Ohřevy TUV", "za den", 1, -1], ["pump", "Starty čerpadla podlahy", "za den", 1, -1], ["an_run", "Délka ohřevu AN", "min", 1, 1], ["cop", "Odhad COP topení", "", 2, 1]];
const rtext = (x, y, s, c, size = 11, more = "") => `<text x="${x}" y="${y}" fill="${c}" font-size="${size}" ${more}>${esc(s)}</text>`;
const rday = (iso) => (iso ? `${Number(iso.slice(8, 10))}. ${Number(iso.slice(5, 7))}. ${iso.slice(0, 4)}` : "—");
const rpct = (v, d = 0) => (Math.abs(v * 100) < 0.5 / 10 ** d ? fmt(0, d, "%") : `${v > 0 ? "+" : "−"}${fmt(Math.abs(v) * 100, d, "%")}`);
const rtone = (c, dir, k) => (!c || !c.sure ? k.mut : c.v * dir > 0 ? k.good : k.bad);

// Zvýraznění a popisky v panelu; do PDF (INK) se neviditelné plochy nekreslí. Klíče: ukazatel (e, an, …), období r0 / r1, den rd-…
const repMark = (keys) => `class="m" data-s="${keys}"`;
const repHit = (k, hl, tip, tag, attrs) => (k === THEME ? `<${tag} class="hit" data-hl="${hl}" data-tip="${esc(tip)}" ${attrs}/>` : "");
const repDayTip = (d, i, r) => [`${rday(d.date)} (${i ? "po" : "před"})`, d.out == null ? "" : `venku ${fmt(d.out, 1, "°C").replace("-", "−")}`,
  `spotřeba ${d.e == null ? "nejde odhadnout (omezený výkon)" : fmt(d.e, 1, "kWh") + (r.real ? "" : " (odhad)")}`,
  `starty TČ ${fmt(d.starts, 0)}×, ohřevy AN ${fmt(d.an, 0)}×, TUV ${fmt(d.tuv, 0)}×`,
  d.house == null ? "" : `dům ${fmt(d.house, 2, "°C")}${d.dev == null ? "" : `, požadovaná ${fmt(d.house - d.dev, 1, "°C")}`}`,
  d.used ? "" : "do srovnání se nepočítá (jiné počasí)"].filter(Boolean).join("\n");
const repTip = (r, key, name, unit, dec) => {
  const [a, b] = r.norm[key] || [r.base.m[key], r.after.m[key]], c = r.changes[key];
  return [`${name}${key === "e" && !r.real ? " (odhad)" : ""}`, `před ${fmt(a, dec)}, po ${fmt(b, dec)} ${unit}`,
    c?.v == null ? "" : `změna ${rpct(c.v)}${c.ci == null ? "" : ` ± ${fmt(c.ci * 100, 0)} %`}`, c?.v == null ? "" : c.sure ? "průkazný rozdíl" : "neprůkazné, může být náhoda"].filter(Boolean).join("\n");
};

// změna v % s intervalem nejistoty
function repChange(r, W, k) {
  const list = RCH.filter(([key]) => r.changes[key]?.v != null), L = Math.min(170, W * 0.4), RR = 48, row = 30, H = list.length * row + 34;
  const max = Math.min(2, Math.max(0.1, ...list.map(([key]) => Math.abs(r.changes[key].v) + (r.changes[key].ci || 0))));
  const { step, top } = nice(max, 2, 0.05), w = W - L - RR, x = (v) => L + (w / 2) * (1 + Math.max(-top, Math.min(top, v)) / top);
  let s = "";
  for (let v = -top; v <= top + 1e-9; v += step) s += `<line x1="${x(v)}" x2="${x(v)}" y1="4" y2="${H - 26}" stroke="${Math.abs(v) < 1e-9 ? k.mut : k.grid}"/>${rtext(x(v), H - 10, rpct(v), k.mut, 11, 'text-anchor="middle"')}`;
  list.forEach(([key, name, unit, dec, dir], i) => {
    const c = r.changes[key], y = 4 + row * i + row / 2, col = rtone(c, dir, k), a = Math.min(x(0), x(c.v));
    s += `<g ${repMark(key)}>` + rtext(0, y + 4, name, k.fg, 12) + `<rect x="${a}" y="${y - 7}" width="${Math.max(1, Math.abs(x(c.v) - x(0)))}" height="14" rx="2" fill="${col}" fill-opacity="${c.sure ? 1 : 0.55}"/>`;
    if (c.ci != null) s += `<path d="M${x(c.v - c.ci)} ${y}H${x(c.v + c.ci)}M${x(c.v - c.ci)} ${y - 4}v8M${x(c.v + c.ci)} ${y - 4}v8" stroke="${k.fg}" stroke-width="1.2" fill="none"/>`;
    s += rtext(W, y + 4, rpct(c.v), col, 12, 'text-anchor="end" font-weight="bold"') + "</g>"
      + repHit(k, key, repTip(r, key, name, unit, dec), "rect", `x="0" y="${4 + row * i}" width="${W}" height="${row}"`);
  });
  return { s, H };
}

// dvojice sloupců před / po, hodnoty přepočtené na stejné počasí
function repBars(r, W, k) {
  const list = RCH.filter(([key]) => r.norm[key]?.every((v) => v != null)), H = 170, n = list.length, bw = W / n, base = H - 34;
  let s = "";
  list.forEach(([key, name, unit, dec], i) => {
    const [a, b] = r.norm[key], m = Math.max(a, b) || 1, h = (v) => (base - 22) * (v / m), w = Math.min(34, bw * 0.34), c = bw * (i + 0.5);
    const words = name.replace("čerpadla podlahy", "čerpadla").replace("Spotřeba elektřiny", "Spotřeba").split(" ");
    [[a, R0, c - w - 1], [b, R1, c + 1]].forEach(([v, col, x], j) => {
      s += `<rect ${repMark(`${key} r${j}`)} x="${x}" y="${base - h(v)}" width="${w}" height="${h(v)}" rx="2" fill="${col}"/>${rtext(x + w / 2, base - h(v) - 5, fmt(v, 1), k.fg, 11, 'text-anchor="middle"')}`;
    });
    s += rtext(c, base + 14, words.join(" "), k.fg, Math.min(11, bw / 7.2), 'text-anchor="middle"') + rtext(c, base + 27, key === "e" ? "kWh/den" : unit, k.mut, 10, 'text-anchor="middle"')
      + repHit(k, key, repTip(r, key, name, unit, dec), "rect", `x="${bw * i}" y="0" width="${bw}" height="${H}"`);
  });
  return { s: s + `<line x1="0" x2="${W}" y1="${base}" y2="${base}" stroke="${k.mut}"/>`, H };
}

// každý den jako bod: vodorovně venkovní teplota, svisle ukazatel; přímka = průběh v daném období
function repScatter(r, W, k, key, unit) {
  const H = 210, L = 34, RR = 8, T = 20, B = 34, g = [r.base.days, r.after.days].map((l) => l.filter((d) => d[key] != null && d.out != null)), all = g.flat();
  if (!all.length) return { s: "", H: 0 };
  const x0 = Math.floor(Math.min(...all.map((d) => d.out)) - 0.5), x1 = Math.ceil(Math.max(...all.map((d) => d.out)) + 0.5);
  const { step, top } = nice(Math.max(1, ...all.map((d) => d[key])), 4), x = (v) => L + ((W - L - RR) * (v - x0)) / (x1 - x0), y = (v) => T + (H - T - B) * (1 - v / top);
  let s = rtext(0, 11, unit, k.mut, 11), hits = "";
  for (let v = 0; v <= top + 1e-9; v += step) s += `<line x1="${L}" x2="${W - RR}" y1="${y(v)}" y2="${y(v)}" stroke="${k.grid}"/>${rtext(L - 6, y(v) + 4, fmt(v, step < 1 ? 1 : 0), k.mut, 11, 'text-anchor="end"')}`;
  const xs = Math.max(1, Math.ceil((x1 - x0) / 7));
  for (let v = x0; v <= x1; v += xs) s += rtext(x(v), H - 18, fmt(v, 0).replace("-", "−"), k.mut, 11, 'text-anchor="middle"');
  s += rtext(L + (W - L - RR) / 2, H - 3, "průměrná venkovní teplota dne (°C)", k.mut, 11, 'text-anchor="middle"');
  g.forEach((l, i) => {
    const col = i ? R1 : R0, u = l.filter((d) => d.used);
    if (u.length >= 4) {
      const mx = u.reduce((a, d) => a + d.out, 0) / u.length, my = u.reduce((a, d) => a + d[key], 0) / u.length;
      const sxx = u.reduce((a, d) => a + (d.out - mx) ** 2, 0), b = sxx ? u.reduce((a, d) => a + (d.out - mx) * (d[key] - my), 0) / sxx : 0;
      const lo = Math.min(...u.map((d) => d.out)), hi = Math.max(...u.map((d) => d.out)), f = (o) => Math.max(0, Math.min(top, my + b * (o - mx)));
      if (hi - lo >= 2) s += `<line ${repMark(`${key} r${i}`)} x1="${x(lo)}" y1="${y(f(lo))}" x2="${x(hi)}" y2="${y(f(hi))}" stroke="${col}" stroke-width="2"/>`;
    }
    // před = čtverec, po = kolečko; nepoužité dny (jiné počasí) jen obrysem
    l.forEach((d) => {
      const st = d.used ? `fill="${col}" fill-opacity=".8"` : `fill="none" stroke="${col}" stroke-opacity=".6"`;
      const m = repMark(`${key} r${i} rd-${d.date}`);
      s += i ? `<circle ${m} cx="${x(d.out)}" cy="${y(d[key])}" r="4" ${st}/>` : `<rect ${m} x="${x(d.out) - 3.5}" y="${y(d[key]) - 3.5}" width="7" height="7" ${st}/>`;
      hits += repHit(k, `rd-${d.date}`, repDayTip(d, i, r), "circle", `cx="${x(d.out)}" cy="${y(d[key])}" r="10"`);
    });
  });
  return { s: s + hits, H };
}

// teplota v domě po dnech, aby bylo vidět, že úspora není na úkor pohodlí
function repHouse(r, W, k) {
  const H = 170, L = 34, T = 20, B = 24, gap = 14, a = r.base.days, b = r.after.days, all = [...a, ...b].filter((d) => d.house != null);
  if (!all.length) return { s: "", H: 0 };
  const sp = all.filter((d) => d.dev != null).map((d) => d.house - d.dev), v = [...all.map((d) => d.house), ...sp];
  const lo = Math.floor((Math.min(...v) - 0.3) * 2) / 2, hi = Math.ceil((Math.max(...v) + 0.3) * 2) / 2, y = (t) => T + (H - T - B) * (1 - (t - lo) / (hi - lo));
  const w = (W - L - gap) / (a.length + b.length), step = hi - lo > 3 ? 1 : 0.5;
  let s = rtext(0, 11, "°C", k.mut, 11);
  for (let t = lo; t <= hi + 1e-9; t += step) s += `<line x1="${L}" x2="${W}" y1="${y(t)}" y2="${y(t)}" stroke="${k.grid}"/>${rtext(L - 6, y(t) + 4, fmt(t, 1), k.mut, 11, 'text-anchor="end"')}`;
  [[a, L, R0, "před"], [b, L + w * a.length + gap, R1, "po"]].forEach(([l, x0, col, name], j) => {
    const p = l.map((d, i) => [x0 + w * (i + 0.5), d]).filter(([, d]) => d.house != null);
    if (!p.length) return;
    const q = p.filter(([, d]) => d.dev != null);
    if (q.length) s += `<path d="${q.map(([x, d], i) => `${i ? "L" : "M"}${x - w / 2} ${y(d.house - d.dev)}L${x + w / 2} ${y(d.house - d.dev)}`).join("")}" stroke="${k.mut}" stroke-dasharray="4 3" fill="none"/>`;
    s += `<path ${repMark(`house r${j}`)} d="${p.map(([x, d], i) => `${i ? "L" : "M"}${x} ${y(d.house)}`).join("")}" stroke="${col}" stroke-width="2" fill="none"/>${p.map(([x, d]) => `<circle ${repMark(`house r${j} rd-${d.date}`)} cx="${x}" cy="${y(d.house)}" r="2.5" fill="${col}"/>${repHit(k, `rd-${d.date}`, repDayTip(d, j, r), "rect", `x="${x - w / 2}" y="${T}" width="${w}" height="${H - T - B}"`)}`).join("")}`;
    s += rtext(x0 + (w * l.length) / 2, H - 6, name, k.mut, 11, 'text-anchor="middle"');
  });
  return { s, H };
}
const repSvg = ({ s, H }, W, label) => (H ? `<svg class="rep" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}">${s}</svg>` : "");

const repHouseText = (r) => {
  const a = r.base.m, b = r.after.m;
  if (a.house == null || b.house == null) return "";
  const d = (b.dev ?? b.house) - (a.dev ?? a.house);
  return `V domě bylo průměrně ${fmt(a.house, 1)} °C před a ${fmt(b.house, 1)} °C po${d < -0.1 ? `, proti požadované teplotě o ${fmt(-d, 1)} °C chladněji` : ", pohodlí se nezhoršilo"}.`;
};
const repHead = (r) => {
  const e = r.changes.e, what = r.real ? "Spotřeba elektřiny" : "Odhad spotřeby elektřiny";
  if (e.v == null) return "Spotřebu zatím nejde porovnat.";
  if (!e.sure) return `${what}: rozdíl zatím není průkazný (${rpct(e.v)} ± ${fmt((e.ci || 0) * 100, 0)} %)`;
  return `${what} ${e.v < 0 ? "klesla" : "stoupla"} o ${fmt(Math.abs(e.v) * 100, 0)} % (± ${fmt(e.ci * 100, 0)} %)`.replace("Odhad spotřeby elektřiny klesla", "Odhad spotřeby elektřiny klesl").replace("Odhad spotřeby elektřiny stoupla", "Odhad spotřeby elektřiny stoupl");
};
const repNotes = (r) => [
  r.stage === "final" ? "„Po“ jsou celé dny od nalezení nejlepšího nastavení." : "Hledání nejlepšího nastavení ještě běží. „Po“ je posledních 14 dní včetně zkoušek, výsledek je průběžný.",
  `Porovnávají se jen dny s podobnou venkovní teplotou: ${r.base.used} z ${r.base.n} dní před a ${r.after.used} z ${r.after.n} dní po. Topení, starty a spotřeba jsou přepočtené na stejné počasí (teplo na denostupně, počty podle toho, jak se ve vašem domě mění s venkovní teplotou), ohřevy TUV a starty s nimi ne.`,
  ...(r.guess ? ["Část dní běžela s omezeným výkonem. TČ pak hlásí nižší výkon v %, než odpovídá skutečnému teplu, proto se počítá se stejnou potřebou tepla jako před změnou a tyto dny v grafu spotřeby chybí."] : []),
  "Rozmezí ± je 95% interval spolehlivosti z rozdílů mezi dny. Rozdíl, který je menší než toto rozmezí, může být náhoda a je šedý.",
  r.real ? "Spotřeba je změřená elektroměrem na tepelném čerpadle." : "Spotřeba a COP jsou ODHAD z výkonu kompresoru a technického listu (±20–30 %), nejsou změřené elektroměrem. Počty startů, délky běhu a teploty jsou změřené.",
  "Výsledek platí pro tento dům. Vliv mělo i chování obyvatel, slunce a vítr, které se nepřepočítávají.",
];
// co je nastavené jinak než na začátku
const repSetup = (d) => {
  const o = d.originals || {}, v = d.values || {}, out = (d.levers || []).filter((l) => l.value && l.status !== "broken" && l.status !== "not_needed").map((l) => l.label);
  const bands = Object.entries(d.curve || {}).filter(([, b]) => b.base !== Math.round(o.korekce || 0)).map(([n, b]) => `${n}: ${b.base > 0 ? "+" : b.base < 0 ? "−" : ""}${Math.abs(b.base)} °C`);
  if (bands.length) out.push(`Korekce teploty vody podle venkovní teploty (${bands.join("; ")})`);
  [["w_hi", "horní teplota vody"], ["w_lo", "spodní teplota vody"], ["o_lo", "spodní venkovní teplota"], ["o_hi", "horní venkovní teplota"]].forEach(([k, n]) => {
    if (o[k] != null && v[k] != null && o[k] !== v[k]) out.push(`Ekvitermní křivka, ${n}: ${fmt(o[k], 0)} → ${fmt(v[k], 0)} °C`);
  });
  if (o.summer_temp != null && v.summer_temp != null && o.summer_temp !== v.summer_temp) out.push(`Teplota pro letní režim: ${fmt(o.summer_temp, 0)} → ${fmt(v.summer_temp, 0)} °C`);
  return out;
};
// řádky tabulky: [název, před, po, změna, směr]
const repRows = (r) => {
  const a = r.base.m, b = r.after.m, f = (v, d, u) => fmt(v, d, u);
  return [...RCH.map(([key, name, unit, dec, dir]) => {
    const [x, y] = r.norm[key] || [a[key], b[key]], c = r.changes[key];
    return [`${name}${key === "e" && !r.real ? " (odhad)" : ""}`, f(x, dec, unit), f(y, dec, unit), c, dir];
  }),
  ["Teplota v domě", f(a.house, 2, "°C"), f(b.house, 2, "°C")], ["Odchylka od požadované teploty", f(a.dev, 2, "°C"), f(b.dev, 2, "°C")],
  ["Čas pod požadovanou teplotou", pct(a.below, 1), pct(b.below, 1)], ["Elektrokotel při topení", f(a.biv, 0, "min/den"), f(b.biv, 0, "min/den")],
  ["Venkovní teplota", f(a.out, 1, "°C"), f(b.out, 1, "°C")]];
};
const repChangeText = (c) => (!c || c.v == null ? "" : `${rpct(c.v)}${c.ci == null ? "" : ` ± ${fmt(c.ci * 100, 0)} %`}`);

// --- stránky A4 (595 × 842 bodů) jako SVG
function repPages(d) {
  const r = d.report, k = INK, W = 595, H = 842, M = 40, IW = W - 2 * M;
  const ctx = document.createElement("canvas").getContext("2d"), font = "Roboto, 'Segoe UI', Arial, sans-serif";
  const wrap = (t, size, w) => {
    ctx.font = `${size}px ${font}`;
    const out = [""];
    t.split(" ").forEach((x) => {
      const n = out[out.length - 1] ? `${out[out.length - 1]} ${x}` : x;
      if (ctx.measureText(n).width * 1.03 > w && out[out.length - 1]) out.push(x); else out[out.length - 1] = n;
    });
    return out;
  };
  const pages = [];
  let s = "", y = 0;
  const para = (t, size = 10.5, col = k.fg, more = "", x = M, w = IW) => wrap(t, size, w).forEach((l) => { s += rtext(x, y, l, col, size, more); y += size * 1.45; });
  const h2 = (t) => { y += 14; s += rtext(M, y, t, k.fg, 13, 'font-weight="bold"'); y += 10; };
  const chart = (c, x = M) => { s += `<g transform="translate(${x} ${y})">${c.s}</g>`; y += c.H + 12; };
  const legend = () => { s += `<rect x="${M}" y="${y}" width="9" height="9" fill="${R0}"/>${rtext(M + 14, y + 8.5, "před optimalizací", k.mut, 10)}<circle cx="${M + 124}" cy="${y + 4.5}" r="4.5" fill="${R1}"/>${rtext(M + 133, y + 8.5, "po optimalizaci", k.mut, 10)}`; y += 24; };
  const end = () => { pages.push(s); s = ""; y = 56; };

  y = 58;
  s += rtext(M, y, "Optimalizace tepelného čerpadla: před a po", k.fg, 21, 'font-weight="bold"'); y += 20;
  para(`Před: ${rday(r.base.from)} – ${rday(r.base.to)}   ·   Po: ${rday(r.after.from)} – ${rday(r.after.to)}`, 11, k.mut);
  y += 6;
  const final = r.stage === "final", lines = wrap(repHead(r), 15, IW - 28), bh = lines.length * 21 + 40;
  s += `<rect x="${M}" y="${y}" width="${IW}" height="${bh}" rx="6" fill="#f3f4f8"/><rect x="${M}" y="${y}" width="5" height="${bh}" rx="2" fill="${rtone(r.changes.e, -1, k)}"/>`;
  const y1 = y + bh; y += 24;
  lines.forEach((l) => { s += rtext(M + 18, y, l, k.fg, 15, 'font-weight="bold"'); y += 21; });
  s += rtext(M + 18, y - 2, repHouseText(r), k.mut, 10.5); y = y1 + 8;
  if (!final) { y += 8; para("Průběžný výsledek: hledání nejlepšího nastavení ještě neskončilo.", 11, k.bad, 'font-weight="bold"'); }
  h2("Změna proti výchozímu stavu"); chart(repChange(r, IW, k));
  para("Úsečka ukazuje nejistotu (95 %). Zeleně je průkazné zlepšení, červeně zhoršení, šedě rozdíl, který může být náhoda.", 9.5, k.mut);
  h2("Před a po při stejném počasí"); y += 4; legend(); chart(repBars(r, IW, k)); end();

  s += rtext(M, y, "Den po dni", k.fg, 17, 'font-weight="bold"'); y += 16; legend();
  para("Každý bod je jeden den. Prázdné značky jsou dny s jiným počasím, které se do srovnání nepočítají.", 9.5, k.mut);
  h2(`Spotřeba podle venkovní teploty${r.real ? "" : " (odhad)"}`); y += 2; chart(repScatter(r, IW, k, "e", "kWh za den"));
  h2("Starty TČ podle venkovní teploty"); y += 2; chart(repScatter(r, IW, k, "starts", "startů za den"));
  h2("Teplota v domě (čárkovaně požadovaná)"); y += 2; chart(repHouse(r, IW, k)); end();

  s += rtext(M, y, "Statistiky", k.fg, 17, 'font-weight="bold"'); y += 22;
  const X = [M, M + 290, M + 390, M + IW], right = 'text-anchor="end"';
  s += rtext(X[1], y, "Před", k.mut, 10, right) + rtext(X[2], y, "Po", k.mut, 10, right) + rtext(X[3], y, "Změna", k.mut, 10, right); y += 6;
  repRows(r).forEach(([name, a, b, c, dir]) => {
    s += `<line x1="${M}" x2="${M + IW}" y1="${y}" y2="${y}" stroke="${k.grid}"/>`; y += 14;
    s += rtext(X[0], y, name, k.fg, 10.5) + rtext(X[1], y, a, k.fg, 10.5, right) + rtext(X[2], y, b, k.fg, 10.5, right) + rtext(X[3], y, repChangeText(c), rtone(c, dir, k), 10.5, right); y += 6;
  });
  const bullets = (list) => list.forEach((t) => { s += `<circle cx="${M + 3}" cy="${y - 3.5}" r="1.8" fill="${k.mut}"/>`; para(t, 10.5, k.fg, "", M + 13, IW - 13); y += 3; });
  y += 18; h2("Co optimalizace nastavila"); y += 8;
  const set = repSetup(d);
  bullets(set.length ? set : ["Zatím nic, nastavení je stejné jako na začátku."]);
  h2("Jak číst výsledky"); y += 8; bullets(repNotes(r)); end();
  const made = new Date(d.now).toLocaleDateString("cs-CZ");
  return pages.map((p, i) => `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" font-family="${font.replace(/'/g, "")}"><rect width="${W}" height="${H}" fill="#fff"/>${p}
    ${rtext(M, H - 26, `TČ Optimalizace · github.com/k4b-labs/tc_optimalizace · vytvořeno ${made}`, k.mut, 9)}${rtext(W - M, H - 26, `${i + 1} / ${pages.length}`, k.mut, 9, 'text-anchor="end"')}</svg>`);
}

// PDF bez knihoven: každá stránka je obrázek, proto sedí čeština i grafy na každém zařízení
async function repPdf(d) {
  const S = 2.5, W = 595, H = 842, imgs = [];
  for (const svg of repPages(d)) {
    const img = new Image();
    img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
    await img.decode();
    const c = document.createElement("canvas");
    c.width = Math.round(W * S); c.height = Math.round(H * S);
    const g = c.getContext("2d");
    g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height);
    g.drawImage(img, 0, 0, c.width, c.height);
    const b = atob(c.toDataURL("image/jpeg", 0.93).split(",")[1]);
    imgs.push({ w: c.width, h: c.height, data: Uint8Array.from(b, (x) => x.charCodeAt(0)) });
  }
  const enc = new TextEncoder(), parts = [], pos = [];
  let len = 0;
  const put = (x) => { const b = typeof x === "string" ? enc.encode(x) : x; parts.push(b); len += b.length; };
  const obj = (n, head, data) => { pos[n] = len; put(`${n} 0 obj\n${head}\n`); if (data) { put("stream\n"); put(data); put("\nendstream\n"); } put("endobj\n"); };
  put("%PDF-1.4\n");
  obj(1, "<< /Type /Catalog /Pages 2 0 R >>");
  obj(2, `<< /Type /Pages /Count ${imgs.length} /Kids [${imgs.map((_, i) => `${3 + i * 3} 0 R`).join(" ")}] >>`);
  imgs.forEach((im, i) => {
    const n = 3 + i * 3, draw = enc.encode(`q ${W} 0 0 ${H} 0 0 cm /I Do Q`);
    obj(n, `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${W} ${H}] /Resources << /XObject << /I ${n + 1} 0 R >> >> /Contents ${n + 2} 0 R >>`);
    obj(n + 1, `<< /Type /XObject /Subtype /Image /Width ${im.w} /Height ${im.h} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${im.data.length} >>`, im.data);
    obj(n + 2, `<< /Length ${draw.length} >>`, draw);
  });
  const xref = len;
  put(`xref\n0 ${pos.length}\n0000000000 65535 f \n${pos.slice(1).map((p) => `${String(p).padStart(10, "0")} 00000 n \n`).join("")}trailer\n<< /Size ${pos.length} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`);
  return new Blob(parts, { type: "application/pdf" });
}

// denní hodnoty pro Excel: středník a desetinná čárka, bez názvů entit a osobních údajů
function repCsv(r) {
  const cols = [["out", "venku °C", 2], ["dd", "denostupně", 2], ["e", r.real ? "spotřeba kWh (měřená)" : "spotřeba kWh (odhad)", 2], ["starts", "starty TČ", 1], ["an", "ohřevy AN", 1], ["tuv", "ohřevy TUV", 1], ["cop", "COP (odhad)", 2], ["house", "dům °C", 2], ["dev", "odchylka od požadované °C", 2]];
  const rows = [["období", "datum", "ve srovnání", ...cols.map((c) => c[1])]];
  [["před", r.base], ["po", r.after]].forEach(([n, g]) => g.days.forEach((d) => rows.push([n, d.date, d.used ? "ano" : "ne", ...cols.map(([key, , dec]) => (d[key] == null ? "" : d[key].toFixed(dec).replace(".", ",")))])));
  return new Blob(["﻿" + rows.map((x) => x.join(";")).join("\r\n") + "\r\n"], { type: "text/csv;charset=utf-8" });
}

class TcOptimalizacePanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._data = null;
    this._err = null;
    this._open = new Set(["det"]);   // podrobnosti jsou rozbalené; další zálohy a změny zůstanou i po obnovení dat
    this._pin = {};              // zvýraznění zapnuté kliknutím: id karty → klíče
    this._hover = null;          // zvýraznění pod myší: [id karty, klíče]
    this._events();
  }
  get _card() { return false; }
  set hass(h) {
    const first = !this._hass;
    this._hass = h;
    if (first) this._load(); else this._menuBtn();
  }
  set narrow(n) { this._narrow = n; this._menuBtn(); }
  set panel(p) { this._panel = p; }
  // tlačítko postranního menu jako v ostatních panelech: na telefonu, nebo když je menu skryté
  _menuBtn() {
    const b = this.shadowRoot.getElementById("sidebar");
    const narrow = this._narrow ?? matchMedia("(max-width: 870px)").matches;
    if (b) b.hidden = !(narrow || this._hass?.dockedSidebar === "always_hidden");
  }
  // šířka grafu v pixelech: graf se kreslí 1:1, aby popisky zůstaly čitelné i na telefonu
  _chartW() {
    const w = Math.min(this.clientWidth || 1000, 1400);
    return Math.max(240, w - (w < NARROW ? 2 * 8 + 2 * 12 : 2 * 16 + 2 * 16) - 2);
  }

  get _phone() { return !!this.clientWidth && this.clientWidth < NARROW; }
  // tabulka ohřevů: na telefonu den jako nadpis, v řádku jen čas a jednotky v záhlaví
  // cols: [záhlaví, záhlaví na telefonu, hodnota(e, telefon)]
  _eventTable(list, hl, cols) {
    const p = this._phone;
    let day = "";
    const rows = list.map((e) => {
      const k = dayKey(e.t0), id = hl(e);
      const head = p && k !== day ? `<tr class="day"><td colspan="${cols.length + 1}">${new Date(e.t0).toLocaleDateString("cs-CZ", { weekday: "long", day: "numeric", month: "numeric" })}</td></tr>` : "";
      day = k;
      return `${head}<tr data-hl="${id}" data-s="${id}"><td>${p ? hm(e.t0) : tm(e.t0)}</td>${cols.map((c) => `<td>${c[2](e, p)}</td>`).join("")}</tr>`;
    }).join("");
    return `<div class="scroll"><table class="${p ? "tight" : ""}"><tr><th>Začátek</th>${cols.map((c) => `<th>${p ? c[1] : c[0]}</th>`).join("")}</tr>${rows}</table></div>`;
  }
  // po vykreslení: hodnoty se nelámou a široké tabulky (.stk) se na telefonu změní na bloky „popis – hodnota“
  _tidy() {
    const w = document.createTreeWalker(this.shadowRoot, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      if (n.parentNode.localName === "style") continue;
      const t = n.data.replace(NOBR, "$1$2\u00a0");
      if (t !== n.data) n.data = t;
    }
    if (!this._phone) return;
    this.shadowRoot.querySelectorAll("table.stk").forEach((t) => {
      const [head, ...rows] = t.rows, names = [...head.cells].map((c) => c.textContent);
      t.classList.add("nar");
      if (t.classList.contains("tt")) rows.forEach((r) => [...r.cells].forEach((c, i) => c.classList.toggle("l", i > 0)));
      rows.forEach((r) => { if (r.cells[0].colSpan === 1) [...r.cells].forEach((c, i) => { if (i && names[i]) c.dataset.l = names[i]; c.classList.toggle("none", c.classList.contains("l") && c.textContent.trim() === "—"); }); });
    });
  }

  _events() {
    const root = this.shadowRoot;
    const trigger = (el) => el?.closest?.("[data-hl]");
    const cardOf = (el) => el.dataset.in || el.closest(".card")?.id;
    const point = (e) => {
      // při tažení prstem míří události pořád na první prvek, proto se hledá prvek pod prstem
      const el = e.pointerType === "mouse" ? e.composedPath()[0] : root.elementFromPoint(e.clientX, e.clientY);
      const hit = el?.closest?.("[data-tip]") || null;
      if (hit !== this._tipEl) this._tip(hit);
      if (e.pointerType !== "mouse") return;
      const t = trigger(el), key = t ? [cardOf(t), t.dataset.hl] : null;   // dlaždice „v grafu“ zvýrazní graf v cílové kartě
      if (String(key) !== String(this._hover)) { this._hover = key; this._mark(); }
    };
    root.addEventListener("pointermove", point);
    root.addEventListener("pointerdown", point);
    this.addEventListener("pointerleave", (e) => {
      if (e.pointerType !== "mouse") return;
      this._tip(null);
      this._hover = null;
      this._mark();
    });
    root.addEventListener("click", (e) => {
      const menu = root.getElementById("menu");
      if (menu && !e.target.closest?.("#more")) menu.hidden = true;
      const t = trigger(e.target);
      if (!t) { this._unpin(); return; }           // klepnutí kamkoli vedle zruší zvýraznění
      const id = cardOf(t), hl = t.dataset.hl;
      if (!t.dataset.in && this._pin[id] === hl) { delete this._pin[id]; this._hover = null; } else this._pin[id] = hl;
      this._mark();
      if (t.dataset.in) this._goto(id);
    });
    root.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && root.getElementById("menu")) root.getElementById("menu").hidden = true;
      if ((e.key === "Enter" || e.key === " ") && e.target.getAttribute?.("role") === "button") { e.preventDefault(); e.target.click(); }
    });
  }
  _unpin() {
    if (!Object.keys(this._pin).length && !this._hover) return;
    this._pin = {};
    this._hover = null;
    this._mark();
  }
  _goto(id) {
    if (!this.shadowRoot.getElementById(id) && !this._open.has("det")) { this._open.add("det"); this._render(); }   // karta je v Podrobnostech
    this.shadowRoot.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
  }
  _mark() {
    this.shadowRoot.querySelectorAll(".card[id]").forEach((card) => {
      const pin = this._pin[card.id], now = this._hover?.[0] === card.id ? this._hover[1] : pin;
      const keys = now ? now.split(" ") : [];
      card.querySelectorAll("[data-s]").forEach((el) => el.classList.toggle("lit", keys.some((k) => el.dataset.s.split(" ").includes(k))));
      // když v grafu není co zvýraznit (třeba dnes ještě neběžel žádný ohřev), nic se neztlumí
      card.querySelectorAll("svg.chart,svg.rep").forEach((g) => g.classList.toggle("dim", !!g.querySelector(".m.lit")));
      card.querySelectorAll(".leg,.kpi[data-hl]:not([data-in])").forEach((el) => {
        el.classList.toggle("pin", el.dataset.hl === pin);
        el.setAttribute("aria-pressed", el.dataset.hl === pin);
      });
    });
  }
  // bublina s hodnotami nad místem v grafu
  _tip(el) {
    const tip = this.shadowRoot.getElementById("tip");
    this._tipEl?.classList.remove("cur");
    this._tipEl = el;
    if (!tip) return;
    tip.hidden = !el;
    if (!el) return;
    el.classList.add("cur");
    tip.textContent = el.dataset.tip;
    const h = this.getBoundingClientRect(), b = el.getBoundingClientRect(), w = tip.offsetWidth;
    tip.style.left = `${Math.max(8, Math.min(h.width - w - 8, b.left - h.left + b.width / 2 - w / 2))}px`;
    const above = b.top - tip.offsetHeight - 6;
    tip.style.top = `${(above > 60 ? above : b.bottom + 6) - h.top}px`;
  }
  _nav(path) {
    history.pushState(null, "", path);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }
  connectedCallback() {
    this._ro = new ResizeObserver(() => {
      if (this._drawn && Math.abs(this._chartW() - this._drawn) > 1 && !this._busy()) this._render();
    });
    this._ro.observe(this);
    this._timer = setInterval(() => this._load(), 60000);
    // u karty v dashboardu i klepnutí mimo ni a na její prázdný okraj vedle obsahu
    this._outside = (e) => { if (!e.composedPath().includes(this.shadowRoot)) { this._tip(null); this._unpin(); } };
    document.addEventListener("click", this._outside);
    if (this._hass) this._load();
  }
  disconnectedCallback() { clearInterval(this._timer); document.removeEventListener("click", this._outside); this._ro?.disconnect(); }
  // nepřerušit dotaz, psaní a otevřenou nabídku
  _busy() {
    const m = this.shadowRoot.getElementById("menu");
    return this._asking || this.shadowRoot.activeElement?.id === "bname" || (m && !m.hidden);
  }

  async _load() {
    if (!this._hass) return;
    try {
      this._data = await this._hass.callWS({ type: `${DOMAIN}/data` });
      WX = this._data?.wx || null;
      this._err = null;
    } catch (e) {
      this._err = e.message || String(e);
    }
    if (this._busy()) return;
    this._render();
  }
  // dotaz přímo v panelu: okna confirm() některé aplikace a vložené prohlížeče nepodporují
  _ask(text, yes) {
    return new Promise((done) => {
      const box = document.createElement("div");
      box.className = "ask";
      box.setAttribute("role", "dialog");
      box.setAttribute("aria-modal", "true");
      box.innerHTML = `<div><p style="white-space:pre-line">${esc(text)}</p><div class="modes"><button data-a="1" class="${yes === "OK" ? "" : "no"}">${esc(yes)}</button>${yes === "OK" ? "" : '<button data-a="0">Zrušit</button>'}</div></div>`;
      const end = (v) => { box.remove(); this._asking = null; done(v); };
      box.addEventListener("click", (e) => {
        const a = e.target.dataset?.a;
        if (a != null) end(a === "1"); else if (e.target === box) end(false);
      });
      box.addEventListener("keydown", (e) => { if (e.key === "Escape") end(false); });
      this._asking = box;
      this.shadowRoot.appendChild(box);
      box.querySelector("button:last-child").focus();
    });
  }
  async _act(action, extra = {}) {
    if (CONFIRM[action] && !(await this._ask(...CONFIRM[action]))) return;
    if (action === "backup") {
      extra = { name: (this._bname || "").trim().slice(0, 80) };
      this._bname = "";
    }
    try {
      this._data = await this._hass.callWS({ type: `${DOMAIN}/action`, action, ...extra });
      WX = this._data?.wx || null;
    } catch (e) {
      this._render();
      this._ask("Akci se nepodařilo provést: " + (e.message || e), "OK");
      return;
    }
    this._render();
    if (action === "backup") this.shadowRoot.getElementById("backups")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  _render() {
    const d = this._data;
    const admin = this._hass?.user?.is_admin;
    const css = `
      :host{display:block;position:relative;${this._card ? "" : "background:var(--primary-background-color);min-height:100vh;"}color:var(--primary-text-color);font-family:var(--paper-font-body1_-_font-family, Roboto, sans-serif)}
      [hidden]{display:none!important}
      header{position:sticky;top:0;z-index:5;display:flex;align-items:center;gap:8px;padding:var(--safe-area-inset-top,0px) 8px 0;height:56px;background:var(--app-header-background-color,var(--primary-color));color:var(--app-header-text-color,#fff)}
      header h1{font-size:20px;font-weight:400;margin:0 8px;flex:1}
      header .ico{width:48px;height:48px;padding:12px;border:none;background:none;color:inherit;border-radius:50%}
      #menu{position:absolute;right:8px;top:100%;background:var(--card-background-color);color:var(--primary-text-color);border:1px solid var(--divider-color);border-radius:12px;box-shadow:0 4px 16px rgba(0,0,0,.35);padding:6px;display:flex;flex-direction:column;min-width:230px}
      #menu button{border:none;background:none;text-align:left;padding:12px}
      #menu button:hover{background:var(--secondary-background-color)}
      .card{scroll-margin-top:${this._card ? 120 : 72}px}
      .wrap{padding:16px;max-width:1400px;margin:0 auto;display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(min(max(420px,calc(50% - 8px)),100%),1fr))}
      .card{min-width:0}
      .card{background:var(--card-background-color);border-radius:var(--ha-card-border-radius,12px);box-shadow:var(--ha-card-box-shadow,none);border:1px solid var(--divider-color);padding:16px}
      .card h2{font-size:16px;margin:0 0 12px;font-weight:500}
      .wide{grid-column:1/-1}
      .muted{color:var(--secondary-text-color);font-size:13px}
      .status{font-size:18px;margin:4px 0 8px}
      .modes{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0}
      button{font:inherit;border-radius:8px;border:1px solid var(--divider-color);background:var(--secondary-background-color);color:var(--primary-text-color);padding:6px 12px;cursor:pointer}
      button.on{background:var(--primary-color);color:var(--text-primary-color,#fff);border-color:var(--primary-color)}
      button.ok{background:var(--success-color,#43a047);color:#fff;border:none}
      button.no{background:var(--error-color,#db4437);color:#fff;border:none}
      button:disabled{opacity:.5;cursor:default}
      .pending{border-left:4px solid var(--primary-text-color)}
      .dot{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px}
      .power{font-size:17px;font-weight:500;padding:14px 26px;border-radius:12px;display:flex;align-items:center;gap:10px;border:none;color:#fff}
      .power.run{background:var(--success-color,#43a047)} .power.off{background:#616161}
      .power small{font-weight:400;font-size:12px;opacity:.9}
      .top{display:flex;gap:16px;align-items:center;flex-wrap:wrap}
      .bar{height:8px;border-radius:4px;background:var(--secondary-background-color);overflow:hidden;margin:8px 0}
      .bar div{height:100%;background:var(--primary-text-color);opacity:.55}
      .plab{display:flex;justify-content:space-between;gap:12px;margin-top:8px;font-size:15px} .plab b{font-weight:500} .plab span{color:var(--secondary-text-color)}
      .days{display:flex;gap:3px;margin:6px 0 10px} .days div{flex:1;min-width:0;text-align:center;font-size:11px;color:var(--secondary-text-color)}
      .days i{display:block;height:12px;border-radius:3px;margin-bottom:3px;background:var(--secondary-background-color);border:1px solid var(--divider-color);box-sizing:border-box}
      .days .done i{background:var(--success-color,#43a047);border-color:transparent} .days .done{color:var(--primary-text-color)} .days .now i{border-color:transparent;background:radial-gradient(circle at center,#fff 2.5px,transparent 3px) var(--success-color,#43a047)}
      .link{background:none;border:none;padding:0;color:inherit;text-decoration:underline;text-underline-offset:3px;text-align:left}
      #bname{font:inherit;padding:8px 12px;border-radius:8px;border:1px solid var(--divider-color);background:var(--card-background-color);color:var(--primary-text-color);min-width:220px}
      .ask{position:fixed;inset:0;background:rgba(0,0,0,.5);display:flex;align-items:center;justify-content:center;z-index:10;padding:16px}
      .ask>div{background:var(--card-background-color);border-radius:12px;padding:20px;max-width:460px;line-height:1.5}
      .scroll{overflow-x:auto}
      .sub{display:block;font-size:12px;color:var(--secondary-text-color)}
      .sub.good{color:var(--success-color,#43a047)} .sub.bad{color:var(--error-color,#db4437)}
      .l{text-align:left!important}
      .diff{font-weight:500}
      table.cmp{table-layout:fixed;min-width:760px} table.lev{table-layout:fixed;min-width:760px}
      table.tt td{vertical-align:top} td.l{white-space:normal}
      .log .eff{border:none;padding:0}
      .eff{display:flex;flex-wrap:wrap;gap:4px 6px;font-size:13px} .eff span{padding:1px 8px;border-radius:8px;background:var(--secondary-background-color)}
      .eff.col{flex-direction:column;align-items:flex-start;gap:3px} .cmp .eff.col{align-items:flex-end}
      .eh{font-size:12px;font-weight:500;margin:4px 0 2px}
      tr.res td{vertical-align:top;font-size:13px;white-space:normal}
      ul.f{margin:0 0 8px 18px;padding:0}
      .grp td{font-weight:500;padding-top:14px}
      .set{border-left:4px solid;padding-left:12px;margin-top:14px}
      .set h3{font-size:14px;font-weight:500;margin:0 0 8px}
      .kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px}
      .kpi{background:var(--secondary-background-color);border:1px solid transparent;border-radius:10px;padding:10px}
      .kpi .v{font-size:22px;font-weight:500}
      .kpi .l{font-size:12px;color:var(--secondary-text-color)}
      table{width:100%;border-collapse:collapse;font-size:14px}
      th,td{padding:6px 8px;text-align:right;border-bottom:1px solid var(--divider-color)}
      td .link{white-space:nowrap} td{white-space:nowrap} td:first-child,td.l,td[colspan]{white-space:normal}
      th:first-child,td:first-child{text-align:left}
      table.tight{font-variant-numeric:tabular-nums} .tight th{vertical-align:bottom;line-height:1.35} .tight th,.tight td{padding:7px 3px} .tight tr>:first-child{padding-left:0} .tight tr>:last-child{padding-right:0}
      tr.day td{font-size:12px;font-weight:500;color:var(--secondary-text-color);padding-top:12px}
      table.nar{min-width:0;display:block} .nar>tbody{display:block} .nar>tbody>tr:first-child{display:none}
      .nar>tbody>tr{display:grid;grid-template-columns:1fr 1fr;gap:4px 18px;align-items:center;padding:10px 0;border-bottom:1px solid var(--divider-color)}
      .nar>tbody>tr:last-child{border-bottom:none}
      .nar>tbody>tr>td{border:none;padding:0;min-width:0;display:flex;justify-content:space-between;align-items:baseline;gap:8px}
      .nar>tbody>tr>td:empty{display:none}
      .nar>tbody>tr>td[data-l]::before{content:attr(data-l);white-space:normal;text-align:left;font-size:12px;line-height:1.3;color:var(--secondary-text-color)}
      .nar>tbody>tr>td:first-child{display:block;font-weight:500} .nar>tbody>tr>td:not([data-l]):not(:first-child){justify-content:flex-end}
      .nar>tbody>tr>td.l,.nar>tbody>tr>td.full,.nar>tbody>tr>td[colspan]{grid-column:1/-1}
      .nar>tbody>tr>td:first-child:has(+td.l){grid-column:1/-1} .nar>tbody>tr>td.l{display:block;position:relative;min-height:20px} .nar>tbody>tr>td.l[data-l]{padding-left:112px}
      .nar>tbody>tr>td.l[data-l]::before{position:absolute;left:0;top:2px;width:104px} .nar>tbody>tr>td.none{display:none}
      .nar>tbody>tr>td[colspan]{display:block}
      table.cmpn{table-layout:fixed;font-size:13px} .cmpn th,.cmpn td{padding:2px 2px 8px;text-align:right} .cmpn th:first-child,.cmpn td:first-child{text-align:left}
      .cmpn .nm td{border:none;padding:8px 0 0;font-size:12px;color:var(--secondary-text-color)} .cmpn .grp td{padding:14px 0 4px;font-size:14px}
      .chg{border-top:1px solid var(--divider-color);padding:10px 0;font-size:14px}
      th{font-weight:500;color:var(--secondary-text-color);font-size:12px}
      .mine{color:var(--info-color,#039be5)} .good{color:var(--success-color,#43a047)} .bad{color:var(--error-color,#db4437)}
      .chip{display:inline-block;padding:2px 8px;border-radius:10px;font-size:12px;background:var(--secondary-background-color)}
      .log{max-height:360px;overflow:auto}
      .log div{padding:6px 0;border-bottom:1px solid var(--divider-color);font-size:13px}
      .tag{font-size:11px;padding:1px 6px;border-radius:6px;color:#fff;margin-right:6px}
      svg.rep{display:block;touch-action:pan-y;max-width:100%;height:auto} .rhead{font-size:18px;font-weight:500;margin:4px 0}
      .rgrid{display:grid;gap:20px;grid-template-columns:repeat(auto-fit,minmax(min(380px,100%),1fr));margin-top:14px} .rgrid h3{font-size:14px;font-weight:500;margin:0 0 8px}
      svg.chart{display:block;touch-action:pan-y;overflow:visible}
      svg.chart text{fill:var(--primary-text-color);opacity:.8;font-size:13px}
      svg.chart .cap{font-size:12px;opacity:.65}
      .m{transition:opacity .15s} svg.dim .m{opacity:.15} svg.dim .m.lit{opacity:1}
      .x{visibility:hidden} .x.lit{visibility:visible}
      tr.off td:not(:nth-child(2)){opacity:.55}
      .hit{fill:var(--primary-text-color);fill-opacity:0} .hit.cur{fill-opacity:.12} .hit[data-hl]{cursor:pointer}
      tr[data-hl],.log [data-hl]{cursor:pointer} tr.lit td{background:var(--secondary-background-color)}
      #tip{position:absolute;z-index:6;pointer-events:none;white-space:pre-line;max-width:260px;font-size:13px;line-height:1.45;padding:8px 10px;border-radius:8px;background:var(--card-background-color);color:var(--primary-text-color);border:1px solid var(--divider-color);box-shadow:0 2px 10px rgba(0,0,0,.35)}
      #tip::first-line{font-weight:500}
      .legend{display:flex;gap:6px;font-size:13px;color:var(--secondary-text-color);margin-top:8px;flex-wrap:wrap;align-items:center}
      .leg{font-size:13px;padding:5px 10px;border-radius:14px;text-align:left}
      .leg:hover,.kpi[data-hl]:hover{border-color:var(--primary-color)} .leg.pin,.kpi.pin{border-color:var(--primary-color);box-shadow:inset 0 0 0 1px var(--primary-color)}
      .kpi[data-hl]{cursor:pointer}
      .go{color:var(--primary-color);white-space:nowrap}
      :focus-visible{outline:2px solid var(--primary-color);outline-offset:2px}
      button.chip{border:none;padding:4px 10px;font-size:12px}
      ${this.clientWidth && this.clientWidth < NARROW ? ".wrap{padding:8px;gap:8px} .card{padding:12px} .kpis{grid-template-columns:repeat(auto-fit,minmax(112px,1fr))}" : ""}
      .err{color:var(--error-color)}
      .steps{list-style:none;margin:0;padding:0} .steps li{display:flex;gap:10px;padding:7px 0;font-size:14px} .steps b{font-weight:500}
      .steps i{flex:none;width:24px;height:24px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-style:normal;font-size:12px;box-sizing:border-box;border:1px solid var(--divider-color);color:var(--secondary-text-color)}
      .steps .done i{background:var(--success-color,#43a047);border-color:transparent;color:#fff} .steps .now i{border:2px solid var(--primary-color);color:var(--primary-color)}
      .steps .wait b{font-weight:400;color:var(--secondary-text-color)}
      .fact{padding:8px 0;border-top:1px solid var(--divider-color);font-size:14px} .fact:first-of-type{border-top:none;padding-top:0} .fact .muted,.fact b{display:block} .fact b{font-weight:500;font-size:15px}
      .det{grid-column:1/-1;padding:14px;font-size:15px;text-align:left}
    `;
    let body;
    if (this._err) body = `<div class="wrap"><div class="card wide err">Chyba: ${esc(this._err)}</div></div>`;
    else if (!d) body = `<div class="wrap"><div class="card wide">Načítám…</div></div>`;
    else body = `<div class="wrap">${this._status(d, admin)}${this._plan(d)}${this._insight(d)}${this._report(d)}${this._kpis(d)}${this._daysChart(d)}${this._more()}${this._open.has("det") ? `${this._hoursChart(d)}${this._an(d)}${this._dhw(d)}${this._levers(d)}${this._curve(d)}${this._summer(d)}${this._compare(d)}${this._history(d)}${this._dyn(d)}${this._night(d)}${this._backups(d, admin)}${this._log(d)}${this._about(d)}` : ""}</div>`;
    const ico = (path) => `<svg viewBox="0 0 24 24" width="24" height="24"><path fill="currentColor" d="${path}"/></svg>`;
    const head = this._card ? "" : `<header><button class="ico" id="sidebar" aria-label="Postranní menu" hidden>${ico("M3 6h18v2H3zm0 5h18v2H3zm0 5h18v2H3z")}</button><h1>TČ Optimalizace</h1>
      <button class="ico" id="more" aria-label="Další možnosti" aria-haspopup="menu">${ico("M12 8a2 2 0 1 0 0-4 2 2 0 0 0 0 4m0 2a2 2 0 1 0 0 4 2 2 0 0 0 0-4m0 6a2 2 0 1 0 0 4 2 2 0 0 0 0-4")}</button>
      <div id="menu" role="menu" hidden><button role="menuitem" data-menu="reload">Obnovit data</button><button role="menuitem" data-menu="howto">Přidat do jiného panelu…</button>
        <button role="menuitem" data-menu="report">Před a po</button><button role="menuitem" data-menu="backups">Zálohy nastavení</button><button role="menuitem" data-menu="log">Záznam změn</button>
        ${admin ? '<button role="menuitem" data-menu="config">Nastavení integrace</button>' : ""}</div></header>`;
    // posunuté tabulky zůstanou po překreslení na místě
    const scrolls = () => {
      const n = {};
      return [...this.shadowRoot.querySelectorAll(".scroll,.log")].map((el) => {
        const k = el.closest(".card")?.querySelector("h2")?.textContent;
        n[k] = (n[k] || 0) + 1;
        return [k + n[k], el];
      });
    };
    const pos = new Map(scrolls().map(([k, el]) => [k, [el.scrollLeft, el.scrollTop]]));
    this._drawn = this._chartW();
    this._tipEl = null;
    this.shadowRoot.innerHTML = `<style>${css}</style>${head}${body}<div id="tip" role="status" hidden></div>`;
    scrolls().forEach(([k, el]) => { if (pos.has(k)) [el.scrollLeft, el.scrollTop] = pos.get(k); });
    this._tidy();
    this._menuBtn();
    this._mark();
    this.shadowRoot.getElementById("sidebar")?.addEventListener("click", () =>
      this.dispatchEvent(new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true })));
    this.shadowRoot.getElementById("more")?.addEventListener("click", () => {
      const m = this.shadowRoot.getElementById("menu");
      m.hidden = !m.hidden;
    });
    this.shadowRoot.querySelectorAll("[data-menu]").forEach((b) => b.addEventListener("click", () => {
      this.shadowRoot.getElementById("menu").hidden = true;
      const a = b.dataset.menu;
      if (a === "reload") this._load();
      else if (a === "howto") this._ask(HOWTO, "OK");
      else if (a === "config") this._nav(`/config/integrations/integration/${DOMAIN}`);
      else this._goto(a);
    }));
    this.shadowRoot.querySelectorAll("[data-act]").forEach((b) =>
      b.addEventListener("click", () => this._act(b.dataset.act, { ...(b.dataset.mode ? { mode: b.dataset.mode } : {}), ...(b.dataset.id ? { backup_id: Number(b.dataset.id) } : {}), ...(b.dataset.hours ? { hours: Number(b.dataset.hours) } : {}), ...(b.dataset.t ? { t: b.dataset.t } : {}) })));
    this.shadowRoot.getElementById("bname")?.addEventListener("input", (e) => { this._bname = e.target.value; });
    this.shadowRoot.querySelectorAll("[data-open]").forEach((b) =>
      b.addEventListener("click", () => {
        const k = b.dataset.open;
        if (this._open.has(k)) this._open.delete(k); else this._open.add(k);
        this._render();
      }));
    this.shadowRoot.querySelectorAll("[data-save]").forEach((b) => b.addEventListener("click", () => this._save(b.dataset.save)));
    this.shadowRoot.querySelectorAll("[data-goto]").forEach((b) =>
      b.addEventListener("click", () => this._goto(b.dataset.goto)));
  }

  _status(d, admin) {
    const modes = Object.entries(d.modes)
      .map(([k, n]) => `<button ${admin ? "" : "disabled"} class="${d.mode === k ? "on" : ""}" data-act="mode" data-mode="${k}">${esc(n)}</button>`)
      .join("");
    const p = d.pending;
    const pend = p
      ? `<div class="card pending" style="margin-top:12px"><b>Návrh:</b> ${esc(p.title)}<div class="muted" style="margin:6px 0 10px">${esc(p.detail)}</div>
         <button class="ok" ${admin ? "" : "disabled"} data-act="approve">Schválit</button> <button class="no" ${admin ? "" : "disabled"} data-act="reject">Zamítnout</button></div>`
      : "";
    const safe = d.safe_until && new Date(d.safe_until) > new Date() ? `<div class="chip" style="background:var(--error-color);color:#fff">Pojistka do ${tm(d.safe_until)}</div> ` : "";
    const v = d.values || {}, pr = d.progress || { lines: [] }, on = d.enabled !== false;
    const man = (d.manual || []).filter((w) => dayKey(w.t) === dayKey(d.now)).length;
    const left = d.job ? Object.entries(d.job.vals).filter(([e, x]) => d.now_items?.[e] && d.now_items[e].v !== x).length : 0;
    return `<div class="card wide"><div class="top">
        <button class="power ${on ? "run" : "off"}" ${admin ? "" : "disabled"} data-act="${on ? "disable" : "enable"}" aria-pressed="${on}">
          <svg viewBox="0 0 24 24" width="28" height="28"><path fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" d="M12 3v9M6.3 6.8a8 8 0 1 0 11.4 0"/></svg>
          <span style="text-align:left">${on ? "Optimalizace je zapnutá" : "Optimalizace je vypnutá"}<br><small>${on ? "kliknutím vypnout" : "kliknutím zapnout"}</small></span></button>
        <div style="flex:1;min-width:240px"><div class="muted">Co právě dělá</div><div class="status">${esc(d.status)}</div></div></div>
      ${d.job ? `<div class="chip" style="margin-top:8px">Obnovuje se záloha „${esc(d.job.name)}“, zbývá zapsat ${left} hodnot</div>` : ""}
      ${this._progress(pr)}
      <ul class="f" style="margin-top:8px">${pr.lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>
      ${pend}
      <div class="modes" ${on ? "" : 'style="opacity:.5"'}>${modes}</div>
      <div class="muted" style="margin-bottom:10px">Jen měřit = nic nemění · Navrhovat = změny čekají na schválení · Automaticky = provádí sama. Pojistky (návrat k teplejší vodě, vypnutí omezení) fungují v obou režimech, které mění nastavení.</div>
      <div class="modes"><button data-goto="backups">Obnovit nastavení…</button><button ${admin ? "" : "disabled"} data-act="backup">Vytvořit zálohu nastavení</button><button data-open="vent" aria-expanded="${this._open.has("vent")}">${this._open.has("vent") ? "▾" : "▸"} Větralo se…</button></div>
      ${this._open.has("vent") ? this._vent(d, admin) : ""}
      ${safe}<span class="chip">Venku teď ${fmt(v.out)} °C, průměr 24 h ${fmt(d.out24)} °C (pásmo ${esc(d.band)})</span>
      <span class="chip">Korekce teď: ${fmt(v.korekce, 0)} °C</span>
      <span class="chip">Noční režim (omezení výkonu): ${v.night ? "zapnut" : "vypnut"}</span>
      <button class="chip" data-open="writes" aria-expanded="${this._open.has("writes")}">${this._open.has("writes") ? "▾" : "▸"} Zápisů do PLC dnes: ${d.writes?.n ?? 0}${man ? ` · vaše změny: ${man}` : ""}</button>
      ${this._open.has("writes") ? this._writes(d) : ""}
      <div style="margin-top:12px"><button class="link" data-open="how">Jak se rozhoduje, co je lepší?</button>
      ${this._open.has("how") ? `<ul class="f" style="margin-top:8px">
        <li>Mění se vždy jen jedna věc. Dny se změnou se střídají se dny bez ní (u TUV po třech dnech, první se nepočítá), aby rozdíl nezpůsobilo počasí, a hodnotí se jen to, co daná změna může ovlivnit.</li>
        <li>Spotřeba se přepočte na denostupně (jak velký byl rozdíl mezi domem a venkem), počty ohřevů podle toho, jak se ve vašem domě mění s venkovní teplotou. Teplý a studený den tak jdou porovnat.</li>
        <li>U zkoušek topení se nepočítají neúplné dny ani stání na začátku dne, když je dům ještě vyhřátý z předchozího dne.</li>
        <li>U úprav topení se porovnává stejné množství dodaného tepla, protože podlaha si teplo mezi dny půjčuje. Když TČ se změnou dodá výrazně méně tepla, změna neprojde.</li>
        <li>Skóre změny = úspora spotřeby + pětina úbytku ohřevů AN + desetina úbytku ohřevů TUV + dvacetina úbytku startů čerpadla podlahy. Příklad: spotřeba −2 % a ohřevy AN −30 % dají 2 + 6 = 8 %.</li>
        <li>U výsledku se počítá i nejistota z rozdílů mezi dny (±). Dokud změna není zřetelně větší než náhodné výkyvy, měří se dál.</li>
        <li>Změna zůstane, když je skóre aspoň 3 %, spotřeba nevzroste o víc než 3 %, v domě není chladněji (průměr nejvýš o 0,1 °C) a nepřibyl elektrokotel. Jinak se vrátí předchozí nastavení.</li>
        <li>Po změně, která pomohla, se zkusí další stupeň. Když se v kole něco zlepšilo, začne další kolo, protože se úpravy navzájem ovlivňují. Kolo bez zlepšení znamená nejlepší nalezené nastavení.</li>
        <li>Když dům s přijatou změnou dvakrát za týden nedrží teplotu, změna se sama vrátí a znovu se zkusí až při dalším prověření.</li>
        <li>Teplota vody se snižuje po 1 °C zvlášť pro každé pásmo venkovní teploty, dokud dům drží teplotu. Z toho se nastaví všechny čtyři body ekvitermní křivky.</li></ul>` : ""}</div></div>`;
  }

  // postup optimalizace v krocích a co se z výsledků už používá
  _plan(d) {
    if (!d.plan) return "";
    const mark = { done: "✓", now: "●", wait: "" }, word = { done: "hotovo", now: "teď", wait: "čeká" };
    const rows = d.plan.map((s, i) => `<li class="${s.state}"><i aria-label="${word[s.state]}">${mark[s.state] || i + 1}</i><div><b>${esc(s.name)}</b><span class="sub">${esc(s.text)}</span></div></li>`).join("");
    const used = repSetup(d);
    return `<div class="card" id="plan"><h2>Postup optimalizace</h2><ol class="steps">${rows}</ol>
      <div style="margin-top:12px;font-size:14px"><b>Co už pomohlo a používá se</b>${used.length ? `<ul class="f">${used.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : '<div class="muted">Zatím nic, topí se s původním nastavením.</div>'}</div></div>`;
  }

  _insight(d) {
    if (!d.insight?.length) return "";
    return `<div class="card" id="insight"><h2>Co se zjistilo o domě a topení</h2>${d.insight.map((x) => `<div class="fact"><span class="muted">${esc(x.k)}</span><b>${esc(x.v)}</b>${x.t ? `<span class="sub">${esc(x.t)}</span>` : ""}</div>`).join("")}</div>`;
  }

  _more() {
    const o = this._open.has("det");
    return `<button class="det" data-open="det" aria-expanded="${o}">${o ? "▾ Skrýt podrobnosti" : "▸ Podrobnosti: ohřevy, zkoušky, křivka, zálohy, záznam změn"}</button>`;
  }

  // větrání: zadá se, kdy začalo; ovlivněné hodiny a měření odezvy se pak nepočítají
  _vent(d, admin) {
    const off = admin ? "" : "disabled";
    const btn = [0, 1, 2, 3, 4, 6, 8, 12, 24].map((h) => `<button ${off} data-act="vent" data-hours="${h}">${h ? `Před ${h} h` : "Právě teď"}</button>`).join("");
    const list = (d.vents || []).map((v) => `<div style="margin-top:6px">${v.note ? "Rozpoznané větrání" : "Větrání"} od ${tm(v.t)} <button ${off} data-act="unvent" data-t="${esc(v.t)}">Zrušit</button>${v.note ? `<span class="sub">${esc(v.note)}</span>` : ""}</div>`).join("");
    return `<div class="set" style="border-color:${C.house};margin-bottom:12px"><h3>Kdy se začalo větrat?</h3>
      <div class="muted" style="margin-bottom:6px">Náhlý pokles teploty v domě integrace pozná sama. Ručně zadejte jen větrání, které dům ochladilo a v seznamu dole chybí. Dalších 6 hodin se nepočítá do zkoušek topení ani do ladění teploty vody. Měření odezvy domu z té doby se vyřadí a navrhne znovu.</div>
      <div class="modes">${btn}</div>${list}</div>`;
  }

  // průběh měření: u výchozího stavu jeden dílek = jeden den, jinak souvislý pruh s procenty
  _progress(pr) {
    if (pr.frac == null) return "";
    if (!pr.days) return `<div class="plab"><b>Hotovo ${pct(pr.frac)}</b></div><div class="bar"><div style="width:${(pr.frac * 100).toFixed(0)}%"></div></div>`;
    const [n, all] = pr.days, left = all - n, word = (x) => (x === 1 ? "den" : x > 1 && x < 5 ? "dny" : "dní");
    const seg = Array.from({ length: all }, (_, i) => `<div class="${i < n ? "done" : i === n ? "now" : ""}"><i></i><span>${i + 1}</span></div>`).join("");
    return `<div class="plab"><b>Změřeno ${n} z ${all} dní</b><span>${left ? `zbývá ${left} ${word(left)}` : "hotovo"}</span></div>
      <div class="days" role="img" aria-label="Změřeno ${n} z ${all} dní">${seg}</div>`;
  }

  // zápisy do PLC: co, z čeho na co, proč a jak dopadly
  _writes(d) {
    const own = d.writelog || [], today = dayKey(d.now), n = d.writes?.n ?? 0;
    const list = [...own, ...(d.manual || [])].sort((a, b) => new Date(b.t) - new Date(a.t));
    const BY = { ha: "Změněno ručně v Home Assistantu", auto: "Změnila automatizace nebo skript v Home Assistantu", plc: "Změněno mimo Home Assistant (na TČ nebo na jeho webu)" };
    const state = (w) => (w.ok === true ? '<span class="good">zapsáno</span>' : w.ok === false ? `<span class="bad">nepovedlo se${w.err ? ` (${esc(w.err)})` : ""}</span>` : w.ok === null ? "zapisuje se" : "výsledek neznámý (restart)");
    const row = (w) => `<div><span class="muted">${dayKey(w.t) === today ? hm(w.t) : tm(w.t)}</span> ${esc(w.name)}: ${showVal(w.from, w.unit)} → <b>${showVal(w.to, w.unit)}</b> · ${w.by ? '<span class="mine">vaše změna</span>' : state(w)}<span class="sub">${esc(w.by ? BY[w.by] : w.why)}</span></div>`;
    const now = list.filter((w) => dayKey(w.t) === today), old = list.filter((w) => dayKey(w.t) !== today).slice(0, 30);
    const part = (name, rows) => (rows.length ? `<div class="eh">${name}</div>${rows.map(row).join("")}` : "");
    const lost = own.length < 150 ? n - own.filter((w) => dayKey(w.t) === today).length : 0;
    return `<div class="set" style="border-color:${C.house}"><h3>Zápisy do PLC a vaše změny</h3>
      <div class="muted" style="margin-bottom:6px">Zápisy integrace mají výsledek a důvod. Označení <span class="mine">vaše změna</span> má vše, co integrace neudělala: změny na TČ, v Home Assistantu i z automatizací. Do počtu zápisů se nepočítají.</div>
      ${lost > 0 ? `<div class="muted">Dnešní zápisy bez podrobností: ${lost}. Proběhly před aktualizací na verzi 0.6.0.</div>` : ""}
      ${now.length || old.length ? `<div class="log">${part("Dnes", now)}${part("Předchozí dny", old)}</div>` : lost > 0 ? "" : '<div class="muted">Zatím žádný zápis ani změna.</div>'}</div>`;
  }

  // zálohy nastavení: seznam, náhled po kliknutí na datum, obnovení
  _backups(d, admin) {
    const now = d.now_items || {};
    const rows = (d.backups || []).map((b, i, all) => {
      const k = "b" + b.id, open = this._open.has(k), items = Object.entries(b.items || {});
      const diff = items.filter(([e, x]) => now[e] && now[e].v !== x.v).length;
      const first = i === all.length - 1 && b.auto;
      let view = "";
      if (open) {
        const left = new Map(items);
        view = SETTING_GROUPS.map(([name, color, test]) => {
          const g = [...left].filter(([e]) => test(e));
          g.forEach(([e]) => left.delete(e));
          if (!g.length) return "";
          return `<tr class="grp"><td colspan="3">${dot(color)}${name}</td></tr>` + g.map(([e, x]) => {
            const cur = now[e], ch = cur && cur.v !== x.v;
            return `<tr><td>${esc(x.name)}${x.info ? ' <span class="muted">(jen pro přehled, neobnovuje se)</span>' : ""}</td><td class="${ch ? "diff" : ""}">${showVal(x.v, x.unit)}</td><td class="${ch ? "diff" : "muted"}">${cur ? showVal(cur.v, cur.unit) : "—"}${ch ? " ≠" : ""}</td></tr>`;
          }).join("");
        }).join("");
        view = `<tr><td colspan="4" style="padding:0 0 12px"><div class="scroll"><table><tr><th>Nastavení</th><th>V záloze</th><th>Teď v TČ</th></tr>${view}</table></div></td></tr>`;
      }
      return `<tr><td><button class="link" data-open="${k}" aria-expanded="${open}">${open ? "▾" : "▸"} ${tm(b.t)}</button></td><td class="l">${esc(b.name)}</td>
        <td class="l">${diff ? `${diff} hodnot jinak než teď` : "stejné jako teď"}</td>
        <td class="full"><button class="ok" ${admin ? "" : "disabled"} data-act="restore_backup" data-id="${b.id}">Obnovit</button>
        ${first ? "" : `<button ${admin ? "" : "disabled"} data-act="delete_backup" data-id="${b.id}">Smazat</button>`}</td></tr>${view}`;
    }).join("");
    const o = d.originals;
    const orig = o && !(d.backups || []).some((b) => b.auto && /Před optimalizací/.test(b.name))
      ? `<p class="muted">Původní nastavení před první změnou: voda ${fmt(o.w_hi, 0)}/${fmt(o.w_lo, 0)} °C, korekce ${fmt(o.korekce, 0)} °C, noční režim ${o.night ? "zapnut" : "vypnut"} ${esc(o.night_from)}–${esc(o.night_to)}. <button ${admin ? "" : "disabled"} data-act="restore">Obnovit původní</button></p>` : "";
    return `<div class="card wide" id="backups"><h2>Zálohy nastavení TČ</h2>
      <div class="muted" style="margin-bottom:8px">Kliknutím na datum zobrazíte uložené hodnoty a porovnání se současným nastavením.</div>
      ${rows ? `<div class="scroll"><table class="stk"><tr><th>Datum</th><th class="l">Název</th><th class="l">Rozdíl</th><th></th></tr>${rows}</table></div>` : `<div class="muted">Zatím žádná záloha.</div>`}${orig}
      <div class="modes"><input id="bname" maxlength="80" placeholder="Název zálohy (nepovinný)" aria-label="Název zálohy" value="${esc(this._bname || "")}"><button ${admin ? "" : "disabled"} data-act="backup">Vytvořit zálohu nastavení</button></div></div>`;
  }

  _kpis(d) {
    const t = d.today || {}, h = d.h24 || {}, v = d.values || {}, w = d.dhw_stats || {};
    const days = this._shownDays(d).length >= 2, hours = (d.hours || []).length >= 2;
    const biv = (d.an?.events || []).some((e) => e.biv_s > 60);
    return `<div class="card wide"><h2>Dnes a posledních 24 h</h2>
      ${kset("Ohřev TUV", C.tuv, [kpi(fmt(t.tuv_starts, 0), "ohřevy TUV dnes", t.tuv_starts && "tuv-today", "an"), kpi(fmt(w.per_day, 1), "ohřevů TUV za den (průměr)", days && "tuv", "days"),
        kpi(fmt(v.dhw_temp, 1, "°C"), "teplota TUV teď"), kpi(fmt(v.dhw_set, 0, "°C"), "požadovaná teplota TUV")])}
      ${kset("Ohřev AN (topení)", C.an, [kpi(fmt(t.an_starts, 0), "ohřevy AN dnes", t.an_starts && "an-today", "an"), kpi(fmt(t.an_h, 1, "h"), "doba ohřevu AN dnes", t.an_starts && "an-today", "an"),
        kpi(fmt(t.starts_h, 0), "starty TČ pro topení dnes"), kpi(fmt(h.run_h_avg, 0, "min"), "průměrný běh TČ při topení (24 h)"),
        kpi(fmt(h.biv_h_min, 0, "min"), "elektrokotel při topení (24 h)", biv && "an-biv", "an")])}
      ${kset("Teplota nádrže", C.tank, [kpi(fmt(v.tank, 1, "°C"), "nádrž teď", hours && "tank-now", "hours"), kpi(fmt(v.target, 1, "°C"), "vypočtená teplota vody"),
        kpi(fmt(h.tank_min, 0) + "–" + fmt(h.tank_max, 0, "°C"), "nádrž min–max (24 h)", hours && "tank-24", "hours")])}
      ${kset("Spotřeba", C.energy, [kpi(fmt(t.e_tot, 1, "kWh"), "spotřeba dnes"), kpi(fmt(h.e_tot, 1, "kWh"), "spotřeba za 24 h")])}
      ${kset("Dům a podlaha", C.house, [kpi(fmt(h.house_mean, 2, "°C"), "teplota v domě (24 h)"), kpi(fmt(h.out_mean, 1, "°C"), "venku (24 h)"),
        kpi(pct(h.pump_duty), "čerpadlo podlahy běží (24 h)")])}</div>`;
  }

  // ohřev akumulační nádrže: časová osa 24 h, obvyklé hodnoty a poslední ohřevy
  _an(d) {
    const a = d.an || {}, s = a.stats || {}, h = d.h24 || {}, ev = a.events || [];
    const now = new Date(d.now).getTime(), t0 = now - 24 * 3600e3, W = this._chartW(), BH = 56, H = BH + 30;
    const x = (t) => ((Math.max(t0, Math.min(now, t)) - t0) / (now - t0)) * W;
    const today = dayKey(now);
    // oba druhy ohřevů v jedné časové řadě; klíče určují, co se při zvýraznění rozsvítí
    const evs = [
      ...(d.dhw_events || []).map((e) => ({ k: "tuv", name: "Ohřev TUV", c: C.tuv, t: new Date(e.t0).getTime(), min: e.dur || 0, more: `${fmt(e.temp0, 1)} → ${fmt(e.tmax, 1, "°C")}`, biv: e.biv_s > 60 })),
      ...ev.map((e) => ({ k: "an", name: "Ohřev AN", c: C.an, t: new Date(e.t0).getTime(), min: e.dur, more: `nádrž ${fmt(e.tank0, 1)} → ${fmt(e.tank1, 1, "°C")}`, gap: e.gap, biv: e.biv_s > 60 })),
      ...(a.since ? [{ k: "an", name: "Ohřev AN (běží)", c: C.an, t: new Date(a.since).getTime(), min: (now - new Date(a.since).getTime()) / 60e3, more: "", run: true }] : []),
    ].map((e) => ({ ...e, z: e.t + e.min * 60e3 })).filter((e) => e.z > t0).sort((p, q) => p.t - q.t);
    let g = `<rect x="0" y="4" width="${W}" height="${BH}" fill="var(--secondary-background-color)"/>`, extra = "", hits = "";
    const last = {};
    evs.forEach((e, i) => {
      const x0 = x(e.t), x1 = Math.max(x0 + 1.5, x(e.z)), id = `${e.k}-${e.t}`;
      g += `<rect class="m" data-s="${e.k} ${id}${dayKey(e.t) === today ? ` ${e.k}-today` : ""}${e.biv ? ` ${e.k}-biv` : ""}" x="${x0}" y="4" width="${x1 - x0}" height="${BH}" fill="${e.c}"/>`;
      // pauza, začátek a konec ohřevu jsou vidět jen při zvýraznění
      if (last[e.k] && e.t > last[e.k] && (e.k === "tuv" || e.gap != null)) extra += `<rect class="m x" data-s="${e.k}-gap" x="${x(last[e.k])}" y="${BH / 2 - 1}" width="${Math.max(1, x0 - x(last[e.k]))}" height="10" fill="var(--primary-text-color)"/>`;
      last[e.k] = e.z;
      if (e.t >= t0) extra += `<rect class="m x" data-s="${e.k}-on" x="${x0 - 1}" y="0" width="2.5" height="${BH + 8}" fill="var(--primary-text-color)"/>`;
      if (!e.run) extra += `<rect class="m x" data-s="${e.k}-off" x="${x1 - 1}" y="0" width="2.5" height="${BH + 8}" fill="var(--primary-text-color)"/>`;
      // plocha pro dotyk sahá do půlky mezery k sousedům, úzké ohřevy by prstem nešlo trefit
      const l = i ? (x(evs[i - 1].z) + x0) / 2 : Math.max(0, x0 - 12), rr = i < evs.length - 1 ? (x1 + x(evs[i + 1].t)) / 2 : Math.min(W, x1 + 12);
      const tip = [e.name, `${hm(e.t)}–${e.run ? "teď" : hm(e.z)} (${fmt(e.min, 0)} min)`, ...(e.more ? [e.more] : []), ...(e.gap != null ? [`pauza před: ${fmt(e.gap, 0)} min`] : []), ...(e.biv ? ["běžel i elektrokotel"] : [])].join("\n");
      hits += `<rect class="hit" data-hl="${id}" data-tip="${esc(tip)}" x="${l}" y="0" width="${Math.max(1, rr - l)}" height="${BH + 8}"/>`;
    });
    const first = new Date(t0), every = W / 8 > 44 ? 3 : 6;
    first.setMinutes(0, 0, 0);
    for (let t = first.getTime() + 3600e3; t < now; t += 3600e3) {
      const hr = new Date(t).getHours(), main = hr % every === 0;
      g += `<line x1="${x(t)}" x2="${x(t)}" y1="${BH + 4}" y2="${BH + (main ? 12 : 8)}" stroke="var(--secondary-text-color)"/>`;
      if (main && x(t) > 18 && x(t) < W - 18) g += `<text x="${x(t)}" y="${BH + 26}" text-anchor="middle">${hr}:00</text>`;
    }
    g += extra + hits;
    const side = (v) => (v == null ? "—" : `${fmt(Math.abs(v), 1, "°C")} ${v < 0 ? "pod" : "nad"}`);
    const kotel = (e) => (e.biv_s > 60 ? "elektrokotel" : "");
    const rows = ev.length ? this._eventTable(ev.slice(-12).reverse(), (e) => `an-${new Date(e.t0).getTime()}`, [
      ["Délka", "Délka<br>min", (e, p) => fmt(e.dur, 0, p ? "" : "min")], ["Pauza před", "Pauza<br>min", (e, p) => fmt(e.gap, 0, p ? "" : "min")],
      ["Nádrž", "Nádrž<br>°C", (e, p) => `${fmt(e.tank0, 1)} → ${fmt(e.tank1, 1)}${p ? (kotel(e) ? `<span class="sub">${kotel(e)}</span>` : "") : " °C"}`],
      ["Vypočtená", "Vypoč.<br>°C", (e, p) => fmt(e.target0, 1, p ? "" : "°C")], ["Venku", "Venku<br>°C", (e, p) => fmt(e.out, 1, p ? "" : "°C")],
      ...(this._phone ? [] : [["", "", kotel]])]) : "";
    // stejné ukazatele pro TUV, aby šly oba ohřevy porovnat pod sebou
    const v = d.values || {}, ds = d.dhw_stats || {};
    const all = (d.dhw_events || []).map((e) => ({ t: new Date(e.t0).getTime(), z: new Date(e.t0).getTime() + (e.dur || 0) * 60e3, dur: e.dur || 0 })).sort((p, q) => p.t - q.t);
    const day = all.filter((e) => e.z > t0), gaps = all.slice(1).map((e, i) => (e.t - all[i].z) / 60e3).filter((x) => x > 0).sort((p, q) => p - q);
    const gap = gaps.length ? gaps[Math.floor(gaps.length / 2)] : null;
    const busy = day.reduce((n, e) => n + (Math.min(now, e.z) - Math.max(t0, e.t)) / 60e3, 0);
    const len = (m) => (m == null ? "—" : m < 90 ? fmt(m, 0, "min") : fmt(m / 60, 1, "h"));
    const sp = ds.set ?? v.dhw_set, off = (t) => (t == null || sp == null ? null : t - sp);
    const state = a.on == null ? "bez dat" : a.on ? `nahřívá se${a.since ? " od " + hm(a.since) : ""}` : "nenahřívá se";
    return `<div class="card wide" id="an"><h2>${dot(C.tuv)}${dot(C.an)}Ohřev TUV a AN</h2>
      ${v.dhw == null ? "" : `<span class="chip">TUV teď: ${v.dhw ? "ohřívá se" : "neohřívá se"}</span> `}<span class="chip">AN teď: ${state}</span> <span class="chip">Zdroj AN: ${a.helper ? esc(a.helper) : "výpočet z výkonu, TUV a elektrokotle"}</span>
      <svg class="chart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" style="margin-top:10px" role="img" aria-label="Ohřevy TUV a AN za posledních 24 hodin">${g}</svg>
      <div class="legend" style="margin-bottom:10px">${leg("tuv", C.tuv, "ohřev TUV")}${leg("an", C.an, "ohřev AN")}<span>posledních 24 hodin; kliknutí na popisek, hodnotu nebo řádek tabulky ji zvýrazní v grafu</span></div>
      ${kset("Ohřev TUV", C.tuv, [kpi(fmt(day.length, 0), "ohřevů TUV za 24 h", "tuv"), kpi(day.length ? fmt(day.reduce((n, e) => n + e.dur, 0) / day.length, 1, "min") : "—", "průměrná délka ohřevu", "tuv"),
        kpi(len(gap), "obvyklá pauza mezi ohřevy", "tuv-gap"), kpi(pct(busy / 1440), "času se TUV ohřívá", "tuv"),
        kpi(side(off(ds.temp0_med)), "požadovanou teplotou se ohřev zapíná", "tuv-on"), kpi(side(off(ds.temp1_med)), "požadovanou teplotou se ohřev vypíná", "tuv-off")])}
      ${kset("Ohřev AN (topení)", C.an, [kpi(fmt(h.an_starts, 0), "ohřevů AN za 24 h", "an"), kpi(fmt(h.an_run_avg, 1, "min"), "průměrná délka ohřevu", "an"),
        kpi(fmt(s.gap, 0, "min"), "obvyklá pauza (bez pauz s TUV)", "an-gap"), kpi(pct(h.an_frac), "času se AN nahřívá", "an"),
        kpi(side(s.on_diff), "vypočtenou teplotou se ohřev zapíná", "an-on"), kpi(side(s.off_diff), "vypočtenou teplotou se ohřev vypíná", "an-off")])}
      ${rows ? `<div class="muted" style="margin-top:12px">Poslední ohřevy AN (ohřevy TUV jsou v kartě níže)</div>${rows}` : `<div class="muted" style="margin-top:10px">Jednotlivé ohřevy se začnou zapisovat od instalace této verze.</div>`}
      <div class="muted" style="margin-top:8px">Ohřev AN nemá vlastní vypínač, zapíná ho regulace podle teploty nádrže. Integrace ho ovlivňuje nepřímo: korekcí ekvitermy (širší hystereze), omezením výkonu a teplotou vody.</div></div>`;
  }

  // výchozí stav, poslední tři změny po sobě a posledních 7 dní
  _compare(d) {
    const base = d.base_m, all = d.steps || [];
    const run = all[0] && all[0].state === "running" ? { ...all[0], m: d.step_now } : null;
    const last = [...(run ? [run] : []), ...all.filter((s) => s.m && s !== all.find((x) => x.state === "running"))].slice(0, 3).reverse();
    if (!base) return `<div class="card wide"><h2>Porovnání změn</h2><div class="muted">Výchozí stav se teprve měří.</div></div>`;
    const NOTE = "Barevně jsou hodnoty, které daná změna může ovlivnit. Procenta jsou proti výchozímu stavu a u topení, spotřeby a startů jsou přepočtená na stejné počasí, proto nemusí odpovídat prostému rozdílu čísel. „Vliv samotné změny“ porovnává dny se změnou a bez ní ve stejném období, u teploty vody období před ní a po ní. Ohřevy a starty u zkoušek topení se počítají na stejné množství dodaného tepla: i když jich je za den méně, může být procento kladné, protože TČ dodalo tepla ještě méně. Rozdělaná zkouška se barvou nehodnotí.";
    const cols = [...last.map((s) => ({ head: `Změna č. ${s.id}`, sub: s.title, date: `${tm(s.start)} – ${s.end ? tm(s.end) : "teď"}${s.state === "running" && s.m ? `<br>předběžně, naměřeno ${fmt(s.m.hours, 0, "h")}` : ""}`, m: s.m, s })),
      { head: "Posledních 7 dní", sub: "všechno dohromady", date: "", m: d.recent_m }];
    const AN = ["an", "an_run", "cop", "biv"], TUV = ["tuv", "e_d"];
    const cell = (m, key, dec, unit, dir, weather, s) => {
      if (!m || m[key] == null) return "<td>—</td>";
      const val = fmt(key === "below" ? m[key] * 100 : m[key], dec, unit);
      const c = dir === 0 ? null : relChange(m, base, key, weather, s);
      // barvou se hodnotí jen to, co daná změna může ovlivnit
      const other = s && (s.key === "dhw" ? AN.includes(key) : TUV.includes(key));
      // rozdělaná zkouška má málo hodin (chybí třeba noc), proto se ještě nehodnotí
      const cls = c == null || other || s?.state === "running" || Math.abs(c) < 0.02 ? "" : c * dir > 0 ? "good" : "bad";
      return `<td>${val}${c == null ? "" : `<span class="sub ${cls}">${signPct(c)}</span>`}</td>`;
    };
    const rows = GROUPS.map(([g, color, list]) => `<tr class="grp"><td colspan="${cols.length + 2}">${dot(color)}${g}</td></tr>` + list.map(([name, key, dec, unit, dir, w]) =>
      `<tr><td>${name}</td><td>${base[key] == null ? "—" : fmt(key === "below" ? base[key] * 100 : base[key], dec, unit)}</td>${cols.map((c) => cell(c.m, key, dec, unit, dir, w, c.s)).join("")}</tr>`).join("")).join("");
    const good = (l) => (l && l.length ? `<div class="eh good">Lepší</div>${effects(l, "good col")}` : "");
    const bad = (l) => (l && l.length ? `<div class="eh bad">Horší</div>${effects(l, "bad col")}` : "");
    const verdict = (title, f) => `<tr class="res"><td>${title}</td><td></td>${cols.map((c) => `<td>${c.s ? f(c.s) || "—" : ""}</td>`).join("")}</tr>`;
    const tail = last.length ? `<tr class="grp"><td colspan="${cols.length + 2}">Vyhodnocení</td></tr>
      ${verdict("Vliv samotné změny", (s) => (s.res ? good(s.res.better) + bad(s.res.worse) || "bez znatelné změny" : s.state === "running" ? "měří se" : ""))}
      ${verdict("Proti předchozí změně", (s) => (s.vs_prev ? good(s.vs_prev.better) + bad(s.vs_prev.worse) || "bez znatelné změny" : ""))}
      ${verdict("Skóre", (s) => (s.res && s.res.gain != null ? `${signPct(s.res.gain)}${s.res.se != null ? `<span class="sub">± ${fmt(s.res.se * 100, 0)} %</span>` : ""}` : ""))}
      ${verdict("Výsledek", (s) => (s.state === "running" ? "probíhá" : `<b>${esc(s.note)}</b>`))}` : "";
    // telefon: název hodnoty nad řádkem, sloupce jen krátce označené, slovní vyhodnocení každé změny zvlášť pod tabulkou
    if (this._phone) {
      const n = cols.length + 1, short = cols.map((c) => (c.s ? `č. ${c.s.id}` : "7 dní"));
      const body = GROUPS.map(([g, color, list]) => `<tr class="grp"><td colspan="${n}">${dot(color)}${g}</td></tr>` + list.map(([name, key, dec, unit, dir, w]) =>
        `<tr class="nm"><td colspan="${n}">${name}${unit && unit !== "×" ? ` (${unit})` : ""}</td></tr><tr><td>${base[key] == null ? "—" : fmt(key === "below" ? base[key] * 100 : base[key], dec)}</td>${cols.map((c) => cell(c.m, key, dec, "", dir, w, c.s)).join("")}</tr>`).join("")).join("");
      const block = ({ s, date }) => {
        const own = s.res ? good(s.res.better) + bad(s.res.worse) || "bez znatelné změny" : s.state === "running" ? "měří se" : "";
        const prev = s.vs_prev ? good(s.vs_prev.better) + bad(s.vs_prev.worse) || "bez znatelné změny" : "";
        const score = s.res && s.res.gain != null ? `${signPct(s.res.gain)}${s.res.se != null ? ` ± ${fmt(s.res.se * 100, 0)} %` : ""}` : "";
        return `<div class="chg"><b>Změna č. ${s.id}: ${esc(s.title)}</b><div class="muted">${date}</div><div>Výsledek: <b>${s.state === "running" ? "probíhá" : esc(s.note)}</b>${score ? ` · skóre ${score}` : ""}</div>
          ${own ? `<div class="muted" style="margin-top:6px">Vliv samotné změny</div>${own}` : ""}${prev ? `<div class="muted" style="margin-top:6px">Proti předchozí změně</div>${prev}` : ""}</div>`;
      };
      return `<div class="card wide"><h2>Porovnání změn</h2>
        ${last.length ? "" : `<div class="muted" style="margin-bottom:8px">Zatím se nezkoušela žádná změna. Po první tady přibude její sloupec, vždy jsou vidět poslední tři.</div>`}
        <table class="cmpn"><tr><th>Výchozí</th>${short.map((x) => `<th>${x}</th>`).join("")}</tr>${body}</table>${cols.filter((c) => c.s).map(block).join("")}
        ${d.pending ? `<div class="chg"><b>Další návrh:</b> ${esc(d.pending.title)}</div>` : ""}<div class="muted" style="margin-top:8px">${NOTE}</div></div>`;
    }
    const next = d.pending ? `<div style="margin-top:10px"><b>Další návrh:</b> ${esc(d.pending.title)}</div>` : "";
    return `<div class="card wide"><h2>Porovnání změn</h2>
      ${last.length ? "" : `<div class="muted" style="margin-bottom:8px">Zatím se nezkoušela žádná změna. Po první tady přibude její sloupec, vždy jsou vidět poslední tři.</div>`}
      <div class="scroll"><table class="cmp"><colgroup><col style="width:22%"><col style="width:11%">${cols.map(() => `<col style="width:${67 / cols.length}%">`).join("")}</colgroup><tr><th></th><th>Výchozí stav</th>${cols.map((c) => `<th>${esc(c.head)}<br>${esc(c.sub)}<br>${c.date}</th>`).join("")}</tr>${rows}${tail}</table></div>${next}
      <div class="muted" style="margin-top:8px">${NOTE}</div></div>`;
  }

  // srovnání před a po optimalizaci s exportem
  _report(d) {
    const r = d.report, card = (x) => `<div class="card wide" id="report"><h2>Před a po optimalizaci</h2>${x}</div>`;
    if (!r) return "";
    if (r.stage === "baseline") return card('<div class="muted">Teď se měří výchozí stav („před“). Srovnání se zobrazí, až optimalizace něco změní a naměří aspoň 3 celé topné dny. Čím delší je měření výchozího stavu, tím přesnější bude výsledek: pro srovnání, které chcete ukázat ostatním, nastavte v Nastavení optimalizace aspoň 14 dní.</div>');
    if (!r.ok) return card(`<div class="muted">Zatím málo srovnatelných dní: před ${r.base.used} z ${r.base.n}, po ${r.after.used} z ${r.after.n}. V každém období jsou potřeba aspoň ${r.need} celé topné dny s podobnou venkovní teplotou.</div>`);
    // dva sloupce grafů, když se vejdou vedle sebe
    const full = this._chartW(), W = full >= 780 ? (full - 20) / 2 : full, k = THEME;
    const tile = ([key, name, unit, dec, dir]) => {
      const [a, b] = r.norm[key] || [r.base.m[key], r.after.m[key]], c = r.changes[key];
      return `<div class="kpi" data-hl="${key}" role="button" tabindex="0"><div class="l">${name}${key === "e" && !r.real ? " (odhad)" : ""}</div><div class="v" style="color:${c.sure ? rtone(c, dir, k) : "inherit"}">${c.v == null ? "—" : rpct(c.v)}</div><div class="l">${fmt(a, dec)} → ${fmt(b, dec)} ${unit}${c.ci == null ? "" : `<br>± ${fmt(c.ci * 100, 0)} %${c.sure ? "" : ", neprůkazné"}`}</div></div>`;
    };
    const part = (name, c) => (c.H ? `<div><h3>${name}</h3>${repSvg(c, W, name)}</div>` : "");
    const p = this._phone;
    const rows = repRows(r).map(([n, a, b, c, dir], i) => [RCH[i] ? ` data-hl="${RCH[i][0]}" data-s="${RCH[i][0]}"` : "", n, a, b, c, dir])
      .map(([hl, n, a, b, c, dir]) => `${p ? `<tr class="nm"${hl}><td colspan="3">${n}</td></tr><tr${hl}>` : `<tr${hl}><td>${n}</td>`}<td>${a}</td><td>${b}</td><td style="color:${rtone(c, dir, k)}">${repChangeText(c)}</td></tr>`).join("");
    const set = repSetup(d), open = this._open.has("rep");
    return card(`<div class="muted">Před: ${rday(r.base.from)} – ${rday(r.base.to)} · Po: ${rday(r.after.from)} – ${rday(r.after.to)}${r.stage === "final" ? "" : " · <b>průběžný výsledek, hledání ještě běží</b>"}</div>
      <div class="rhead">${esc(repHead(r))}</div><div class="muted">${esc(repHouseText(r))}</div>
      <div class="kpis" style="margin-top:12px">${RCH.filter(([key]) => r.changes[key]).map(tile).join("")}</div>
      <div class="modes" style="margin-top:12px"><button class="on" data-save="pdf">Stáhnout PDF</button><button data-save="csv">Stáhnout data (CSV)</button></div>
      <div class="legend">${leg("r0", R0, "před")}${leg("r1", R1, "po optimalizaci")}</div>
      <div class="rgrid">${part("Změna a její nejistota", repChange(r, W, k))}${part("Před a po při stejném počasí", repBars(r, W, k))}
        ${part(`Spotřeba podle venkovní teploty${r.real ? "" : " (odhad)"}`, repScatter(r, W, k, "e", "kWh za den"))}${part("Starty TČ podle venkovní teploty", repScatter(r, W, k, "starts", "startů za den"))}
        ${part("Teplota v domě (čárkovaně požadovaná)", repHouse(r, W, k))}</div>
      <div style="margin-top:12px"><button class="link" data-open="rep" aria-expanded="${open}">${open ? "▾" : "▸"} Tabulka, nastavení a jak výsledky číst</button>
      ${open ? `<div class="scroll" style="margin-top:8px"><table class="${p ? "cmpn" : ""}"><tr>${p ? "" : "<th></th>"}<th>Před</th><th>Po</th><th>Změna</th></tr>${rows}</table></div>
        <div class="eh" style="margin-top:12px">Co optimalizace nastavila</div><ul class="f">${(set.length ? set : ["Zatím nic, nastavení je stejné jako na začátku."]).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
        <div class="eh">Jak číst výsledky</div><ul class="f">${repNotes(r).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</div>`);
  }

  async _save(kind) {
    const d = this._data;
    try {
      const blob = kind === "pdf" ? await repPdf(d) : repCsv(d.report), a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `tc-optimalizace-pred-a-po-${dayKey(d.now)}.${kind}`;
      document.body.append(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    } catch (e) {
      this._ask("Soubor se nepodařilo vytvořit: " + (e.message || e), "OK");
    }
  }

  _history(d) {
    const list = d.steps || [];
    if (!list.length) return "";
    const rows = list.map((s) => {
      const k = "s" + s.id, open = this._open.has(k), m = s.m, r = s.ref;
      let more = "";
      if (open) {
        const cfg = s.config || {}, pts = cfg.pts;
        const vals = m ? GROUPS.map(([g, color, l]) => `<tr class="grp"><td colspan="3">${dot(color)}${g}</td></tr>` + l.map(([name, key, dec, unit]) =>
          `<tr><td>${name}</td><td>${r && r[key] != null ? fmt(key === "below" ? r[key] * 100 : r[key], dec, unit) : "—"}</td><td>${m[key] == null ? "—" : fmt(key === "below" ? m[key] * 100 : m[key], dec, unit)}</td></tr>`).join("")).join("") : "";
        more = `<tr><td colspan="7" style="padding:0 0 12px">${vals ? `<div class="scroll"><table><tr><th></th><th>Bez změny</th><th>Se změnou</th></tr>${vals}</table></div>` : `<div class="muted">Bez naměřených hodnot.</div>`}
          <div class="muted">Korekce pásem při začátku: ${Object.entries(cfg.curve || {}).map(([n, b]) => `${esc(n)}: ${b > 0 ? "+" : ""}${b} °C`).join(", ") || "neladěno"}${pts ? ` · křivka voda ${pts[0]}/${pts[1]} °C` : ""}</div></td></tr>`;
      }
      const res = s.res;
      return `<tr><td><button class="link" data-open="${k}" aria-expanded="${open}">${open ? "▾" : "▸"} č. ${s.id}</button></td><td class="l">${esc(s.title)}</td><td>${tm(s.start)}</td>
        <td class="l">${effects(res?.better, "good col") || "—"}</td><td class="l">${effects(res?.worse, "bad col") || "—"}</td>
        <td>${res && res.gain != null ? signPct(res.gain) : "—"}</td><td class="l">${s.state === "running" ? "probíhá" : esc(s.note)}</td></tr>${more}`;
    }).join("");
    return `<div class="card wide"><h2>Historie změn</h2><div class="muted" style="margin-bottom:6px">Kliknutím na číslo zobrazíte všechny hodnoty.</div>
      <div class="log scroll" style="max-height:560px"><table class="tt stk"><tr><th>Změna</th><th class="l">Co se změnilo</th><th>Začátek</th><th class="l">Lepší</th><th class="l">Horší</th><th>Skóre</th><th class="l">Výsledek</th></tr>${rows}</table></div></div>`;
  }

  _shownDays(d) { return (d.days || []).filter((x) => x.hours >= 6).slice(-45); }

  _daysChart(d) {
    const days = this._shownDays(d);
    if (days.length < 2) return `<div class="card wide" id="days"><h2>Vývoj po dnech</h2><div class="muted">Graf se zobrazí po dvou dnech měření.</div></div>`;
    const W = this._chartW(), H = 280, L = 30, R = 40, T = 26, B = 30;
    const n = days.length, bw = (W - L - R) / n, bottom = H - B;
    const s1 = nice(Math.max(4, ...days.map((x) => x.an_starts + x.tuv_starts)), 4, 1);
    const s2 = nice(Math.max(0.1, ...days.map((x) => x.e_per_dd).filter((v) => v != null)), 4);
    const y1 = (v) => T + (bottom - T) * (1 - v / s1.top), y2 = (v) => T + (bottom - T) * (1 - v / s2.top);
    let s = `<text class="cap" x="0" y="12">ohřevů za den</text><text class="cap" x="${W}" y="12" text-anchor="end">kWh/°Cd</text>`, hits = "";
    for (let v = 0; v <= s1.top + 1e-9; v += s1.step) s += `<line x1="${L}" x2="${W - R}" y1="${y1(v)}" y2="${y1(v)}" stroke="var(--divider-color)"/><text x="${L - 6}" y="${y1(v) + 4}" text-anchor="end">${v}</text>`;
    for (let v = 0; v <= s2.top + 1e-9; v += s2.step) s += `<text x="${W - R + 5}" y="${y2(v) + 4}">${fmt(v, 2)}</text>`;
    const chg = {};
    (d.log || []).filter((e) => ["experiment", "curve", "approved", "auto", "safety"].includes(e.kind)).forEach((e) => (chg[dayKey(e.t)] ??= []).push(e));
    const every = Math.ceil((n * 46) / (W - L - R));
    days.forEach((x, i) => {
      const x0 = L + bw * i, xx = x0 + bw * 0.15, w = bw * 0.7, mid = x0 + bw / 2, key = `d-${x.date}`;
      const yh = y1(x.an_starts), yd = y1(x.an_starts + x.tuv_starts), name = `${Number(x.date.slice(8, 10))}.${Number(x.date.slice(5, 7))}.`;
      s += `<rect class="m" data-s="an ${key}" x="${xx}" y="${yh}" width="${w}" height="${bottom - yh}" fill="${C.an}"/><rect class="m" data-s="tuv ${key}" x="${xx}" y="${yd}" width="${w}" height="${yh - yd}" fill="${C.tuv}"/>`;
      if (x.cap_frac > 0.3) s += `<rect class="m" data-s="cap ${key}" x="${xx}" y="${bottom + 2}" width="${w}" height="5" fill="${C.cap}"/>`;
      if (chg[x.date]) s += `<line class="m" data-s="chg ${key}" x1="${mid}" x2="${mid}" y1="${T - 6}" y2="${bottom}" stroke="var(--primary-text-color)" stroke-width="1.5" stroke-dasharray="3 3"/>`;
      if (i % every === 0 && mid < W - 18) s += `<text x="${mid}" y="${H - 6}" text-anchor="middle">${name}</text>`;
      const ch = (chg[x.date] || []).map((e) => `• ${e.msg.length > 90 ? e.msg.slice(0, 88) + "…" : e.msg}`);
      const tip = [name, `ohřevy AN ${x.an_starts}×, TUV ${x.tuv_starts}×`, `spotřeba ${fmt(x.e_tot, 1, "kWh")}${x.e_per_dd == null ? "" : ` (topení ${fmt(x.e_per_dd, 2)} kWh/°Cd)`}`,
        `venku ${fmt(x.out_mean, 1, "°C")}, dům ${fmt(x.house_mean, 1, "°C")}`, ...(x.cap_frac > 0.3 ? ["omezený výkon"] : []), ...ch.slice(0, 3), ...(ch.length > 3 ? [`a další (${ch.length - 3})`] : [])].join("\n");
      hits += `<rect class="hit" data-tip="${esc(tip)}" x="${x0}" y="${T - 6}" width="${bw}" height="${bottom - T + 14}"/>`;
    });
    const pts = days.map((x, i) => (x.e_per_dd == null ? null : [L + bw * i + bw / 2, y2(x.e_per_dd), x.date])).filter(Boolean);
    s += `<polyline class="m" data-s="e" points="${pts.map((p) => `${p[0]},${p[1]}`).join(" ")}" fill="none" stroke="${C.energy}" stroke-width="2.5"/>`
      + pts.map((p) => `<circle class="m" data-s="e d-${p[2]}" cx="${p[0]}" cy="${p[1]}" r="3" fill="${C.energy}"/>`).join("");
    return `<div class="card wide" id="days"><h2>Vývoj po dnech</h2><svg class="chart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="Vývoj po dnech">${s}${hits}</svg>
      <div class="legend">${leg("an", C.an, "ohřevy AN (topení) za den")}${leg("tuv", C.tuv, "ohřevy TUV za den")}${leg("e", C.energy, "spotřeba topení na denostupeň (pravá osa)")}
      ${days.some((x) => x.cap_frac > 0.3) ? leg("cap", C.cap, "den s omezením výkonu") : ""}${days.some((x) => chg[x.date]) ? leg("chg", "", "┆ změna nastavení") : ""}</div></div>`;
  }

  _hoursChart(d) {
    const hs = d.hours || [];
    if (hs.length < 2) return "";
    // nahoře ohřevy AN a TUV, pod nimi ve vlastním pásu teplota nádrže
    const W = this._chartW(), L = 34, R = 8, T = 24, H1 = 120, T2 = 184, H2 = 110, H = 342, bottom = T2 + H2;
    const n = hs.length, bw = (W - L - R) / n;
    const s1 = nice(Math.max(3, ...hs.map((x) => x.an_starts + x.tuv_starts)), 4, 1);
    const temps = hs.flatMap((x) => [x.tank_min, x.tank_max]).filter((v) => v != null);
    const lo = Math.min(...temps, 25), hi = Math.max(...temps, 35), st = hi - lo > 25 ? 10 : 5;
    const tMin = Math.floor(lo / st) * st, tMax = Math.ceil(hi / st) * st;
    const y1 = (v) => T + H1 * (1 - v / s1.top), yt = (v) => T2 + H2 * (1 - (v - tMin) / (tMax - tMin));
    const grid = (y, label) => `<line x1="${L}" x2="${W - R}" y1="${y}" y2="${y}" stroke="var(--divider-color)"/><text x="${L - 6}" y="${y + 4}" text-anchor="end">${label}</text>`;
    let s = `<text class="cap" x="0" y="12">zahájených ohřevů za hodinu</text><text class="cap" x="0" y="${T2 - 14}">teplota nádrže °C</text>`, hits = "";
    for (let i = 0; i <= s1.top; i += s1.step) s += grid(y1(i), i);
    for (let v = tMin; v <= tMax; v += st) s += grid(yt(v), v + "°");
    const every = bw * 3 > 44 ? 3 : bw * 6 > 44 ? 6 : 12;
    hs.forEach((x, i) => {
      const xx = L + bw * i, bx = xx + bw * 0.2, w = bw * 0.6, hr = Number(x.h.slice(11));
      const yh = y1(x.an_starts), yd = y1(x.an_starts + x.tuv_starts), date = `${Number(x.h.slice(8, 10))}.${Number(x.h.slice(5, 7))}.`;
      if (x.an_starts) s += `<rect class="m" data-s="an" x="${bx}" y="${yh}" width="${w}" height="${T + H1 - yh}" fill="${C.an}"/>`;
      if (x.tuv_starts) s += `<rect class="m" data-s="tuv" x="${bx}" y="${yd}" width="${w}" height="${yh - yd}" fill="${C.tuv}"/>`;
      if (x.tank_min != null) s += `<rect class="m" data-s="tank${i >= n - 24 ? " tank-24" : ""}${i === n - 1 ? " tank-now" : ""}" x="${bx}" y="${yt(x.tank_max)}" width="${w}" height="${Math.max(2, yt(x.tank_min) - yt(x.tank_max))}" fill="${C.tank}"/>`;
      if (hr % every === 0) {
        s += `<line x1="${xx}" x2="${xx}" y1="${bottom}" y2="${bottom + 6}" stroke="var(--secondary-text-color)"/>`;
        if (xx < W - 18) s += `<text x="${xx}" y="${bottom + 21}" text-anchor="middle">${hr}:00</text>`;
      }
      if (hr === 0 && xx < W - 18) s += `<line x1="${xx}" x2="${xx}" y1="${T}" y2="${bottom}" stroke="var(--secondary-text-color)" stroke-dasharray="2 4"/><text x="${xx}" y="${bottom + 39}" text-anchor="middle" style="font-weight:500">${date}</text>`;
      const tip = [`${date} ${hr}:00–${(hr + 1) % 24}:00`, `zahájeno ohřevů: AN ${x.an_starts}×, TUV ${x.tuv_starts}×`, `AN se nahřívá ${pct(x.an_frac)} času`,
        `kompresor běží ${pct(x.comp_frac)}, čerpadlo ${pct(x.pump_duty)}`, ...(x.tank_min == null ? [] : [`nádrž ${fmt(x.tank_min)}–${fmt(x.tank_max, 1, "°C")}`])].join("\n");
      hits += `<rect class="hit" data-tip="${esc(tip)}" x="${xx}" y="${T}" width="${bw}" height="${bottom - T}"/>`;
    });
    return `<div class="card wide" id="hours"><h2>Posledních 48 hodin</h2><svg class="chart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="Ohřevy a teplota nádrže za posledních 48 hodin">${s}${hits}</svg>
      <div class="legend">${leg("an", C.an, "ohřevy AN (topení)")}${leg("tuv", C.tuv, "ohřevy TUV")}${leg("tank", C.tank, "teplota nádrže, nejnižší až nejvyšší")}</div></div>`;
  }

  _levers(d) {
    const color = { cap: C.cap, hyst: C.an, block: C.tank, dhw: C.tuv, pump: C.house };
    const rows = d.levers.map((l) => {
      const now = d.exp && d.exp.lever === l.key ? `<span class="sub">dnes ${d.exp_arm === "test" ? "se změnou" : "bez změny"}</span>` : "";
      return `<tr><td>${dot(color[l.key] || C.house)}${esc(l.name)}</td><td class="l">${esc(l.label)}</td><td class="l">${esc(l.status_name)}${now}</td><td class="l">${l.result?.better ? effects(l.result.better, "good") || "—" : esc(l.result?.reason || "—")}</td><td class="l">${effects(l.result?.worse, "bad") || "—"}</td></tr>`;
    }).join("");
    const r = d.round || {};
    return `<div class="card wide"><h2>Co se zkouší (kolo ${r.n || 1})</h2><div class="scroll"><table class="tt lev stk"><tr><th>Úprava</th><th class="l">Nastaveno</th><th class="l">Stav</th><th class="l">Naposledy lepší</th><th class="l">Naposledy horší</th></tr>${rows}</table></div>
      <div class="muted" style="margin-top:8px">Omezení výkonu se používá jen při průměrné venkovní teplotě nad ${fmt(d.cap_min_out, 0)} °C (hranici si integrace posouvá, když nestačí). Ohřev TUV se odkládá vypínačem, požadovaná teplota se nemění; začne se zkoušet, až bude z dat jasné, kdy běží ochrana proti legionele (nejpozději po 10 dnech měření).</div></div>`;
  }

  // odezvy domu a provoz podle aktuální venkovní teploty
  _dyn(d) {
    const items = (d.dyn_findings || []).map((f) => `<li>${esc(f)}</li>`).join("");
    const m = (v) => (v == null ? "—" : v < 90 ? fmt(v, 0, "min") : fmt(v / 60, 1, "h"));
    const admin = this._hass?.user?.is_admin ? "" : "disabled", r = d.resp || {};
    const again = r.status === "running" ? "" : r.again === "go" ? '<div class="muted" style="margin-top:8px">Měření se zopakuje, jakmile to půjde.</div>'
      : d.phase === "baseline" ? "" : d.mode === "measure" || d.enabled === false ? '<div class="muted" style="margin-top:8px">Měření odezvy jde zopakovat v režimu Navrhovat nebo Automaticky.</div>'
      : `<div class="modes" style="margin-top:8px"><button ${admin} data-act="resp_again">Změřit odezvu znovu</button></div>`;
    const ev = (d.dyn_events || []).map((e) => `<tr${e.bad ? ' class="off"' : ""}><td>${tm(e.t0)}${e.resp ? '<span class="sub">řízené měření</span>' : ""}${e.bad ? `<span class="sub">nepočítá se (${e.bad === "user" ? "vyřazeno" : "větrání"})</span>` : ""}${e.live ? `<span class="sub">${e.on ? "dům se ještě ohřívá" : "podlaha stojí"}</span>` : ""}</td><td><button ${admin} data-act="${e.bad ? "dyn_ok" : "dyn_bad"}" data-t="${esc(e.t0)}">${e.bad ? "Vrátit" : "Vyřadit"}</button></td><td>${fmt(e.out, 1)} °C</td><td>${m((new Date(e.on || d.now) - new Date(e.t0)) / 60e3)}</td><td>${m(e.d1)}</td><td>${m(e.d2)}</td><td>${m(e.r1)}</td><td>${m(e.back)}</td></tr>`).join("");
    const by = (d.by_out || []).map((b) => `<tr><td>${b.from} až ${b.to} °C</td><td>${fmt(b.hours, 0)} h</td><td>${fmt(b.an, 0)}×</td><td>${b.an_run ? fmt(b.an_run, 1, "min") : "—"}</td><td>${fmt(b.target, 1)} °C</td><td>${fmt(b.e_h, 1)} kWh</td><td>${fmt(b.cop, 2)}</td></tr>`).join("");
    return `<div class="card wide"><h2>${dot(C.house)}Odezva domu a vliv venkovní teploty</h2><ul class="f">${items}</ul>
      ${ev ? `<div class="scroll"><table class="stk"><tr><th>Podlaha stála od</th><th></th><th>Venku</th><th>Jak dlouho</th><th>Pokles o 0,1 °C</th><th>Pokles o 0,2 °C</th><th>Po zapnutí stoupá za</th><th>Zpět na teplotě za</th></tr>${ev}</table></div>` : ""}${again}
      ${by ? `<h3 style="font-size:14px;font-weight:500;margin:16px 0 4px">${dot(C.an)}Topení podle aktuální venkovní teploty (21 dní, přepočteno na den)</h3><div class="scroll"><table class="stk by"><tr><th>Venku</th><th>Naměřeno</th><th>Ohřevy AN</th><th>Délka ohřevu</th><th>Vypočtená voda</th><th>Spotřeba topení</th><th>COP</th></tr>${by}</table></div>` : ""}</div>`;
  }

  _dhw(d) {
    const s = d.dhw_stats || {}, v = d.values || {};
    const items = (d.dhw_findings || []).map((f) => `<li>${esc(f)}</li>`).join("");
    // každý sloupec má pod sebou hodinu a nad sebou počet; na úzké obrazovce ve dvou řadách po 12 hodinách
    const hist = () => {
      const W = this._chartW(), per = W / 24 >= 24 ? 24 : 12, bw = W / per, BH = 64, RH = BH + 42, mx = Math.max(1, ...s.hours);
      const g = s.hours.map((n, h) => {
        const x0 = (h % per) * bw, y0 = Math.floor(h / per) * RH + 18, bh = (n / mx) * BH;
        return `<line x1="${x0}" x2="${x0 + bw}" y1="${y0 + BH}" y2="${y0 + BH}" stroke="var(--divider-color)"/>
          <rect class="m" data-s="h-${h}" x="${x0 + bw * 0.15}" y="${y0 + BH - bh}" width="${bw * 0.7}" height="${bh}" fill="${C.tuv}"/>
          ${n ? `<text x="${x0 + bw / 2}" y="${y0 + BH - bh - 4}" text-anchor="middle">${n}</text>` : ""}
          <text x="${x0 + bw / 2}" y="${y0 + BH + 16}" text-anchor="middle">${h}</text>
          <rect class="hit" data-hl="h-${h}" data-tip="${h}:00–${(h + 1) % 24}:00\nzahájeno ohřevů TUV: ${n}×" x="${x0}" y="${y0 - 14}" width="${bw}" height="${BH + 34}"/>`;
      }).join("");
      const H = RH * (24 / per);
      return `<svg class="chart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" style="margin:4px 0 10px" role="img" aria-label="Ohřevy TUV podle hodiny">${g}</svg>`;
    };
    const ev = (d.dhw_events || []).length ? this._eventTable(d.dhw_events, (e) => `h-${new Date(e.t0).getHours()}`, [
      ["Délka", "Délka<br>min", (e, p) => fmt(e.dur, 0, p ? "" : "min")],
      ["TUV", "TUV<br>°C", (e, p) => `${fmt(e.temp0, 1)} → ${fmt(e.tmax, 1)}${p ? (e.biv_s > 60 ? '<span class="sub">elektrokotel</span>' : "") : " °C"}`],
      ["Venku", "Venku<br>°C", (e, p) => fmt(e.out, 1, p ? "" : "°C")], ["Odhad", "Odhad<br>kWh", (e, p) => fmt(e.e, 2, p ? "" : "kWh")],
      ["Přerušení", "Přeru-<br>šení", (e, p) => `${e.restarts || ""}${!p && e.biv_s > 60 ? " elektrokotel" : ""}`]]) : "";
    return `<div class="card wide" id="dhw"><h2>${dot(C.tuv)}Ohřev TUV – statistiky a co by pomohlo</h2>
      <div class="muted" style="margin-bottom:6px">Požadovaná teplota TUV ${fmt(v.dhw_set, 0)} °C – integrace ji nemění. Teď ${fmt(v.dhw_temp, 1)} °C.</div>
      <ul style="margin:0 0 8px 18px;padding:0">${items}</ul>
      ${s.hours ? `<div class="muted">Počet ohřevů podle hodiny, kdy začaly (posledních 14 dní). Kliknutím na sloupec se označí ohřevy v tabulce a naopak.</div>${hist()}` : ""}
      ${ev}</div>`;
  }

  _summer(d) {
    const sm = d.summer || {}, v = d.values || {}, o = d.originals || {};
    const items = (d.summer_findings || []).map((f) => `<li>${esc(f)}</li>`).join("");
    return `<div class="card"><h2>Letní režim</h2>
      <table><tr><th></th><th>Teď</th><th>Původně</th></tr><tr><td>Teplota pro letní režim</td><td>${fmt(v.summer_temp, 0)} °C</td><td>${fmt(o.summer_temp, 0)} °C</td></tr>
      <tr><td>Letní režim</td><td>${v.summer_active ? "aktivní" : "neaktivní"}</td><td></td></tr></table>
      <ul style="margin:8px 0 0 18px;padding:0">${items}</ul>
      <div class="muted" style="margin-top:8px">Integrace z denních dat zjišťuje, nad jakou venkovní teplotou dům topení nepotřebuje, a hranici letního režimu snižuje nejvýš o 2 °C najednou (nikdy pod 12 °C ani nad původní). Když dům v letním režimu chladne, hranici sama zvedne.</div></div>`;
  }

  _night(d) {
    const n = d.night || {};
    const stage = { window: "zkouší rozmezí od–do", edge: "zkouší spuštění časem OD", broken: "nefunguje" }[n.stage] || "";
    const how = n.method ? (n.method === "window" ? "funguje podle rozmezí od–do" : "spouští se časem OD") : stage;
    const items = (d.night_findings || []).map((f) => `<li>${esc(f)}</li>`).join("");
    const ev = (d.night_events || []).map((e) => `<tr><td>${tm(e.t)}</td><td>${e.active ? "spustil se" : "skončil"}</td>
      <td>${e.switch === null || e.switch === undefined ? "—" : e.switch ? "zap" : "vyp"}</td><td>${esc(e.from || "")}–${esc(e.to || "")}</td>
      <td class="full">${e.since_from ?? "—"} / ${e.since_to ?? "—"} / ${e.since_switch ?? "—"}</td></tr>`).join("");
    return `<div class="card wide"><h2>Noční režim TČ – co integrace zjistila</h2>
      <div class="muted" style="margin-bottom:6px">Stav zjišťování: ${esc(how || "zatím nezkoumáno")}</div><ul style="margin:0 0 8px 18px;padding:0">${items}</ul>
      ${ev ? `<table class="stk"><tr><th>Čas</th><th>Změna</th><th>Přepínač</th><th>Od–do</th><th>min od OD / od DO / od přepnutí</th></tr>${ev}</table>` : ""}</div>`;
  }

  _curve(d) {
    const bands = Object.entries(d.curve || {});
    const o = d.originals || {}, v = d.values || {}, cf = d.cfit || {};
    const rows = bands.map(([name, b]) => `<tr${name === d.band ? ' style="font-weight:500"' : ""}><td>${esc(name)}${name === d.band ? " ← teď" : ""}</td><td>${b.base > 0 ? "+" : ""}${b.base} °C</td><td>${b.state === "found" ? "naladěno" : "snižuje se"}</td><td>${tm(b.since)}</td></tr>`).join("");
    const ver = d.curve_verified == null ? `ověřuje se (${cf.n || 0} měření)` : d.curve_verified ? `ověřeno (${Math.round((cf.ok / cf.n) * 100)} % měření sedí)` : "NESEDÍ – body se nemění";
    const pt = (lbl, cur, orig) => `<tr><td>${lbl}</td><td>${fmt(cur, 0)} °C</td><td>${fmt(orig, 0)} °C</td></tr>`;
    const res = cf.result ? `<div class="muted" style="margin-top:6px">Poslední úprava ${tm(cf.result.t)}: sklon ${fmt(cf.result.slope, 2)} °C vody na 1 °C venku.</div>` : "";
    return `<div class="card"><h2>${dot(C.an)}Teplota vody (ekvitermní křivka)</h2>
      <table><tr><th>Bod křivky</th><th>Teď</th><th>Původně</th></tr>
        ${pt("1. Spodní venkovní teplota", v.o_lo, o.o_lo)}${pt("2. Horní teplota vody (při spodní venkovní)", v.w_hi, o.w_hi)}${pt("3. Horní venkovní teplota", v.o_hi, o.o_hi)}${pt("4. Spodní teplota vody (při horní venkovní)", v.w_lo, o.w_lo)}
        <tr><td>Korekce</td><td>${fmt(v.korekce, 0)} °C</td><td>${fmt(o.korekce, 0)} °C</td></tr></table>
      <div class="muted" style="margin:6px 0">Výpočet PLC (přímka mezi body): ${ver}</div>${res}
      ${bands.length ? `<table class="tight"><tr><th>Venkovní teplota (24 h)</th><th>Korekce pásma</th><th>Stav</th><th>Od</th></tr>${rows}</table>` : `<div class="muted">Ladění pásem začne po testech úprav.</div>`}
      <div class="muted" style="margin-top:8px">Postup: v každém pásmu venkovní teploty integrace snižuje teplotu vody po 1 °C, dokud dům drží požadovanou teplotu (při chladnu ji vrátí). Jakmile zná aspoň dvě pásma, proloží jimi přímku a vybere takovou kombinaci všech čtyř bodů, která ji při celých stupních v PLC vystihne nejlépe.</div></div>`;
  }

  _log(d) {
    const shown = new Set(this._shownDays(d).map((x) => x.date));
    const items = (d.log || []).map((e) => {
      const [n, c] = KIND[e.kind] || KIND.info;
      const day = dayKey(e.t), go = shown.size >= 2 && shown.has(day);
      return `<div ${go ? `data-hl="d-${day}" data-in="days" role="button" tabindex="0"` : ""}><span class="tag" style="background:${c}">${n}</span><span class="muted">${tm(e.t)}</span> ${esc(e.msg)}${go ? ' <span class="go">v grafu ›</span>' : ""}</div>`;
    }).join("");
    return `<div class="card wide" id="log"><h2>Záznam změn a rozhodnutí</h2><div class="log">${items || '<div class="muted">Zatím nic.</div>'}</div></div>`;
  }

  _about(d) {
    return `<div class="card wide muted">Spotřeba elektřiny je ${d.has_real_power ? "měřená měřákem příkonu" : "odhad z výkonu kompresoru a technického listu PUHZ-SW100YHA (±20–30 %)"}.
      Pro srovnání před a po změně stačí i odhad, protože chyba je v obou obdobích podobná. Rozhodnutí o úpravách stojí hlavně na měřených hodnotách: počtu startů, délce běhů, teplotě v domě a běhu elektrokotle.</div>`;
  }
}

// stejný obsah jako karta do libovolného dashboardu (horní lištu a menu má dashboard svoje)
class TcOptimalizaceCard extends TcOptimalizacePanel {
  get _card() { return true; }
  setConfig(config) { this._config = config; }
  getCardSize() { return 50; }
  getGridOptions() { return { columns: "full", min_columns: 6 }; }
  static getStubConfig() { return {}; }
}

if (!customElements.get("tc-optimalizace-panel")) customElements.define("tc-optimalizace-panel", TcOptimalizacePanel);
if (!customElements.get("tc-optimalizace-card")) {
  customElements.define("tc-optimalizace-card", TcOptimalizaceCard);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: "tc-optimalizace-card", name: "TČ Optimalizace", preview: false,
    description: "Celý panel optimalizace tepelného čerpadla. Nejlépe v záložce typu Panel (jedna karta).",
    documentationURL: "https://github.com/k4b-labs/tc_optimalizace" });
}
