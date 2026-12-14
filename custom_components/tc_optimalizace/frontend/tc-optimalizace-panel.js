// Panel „TČ Optimalizace“ (postranní menu HA). Čistý web component bez závislostí.
const DOMAIN = "tc_optimalizace";

const fmt = (v, d = 1, unit = "") =>
  v === null || v === undefined || Number.isNaN(v) ? "—" : `${Number(v).toLocaleString("cs-CZ", { minimumFractionDigits: d, maximumFractionDigits: d })}${unit ? " " + unit : ""}`;
const pct = (v, d = 0) => (v === null || v === undefined ? "—" : fmt(v * 100, d, "%"));
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const tm = (iso) => (iso ? new Date(iso).toLocaleString("cs-CZ", { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" }) : "");

const KIND = {
  safety: ["Pojistka", "var(--error-color, #db4437)"],
  experiment: ["Test", "var(--info-color, #039be5)"],
  curve: ["Křivka", "var(--warning-color, #ffa600)"],
  approved: ["Schváleno", "var(--success-color, #43a047)"],
  rejected: ["Zamítnuto", "var(--secondary-text-color)"],
  auto: ["Automaticky", "var(--success-color, #43a047)"],
  baseline: ["Výchozí stav", "var(--primary-color)"],
  info: ["Info", "var(--secondary-text-color)"],
};

// řádky srovnání: [název, funkce(summary)->hodnota, desetinná místa, jednotka, lepší je nižší?]
const perDay = (s, k) => (s && s.hours > 0 ? (s[k] / s.hours) * 24 : null);
const ROWS = [
  ["Starty TČ za den – topení", (s) => perDay(s, "starts_h"), 1, "", true],
  ["Starty TČ za den – TUV", (s) => perDay(s, "starts_d"), 1, "", true],
  ["Průměrná délka běhu (topení)", (s) => s?.run_h_avg, 0, "min", false],
  ["Starty na denostupeň", (s) => s?.starts_per_dd, 2, "", true],
  ["Odhad spotřeby za den", (s) => perDay(s, "e_tot"), 1, "kWh", true],
  ["Spotřeba topení na denostupeň", (s) => s?.e_per_dd, 3, "kWh/°Cd", true],
  ["Odhad COP topení", (s) => s?.cop_h, 2, "", false],
  ["Běh čerpadla podlahy", (s) => (s?.pump_duty == null ? null : s.pump_duty * 100), 0, "%", null],
  ["Starty čerpadla podlahy za den", (s) => perDay(s, "pump_starts"), 0, "", true],
  ["Teplota v domě (průměr)", (s) => s?.house_mean, 2, "°C", null],
  ["Odchylka od požadované", (s) => s?.dev_mean, 2, "°C", null],
  ["Čas pod požadovanou teplotou", (s) => (s?.below_frac == null ? null : s.below_frac * 100), 1, "%", true],
  ["Elektrokotel při topení za den", (s) => perDay(s, "biv_h_min"), 0, "min", true],
  ["Teplota vody – průměr nádrže", (s) => s?.tank_mean, 1, "°C", null],
  ["Venkovní teplota (průměr)", (s) => s?.out_mean, 1, "°C", null],
];

class TcOptimalizacePanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._data = null;
    this._err = null;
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
    this._render();
  }
  async _act(action, extra = {}) {
    if (action === "restore" && !confirm("Vrátit původní nastavení TČ a přepnout na režim Jen měřit?")) return;
    try {
      this._data = await this._hass.callWS({ type: `${DOMAIN}/action`, action, ...extra });
    } catch (e) {
      alert("Akci se nepodařilo provést: " + (e.message || e));
    }
    this._render();
  }

  _render() {
    const d = this._data;
    const admin = this._hass?.user?.is_admin;
    const css = `
      :host{display:block;background:var(--primary-background-color);color:var(--primary-text-color);min-height:100vh;font-family:var(--paper-font-body1_-_font-family, Roboto, sans-serif)}
      header{display:flex;align-items:center;gap:12px;padding:0 16px;height:56px;background:var(--app-header-background-color,var(--primary-color));color:var(--app-header-text-color,#fff)}
      header h1{font-size:20px;font-weight:400;margin:0;flex:1}
      .wrap{padding:16px;max-width:1400px;margin:0 auto;display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(420px,1fr))}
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
      .pending{border-left:4px solid var(--warning-color,#ffa600)}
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
    else body = `<div class="wrap">${this._status(d, admin)}${this._kpis(d)}${this._compare(d)}${this._daysChart(d)}${this._hoursChart(d)}${this._levers(d)}${this._curve(d)}${this._night(d)}${this._dhw(d)}${this._summer(d)}${this._log(d)}${this._about(d)}</div>`;
    this.shadowRoot.innerHTML = `<style>${css}</style><header><h1>TČ Optimalizace</h1></header>${body}`;
    this.shadowRoot.querySelectorAll("[data-act]").forEach((b) =>
      b.addEventListener("click", () => this._act(b.dataset.act, b.dataset.mode ? { mode: b.dataset.mode } : {})));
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
    const v = d.values || {};
    return `<div class="card wide"><div class="muted">Stav</div><div class="status">${esc(d.status)}</div>${safe}
      <span class="chip">Venku průměr 24 h: ${fmt(d.out24)} °C (pásmo ${esc(d.band)})</span>
      <span class="chip">Korekce teď: ${fmt(v.korekce, 0)} °C</span>
      <span class="chip">Noční režim (omezení výkonu): ${v.night ? "zapnut" : "vypnut"}</span>
      <span class="chip">Zápisů do PLC dnes: ${d.writes?.n ?? 0}</span>
      <div class="modes">${modes}<span style="flex:1"></span><button ${admin ? "" : "disabled"} data-act="restore">Obnovit původní nastavení</button></div>
      <div class="muted">Jen měřit = nic nemění · Navrhovat = úsporné změny čekají na schválení · Automaticky = provádí sama. Pojistky (návrat k teplejší vodě, vypnutí omezení) fungují vždy.</div>${pend}</div>`;
  }

  _kpis(d) {
    const t = d.today || {}, h = d.h24 || {};
    const k = (v, l) => `<div class="kpi"><div class="v">${v}</div><div class="l">${l}</div></div>`;
    return `<div class="card wide"><h2>Dnes a posledních 24 h</h2><div class="kpis">
      ${k(fmt(t.starts_h, 0), "starty TČ dnes – topení")}${k(fmt(t.starts_d, 0), "starty TČ dnes – TUV")}
      ${k(fmt(h.starts_h, 0), "starty topení za 24 h")}${k(fmt(h.run_h_avg, 0, "min"), "průměrný běh (24 h)")}
      ${k(pct(h.pump_duty), "čerpadlo podlahy běží (24 h)")}${k(fmt(t.e_tot, 1, "kWh"), "odhad spotřeby dnes")}
      ${k(fmt(h.house_mean, 2, "°C"), "teplota v domě (24 h)")}${k(fmt(h.out_mean, 1, "°C"), "venku (24 h)")}
      ${k(fmt(h.tank_min, 0) + "–" + fmt(h.tank_max, 0, "°C"), "nádrž min–max (24 h)")}${k(fmt(h.biv_h_min, 0, "min"), "elektrokotel při topení (24 h)")}
    </div></div>`;
  }

  _compare(d) {
    const b = d.baseline, r = d.recent;
    if (!b) return `<div class="card wide"><h2>Před změnami vs. teď</h2><div class="muted">Výchozí stav se teprve měří.</div></div>`;
    const rows = ROWS.map(([name, f, dec, unit, lowerBetter]) => {
      const x = f(b), y = f(r);
      let ch = "—", cls = "";
      if (x != null && y != null && Math.abs(x) > 1e-9 && lowerBetter !== null) {
        const c = (y / x - 1) * 100;
        ch = Math.abs(c) < 0.5 ? "0 %" : `${c >= 0 ? "+" : "−"}${Math.abs(c).toFixed(0)} %`;
        const good = lowerBetter ? c < -2 : c > 2, bad = lowerBetter ? c > 2 : c < -2;
        cls = good ? "good" : bad ? "bad" : "";
      } else if (x != null && y != null) {
        const c = y - x;
        ch = `${c >= 0 ? "+" : "−"}${fmt(Math.abs(c), dec)}`;
      }
      return `<tr><td>${name}</td><td>${fmt(x, dec, unit)}</td><td>${fmt(y, dec, unit)}</td><td class="${cls}">${ch}</td></tr>`;
    }).join("");
    const bs = d.baseline_start ? tm(d.baseline_start) : "", be = d.baseline_end ? tm(d.baseline_end) : "teď";
    return `<div class="card wide"><h2>Před změnami vs. teď</h2>
      <table><tr><th></th><th>Výchozí stav<br>${bs} – ${be}</th><th>Posledních 7 dní</th><th>Změna</th></tr>${rows}</table>
      <div class="muted" style="margin-top:8px">Hodnoty „na denostupeň“ jsou přepočtené na počasí (denostupeň = 1 °C rozdílu mezi požadovanou teplotou v domě a venkovní teplotou po dobu jednoho dne), takže se dají srovnat i při jiném počasí.</div></div>`;
  }

  _daysChart(d) {
    const days = (d.days || []).filter((x) => x.hours >= 6).slice(-45);
    if (days.length < 2) return `<div class="card wide"><h2>Vývoj po dnech</h2><div class="muted">Graf se zobrazí po dvou dnech měření.</div></div>`;
    const W = 1000, H = 260, L = 40, R = 50, T = 14, B = 34;
    const n = days.length, bw = (W - L - R) / n;
    const maxS = Math.max(5, ...days.map((x) => x.starts_h + x.starts_d));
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
      s += `<line x1="${x}" x2="${x}" y1="${T}" y2="${H - B}" stroke="${KIND[e.kind]?.[1] || "gray"}" stroke-dasharray="3 3"><title>${esc(tm(e.t) + " " + e.msg)}</title></line>`;
    });
    days.forEach((x, i) => {
      const xx = L + bw * i + bw * 0.15, w = bw * 0.7;
      const yh = y1(x.starts_h), yd = y1(x.starts_h + x.starts_d);
      s += `<rect x="${xx}" y="${yh}" width="${w}" height="${H - B - yh}" fill="var(--primary-color)" opacity=".8"><title>${x.date}: ${x.starts_h} startů topení, ${x.starts_d} TUV, ${fmt(x.e_tot)} kWh, venku ${fmt(x.out_mean)} °C</title></rect>`;
      s += `<rect x="${xx}" y="${yd}" width="${w}" height="${yh - yd}" fill="var(--accent-color,#ff9800)" opacity=".8"/>`;
      if (x.cap_frac > 0.3) s += `<rect x="${xx}" y="${H - B + 2}" width="${w}" height="4" fill="var(--success-color,#43a047)"><title>omezení výkonu</title></rect>`;
      if (i % Math.ceil(n / 12) === 0) s += `<text x="${xx + w / 2}" y="${H - 8}" text-anchor="middle">${x.date.slice(8, 10)}.${x.date.slice(5, 7)}.</text>`;
    });
    const pts = days.map((x, i) => (x.e_per_dd == null ? null : `${L + bw * i + bw / 2},${y2(x.e_per_dd)}`)).filter(Boolean).join(" ");
    s += `<polyline points="${pts}" fill="none" stroke="var(--error-color,#db4437)" stroke-width="2"/>`;
    return `<div class="card wide"><h2>Vývoj po dnech</h2><svg viewBox="0 0 ${W} ${H}" width="100%">${s}</svg>
      <div class="legend"><span><i style="background:var(--primary-color)"></i>starty topení</span><span><i style="background:var(--accent-color,#ff9800)"></i>starty TUV</span>
      <span><i style="background:var(--error-color,#db4437)"></i>spotřeba topení na denostupeň (pravá osa, kWh/°Cd)</span><span><i style="background:var(--success-color,#43a047)"></i>den s omezením výkonu</span><span>čárkovaně = změna nastavení</span></div></div>`;
  }

  _hoursChart(d) {
    const hs = d.hours || [];
    if (hs.length < 2) return "";
    const W = 1000, H = 220, L = 40, R = 40, T = 10, B = 30;
    const n = hs.length, bw = (W - L - R) / n;
    const maxS = Math.max(3, ...hs.map((x) => x.starts_h + x.starts_d));
    const temps = hs.flatMap((x) => [x.tank_min, x.tank_max]).filter((v) => v != null);
    const tMin = Math.min(20, ...temps), tMax = Math.max(40, ...temps);
    const y1 = (v) => T + (H - T - B) * (1 - v / maxS), yt = (v) => T + (H - T - B) * (1 - (v - tMin) / (tMax - tMin));
    let s = "";
    for (let i = 0; i <= maxS; i++) s += `<line x1="${L}" x2="${W - R}" y1="${y1(i)}" y2="${y1(i)}" stroke="var(--divider-color)"/><text x="${L - 6}" y="${y1(i) + 4}" text-anchor="end">${i}</text>`;
    hs.forEach((x, i) => {
      const xx = L + bw * i;
      if (x.tank_min != null) s += `<rect x="${xx + bw * 0.1}" y="${yt(x.tank_max)}" width="${bw * 0.8}" height="${Math.max(1, yt(x.tank_min) - yt(x.tank_max))}" fill="var(--warning-color,#ffa600)" opacity=".35"><title>nádrž ${fmt(x.tank_min)}–${fmt(x.tank_max)} °C</title></rect>`;
      const tot = x.starts_h + x.starts_d;
      if (tot) s += `<rect x="${xx + bw * 0.3}" y="${y1(tot)}" width="${bw * 0.4}" height="${H - B - y1(tot)}" fill="var(--primary-color)"><title>${x.h}:00 – ${x.starts_h} startů topení, ${x.starts_d} TUV, kompresor ${pct(x.comp_frac)}, čerpadlo ${pct(x.pump_duty)}</title></rect>`;
      if (x.h.endsWith(" 00") || x.h.endsWith(" 12")) s += `<text x="${xx}" y="${H - 8}">${x.h.slice(8, 10)}. ${x.h.slice(11)}:00</text>`;
    });
    s += `<text x="${W - R + 4}" y="${yt(tMax) + 10}">${tMax.toFixed(0)}°</text><text x="${W - R + 4}" y="${yt(tMin)}">${tMin.toFixed(0)}°</text>`;
    return `<div class="card wide"><h2>Posledních 48 hodin</h2><svg viewBox="0 0 ${W} ${H}" width="100%">${s}</svg>
      <div class="legend"><span><i style="background:var(--primary-color)"></i>starty TČ za hodinu</span><span><i style="background:var(--warning-color,#ffa600);opacity:.5"></i>rozsah teploty nádrže</span></div></div>`;
  }

  _levers(d) {
    const rows = d.levers.map((l) => {
      const r = l.result;
      let res = "—";
      if (r && r.test && r.ctrl) {
        res = `starty/°Cd ${fmt(r.ctrl.starts_per_dd, 2)} → ${fmt(r.test.starts_per_dd, 2)}, spotřeba/°Cd ${fmt(r.ctrl.e_per_dd, 3)} → ${fmt(r.test.e_per_dd, 3)}<br><span class="muted">${esc(r.reason)}</span>`;
      } else if (r) res = esc(r.reason || "");
      const now = d.exp && d.exp.lever === l.key ? ` <span class="chip">dnes: ${d.exp_arm === "test" ? "zkouška" : "bez změny"}</span>` : "";
      return `<tr><td>${esc(l.name)}</td><td>${esc(l.status_name)}${now}</td><td style="text-align:left">${res}</td></tr>`;
    }).join("");
    return `<div class="card"><h2>Testované úpravy</h2><table><tr><th>Úprava</th><th>Stav</th><th style="text-align:left">Výsledek (bez změny → se změnou)</th></tr>${rows}</table>
      <div class="muted" style="margin-top:8px">Omezení výkonu se používá jen při průměrné venkovní teplotě nad ${fmt(d.cap_min_out, 0)} °C (hranici si integrace posouvá, když nestačí).</div></div>`;
  }

  _dhw(d) {
    const s = d.dhw_stats || {}, v = d.values || {};
    const items = (d.dhw_findings || []).map((f) => `<li>${esc(f)}</li>`).join("");
    const mx = Math.max(1, ...(s.hours || [0]));
    const bars = (s.hours || []).map((n, h) => `<div title="${h}:00 – ${n}×" style="flex:1;display:flex;flex-direction:column;justify-content:flex-end;align-items:center">
      <div style="width:70%;height:${(n / mx) * 60}px;background:var(--primary-color);border-radius:2px 2px 0 0"></div><div class="muted" style="font-size:10px">${h % 3 === 0 ? h : ""}</div></div>`).join("");
    const ev = (d.dhw_events || []).map((e) => `<tr><td>${tm(e.t0)}</td><td>${fmt(e.dur, 0)} min</td><td>${fmt(e.temp0, 1)} → ${fmt(e.tmax, 1)} °C</td>
      <td>${fmt(e.out, 1)} °C</td><td>${fmt(e.e, 2)} kWh</td><td>${e.restarts || ""}${e.biv_s > 60 ? " elektrokotel" : ""}</td></tr>`).join("");
    return `<div class="card wide"><h2>Ohřev TUV – statistiky a co by pomohlo</h2>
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
    return `<div class="card"><h2>Teplota vody (ekvitermní křivka)</h2>
      <table><tr><th>Bod křivky</th><th>Teď</th><th>Původně</th></tr>
        ${pt(`Voda při ${fmt(v.o_lo, 0)} °C venku (horní)`, v.w_hi, o.w_hi)}${pt(`Voda při ${fmt(v.o_hi, 0)} °C venku (spodní)`, v.w_lo, o.w_lo)}
        <tr><td>Korekce</td><td>${fmt(v.korekce, 0)} °C</td><td>${fmt(o.korekce, 0)} °C</td></tr></table>
      <div class="muted" style="margin:6px 0">Výpočet PLC (přímka mezi body): ${ver}</div>${res}
      ${bands.length ? `<table><tr><th>Venkovní teplota (24 h)</th><th>Korekce pásma</th><th>Stav</th><th>Od</th></tr>${rows}</table>` : `<div class="muted">Ladění pásem začne po testech úprav.</div>`}
      <div class="muted" style="margin-top:8px">Postup: v každém pásmu venkovní teploty integrace snižuje teplotu vody po 1 °C, dokud dům drží požadovanou teplotu (při chladnu ji vrátí). Jakmile zná aspoň dvě pásma, proloží jimi přímku a přepíše body křivky (horní a spodní teplotu vody), takže sedí sklon i posun. Body venkovní teploty určují jen, kde přímka začíná a končí; stejnou přímku popíší i jiné hodnoty, proto zůstávají.</div></div>`;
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
