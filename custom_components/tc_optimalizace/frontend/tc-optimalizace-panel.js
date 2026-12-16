// Panel „TČ Optimalizace“ (postranní menu HA). Čistý web component bez závislostí.
const DOMAIN = "tc_optimalizace";

const fmt = (v, d = 1, unit = "") =>
  v === null || v === undefined || Number.isNaN(v) ? "—" : `${Number(v).toLocaleString("cs-CZ", { minimumFractionDigits: d, maximumFractionDigits: d })}${unit ? " " + unit : ""}`;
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
// změna proti výchozímu stavu; hodnoty závislé na počasí se dělí denostupni
const relChange = (m, b, key, weather, step) => {
  if (!m || !b || m[key] == null || !b[key]) return null;
  if (!weather) return m[key] / b[key] - 1;
  if (!(m.dd > 0.5) || !(b.dd > 0.5)) return null;
  // zkoušky topení střídají dny a podlaha si mezi nimi teplo půjčuje: porovnává se stejné množství dodaného tepla
  const heat = (x) => (x.e_h || 0) * (x.cop || 0);
  if (step && step.kind === "lever" && step.key !== "dhw" && key !== "pump" && key !== "pump_h" && key !== "biv" && heat(m) && heat(b)) {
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
  restore: ["Vrátit původní nastavení TČ a přepnout na režim Jen měřit?", "Obnovit"],
};

// seznam změn k lepšímu / horšímu: každá položka zvlášť a nikdy se nezalomí uprostřed čísla
const effects = (list, cls) => (list && list.length ? `<div class="eff ${cls}">${list.map((x) => `<span>${esc(x)}</span>`).join("")}</div>` : "");

class TcOptimalizacePanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._data = null;
    this._err = null;
    this._open = new Set();      // rozbalené zálohy a změny (zůstanou i po obnovení dat)
  }
  set hass(h) {
    const first = !this._hass;
    this._hass = h;
    if (first) this._load();
  }
  set narrow(n) { this._narrow = n; }
  set panel(p) { this._panel = p; }
  connectedCallback() {
    this._timer = setInterval(() => this._load(), 60000);
    if (this._hass) this._load();
  }
  disconnectedCallback() { clearInterval(this._timer); }

  async _load() {
    if (!this._hass) return;
    try {
      this._data = await this._hass.callWS({ type: `${DOMAIN}/data` });
      this._err = null;
    } catch (e) {
      this._err = e.message || String(e);
    }
    if (this._asking || this.shadowRoot?.activeElement?.id === "bname") return;     // nepřerušit dotaz a psaní
    this._render();
  }
  // dotaz přímo v panelu: okna confirm() některé aplikace a vložené prohlížeče nepodporují
  _ask(text, yes) {
    return new Promise((done) => {
      const box = document.createElement("div");
      box.className = "ask";
      box.setAttribute("role", "dialog");
      box.setAttribute("aria-modal", "true");
      box.innerHTML = `<div><p>${esc(text)}</p><div class="modes"><button data-a="1" class="${yes === "OK" ? "" : "no"}">${esc(yes)}</button>${yes === "OK" ? "" : '<button data-a="0">Zrušit</button>'}</div></div>`;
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
      :host{display:block;background:var(--primary-background-color);color:var(--primary-text-color);min-height:100vh;font-family:var(--paper-font-body1_-_font-family, Roboto, sans-serif)}
      header{display:flex;align-items:center;gap:12px;padding:0 16px;height:56px;background:var(--app-header-background-color,var(--primary-color));color:var(--app-header-text-color,#fff)}
      header h1{font-size:20px;font-weight:400;margin:0;flex:1}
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
      .kpi{background:var(--secondary-background-color);border-radius:10px;padding:10px}
      .kpi .v{font-size:22px;font-weight:500}
      .kpi .l{font-size:12px;color:var(--secondary-text-color)}
      table{width:100%;border-collapse:collapse;font-size:14px}
      th,td{padding:6px 8px;text-align:right;border-bottom:1px solid var(--divider-color)}
      th:first-child,td:first-child{text-align:left}
      th{font-weight:500;color:var(--secondary-text-color);font-size:12px}
      .good{color:var(--success-color,#43a047)} .bad{color:var(--error-color,#db4437)}
      .chip{display:inline-block;padding:2px 8px;border-radius:10px;font-size:12px;background:var(--secondary-background-color)}
      .log{max-height:360px;overflow:auto}
      .log div{padding:6px 0;border-bottom:1px solid var(--divider-color);font-size:13px}
      .tag{font-size:11px;padding:1px 6px;border-radius:6px;color:#fff;margin-right:6px}
      svg text{fill:var(--secondary-text-color);font-size:11px}
      .legend{display:flex;gap:14px;font-size:12px;color:var(--secondary-text-color);margin-top:6px;flex-wrap:wrap}
      .legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:4px;vertical-align:middle}
      .err{color:var(--error-color)}
    `;
    let body;
    if (this._err) body = `<div class="wrap"><div class="card wide err">Chyba: ${esc(this._err)}</div></div>`;
    else if (!d) body = `<div class="wrap"><div class="card wide">Načítám…</div></div>`;
    else body = `<div class="wrap">${this._status(d, admin)}${this._kpis(d)}${this._daysChart(d)}${this._hoursChart(d)}${this._an(d)}${this._dhw(d)}${this._levers(d)}${this._curve(d)}${this._summer(d)}${this._compare(d)}${this._history(d)}${this._dyn(d)}${this._night(d)}${this._backups(d, admin)}${this._log(d)}${this._about(d)}</div>`;
    this.shadowRoot.innerHTML = `<style>${css}</style><header><h1>TČ Optimalizace</h1></header>${body}`;
    this.shadowRoot.querySelectorAll("[data-act]").forEach((b) =>
      b.addEventListener("click", () => this._act(b.dataset.act, { ...(b.dataset.mode ? { mode: b.dataset.mode } : {}), ...(b.dataset.id ? { backup_id: Number(b.dataset.id) } : {}) })));
    this.shadowRoot.getElementById("bname")?.addEventListener("input", (e) => { this._bname = e.target.value; });
    this.shadowRoot.querySelectorAll("[data-open]").forEach((b) =>
      b.addEventListener("click", () => {
        const k = b.dataset.open;
        if (this._open.has(k)) this._open.delete(k); else this._open.add(k);
        this._render();
      }));
    this.shadowRoot.querySelectorAll("[data-goto]").forEach((b) =>
      b.addEventListener("click", () => this.shadowRoot.getElementById(b.dataset.goto)?.scrollIntoView({ behavior: "smooth", block: "start" })));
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
    const left = d.job ? Object.entries(d.job.vals).filter(([e, x]) => d.now_items?.[e] && d.now_items[e].v !== x).length : 0;
    return `<div class="card wide"><div class="top">
        <button class="power ${on ? "run" : "off"}" ${admin ? "" : "disabled"} data-act="${on ? "disable" : "enable"}" aria-pressed="${on}">
          <svg viewBox="0 0 24 24" width="28" height="28"><path fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" d="M12 3v9M6.3 6.8a8 8 0 1 0 11.4 0"/></svg>
          <span style="text-align:left">${on ? "Optimalizace je zapnutá" : "Optimalizace je vypnutá"}<br><small>${on ? "kliknutím vypnout" : "kliknutím zapnout"}</small></span></button>
        <div style="flex:1;min-width:240px"><div class="muted">Co právě dělá</div><div class="status">${esc(d.status)}</div></div></div>
      ${d.job ? `<div class="chip" style="margin-top:8px">Obnovuje se záloha „${esc(d.job.name)}“, zbývá zapsat ${left} hodnot</div>` : ""}
      ${pr.frac != null ? `<div class="bar"><div style="width:${(pr.frac * 100).toFixed(0)}%"></div></div>` : ""}
      <ul class="f" style="margin-top:8px">${pr.lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>
      ${pend}
      <div class="modes" ${on ? "" : 'style="opacity:.5"'}>${modes}</div>
      <div class="muted" style="margin-bottom:10px">Jen měřit = nic nemění · Navrhovat = změny čekají na schválení · Automaticky = provádí sama. Pojistky (návrat k teplejší vodě, vypnutí omezení) fungují v obou režimech, které mění nastavení.</div>
      <div class="modes"><button data-goto="backups">Obnovit nastavení…</button><button ${admin ? "" : "disabled"} data-act="backup">Vytvořit zálohu nastavení</button></div>
      ${safe}<span class="chip">Venku teď ${fmt(v.out)} °C, průměr 24 h ${fmt(d.out24)} °C (pásmo ${esc(d.band)})</span>
      <span class="chip">Korekce teď: ${fmt(v.korekce, 0)} °C</span>
      <span class="chip">Noční režim (omezení výkonu): ${v.night ? "zapnut" : "vypnut"}</span>
      <span class="chip">Zápisů do PLC dnes: ${d.writes?.n ?? 0}</span>
      <div style="margin-top:12px"><button class="link" data-open="how">Jak se rozhoduje, co je lepší?</button>
      ${this._open.has("how") ? `<ul class="f" style="margin-top:8px">
        <li>Mění se vždy jen jedna věc. Dny se změnou se střídají se dny bez ní (u TUV po třech dnech, první se nepočítá), aby rozdíl nezpůsobilo počasí, a hodnotí se jen to, co daná změna může ovlivnit.</li>
        <li>Spotřeba a počty ohřevů se přepočtou na denostupně (jak velký byl rozdíl mezi domem a venkem), takže teplý a studený den jdou porovnat.</li>
        <li>U úprav topení se porovnává stejné množství dodaného tepla, protože podlaha si teplo mezi dny půjčuje. Když TČ se změnou dodá výrazně méně tepla, změna neprojde.</li>
        <li>Skóre změny = úspora spotřeby + pětina úbytku ohřevů AN + desetina úbytku ohřevů TUV + dvacetina úbytku startů čerpadla podlahy. Příklad: spotřeba −2 % a ohřevy AN −30 % dají 2 + 6 = 8 %.</li>
        <li>U výsledku se počítá i nejistota z rozdílů mezi dny (±). Dokud změna není zřetelně větší než náhodné výkyvy, měří se dál.</li>
        <li>Změna zůstane, když je skóre aspoň 3 %, spotřeba nevzroste o víc než 3 %, v domě není chladněji (průměr nejvýš o 0,1 °C) a nepřibyl elektrokotel. Jinak se vrátí předchozí nastavení.</li>
        <li>Po změně, která pomohla, se zkusí další stupeň. Když se v kole něco zlepšilo, začne další kolo, protože se úpravy navzájem ovlivňují. Kolo bez zlepšení znamená nejlepší nalezené nastavení.</li>
        <li>Když dům s přijatou změnou dvakrát za týden nedrží teplotu, změna se sama vrátí a znovu se zkusí až při dalším prověření.</li>
        <li>Teplota vody se snižuje po 1 °C zvlášť pro každé pásmo venkovní teploty, dokud dům drží teplotu. Z toho se nastaví všechny čtyři body ekvitermní křivky.</li></ul>` : ""}</div></div>`;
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
        <td>${diff ? `${diff} hodnot jinak než teď` : "stejné jako teď"}</td>
        <td><button class="ok" ${admin ? "" : "disabled"} data-act="restore_backup" data-id="${b.id}">Obnovit</button>
        ${first ? "" : `<button ${admin ? "" : "disabled"} data-act="delete_backup" data-id="${b.id}">Smazat</button>`}</td></tr>${view}`;
    }).join("");
    const o = d.originals;
    const orig = o && !(d.backups || []).some((b) => b.auto && /Před optimalizací/.test(b.name))
      ? `<p class="muted">Původní nastavení před první změnou: voda ${fmt(o.w_hi, 0)}/${fmt(o.w_lo, 0)} °C, korekce ${fmt(o.korekce, 0)} °C, noční režim ${o.night ? "zapnut" : "vypnut"} ${esc(o.night_from)}–${esc(o.night_to)}. <button ${admin ? "" : "disabled"} data-act="restore">Obnovit původní</button></p>` : "";
    return `<div class="card wide" id="backups"><h2>Zálohy nastavení TČ</h2>
      <div class="muted" style="margin-bottom:8px">Kliknutím na datum zobrazíte uložené hodnoty a porovnání se současným nastavením.</div>
      ${rows ? `<div class="scroll"><table><tr><th>Datum</th><th class="l">Název</th><th>Rozdíl</th><th></th></tr>${rows}</table></div>` : `<div class="muted">Zatím žádná záloha.</div>`}${orig}
      <div class="modes"><input id="bname" maxlength="80" placeholder="Název zálohy (nepovinný)" aria-label="Název zálohy" value="${esc(this._bname || "")}"><button ${admin ? "" : "disabled"} data-act="backup">Vytvořit zálohu nastavení</button></div></div>`;
  }

  _kpis(d) {
    const t = d.today || {}, h = d.h24 || {};
    const k = (v, l) => `<div class="kpi"><div class="v">${v}</div><div class="l">${l}</div></div>`;
    const v = d.values || {}, w = d.dhw_stats || {};
    const set = (name, c, items) => `<div class="set" style="border-color:${c}"><h3>${name}</h3><div class="kpis">${items.join("")}</div></div>`;
    return `<div class="card wide"><h2>Dnes a posledních 24 h</h2>
      ${set("Ohřev AN (topení)", C.an, [k(fmt(t.an_starts, 0), "ohřevy AN dnes"), k(fmt(t.an_h, 1, "h"), "doba ohřevu AN dnes"),
        k(fmt(t.starts_h, 0), "starty TČ pro topení dnes"), k(fmt(h.run_h_avg, 0, "min"), "průměrný běh TČ při topení (24 h)"),
        k(fmt(h.biv_h_min, 0, "min"), "elektrokotel při topení (24 h)")])}
      ${set("Ohřev TUV", C.tuv, [k(fmt(t.tuv_starts, 0), "ohřevy TUV dnes"), k(fmt(w.per_day, 1), "ohřevů TUV za den (průměr)"),
        k(fmt(v.dhw_temp, 1, "°C"), "teplota TUV teď"), k(fmt(v.dhw_set, 0, "°C"), "požadovaná teplota TUV")])}
      ${set("Teplota nádrže", C.tank, [k(fmt(v.tank, 1, "°C"), "nádrž teď"), k(fmt(v.target, 1, "°C"), "vypočtená teplota vody"),
        k(fmt(h.tank_min, 0) + "–" + fmt(h.tank_max, 0, "°C"), "nádrž min–max (24 h)")])}
      ${set("Spotřeba", C.energy, [k(fmt(t.e_tot, 1, "kWh"), "spotřeba dnes"), k(fmt(h.e_tot, 1, "kWh"), "spotřeba za 24 h")])}
      ${set("Dům a podlaha", C.house, [k(fmt(h.house_mean, 2, "°C"), "teplota v domě (24 h)"), k(fmt(h.out_mean, 1, "°C"), "venku (24 h)"),
        k(pct(h.pump_duty), "čerpadlo podlahy běží (24 h)")])}</div>`;
  }

  // ohřev akumulační nádrže: časová osa 24 h, obvyklé hodnoty a poslední ohřevy
  _an(d) {
    const a = d.an || {}, s = a.stats || {}, h = d.h24 || {}, ev = a.events || [];
    const now = new Date(d.now).getTime(), t0 = now - 24 * 3600e3, W = 1000, H = 64;
    const x = (t) => ((Math.max(t0, Math.min(now, t)) - t0) / (now - t0)) * W;
    const hm = (t) => new Date(t).toLocaleTimeString("cs-CZ", { hour: "2-digit", minute: "2-digit" });
    const bar = (start, min, color, name) => {
      const z = start + min * 60e3;
      return z < t0 ? "" : `<rect x="${x(start)}" y="4" width="${Math.max(1, x(z) - x(start))}" height="38" fill="${color}"><title>${name} ${hm(start)}–${hm(z)} (${fmt(min, 0)} min)</title></rect>`;
    };
    const AN = C.an, TUV = C.tuv;
    let g = `<rect x="0" y="4" width="${W}" height="38" fill="var(--secondary-background-color)"/>`;
    (d.dhw_events || []).forEach((e) => { g += bar(new Date(e.t0).getTime(), e.dur || 0, TUV, "Ohřev TUV"); });
    ev.forEach((e) => { g += bar(new Date(e.t0).getTime(), e.dur, AN, "Ohřev AN"); });
    if (a.since) g += bar(new Date(a.since).getTime(), (now - new Date(a.since).getTime()) / 60e3, AN, "Ohřev AN (běží)");
    const first = new Date(t0); first.setMinutes(0, 0, 0);
    for (let t = first.getTime() + 3600e3; t < now; t += 3600e3) {
      if (new Date(t).getHours() % 3 === 0 && x(t) > 20 && x(t) < W - 20) g += `<text x="${x(t)}" y="58" text-anchor="middle">${hm(t)}</text>`;
    }
    const k = (v, l) => `<div class="kpi"><div class="v">${v}</div><div class="l">${l}</div></div>`;
    const side = (v) => (v == null ? "—" : `${fmt(Math.abs(v), 1, "°C")} ${v < 0 ? "pod" : "nad"}`);
    const rows = ev.slice(-12).reverse().map((e) => `<tr><td>${tm(e.t0)}</td><td>${fmt(e.dur, 0)} min</td><td>${fmt(e.gap, 0, e.gap == null ? "" : "min")}</td>
      <td>${fmt(e.tank0, 1)} → ${fmt(e.tank1, 1)} °C</td><td>${fmt(e.target0, 1)} °C</td><td>${fmt(e.out, 1)} °C</td><td>${e.biv_s > 60 ? "elektrokotel" : ""}</td></tr>`).join("");
    // stejné ukazatele pro TUV, aby šly oba ohřevy porovnat pod sebou
    const v = d.values || {}, ds = d.dhw_stats || {};
    const all = (d.dhw_events || []).map((e) => ({ t: new Date(e.t0).getTime(), z: new Date(e.t0).getTime() + (e.dur || 0) * 60e3, dur: e.dur || 0 })).sort((p, q) => p.t - q.t);
    const day = all.filter((e) => e.z > t0), gaps = all.slice(1).map((e, i) => (e.t - all[i].z) / 60e3).filter((x) => x > 0).sort((p, q) => p - q);
    const gap = gaps.length ? gaps[Math.floor(gaps.length / 2)] : null;
    const busy = day.reduce((n, e) => n + (Math.min(now, e.z) - Math.max(t0, e.t)) / 60e3, 0);
    const len = (m) => (m == null ? "—" : m < 90 ? fmt(m, 0, "min") : fmt(m / 60, 1, "h"));
    const set = (name, c, items) => `<div class="set" style="border-color:${c}"><h3>${name}</h3><div class="kpis">${items.join("")}</div></div>`;
    const sp = ds.set ?? v.dhw_set, off = (t) => (t == null || sp == null ? null : t - sp);
    const state = a.on == null ? "bez dat" : a.on ? `nahřívá se${a.since ? " od " + hm(a.since) : ""}` : "nenahřívá se";
    return `<div class="card wide"><h2>${dot(C.tuv)}${dot(C.an)}Ohřev TUV a AN</h2>
      ${v.dhw == null ? "" : `<span class="chip">TUV teď: ${v.dhw ? "ohřívá se" : "neohřívá se"}</span> `}<span class="chip">AN teď: ${state}</span> <span class="chip">Zdroj AN: ${a.helper ? esc(a.helper) : "výpočet z výkonu, TUV a elektrokotle"}</span>
      <svg viewBox="0 0 ${W} ${H}" width="100%" style="margin-top:10px">${g}</svg>
      <div class="legend" style="margin-bottom:10px"><span><i style="background:${AN}"></i>ohřev AN</span><span><i style="background:${TUV}"></i>ohřev TUV</span><span>posledních 24 hodin</span></div>
      ${set("Ohřev TUV", C.tuv, [k(fmt(day.length, 0), "ohřevů TUV za 24 h"), k(day.length ? fmt(day.reduce((n, e) => n + e.dur, 0) / day.length, 1, "min") : "—", "průměrná délka ohřevu"),
        k(len(gap), "obvyklá pauza mezi ohřevy"), k(pct(busy / 1440), "času se TUV ohřívá"),
        k(side(off(ds.temp0_med)), "požadovanou teplotou se ohřev zapíná"), k(side(off(ds.temp1_med)), "požadovanou teplotou se ohřev vypíná")])}
      ${set("Ohřev AN (topení)", C.an, [k(fmt(h.an_starts, 0), "ohřevů AN za 24 h"), k(fmt(h.an_run_avg, 1, "min"), "průměrná délka ohřevu"),
        k(fmt(s.gap, 0, "min"), "obvyklá pauza (bez pauz s TUV)"), k(pct(h.an_frac), "času se AN nahřívá"),
        k(side(s.on_diff), "vypočtenou teplotou se ohřev zapíná"), k(side(s.off_diff), "vypočtenou teplotou se ohřev vypíná")])}
      ${rows ? `<div class="muted" style="margin-top:12px">Poslední ohřevy AN (ohřevy TUV jsou v kartě níže)</div><table><tr><th>Začátek</th><th>Délka</th><th>Pauza před</th><th>Nádrž</th><th>Vypočtená</th><th>Venku</th><th></th></tr>${rows}</table>` : `<div class="muted" style="margin-top:10px">Jednotlivé ohřevy se začnou zapisovat od instalace této verze.</div>`}
      <div class="muted" style="margin-top:8px">Ohřev AN nemá vlastní vypínač, zapíná ho regulace podle teploty nádrže. Integrace ho ovlivňuje nepřímo: korekcí ekvitermy (širší hystereze), omezením výkonu a teplotou vody.</div></div>`;
  }

  // výchozí stav, poslední tři změny po sobě a posledních 7 dní
  _compare(d) {
    const base = d.base_m, all = d.steps || [];
    const run = all[0] && all[0].state === "running" ? { ...all[0], m: d.step_now } : null;
    const last = [...(run ? [run] : []), ...all.filter((s) => s.m && s !== all.find((x) => x.state === "running"))].slice(0, 3).reverse();
    if (!base) return `<div class="card wide"><h2>Porovnání změn</h2><div class="muted">Výchozí stav se teprve měří.</div></div>`;
    const cols = [...last.map((s) => ({ head: `Změna č. ${s.id}`, sub: s.title, date: `${tm(s.start)} – ${s.end ? tm(s.end) : "teď"}`, m: s.m, s })),
      { head: "Posledních 7 dní", sub: "všechno dohromady", date: "", m: d.recent_m }];
    const AN = ["an", "an_run", "cop", "biv"], TUV = ["tuv", "e_d"];
    const cell = (m, key, dec, unit, dir, weather, s) => {
      if (!m || m[key] == null) return "<td>—</td>";
      const val = fmt(key === "below" ? m[key] * 100 : m[key], dec, unit);
      const c = dir === 0 ? null : relChange(m, base, key, weather, s);
      // barvou se hodnotí jen to, co daná změna může ovlivnit
      const other = s && (s.key === "dhw" ? AN.includes(key) : TUV.includes(key));
      const cls = c == null || other || Math.abs(c) < 0.02 ? "" : c * dir > 0 ? "good" : "bad";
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
    const next = d.pending ? `<div style="margin-top:10px"><b>Další návrh:</b> ${esc(d.pending.title)}</div>` : "";
    return `<div class="card wide"><h2>Porovnání změn</h2>
      ${last.length ? "" : `<div class="muted" style="margin-bottom:8px">Zatím se nezkoušela žádná změna. Po první tady přibude její sloupec, vždy jsou vidět poslední tři.</div>`}
      <div class="scroll"><table class="cmp"><colgroup><col style="width:22%"><col style="width:11%">${cols.map(() => `<col style="width:${67 / cols.length}%">`).join("")}</colgroup><tr><th></th><th>Výchozí stav</th>${cols.map((c) => `<th>${esc(c.head)}<br>${esc(c.sub)}<br>${c.date}</th>`).join("")}</tr>${rows}${tail}</table></div>${next}
      <div class="muted" style="margin-top:8px">Barevně jsou hodnoty, které daná změna může ovlivnit. Procenta jsou proti výchozímu stavu a u topení, spotřeby a startů jsou přepočtená na stejné počasí, proto nemusí odpovídat prostému rozdílu čísel. „Vliv samotné změny“ porovnává dny se změnou a bez ní ve stejném období, u teploty vody období před ní a po ní.</div></div>`;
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
        <td>${res && res.gain != null ? signPct(res.gain) : "—"}</td><td>${s.state === "running" ? "probíhá" : esc(s.note)}</td></tr>${more}`;
    }).join("");
    return `<div class="card wide"><h2>Historie změn</h2><div class="muted" style="margin-bottom:6px">Kliknutím na číslo zobrazíte všechny hodnoty.</div>
      <div class="log scroll" style="max-height:560px"><table class="tt"><tr><th>Změna</th><th class="l">Co se změnilo</th><th>Začátek</th><th class="l">Lepší</th><th class="l">Horší</th><th>Skóre</th><th>Výsledek</th></tr>${rows}</table></div></div>`;
  }

  _daysChart(d) {
    const days = (d.days || []).filter((x) => x.hours >= 6).slice(-45);
    if (days.length < 2) return `<div class="card wide"><h2>Vývoj po dnech</h2><div class="muted">Graf se zobrazí po dvou dnech měření.</div></div>`;
    const W = 1000, H = 260, L = 40, R = 50, T = 14, B = 34;
    const n = days.length, bw = (W - L - R) / n;
    const maxS = Math.max(5, ...days.map((x) => x.an_starts + x.tuv_starts));
    const epd = days.map((x) => x.e_per_dd).filter((v) => v != null);
    const maxE = Math.max(0.1, ...epd) * 1.15;
    const y1 = (v) => T + (H - T - B) * (1 - v / maxS), y2 = (v) => T + (H - T - B) * (1 - v / maxE);
    let s = "";
    for (let i = 0; i <= 4; i++) {
      const v = (maxS / 4) * i, y = y1(v);
      s += `<line x1="${L}" x2="${W - R}" y1="${y}" y2="${y}" stroke="var(--divider-color)"/><text x="${L - 6}" y="${y + 4}" text-anchor="end">${Math.round(v)}</text><text x="${W - R + 6}" y="${y + 4}">${((maxE / 4) * i).toFixed(2)}</text>`;
    }
    const idx = Object.fromEntries(days.map((x, i) => [x.date, i]));
    (d.log || []).filter((e) => ["experiment", "curve", "approved", "auto", "safety"].includes(e.kind)).forEach((e) => {
      const ds = new Date(e.t).toLocaleDateString("sv-SE");
      if (idx[ds] === undefined) return;
      const x = L + bw * idx[ds] + bw / 2;
      s += `<line x1="${x}" x2="${x}" y1="${T}" y2="${H - B}" stroke="var(--secondary-text-color)" stroke-dasharray="3 3"><title>${esc(tm(e.t) + " " + e.msg)}</title></line>`;
    });
    days.forEach((x, i) => {
      const xx = L + bw * i + bw * 0.15, w = bw * 0.7;
      const yh = y1(x.an_starts), yd = y1(x.an_starts + x.tuv_starts);
      s += `<rect x="${xx}" y="${yh}" width="${w}" height="${H - B - yh}" fill="${C.an}"><title>${x.date}: ${x.an_starts} ohřevů AN, ${x.tuv_starts} ohřevů TUV, ${fmt(x.e_tot)} kWh, venku ${fmt(x.out_mean)} °C</title></rect>`;
      s += `<rect x="${xx}" y="${yd}" width="${w}" height="${yh - yd}" fill="${C.tuv}"><title>${x.date}: ${x.tuv_starts} ohřevů TUV</title></rect>`;
      if (x.cap_frac > 0.3) s += `<rect x="${xx}" y="${H - B + 2}" width="${w}" height="4" fill="${C.cap}"><title>omezení výkonu</title></rect>`;
      if (i % Math.ceil(n / 12) === 0) s += `<text x="${xx + w / 2}" y="${H - 8}" text-anchor="middle">${x.date.slice(8, 10)}.${x.date.slice(5, 7)}.</text>`;
    });
    const pts = days.map((x, i) => (x.e_per_dd == null ? null : `${L + bw * i + bw / 2},${y2(x.e_per_dd)}`)).filter(Boolean).join(" ");
    s += `<polyline points="${pts}" fill="none" stroke="${C.energy}" stroke-width="2.5"/>`;
    return `<div class="card wide"><h2>Vývoj po dnech</h2><svg viewBox="0 0 ${W} ${H}" width="100%">${s}</svg>
      <div class="legend"><span>${dot(C.an)}ohřevy AN (topení) za den</span><span>${dot(C.tuv)}ohřevy TUV za den</span>
      <span>${dot(C.energy)}spotřeba topení na denostupeň (pravá osa, kWh/°Cd)</span><span>${dot(C.cap)}den s omezením výkonu</span><span>čárkovaně = změna nastavení</span></div></div>`;
  }

  _hoursChart(d) {
    const hs = d.hours || [];
    if (hs.length < 2) return "";
    // nahoře ohřevy AN a TUV, pod nimi ve vlastním pásu teplota nádrže
    const W = 1000, L = 40, R = 20, T = 10, H1 = 120, T2 = 160, H2 = 90, H = 280;
    const n = hs.length, bw = (W - L - R) / n;
    const maxS = Math.max(3, ...hs.map((x) => x.an_starts + x.tuv_starts));
    const temps = hs.flatMap((x) => [x.tank_min, x.tank_max]).filter((v) => v != null);
    const tMin = Math.floor(Math.min(...temps, 25) / 5) * 5, tMax = Math.ceil(Math.max(...temps, 35) / 5) * 5;
    const y1 = (v) => T + H1 * (1 - v / maxS), yt = (v) => T2 + H2 * (1 - (v - tMin) / (tMax - tMin));
    const grid = (y, label) => `<line x1="${L}" x2="${W - R}" y1="${y}" y2="${y}" stroke="var(--divider-color)"/><text x="${L - 6}" y="${y + 4}" text-anchor="end">${label}</text>`;
    let s = "";
    for (let i = 0; i <= maxS; i++) s += grid(y1(i), i);
    for (let v = tMin; v <= tMax; v += 5) s += grid(yt(v), v + "°");
    hs.forEach((x, i) => {
      const xx = L + bw * i, bx = xx + bw * 0.2, w = bw * 0.6;
      const tip = `<title>${x.h}:00 – zahájeno ohřevů: AN ${x.an_starts}×, TUV ${x.tuv_starts}×; AN se nahřívá ${pct(x.an_frac)} času, kompresor ${pct(x.comp_frac)}, čerpadlo ${pct(x.pump_duty)}</title>`;
      const yh = y1(x.an_starts), yd = y1(x.an_starts + x.tuv_starts);
      if (x.an_starts) s += `<rect x="${bx}" y="${yh}" width="${w}" height="${T + H1 - yh}" fill="${C.an}">${tip}</rect>`;
      if (x.tuv_starts) s += `<rect x="${bx}" y="${yd}" width="${w}" height="${yh - yd}" fill="${C.tuv}">${tip}</rect>`;
      if (x.tank_min != null) s += `<rect x="${bx}" y="${yt(x.tank_max)}" width="${w}" height="${Math.max(2, yt(x.tank_min) - yt(x.tank_max))}" fill="${C.tank}"><title>${x.h}:00 – nádrž ${fmt(x.tank_min)}–${fmt(x.tank_max)} °C</title></rect>`;
      if (x.h.endsWith(" 00") || x.h.endsWith(" 12")) s += `<text x="${xx}" y="${H - 8}">${x.h.slice(8, 10)}. ${x.h.slice(11)}:00</text>`;
    });
    return `<div class="card wide"><h2>Posledních 48 hodin</h2><svg viewBox="0 0 ${W} ${H}" width="100%">${s}</svg>
      <div class="legend"><span>${dot(C.an)}ohřevy AN (topení) zahájené v dané hodině</span><span>${dot(C.tuv)}ohřevy TUV zahájené v dané hodině</span><span>${dot(C.tank)}teplota nádrže, nejnižší až nejvyšší (dolní část)</span></div></div>`;
  }

  _levers(d) {
    const color = { cap: C.cap, hyst: C.an, dhw: C.tuv, pump: C.house };
    const rows = d.levers.map((l) => {
      const now = d.exp && d.exp.lever === l.key ? `<span class="sub">dnes ${d.exp_arm === "test" ? "se změnou" : "bez změny"}</span>` : "";
      return `<tr><td>${dot(color[l.key] || C.house)}${esc(l.name)}</td><td class="l">${esc(l.label)}</td><td class="l">${esc(l.status_name)}${now}</td><td class="l">${l.result?.better ? effects(l.result.better, "good") || "—" : esc(l.result?.reason || "—")}</td><td class="l">${effects(l.result?.worse, "bad") || "—"}</td></tr>`;
    }).join("");
    const r = d.round || {};
    return `<div class="card wide"><h2>Co se zkouší (kolo ${r.n || 1})</h2><div class="scroll"><table class="tt lev"><tr><th>Úprava</th><th class="l">Nastaveno</th><th class="l">Stav</th><th class="l">Naposledy lepší</th><th class="l">Naposledy horší</th></tr>${rows}</table></div>
      <div class="muted" style="margin-top:8px">Omezení výkonu se používá jen při průměrné venkovní teplotě nad ${fmt(d.cap_min_out, 0)} °C (hranici si integrace posouvá, když nestačí). Ohřev TUV se odkládá vypínačem, požadovaná teplota se nemění; začne se zkoušet, až bude z dat jasné, kdy běží ochrana proti legionele (nejpozději po 10 dnech měření).</div></div>`;
  }

  // odezvy domu a provoz podle aktuální venkovní teploty
  _dyn(d) {
    const items = (d.dyn_findings || []).map((f) => `<li>${esc(f)}</li>`).join("");
    const m = (v) => (v == null ? "—" : v < 90 ? fmt(v, 0, "min") : fmt(v / 60, 1, "h"));
    const ev = (d.dyn_events || []).map((e) => `<tr><td>${tm(e.t0)}</td><td>${fmt(e.out, 1)} °C</td><td>${m((new Date(e.on) - new Date(e.t0)) / 60e3)}</td><td>${m(e.d1)}</td><td>${m(e.d2)}</td><td>${m(e.r1)}</td><td>${m(e.back)}</td></tr>`).join("");
    const by = (d.by_out || []).map((b) => `<tr><td>${b.from} až ${b.to} °C</td><td>${fmt(b.hours, 0)} h</td><td>${fmt(b.an, 0)}×</td><td>${b.an_run ? fmt(b.an_run, 1, "min") : "—"}</td><td>${fmt(b.target, 1)} °C</td><td>${fmt(b.e_h, 1)} kWh</td><td>${fmt(b.cop, 2)}</td></tr>`).join("");
    return `<div class="card wide"><h2>${dot(C.house)}Odezva domu a vliv venkovní teploty</h2><ul class="f">${items}</ul>
      ${ev ? `<div class="scroll"><table><tr><th>Podlaha stála od</th><th>Venku</th><th>Jak dlouho</th><th>Pokles o 0,1 °C</th><th>Pokles o 0,2 °C</th><th>Po zapnutí stoupá za</th><th>Zpět na teplotě za</th></tr>${ev}</table></div>` : ""}
      ${by ? `<h3 style="font-size:14px;font-weight:500;margin:16px 0 4px">${dot(C.an)}Topení podle aktuální venkovní teploty (21 dní, přepočteno na den)</h3><div class="scroll"><table><tr><th>Venku</th><th>Naměřeno</th><th>Ohřevy AN</th><th>Délka ohřevu</th><th>Vypočtená voda</th><th>Spotřeba topení</th><th>COP</th></tr>${by}</table></div>` : ""}</div>`;
  }

  _dhw(d) {
    const s = d.dhw_stats || {}, v = d.values || {};
    const items = (d.dhw_findings || []).map((f) => `<li>${esc(f)}</li>`).join("");
    const mx = Math.max(1, ...(s.hours || [0]));
    const bars = (s.hours || []).map((n, h) => `<div title="${h}:00 – ${n}×" style="flex:1;display:flex;flex-direction:column;justify-content:flex-end;align-items:center">
      <div style="width:70%;height:${(n / mx) * 60}px;background:${C.tuv};border-radius:2px 2px 0 0"></div><div class="muted" style="font-size:10px">${h % 3 === 0 ? h : ""}</div></div>`).join("");
    const ev = (d.dhw_events || []).map((e) => `<tr><td>${tm(e.t0)}</td><td>${fmt(e.dur, 0)} min</td><td>${fmt(e.temp0, 1)} → ${fmt(e.tmax, 1)} °C</td>
      <td>${fmt(e.out, 1)} °C</td><td>${fmt(e.e, 2)} kWh</td><td>${e.restarts || ""}${e.biv_s > 60 ? " elektrokotel" : ""}</td></tr>`).join("");
    return `<div class="card wide"><h2>${dot(C.tuv)}Ohřev TUV – statistiky a co by pomohlo</h2>
      <div class="muted" style="margin-bottom:6px">Požadovaná teplota TUV ${fmt(v.dhw_set, 0)} °C – integrace ji nemění. Teď ${fmt(v.dhw_temp, 1)} °C.</div>
      <ul style="margin:0 0 8px 18px;padding:0">${items}</ul>
      ${s.hours ? `<div class="muted">Ohřevy podle hodiny (posledních 14 dní)</div><div style="display:flex;height:76px;gap:1px;margin:4px 0 10px">${bars}</div>` : ""}
      ${ev ? `<table><tr><th>Začátek</th><th>Délka</th><th>TUV</th><th>Venku</th><th>Odhad</th><th>Přerušení</th></tr>${ev}</table>` : ""}</div>`;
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
      <td>${e.since_from ?? "—"} / ${e.since_to ?? "—"} / ${e.since_switch ?? "—"}</td></tr>`).join("");
    return `<div class="card wide"><h2>Noční režim TČ – co integrace zjistila</h2>
      <div class="muted" style="margin-bottom:6px">Stav zjišťování: ${esc(how || "zatím nezkoumáno")}</div><ul style="margin:0 0 8px 18px;padding:0">${items}</ul>
      ${ev ? `<table><tr><th>Čas</th><th>Změna</th><th>Přepínač</th><th>Od–do</th><th>min od OD / od DO / od přepnutí</th></tr>${ev}</table>` : ""}</div>`;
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
      ${bands.length ? `<table><tr><th>Venkovní teplota (24 h)</th><th>Korekce pásma</th><th>Stav</th><th>Od</th></tr>${rows}</table>` : `<div class="muted">Ladění pásem začne po testech úprav.</div>`}
      <div class="muted" style="margin-top:8px">Postup: v každém pásmu venkovní teploty integrace snižuje teplotu vody po 1 °C, dokud dům drží požadovanou teplotu (při chladnu ji vrátí). Jakmile zná aspoň dvě pásma, proloží jimi přímku a vybere takovou kombinaci všech čtyř bodů, která ji při celých stupních v PLC vystihne nejlépe.</div></div>`;
  }

  _log(d) {
    const items = (d.log || []).map((e) => {
      const [n, c] = KIND[e.kind] || KIND.info;
      return `<div><span class="tag" style="background:${c}">${n}</span><span class="muted">${tm(e.t)}</span> ${esc(e.msg)}</div>`;
    }).join("");
    return `<div class="card wide"><h2>Záznam změn a rozhodnutí</h2><div class="log">${items || '<div class="muted">Zatím nic.</div>'}</div></div>`;
  }

  _about(d) {
    return `<div class="card wide muted">Spotřeba elektřiny je ${d.has_real_power ? "měřená měřákem příkonu" : "odhad z výkonu kompresoru a technického listu PUHZ-SW100YHA (±20–30 %)"}.
      Pro srovnání před a po změně stačí i odhad, protože chyba je v obou obdobích podobná. Rozhodnutí o úpravách stojí hlavně na měřených hodnotách: počtu startů, délce běhů, teplotě v domě a běhu elektrokotle.</div>`;
  }
}

if (!customElements.get("tc-optimalizace-panel")) customElements.define("tc-optimalizace-panel", TcOptimalizacePanel);
