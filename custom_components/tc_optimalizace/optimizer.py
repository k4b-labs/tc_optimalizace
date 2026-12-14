"""Rozhodování optimalizace (bez závislosti na Home Assistant).

Postup:
  1. Výchozí stav: několik dní jen měří (nic nemění).
  2. Test „Omezení výkonu“ (noční režim TČ = max 50 %): střídá dny se zkouškou a bez ní,
     porovná starty, spotřebu a pohodlí přepočtené na denostupně (aby nerozhodovalo počasí).
  3. Test „Širší hystereze nádrže“: korekce ekvitermy +h, když TČ topí, a −h, když stojí.
  4. Ladění teploty vody: v každém pásmu venkovních teplot snižuje korekci o 1 °C (po několika dnech),
     dokud dům drží teplotu. Když přestane, vrátí o 1 °C zpět a hodnotu si pamatuje.
     Pak dál hlídá (změna počasí, přetápění).

Změny, které šetří nebo zkoušejí (snížení, zapnutí testu), v režimu „Navrhovat“ čekají na schválení.
Změny k bezpečí (pojistka, návrat, zvýšení teploty) se dělají vždy hned.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .const import (
    BANDS, CONF_BASELINE_DAYS, CONF_CAP_MIN_OUT, CONF_EXP_HOURS, CONF_GUARD_DROP, CONF_HYST, CONF_KOR_MAX,
    CONF_KOR_MIN, CONF_MAX_WRITES, CONF_SETTLE_DAYS, CONF_WATER_MIN, DEFAULTS, MODE_AUTO, MODE_MEASURE,
    MODE_NAMES, MODE_SUGGEST,
)
from . import dhw as dhw_obs
from . import night as night_obs
from .tracker import ON_PCT, Tracker, summarize

LEVERS = {
    "cap": "Omezení výkonu TČ (noční režim, max 50 %)",
    "hyst": "Širší hystereze nádrže (korekce ± při běhu / stání)",
    "pump": "Delší pauzy čerpadla podlahy (Topení vypnout, dokud dům neklesne o 0,1 °C)",
}
LEVER_ORDER = ["cap", "hyst", "pump"]
TC_LEVERS = ("cap", "hyst")             # páky na četnost startů TČ
SETTLE_H = 3            # hodin po přepnutí větve testu se nehodnotí (setrvačnost)
SAFE_H = 6              # jak dlouho po zásahu pojistky nic nezkouší
GUARD_MIN = 30          # minut pod hranicí, než pojistka zasáhne
EXP_MAX_DAYS = 28
NIGHT_FROM, NIGHT_TO = "00:00", "23:30"
NIGHT_WAIT = timedelta(minutes=20)     # tolik se čeká, než se noční režim po nastavení projeví
PUMP_PAUSE_MAX = timedelta(minutes=60)  # nejdelší pauza čerpadla podlahy, kterou integrace drží
PUMP_RESUME_WAIT = timedelta(minutes=20)
PUMP_DROP = 0.1                        # pauza trvá, dokud dům neklesne o tolik pod požadovanou
CURVE_REFIT = timedelta(days=7)
SUMMER_REFIT = timedelta(days=14)
SUMMER_MIN = 12.0                      # letní režim nikdy pod 12 °C
SUMMER_GUARD = timedelta(hours=2)
# úprava se přijme, jen když v domě není znatelně chladněji: průměr nejvýš o 0,15 °C níž, čas pod
# požadovanou (o víc než 0,25 °C) nejvýš o 3 % delší než ve dnech bez úpravy
COMFORT_DEV = 0.15
COMFORT_BELOW = 0.03
# typická venkovní teplota (průměr 24 h) v pásmu – pro proložení křivky
BAND_X = {n: (hi - 3 if lo < -50 else lo + 3 if hi > 50 else (lo + hi) / 2) for lo, hi, n in BANDS}


def curve_line(pts, o: float) -> float:
    """Teplota vody podle ekvitermy PLC: přímka mezi body (o_lo, w_hi) a (o_hi, w_lo), mimo ně konstantní."""
    o_lo, w_hi, o_hi, w_lo = pts
    o = min(o_hi, max(o_lo, o))
    return w_hi + (w_lo - w_hi) * (o - o_lo) / (o_hi - o_lo)
STATUS_NAMES = {
    "untested": "čeká na test", "testing": "testuje se", "accepted": "používá se", "rejected": "nepomohlo",
    "skipped": "vynecháno", "broken": "nefunguje", "not_needed": "není potřeba", "awaiting": "čeká na schválení",
    "waiting": "čeká na teplejší počasí",
}


def band_of(t: float | None) -> str:
    if t is None:
        return BANDS[2][2]
    for lo, hi, name in BANDS:
        if lo <= t < hi:
            return name
    return BANDS[-1][2]


def _per_dd(s: dict, key: str) -> float | None:
    return s[key] / s["dd"] if s.get("dd") and s["dd"] >= 0.5 and s.get(key) is not None else None


def verdict(t: dict, c: dict, lever: str = "") -> dict:
    """Porovná zkoušku (t) a srovnání bez změny (c); obojí výstup summarize()."""
    res: dict[str, Any] = {"test": t, "ctrl": c}
    if lever == "pump":
        tp, cp = _per_dd(t, "pump_starts"), _per_dd(c, "pump_starts")
        if not (tp is not None and cp):
            res.update(accept=False, reason="málo dat (chybí topná sezóna)")
            return res
        pg = 1 - tp / cp
        ec = (t["e_per_dd"] / c["e_per_dd"] - 1) if c.get("e_per_dd") and t.get("e_per_dd") is not None else 0.0
        sg = (1 - t["starts_per_dd"] / c["starts_per_dd"]) if c.get("starts_per_dd") and t.get("starts_per_dd") is not None else 0.0
        comfort = t["below_frac"] <= c["below_frac"] + COMFORT_BELOW and (t["dev_mean"] or 0) >= (c["dev_mean"] or 0) - COMFORT_DEV
        accept = comfort and ((pg >= 0.25 and ec <= 0.02) or (ec <= -0.03 and pg >= 0))
        why = [f"starty čerpadla {'−' if pg >= 0 else '+'}{abs(pg) * 100:.0f} %",
               f"starty TČ {'−' if sg >= 0 else '+'}{abs(sg) * 100:.0f} %",
               f"spotřeba {'+' if ec >= 0 else '−'}{abs(ec) * 100:.0f} %"]
        if not comfort:
            why.append("v domě chladněji")
        res.update(accept=accept, pump_gain=pg, starts_gain=sg, energy_change=ec, comfort_ok=comfort, biv_ok=True,
                   reason=", ".join(why))
        return res
    if not (t.get("starts_per_dd") is not None and c.get("starts_per_dd")):
        res.update(accept=False, reason="málo dat (chybí topná sezóna)")
        return res
    sg = 1 - t["starts_per_dd"] / c["starts_per_dd"]
    ec = (t["e_per_dd"] / c["e_per_dd"] - 1) if c.get("e_per_dd") else 0.0
    comfort = t["below_frac"] <= c["below_frac"] + COMFORT_BELOW and (t["dev_mean"] or 0) >= (c["dev_mean"] or 0) - COMFORT_DEV
    biv = (t["biv_per_dd"] or 0) <= (c["biv_per_dd"] or 0) + 2.0
    accept = comfort and biv and ((sg >= 0.15 and ec <= 0.03) or (ec <= -0.03 and sg >= -0.05))
    why = []
    why.append(f"starty {'−' if sg >= 0 else '+'}{abs(sg) * 100:.0f} %")
    why.append(f"spotřeba {'+' if ec >= 0 else '−'}{abs(ec) * 100:.0f} %")
    if not comfort:
        why.append("v domě chladněji")
    if not biv:
        why.append("častěji elektrokotel")
    res.update(accept=accept, starts_gain=sg, energy_change=ec, comfort_ok=comfort, biv_ok=biv,
               reason=", ".join(why))
    return res


def default_state() -> dict[str, Any]:
    return {
        "phase": "baseline", "baseline_start": None, "baseline_end": None,
        "originals": None, "restore": False,
        "levers": {k: {"status": "untested", "result": None} for k in LEVER_ORDER},
        "cap_min_out": None, "cap_block_date": None,
        "exp": None, "curve": {}, "pending": None, "safe_until": None, "below_since": None,
        "writes": {"date": "", "n": 0, "limited": False}, "log": [], "seq": 0,
        # jak se noční režim TČ spouští: "window" = stačí, aby čas byl v okně od–do;
        # "edge" = spustí se až v okamžiku času OD; "broken" = nepodařilo se ho spustit
        "night": {"stage": "window", "method": None, "slot": None, "applied": None, "want": None,
                  "fails": 0, "delay": None, "off_needs_do": False, "off_since": None},
        # ekvitermní křivka: ověření vzorce PLC a proložení naučených pásem
        "cfit": {"n": 0, "ok": 0, "kor_in": 0, "kor_out": 0, "pts": None, "t": None, "result": None},
        # pauzy čerpadla podlahy přes vypínač Topení
        "pump": {"prev": None, "pause": None, "owned": False, "resume": None, "fails": 0, "n": 0},
        # ohřev TUV – jen statistiky a vyhodnocení
        "dhw": dhw_obs.new_state(),
        # teplota pro letní režim: odhad teploty, nad kterou dům topení nepotřebuje
        "summer": {"value": None, "t": None, "tb": None, "r2": None, "n": 0, "low_since": None,
                   "block_until": None, "sdays": [], "obs": [], "prev": None},
    }


class Optimizer:
    def __init__(self, cfg: dict, tz) -> None:
        self.cfg = {**DEFAULTS, **cfg}
        self.tz = tz
        self.mode = self.cfg.get("mode", MODE_MEASURE)
        self.st = default_state()
        self.events: list[dict] = []       # nové záznamy pro HA (logbook, oznámení)
        self.status_text = ""

    # ------------------------------------------------------------ uložení
    def to_dict(self) -> dict:
        return {"mode": self.mode, "st": self.st}

    def load(self, d: dict | None) -> None:
        if not d:
            return
        self.mode = d.get("mode", self.mode)
        st = default_state()
        st.update(d.get("st", {}))
        for k in LEVER_ORDER:
            st["levers"].setdefault(k, {"status": "untested", "result": None})
        for k in ("cfit", "pump", "dhw", "summer"):
            for kk, v in default_state()[k].items():
                st[k].setdefault(kk, v)
        self.st = st

    # ------------------------------------------------------------ pomocné
    def c(self, key: str) -> Any:
        return self.cfg.get(key, DEFAULTS.get(key))

    def ldate(self, now: datetime) -> str:
        return now.astimezone(self.tz).strftime("%Y-%m-%d")

    def log(self, now: datetime, msg: str, kind: str = "info") -> None:
        self.st["seq"] += 1
        e = {"id": self.st["seq"], "t": now.isoformat(), "kind": kind, "msg": msg}
        self.st["log"] = (self.st["log"] + [e])[-300:]
        self.events.append(e)

    def control(self) -> bool:
        return self.mode in (MODE_SUGGEST, MODE_AUTO)

    def safe(self, now: datetime) -> bool:
        su = self.st["safe_until"]
        return bool(su and datetime.fromisoformat(su) > now)

    def cap_min_out(self) -> float:
        v = self.st["cap_min_out"]
        return float(self.c(CONF_CAP_MIN_OUT) if v is None else v)

    # ------------------------------------------------------------ uživatel
    def set_mode(self, mode: str, now: datetime) -> None:
        if mode == self.mode:
            return
        old = self.mode
        self.mode = mode
        if mode == MODE_MEASURE and self.st["originals"]:
            self.st["restore"] = True
        if mode != MODE_MEASURE:
            self.st["restore"] = False
        self.log(now, f"Režim: {MODE_NAMES.get(old, old)} → {MODE_NAMES.get(mode, mode)}")

    def restore_originals(self, now: datetime) -> None:
        """Vrátí původní nastavení TČ a přejde do režimu Jen měřit (učení zůstává uložené)."""
        self.mode = MODE_MEASURE
        self.st["restore"] = bool(self.st["originals"])
        self.st["pending"] = None
        if self.st["exp"]:
            self.st["levers"][self.st["exp"]["lever"]]["status"] = "untested"
            self.st["exp"] = None
        self.log(now, "Obnovuje se původní nastavení TČ, režim Jen měřit", "safety")

    def restored(self) -> None:
        self.st["restore"] = False
        n = self._night()
        n["slot"] = n["applied"] = n["want"] = None

    def capture_originals(self, vals: dict, now: datetime) -> bool:
        if self.st["originals"] is not None:
            o = self.st["originals"]
            if o.get("summer_temp") is None and vals.get("summer_temp") is not None:
                o["summer_temp"] = vals["summer_temp"]
            if o.get("w_hi") is None and vals.get("w_hi") is not None and vals.get("w_lo") is not None:
                o["w_hi"], o["w_lo"] = vals["w_hi"], vals["w_lo"]
                self.log(now, f"Uložena původní ekvitermní křivka: voda {vals['w_hi']:.0f} / {vals['w_lo']:.0f} °C")
            return True
        if vals.get("korekce") is None or vals.get("night") is None:
            return False
        self.st["originals"] = {k: vals.get(k) for k in ("korekce", "night", "night_from", "night_to", "w_hi", "w_lo", "summer_temp")}
        self.log(now, "Uloženo původní nastavení: korekce {korekce}, noční režim {n} ({night_from}–{night_to})".format(
            n="zapnut" if vals.get("night") else "vypnut", **self.st["originals"]))
        return True

    def approve(self, now: datetime) -> bool:
        p = self.st["pending"]
        if not p:
            return False
        self.st["pending"] = None
        self.log(now, f"Schváleno: {p['title']}", "approved")
        self._apply(p["kind"], p["data"], now)
        return True

    def reject(self, now: datetime) -> bool:
        p = self.st["pending"]
        if not p:
            return False
        self.st["pending"] = None
        self.log(now, f"Zamítnuto: {p['title']}", "rejected")
        if p["kind"] == "start_exp":
            self.st["levers"][p["data"]["lever"]]["status"] = "skipped"
        elif p["kind"] == "accept_lever":
            self.st["levers"][p["data"]["lever"]]["status"] = "rejected"
            self._next_phase(now)
        elif p["kind"] == "summer":
            self.st["summer"]["t"] = now.isoformat()
        elif p["kind"] == "curve_fit":
            self.st["cfit"]["t"] = now.isoformat()        # další návrh nejdřív za týden
        elif p["kind"] == "curve_step":
            b = self.st["curve"].get(p["data"]["band"])
            if b:
                b["since"] = now.isoformat()          # další návrh až po další periodě
                b["state"] = "found"
        return True

    def note_write(self, now: datetime) -> None:
        w = self.st["writes"]
        d = self.ldate(now)
        if w["date"] != d:
            w.update(date=d, n=0, limited=False)
        w["n"] += 1
        if w["n"] >= self.c(CONF_MAX_WRITES) and not w["limited"]:
            w["limited"] = True
            self.log(now, f"Dosažen denní limit zápisů do PLC ({w['n']}): do půlnoci bez přepínání hystereze", "safety")

    def write_limited(self, now: datetime) -> bool:
        w = self.st["writes"]
        return w["date"] == self.ldate(now) and w["limited"]

    # ------------------------------------------------------------ návrhy
    def _propose(self, now: datetime, kind: str, title: str, detail: str, data: dict) -> None:
        if self.mode == MODE_AUTO:
            self.log(now, f"{title} — {detail}", "auto")
            self._apply(kind, data, now)
            return
        if self.st["pending"]:
            return
        self.st["seq"] += 1
        self.st["pending"] = {"id": self.st["seq"], "kind": kind, "title": title, "detail": detail,
                              "data": data, "created": now.isoformat()}
        self.events.append({"kind": "suggestion", "id": self.st["seq"], "msg": f"{title} — {detail}",
                            "t": now.isoformat()})

    def _apply(self, kind: str, data: dict, now: datetime) -> None:
        if kind == "start_exp":
            lever = data["lever"]
            self.st["levers"][lever]["status"] = "testing"
            self.st["exp"] = {"lever": lever, "start": now.isoformat(), "date": self.ldate(now)}
            self.st["phase"] = f"exp_{lever}"
            self.log(now, f"Začíná test: {LEVERS[lever]} (střídají se dny se zkouškou a bez ní)", "experiment")
        elif kind == "accept_lever":
            self.st["levers"][data["lever"]]["status"] = "accepted"
            self.log(now, f"{LEVERS[data['lever']]}: používá se trvale", "experiment")
            self._next_phase(now)
        elif kind == "curve_fit":
            old = tuple(data["old"])
            new = (old[0], data["w_hi"], old[2], data["w_lo"])
            for name, b in self.st["curve"].items():
                x = BAND_X[name]
                b["base"] = int(round(curve_line(old, x) + b["base"] - curve_line(new, x)))
            cf = self.st["cfit"]
            cf["sig"] = [list(x) for x in sorted((n, b["base"]) for n, b in self.st["curve"].items()
                                                 if b["state"] == "found")]
            cf.update(pts=[data["w_hi"], data["w_lo"]], t=now.isoformat(),
                      result={"t": now.isoformat(), "old": list(old), "new": list(new), "slope": data["slope"]})
            self.log(now, f"Ekvitermní křivka: voda při {old[0]:.0f} °C {old[1]:.0f} → {data['w_hi']} °C, při "
                          f"{old[2]:.0f} °C {old[3]:.0f} → {data['w_lo']} °C (korekce pásem přepočtena)", "curve")
        elif kind == "summer":
            sm = self.st["summer"]
            old = sm["value"] if sm["value"] is not None else data["old"]
            sm.update(value=data["value"], t=now.isoformat())
            self.log(now, f"Teplota pro letní režim: {old:.0f} → {data['value']:.0f} °C", "curve")
        elif kind == "curve_step":
            b = self.st["curve"][data["band"]]
            b["base"] += data["delta"]
            b["since"] = now.isoformat()
            if data["delta"] < 0:
                b["state"] = "descending"
            self.log(now, f"Teplota vody v pásmu {data['band']}: korekce {b['base'] - data['delta']:+d} → "
                          f"{b['base']:+d} °C", "curve")

    # ------------------------------------------------------------ hlavní krok
    def tick(self, now: datetime, tr: Tracker, vals: dict) -> dict | None:
        """Vyhodnotí stav a vrátí požadované hodnoty ovládaných entit (nebo None = nic neměnit)."""
        if self.st["baseline_start"] is None:
            self.st["baseline_start"] = now.isoformat()
        night_obs.observe(self._night(), now, self.tz, vals)
        self._verify_curve(vals)
        dhw_obs.observe(self.st["dhw"], now, self.tz, vals)
        self._summer_observe(now, vals)
        out24 = tr.out_avg(now)
        if self.mode == MODE_MEASURE:
            tr.profile = "base" if self.st["phase"] == "baseline" else "measure"
            self.status_text = self._status(now)
            out: dict[str, Any] = {}
            if self.st["restore"] and self.st["originals"]:
                out = {k: v for k, v in self.st["originals"].items() if v is not None}
            p = self.st["pump"]
            if p["owned"]:                      # topení vypnula integrace → zapnout zpět
                p["pause"] = None
                if vals.get("heat"):
                    p["owned"] = False
                else:
                    out["heat"] = True
            return out or None
        if not self.capture_originals(vals, now):
            self.status_text = "Čekám na hodnoty z TČ"
            return None

        self._guards(now, tr, vals, out24)
        if not self.safe(now):
            self._strategy(now, tr, vals, out24)
            if not self.st["pending"]:
                self._summer(now, tr, vals)
        desired = self._desired(now, tr, vals, out24)
        self.status_text = self._status(now)
        return desired

    # ------------------------------------------------------------ pojistky
    def _guards(self, now: datetime, tr: Tracker, vals: dict, out24: float | None) -> None:
        h, sp = vals.get("house"), vals.get("setpoint")
        if h is not None and sp is not None and h < sp - self.c(CONF_GUARD_DROP):
            if self.st["below_since"] is None:
                self.st["below_since"] = now.isoformat()
            elif now - datetime.fromisoformat(self.st["below_since"]) >= timedelta(minutes=GUARD_MIN):
                self.st["below_since"] = None
                self._trip(now, f"teplota v domě {h:.1f} °C je pod požadovanou {sp:.1f} °C", raise_curve=True, out24=out24)
        else:
            self.st["below_since"] = None
        heating_biv = (vals.get("biv") or vals.get("biv2")) and not vals.get("dhw")
        cap_on = bool(vals.get("night")) and self._cap_wanted(now, out24, ignore_safe=True)
        if heating_biv and cap_on:
            new = min(10.0, max(self.cap_min_out(), out24 if out24 is not None else self.cap_min_out()) + 2.0)
            self.st["cap_min_out"] = new
            self.st["cap_block_date"] = self.ldate(now)
            self.log(now, f"Pojistka: při omezení výkonu sepnul elektrokotel → omezení dnes vypnuto, "
                          f"příště až nad {new:.0f} °C venku", "safety")
        # omezení výkonu nestíhá: kompresor topí přes 2 h v kuse a nádrž je pod cílem
        if cap_on and tr.run and not tr.run["dhw"] and vals.get("tank") is not None and vals.get("target") is not None:
            if now - tr.run["t0"] > timedelta(hours=2) and vals["tank"] < vals["target"] - 3:
                self.st["cap_block_date"] = self.ldate(now)
                self.log(now, "Pojistka: s omezeným výkonem se nádrž 2 h nenahřála → omezení dnes vypnuto", "safety")
        self._night_check(now, vals, cap_on, self._cap_wanted(now, out24))

    # ------------------------------------------------------------ noční režim: jak se spouští
    def _night(self) -> dict:
        n = self.st.setdefault("night", default_state()["night"])
        for k, v in default_state()["night"].items():
            n.setdefault(k, v)
        return n

    def _next_slot(self, now: datetime) -> datetime:
        """Nejbližší čas po 30 min (aspoň 5 min od teď) – nový čas OD pro spuštění hranou."""
        lt = now.astimezone(self.tz) + timedelta(minutes=5)
        base = lt.replace(minute=0, second=0, microsecond=0)
        return base + timedelta(minutes=30 if lt.minute < 30 else 60)

    def _night_times(self, now: datetime, cap: bool, vals: dict) -> tuple[str, str] | None:
        """Časy od/do pro požadované omezení výkonu (None = časy neměnit)."""
        n = self._night()
        if not cap:
            n["slot"] = n["applied"] = n["want"] = None
            if n["off_needs_do"] and vals.get("night_active"):
                if not n.get("off_slot"):
                    n["off_slot"] = self._next_slot(now).astimezone(self.tz).strftime("%H:%M")
                return (vals.get("night_from") or NIGHT_FROM, n["off_slot"])
            n["off_slot"] = None
            return None
        if n["stage"] == "edge":
            if not n["slot"]:
                n["slot"] = self._next_slot(now).isoformat()
                n["applied"] = None
            s = datetime.fromisoformat(n["slot"]).astimezone(self.tz)
            want = (s.strftime("%H:%M"), (s - timedelta(minutes=30)).strftime("%H:%M"))
        else:
            want = (NIGHT_FROM, NIGHT_TO)
        n["want"] = list(want)
        return want

    def _night_check(self, now: datetime, vals: dict, cap_on: bool, wanted: bool) -> None:
        """Zjistí, jestli a jak se noční režim po nastavení spustil (okno, nebo až čas OD) a jestli
        ho vypnutí přepínače ukončí."""
        n = self._night()
        if not wanted and vals.get("night") is False and vals.get("night_active"):
            n["off_since"] = n["off_since"] or now.isoformat()
            if not n["off_needs_do"] and now - datetime.fromisoformat(n["off_since"]) > NIGHT_WAIT:
                n["off_needs_do"] = True
                self.log(now, "Zjištěno: vypnutí přepínače noční režim neukončí → ukončuji ho posunutím času DO", "experiment")
            return
        n["off_since"] = None
        want = n.get("want")
        if (not cap_on or not want or vals.get("night_active") is None
                or vals.get("night_from") != want[0] or vals.get("night_to") != want[1]):
            return
        if n["applied"] is None:
            n["applied"] = now.isoformat()
        start = datetime.fromisoformat(n["applied"])
        if n["stage"] == "edge" and n["slot"]:
            start = max(start, datetime.fromisoformat(n["slot"]))
        if vals.get("night_active"):
            if n["method"] != n["stage"]:
                n["method"], n["fails"] = n["stage"], 0
                n["delay"] = max(0, round((now - start).total_seconds() / 60))
                how = ("stačí, aby byl aktuální čas v rozmezí od–do" if n["stage"] == "window"
                       else "spouští se až v okamžiku času OD, integrace ho proto nastavuje na nejbližší půlhodinu")
                self.log(now, f"Zjištěno: noční režim TČ {how} (projevil se asi za {n['delay']} min)", "experiment")
            return
        if now - start < NIGHT_WAIT or (n["stage"] == "window" and self._in_gap(now)):
            return
        if n["stage"] == "window":
            n.update(stage="edge", slot=None, applied=None, want=None, method=None)
            self.log(now, "Noční režim se při časech 00:00–23:30 nespustil → zkouším, jestli se spouští "
                          "až v okamžiku času OD (čas OD posunu na nejbližší půlhodinu)", "experiment")
            return
        n["fails"] += 1
        if n["fails"] < 2:
            n.update(slot=None, applied=None, want=None)
            self.log(now, "Noční režim se v čase OD nespustil, zkouším to ještě jednou", "experiment")
            return
        n["stage"] = "broken"
        self.st["levers"]["cap"]["status"] = "broken"
        if self.st["exp"] and self.st["exp"]["lever"] == "cap":
            self.st["exp"] = None
            self._next_phase(now)
        self.log(now, "Noční režim TČ se nepodařilo spustit (ani v okně, ani časem OD) → omezení výkonu "
                      "nepoužívám", "safety")

    def _in_gap(self, now: datetime) -> bool:
        lt = now.astimezone(self.tz)
        return lt.hour == 23 and lt.minute >= 25 or lt.hour == 0 and lt.minute < 5

    def _trip(self, now: datetime, why: str, raise_curve: bool, out24: float | None) -> None:
        if self.safe(now):                      # pojistka už platí: jen prodloužit, nezvedat znovu
            self.st["safe_until"] = (now + timedelta(hours=SAFE_H)).isoformat()
            return
        self.st["safe_until"] = (now + timedelta(hours=SAFE_H)).isoformat()
        msg = f"Pojistka: {why} → {SAFE_H} h bez zkoušek"
        if raise_curve:
            b = self.st["curve"].get(band_of(out24))
            if b and b["base"] < self.c(CONF_KOR_MAX) and b.get("guard", 0) < 2:
                b["guard"] = b.get("guard", 0) + 1
                b["base"] += 1
                b["state"] = "found"
                b["since"] = now.isoformat()
                msg += f", teplota vody v pásmu {band_of(out24)} +1 °C"
        self.log(now, msg, "safety")

    # ------------------------------------------------------------ strategie
    def _next_phase(self, now: datetime) -> None:
        self.st["exp"] = None
        for k in LEVER_ORDER:
            if self.st["levers"][k]["status"] in ("untested", "awaiting"):
                self.st["phase"] = "levers"
                return
        if self.st["phase"] != "curve":
            self.st["phase"] = "curve"
            self.log(now, "Začíná ladění teploty vody (ekvitermní křivky) podle pásem venkovní teploty", "curve")

    def _strategy(self, now: datetime, tr: Tracker, vals: dict, out24: float | None) -> None:
        ph = self.st["phase"]
        if ph == "baseline":
            days = self._baseline_days(now, tr)
            if days >= self.c(CONF_BASELINE_DAYS):
                self.st["baseline_end"] = now.isoformat()
                base = summarize(tr.window(datetime.fromisoformat(self.st["baseline_start"]), now))
                per_day = base["starts_h"] / max(1.0, base["hours"] / 24)
                self.log(now, f"Výchozí stav změřen ({days} dní): {per_day:.0f} startů TČ za den na topení, "
                              f"průměrný běh {base['run_h_avg'] or 0:.0f} min", "baseline")
                if per_day <= 10:
                    for k in TC_LEVERS:
                        self.st["levers"][k]["status"] = "not_needed"
                    self.log(now, "TČ nestartuje často, testy omezení spínání TČ nejsou potřeba")
                pump_day = (base["pump_starts"] or 0) / max(1.0, base["hours"] / 24)
                if pump_day <= 12:
                    self.st["levers"]["pump"]["status"] = "not_needed"
                    self.log(now, f"Čerpadlo podlahy spíná jen {pump_day:.0f}× denně, test pauz není potřeba")
                self._next_phase(now)
            return
        if ph == "levers":
            for k in LEVER_ORDER:
                lev = self.st["levers"][k]
                if lev["status"] == "awaiting":
                    self._propose(now, "accept_lever", f"Používat trvale: {LEVERS[k]}",
                                  f"Výsledek testu: {(lev['result'] or {}).get('reason', '')}.", {"lever": k})
                    return
            if self.st["levers"]["pump"]["status"] == "untested" and vals.get("heat") is None:
                self.st["levers"]["pump"]["status"] = "skipped"
                self.log(now, "Test pauz čerpadla vynechán: chybí vypínač Topení")
            for k in LEVER_ORDER:
                if self.st["levers"][k]["status"] == "untested":
                    self._propose(now, "start_exp", f"Vyzkoušet: {LEVERS[k]}",
                                  "Několik dní se budou střídat dny se zkouškou a bez ní, pak se výsledky porovnají.",
                                  {"lever": k})
                    return
            self._next_phase(now)
            return
        if ph.startswith("exp_") and self.st["exp"]:
            self._evaluate_exp(now, tr)
            return
        if ph == "curve":
            lev = self.st["levers"]["cap"]
            if lev["status"] == "waiting" and out24 is not None and out24 >= self.cap_min_out() + 1:
                self._propose(now, "start_exp", f"Vyzkoušet: {LEVERS['cap']}",
                              "Oteplilo se, dá se dokončit odložený test.", {"lever": "cap"})
                if self.st["exp"] or self.st["pending"]:
                    return
            self._curve(now, tr, vals, out24)

    def _baseline_days(self, now: datetime, tr: Tracker) -> int:
        start = self.ldate(datetime.fromisoformat(self.st["baseline_start"]))
        n = 0
        for d, b in tr.day_buckets().items():
            if start <= d < self.ldate(now) or d == start:
                s = summarize(b)
                if s["hours"] >= 20 and s["dd"] >= 3:
                    n += 1
        return n

    def exp_arm(self, now: datetime) -> str | None:
        e = self.st["exp"]
        if not e:
            return None
        idx = (datetime.strptime(self.ldate(now), "%Y-%m-%d") - datetime.strptime(e["date"], "%Y-%m-%d")).days
        return "test" if idx % 2 == 0 else "ctrl"

    def _evaluate_exp(self, now: datetime, tr: Tracker) -> None:
        e = self.st["exp"]
        lever = e["lever"]
        start = datetime.fromisoformat(e["start"])
        if lever == "cap" and now - start > timedelta(days=4):
            used = tr.profile_bucket("cap_test", start, now)["s"] + tr.profile_bucket("cap_ctrl", start, now)["s"]
            if used < 24 * 3600:
                self.st["levers"]["cap"]["status"] = "waiting"
                self.log(now, "Test omezení výkonu odložen: venku je pod "
                              f"{self.cap_min_out():.0f} °C, zkusí se, až se oteplí", "experiment")
                self._next_phase(now)
                return
        t = summarize(tr.profile_bucket(f"{lever}_test", start, now))
        c = summarize(tr.profile_bucket(f"{lever}_ctrl", start, now))
        need = self.c(CONF_EXP_HOURS)
        timeout = now - start > timedelta(days=EXP_MAX_DAYS)
        enough = t["hours"] >= need and c["hours"] >= need and t["dd"] >= need / 24 * 2 and c["dd"] >= need / 24 * 2
        if not enough and not timeout:
            return
        res = verdict(t, c, lever)
        res["t"] = now.isoformat()
        self.st["levers"][lever]["result"] = res
        if res["accept"]:
            self.st["exp"] = None
            self.st["phase"] = "levers"
            self.st["levers"][lever]["status"] = "awaiting"     # dokud se neschválí, nepoužívá se
            self._propose(now, "accept_lever", f"Používat trvale: {LEVERS[lever]}",
                          f"Výsledek testu: {res['reason']}.", {"lever": lever})
        else:
            self.st["levers"][lever]["status"] = "rejected"
            self.log(now, f"Test {LEVERS[lever]}: nepomohlo ({res['reason']}) → nepoužívá se", "experiment")
            self._next_phase(now)

    # ------------------------------------------------------------ ladění křivky
    def _curve(self, now: datetime, tr: Tracker, vals: dict, out24: float | None) -> None:
        if vals.get("summer_active"):           # v letním režimu se netopí – křivka se neladí
            return
        if self._curve_fit(now, vals):
            return
        name = band_of(out24)
        b = self._band(name, now)
        since = datetime.fromisoformat(b["since"])
        period = timedelta(days=self.c(CONF_SETTLE_DAYS))
        if now - since < period:
            return
        w = summarize(tr.window(since + timedelta(hours=24), now))
        if w["hours"] < 36 or w["dev_mean"] is None:
            return
        dev, below, duty = w["dev_mean"], w["below_frac"], w["pump_duty"] or 0
        comfort_ok = dev >= -0.1 and below <= 0.08
        at_limit = duty >= 0.95 and dev < -0.05
        if not comfort_ok or at_limit:
            if b["base"] < self.c(CONF_KOR_MAX):
                b["base"] += 1
            b["state"] = "found"
            b["since"] = now.isoformat()
            self.log(now, f"Pásmo {name}: dům nedržel teplotu (odchylka {dev:+.2f} °C, čerpadlo {duty * 100:.0f} %) "
                          f"→ korekce zpět na {b['base']:+d} °C", "curve")
            return
        if b["state"] == "found":
            if now - since < timedelta(days=7):
                return
            if not (dev >= 0.25 and duty < 0.6):
                b["since"] = now.isoformat()        # drží, nic neměnit; zkontrolovat za týden
                return
        target = w["target_mean"] if w["target_mean"] is not None else vals.get("target")
        new = b["base"] - 1
        est = None if target is None else min(target + new, target - 1)
        if new < self.c(CONF_KOR_MIN) or (est is not None and est < self.c(CONF_WATER_MIN)):
            if b["state"] != "found":
                b["state"] = "found"
                self.log(now, f"Pásmo {name}: dosažena spodní mez teploty vody", "curve")
            b["since"] = now.isoformat()
            return
        self._propose(now, "curve_step", f"Snížit teplotu vody o 1 °C (pásmo {name})",
                      f"Posledních dní dům držel teplotu (odchylka {dev:+.2f} °C, čerpadlo běželo {duty * 100:.0f} % času).",
                      {"band": name, "delta": -1})

    def _band(self, name: str, now: datetime) -> dict:
        bands = self.st["curve"]
        if name not in bands:
            order = [n for _, _, n in BANDS]
            i = order.index(name)
            near = sorted((abs(order.index(n) - i), n) for n in bands)
            if self.st["cfit"]["pts"]:
                base = 0                     # křivka už je proložená naučenými pásmy
            else:
                base = bands[near[0][1]]["base"] if near else int(round((self.st["originals"] or {}).get("korekce") or 0))
            bands[name] = {"base": base, "state": "descending", "since": now.isoformat()}
            self.log(now, f"Nové pásmo venkovní teploty {name}: začínám s korekcí {base:+d} °C", "curve")
        return bands[name]

    # ------------------------------------------------------------ celá ekvitermní křivka
    def _pts(self, vals: dict) -> tuple[float, float, float, float] | None:
        try:
            pts = tuple(float(vals[k]) for k in ("o_lo", "w_hi", "o_hi", "w_lo"))
        except (KeyError, TypeError, ValueError):
            return None
        return pts if pts[2] - pts[0] >= 5 else None

    def _verify_curve(self, vals: dict) -> None:
        """Ověřuje, že PLC počítá teplotu vody jako přímku mezi body (jinak se body neměnit)."""
        pts, tg, out = self._pts(vals), vals.get("target"), vals.get("out")
        if pts is None or tg is None or out is None:
            return
        cf = self.st["cfit"]
        e = tg - curve_line(pts, out)
        kor = vals.get("korekce") or 0
        cf["n"] += 1
        if abs(e) <= 1.0:
            cf["ok"] += 1
            if abs(kor) >= 2:
                cf["kor_out"] += 1
        elif abs(e - kor) <= 1.0:
            cf["ok"] += 1
            cf["kor_in"] += 1
        if cf["n"] > 4000:
            for k in ("n", "ok", "kor_in", "kor_out"):
                cf[k] //= 2

    def curve_verified(self) -> bool | None:
        cf = self.st["cfit"]
        if cf["n"] < 120:
            return None
        return cf["ok"] / cf["n"] >= 0.9

    def _curve_fit(self, now: datetime, vals: dict) -> bool:
        """Z naučených pásem proloží přímku a navrhne nové body křivky (teploty vody)."""
        cf = self.st["cfit"]
        if self.st["pending"] or not self.curve_verified():
            return False
        if cf["t"] and now - datetime.fromisoformat(cf["t"]) < CURVE_REFIT:
            return False
        pts = self._pts(vals)
        if pts is None:
            return False
        pairs = [(BAND_X[n], curve_line(pts, BAND_X[n]) + b["base"]) for n, b in self.st["curve"].items()
                 if b["state"] == "found"]
        # sklon se dá spolehlivě určit jen z pásem dost daleko od sebe (ne ze dvou sousedních)
        if len(pairs) < 2 or max(x for x, _ in pairs) - min(x for x, _ in pairs) < 8:
            return False
        sig = sorted((n, b["base"]) for n, b in self.st["curve"].items() if b["state"] == "found")
        if cf.get("sig") == [list(x) for x in sig]:
            return False                                 # od minula se nic nového nenaučilo
        cf["sig"] = [list(x) for x in sig]
        xm = sum(x for x, _ in pairs) / len(pairs)
        ym = sum(y for _, y in pairs) / len(pairs)
        cov = sum((x - xm) * (y - ym) for x, y in pairs)
        var = sum((x - xm) ** 2 for x, _ in pairs)
        o_lo, cur_hi, o_hi, cur_lo = pts
        # sklon = o kolik °C teplejší voda na 1 °C chladněji venku; měnit opatrně (pásma blízko sebe
        # dávají nejistý sklon, extrapolace do mrazu by jinak mohla ujet)
        cur_slope = (cur_hi - cur_lo) / (o_hi - o_lo)
        fit = -cov / var
        slope = max(0.15, min(0.8, cur_slope + max(-0.1, min(0.1, fit - cur_slope))))
        lo_min = max(20, int(self.c(CONF_WATER_MIN)))
        w_lo = int(round(ym - slope * (o_hi - xm)))
        w_hi = int(round(ym + slope * (xm - o_lo)))
        w_lo = max(lo_min, int(round(cur_lo)) - 2, min(int(round(cur_lo)) + 2, w_lo))
        w_hi = min(50, int(round(cur_hi)) + 2, max(int(round(cur_hi)) - 2, w_lo + 1, w_hi))
        cf["t"] = now.isoformat()
        if w_hi == round(pts[1]) and w_lo == round(pts[3]):
            return False
        self._propose(now, "curve_fit", f"Upravit ekvitermní křivku: voda {pts[1]:.0f}/{pts[3]:.0f} → {w_hi}/{w_lo} °C",
                      f"Proloženo {len(pairs)} naučenými pásmy venkovní teploty (sklon {slope:.2f} °C vody na 1 °C venku). "
                      f"Body venkovní teploty {o_lo:.0f} a {o_hi:.0f} °C zůstávají, korekce pásem se přepočte, takže "
                      "v naučených pásmech zůstane teplota vody stejná a nenaučená pásma začnou z lepšího odhadu.",
                      {"w_hi": w_hi, "w_lo": w_lo, "old": list(pts), "slope": round(slope, 2)})
        return True

    # ------------------------------------------------------------ letní režim
    def _summer_observe(self, now: datetime, vals: dict) -> None:
        sm = self.st["summer"]
        act = vals.get("summer_active")
        if act is None:
            return
        day = self.ldate(now)
        if act and day not in sm["sdays"]:
            sm["sdays"] = (sm["sdays"] + [day])[-120:]
        if sm["prev"] is not None and bool(sm["prev"]) != bool(act):
            sm["obs"] = (sm["obs"] + [{"t": now.isoformat(), "active": bool(act), "out": vals.get("out"),
                                       "out24": vals.get("out24_plc"), "limit": vals.get("summer_temp")}])[-30:]
        sm["prev"] = bool(act)

    def summer_fit(self, tr: Tracker) -> dict | None:
        """Z denních dat: teplo pro topení vs. venkovní teplota → teplota, nad kterou se netopí."""
        sm = self.st["summer"]
        pts = []
        for d, b in tr.day_buckets().items():
            if d in sm["sdays"]:
                continue
            s = summarize(b)
            if s["hours"] < 20 or s["out_mean"] is None or s["dev_mean"] is None or s["dev_mean"] < -0.15:
                continue
            pts.append((s["out_mean"], s["q_h"] / (s["hours"] / 24)))
        if len(pts) < 14:
            return None
        xs, ys = [x for x, _ in pts], [y for _, y in pts]
        if max(xs) - min(xs) < 6:
            return None
        xm, ym = sum(xs) / len(xs), sum(ys) / len(ys)
        sxx = sum((x - xm) ** 2 for x in xs)
        sxy = sum((x - xm) * (y - ym) for x, y in pts)
        syy = sum((y - ym) ** 2 for y in ys)
        if sxx <= 0 or syy <= 0 or sxy >= 0:
            return None
        b = sxy / sxx
        tb = xm - ym / b
        r2 = sxy * sxy / (sxx * syy)
        return {"tb": tb, "r2": r2, "n": len(pts)}

    def _summer(self, now: datetime, tr: Tracker, vals: dict) -> None:
        sm = self.st["summer"]
        cur = vals.get("summer_temp")
        orig = (self.st["originals"] or {}).get("summer_temp")
        if cur is None or orig is None:
            return
        h, sp = vals.get("house"), vals.get("setpoint")
        # pojistka: v letním režimu dům chladne → hranici zvednout
        if vals.get("summer_active") and h is not None and sp is not None and h < sp - 0.3:
            sm["low_since"] = sm["low_since"] or now.isoformat()
            if now - datetime.fromisoformat(sm["low_since"]) >= SUMMER_GUARD and cur < orig:
                sm["value"] = min(orig, cur + 1)
                sm["block_until"] = (now + timedelta(days=30)).isoformat()
                sm["low_since"] = None
                self.log(now, f"Pojistka: v letním režimu dům chladne ({h:.1f} °C) → teplota pro letní režim "
                              f"{cur:.0f} → {sm['value']:.0f} °C", "safety")
            return
        sm["low_since"] = None
        if sm["block_until"] and now < datetime.fromisoformat(sm["block_until"]):
            return
        if sm["t"] and now - datetime.fromisoformat(sm["t"]) < SUMMER_REFIT:
            return
        fit = self.summer_fit(tr)
        sm["t"] = now.isoformat()
        if not fit:
            return
        sm.update(tb=round(fit["tb"], 1), r2=round(fit["r2"], 2), n=fit["n"])
        if fit["r2"] < 0.6:
            return
        target = max(SUMMER_MIN, min(orig, round(fit["tb"] + 1)))
        new = max(target, cur - 2)                 # nejvýš o 2 °C najednou
        if new >= cur:
            return
        self._propose(now, "summer", f"Snížit teplotu pro letní režim: {cur:.0f} → {new:.0f} °C",
                      f"Z {fit['n']} dní vychází, že nad asi {fit['tb']:.0f} °C venku dům topení nepotřebuje "
                      f"(spolehlivost R² {fit['r2']:.2f}). Nad hranicí letního režimu se netopí, takže se netopí zbytečně "
                      "ve slunečných přechodných dnech. Když by dům v letním režimu chladl, hranice se sama zvedne.",
                      {"value": float(new), "old": float(cur)})

    def summer_findings(self) -> list[str]:
        sm = self.st["summer"]
        out = []
        ob = [o for o in sm.get("obs", []) if o.get("limit") is not None]
        on = [o for o in ob if o["active"]]
        if on:
            d24 = [abs(o["out24"] - o["limit"]) for o in on if o.get("out24") is not None]
            dnow = [abs(o["out"] - o["limit"]) for o in on if o.get("out") is not None]
            if d24 and dnow:
                by = "24h průměru venkovní teploty" if sum(d24) / len(d24) < sum(dnow) / len(dnow) else "okamžité venkovní teploty"
                out.append(f"PLC zapíná letní režim podle {by} (pozorováno {len(on)}×).")
        if sm.get("tb") is not None:
            out.append(f"Odhad: dům nepotřebuje topit nad {sm['tb']:.1f} °C venku (z {sm['n']} dní, R² {sm['r2']:.2f}"
                       f"{'' if (sm['r2'] or 0) >= 0.6 else ', zatím nespolehlivé'}).")
        else:
            out.append("Odhad teploty, nad kterou se netopí, potřebuje aspoň 14 topných dní s rozdílnou venkovní teplotou.")
        return out

    # ------------------------------------------------------------ pauzy čerpadla podlahy
    def _pump_wanted(self, now: datetime, vals: dict | None = None) -> bool:
        if vals and vals.get("summer_active"):
            return False
        lev = self.st["levers"]["pump"]["status"]
        if lev == "testing" and self.exp_arm(now) != "test" or lev not in ("testing", "accepted"):
            return False
        return not (self.safe(now) or self.write_limited(now))

    def _pump_step(self, now: datetime, vals: dict) -> bool | None:
        """Vrátí požadovaný stav vypínače Topení (None = nesahat)."""
        p = self.st["pump"]
        pump, h, sp, heat = vals.get("pump"), vals.get("house"), vals.get("setpoint"), vals.get("heat")
        prev, p["prev"] = p["prev"], pump
        if heat is None:
            return None
        # po zapnutí topení musí čerpadlo naběhnout, když je v domě chladněji
        if p["resume"]:
            if pump:
                p["resume"], p["fails"] = None, 0
            elif now - datetime.fromisoformat(p["resume"]) > PUMP_RESUME_WAIT:
                p["resume"] = None
                if h is not None and sp is not None and h < sp:
                    p["fails"] += 1
                    if p["fails"] >= 2:
                        self.st["levers"]["pump"]["status"] = "broken"
                        if self.st["exp"] and self.st["exp"]["lever"] == "pump":
                            self._next_phase(now)
                        self.log(now, "Po zapnutí Topení čerpadlo podlahy nenaběhlo → pauzy čerpadla nepoužívám", "safety")
        wanted = self._pump_wanted(now, vals)
        if p["pause"]:
            start = datetime.fromisoformat(p["pause"])
            cold = h is not None and sp is not None and h <= sp - PUMP_DROP + 1e-6
            if not wanted or h is None or sp is None or cold or now - start >= PUMP_PAUSE_MAX:
                p["pause"] = None
                p["resume"] = now.isoformat() if cold else None
                return True
            return False
        if p["owned"]:
            if heat:
                p["owned"] = False
                return None
            return True
        if wanted and heat and prev and pump is False and h is not None and sp is not None and h >= sp - 0.05:
            p.update(pause=now.isoformat(), owned=True, n=p["n"] + 1)
            return False
        return None

    # ------------------------------------------------------------ požadované hodnoty
    def _cap_wanted(self, now: datetime, out24: float | None, ignore_safe: bool = False) -> bool:
        lev = self.st["levers"]["cap"]["status"]
        if lev == "testing":
            if self.exp_arm(now) != "test":
                return False
        elif lev != "accepted":
            return False
        if not ignore_safe and self.safe(now):
            return False
        if self.st["cap_block_date"] == self.ldate(now):
            return False
        return out24 is not None and out24 >= self.cap_min_out()

    def _hyst_wanted(self, now: datetime) -> int:
        lev = self.st["levers"]["hyst"]["status"]
        if lev == "testing" and self.exp_arm(now) != "test" or lev not in ("testing", "accepted"):
            return 0
        if self.safe(now) or self.write_limited(now):
            return 0
        return int(self.c(CONF_HYST))

    def base_korekce(self, out24: float | None) -> int:
        orig = int(round((self.st["originals"] or {}).get("korekce") or 0))
        if not self.st["curve"]:                 # křivka se ještě neladila
            return orig
        b = self.st["curve"].get(band_of(out24))
        return b["base"] if b else orig

    def _desired(self, now: datetime, tr: Tracker, vals: dict, out24: float | None) -> dict:
        cap = self._cap_wanted(now, out24)
        h = self._hyst_wanted(now)
        base = max(self.c(CONF_KOR_MIN), min(self.c(CONF_KOR_MAX), self.base_korekce(out24)))
        p = vals.get("power")
        heating = p is not None and p > ON_PCT and not vals.get("dhw")
        kor = base + (h if heating else -h) if h else base
        d: dict[str, Any] = {"korekce": max(-10, min(10, kor)), "night": cap}
        if self.st["cfit"]["pts"]:
            d["w_hi"], d["w_lo"] = (float(x) for x in self.st["cfit"]["pts"])
        if self.st["summer"]["value"] is not None:
            d["summer_temp"] = float(self.st["summer"]["value"])
        heat = self._pump_step(now, vals)
        if heat is not None:
            d["heat"] = heat
        times = self._night_times(now, cap, vals)
        if times:
            d["night_from"], d["night_to"] = times
        # profil pro srovnání testu
        e = self.st["exp"]
        if e and not self.safe(now):
            arm = self.exp_arm(now)
            midnight = now.astimezone(self.tz).replace(hour=0, minute=0, second=0, microsecond=0)
            settle = now - max(midnight, datetime.fromisoformat(e["start"])) < timedelta(hours=SETTLE_H)
            applicable = e["lever"] != "cap" or (out24 is not None and out24 >= self.cap_min_out()
                                                and self.st["cap_block_date"] != self.ldate(now))
            tr.profile = "settle" if settle else (f"{e['lever']}_{arm}" if applicable else "x")
        else:
            tr.profile = "safe" if self.safe(now) else self.st["phase"]
        return d

    # ------------------------------------------------------------ popis stavu
    def _status(self, now: datetime) -> str:
        if self.st["restore"]:
            return "Obnovuje původní nastavení"
        ph = self.st["phase"]
        if self.mode == MODE_MEASURE:
            pre = "Jen měří"
        elif self.safe(now):
            return "Pojistka: dočasně bez zkoušek"
        else:
            pre = ""
        if ph == "baseline":
            txt = "Měří výchozí stav"
        elif ph.startswith("exp_") and self.st["exp"]:
            arm = self.exp_arm(now)
            txt = f"Test: {LEVERS[self.st['exp']['lever']]} – dnes {'zkouška' if arm == 'test' else 'bez změny'}"
        elif ph == "levers":
            txt = "Připravuje další test"
        else:
            txt = "Ladí a hlídá teplotu vody"
        if self.st["pending"]:
            txt += " · čeká na schválení"
        return f"{pre}: {txt.lower()}" if pre else txt
