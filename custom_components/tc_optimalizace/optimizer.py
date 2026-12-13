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
from . import night as night_obs
from .tracker import ON_PCT, Tracker, summarize

LEVERS = {
    "cap": "Omezení výkonu TČ (noční režim, max 50 %)",
    "hyst": "Širší hystereze nádrže (korekce ± při běhu / stání)",
}
LEVER_ORDER = ["cap", "hyst"]
SETTLE_H = 3            # hodin po přepnutí větve testu se nehodnotí (setrvačnost)
SAFE_H = 6              # jak dlouho po zásahu pojistky nic nezkouší
GUARD_MIN = 30          # minut pod hranicí, než pojistka zasáhne
EXP_MAX_DAYS = 28
NIGHT_FROM, NIGHT_TO = "00:00", "23:30"
NIGHT_WAIT = timedelta(minutes=20)     # tolik se čeká, než se noční režim po nastavení projeví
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


def verdict(t: dict, c: dict) -> dict:
    """Porovná zkoušku (t) a srovnání bez změny (c); obojí výstup summarize()."""
    res: dict[str, Any] = {"test": t, "ctrl": c}
    if not (t.get("starts_per_dd") is not None and c.get("starts_per_dd")):
        res.update(accept=False, reason="málo dat (chybí topná sezóna)")
        return res
    sg = 1 - t["starts_per_dd"] / c["starts_per_dd"]
    ec = (t["e_per_dd"] / c["e_per_dd"] - 1) if c.get("e_per_dd") else 0.0
    comfort = t["below_frac"] <= c["below_frac"] + 0.03 and (t["dev_mean"] or 0) >= (c["dev_mean"] or 0) - 0.15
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
            return True
        if vals.get("korekce") is None or vals.get("night") is None:
            return False
        self.st["originals"] = {k: vals.get(k) for k in ("korekce", "night", "night_from", "night_to")}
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
        out24 = tr.out_avg(now)
        if self.mode == MODE_MEASURE:
            tr.profile = "base" if self.st["phase"] == "baseline" else "measure"
            self.status_text = self._status(now)
            if self.st["restore"] and self.st["originals"]:
                return {k: v for k, v in self.st["originals"].items() if v is not None}
            return None
        if not self.capture_originals(vals, now):
            self.status_text = "Čekám na hodnoty z TČ"
            return None

        self._guards(now, tr, vals, out24)
        if not self.safe(now):
            self._strategy(now, tr, vals, out24)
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
            orig = int(round((self.st["originals"] or {}).get("korekce") or 0))
            if b and b["base"] < min(self.c(CONF_KOR_MAX), orig + 2):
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
                    for k in LEVER_ORDER:
                        self.st["levers"][k]["status"] = "not_needed"
                    self.log(now, "TČ nestartuje často, testy omezení spínání nejsou potřeba")
                self._next_phase(now)
            return
        if ph == "levers":
            for k in LEVER_ORDER:
                lev = self.st["levers"][k]
                if lev["status"] == "awaiting":
                    self._propose(now, "accept_lever", f"Používat trvale: {LEVERS[k]}",
                                  f"Výsledek testu: {(lev['result'] or {}).get('reason', '')}.", {"lever": k})
                    return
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
        res = verdict(t, c)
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
            base = bands[near[0][1]]["base"] if near else int(round((self.st["originals"] or {}).get("korekce") or 0))
            bands[name] = {"base": base, "state": "descending", "since": now.isoformat()}
            self.log(now, f"Nové pásmo venkovní teploty {name}: začínám s korekcí {base:+d} °C", "curve")
        return bands[name]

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
