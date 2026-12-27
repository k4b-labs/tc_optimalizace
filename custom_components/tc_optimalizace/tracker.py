"""Měření provozu TČ (bez závislosti na Home Assistant, aby šlo testovat simulací).

Každý vstup přichází jako změna stavu (set). Mezi změnami se hodnoty integrují v čase do hodinových
kbelíků: doba běhu kompresoru, starty (topení / TUV zvlášť), běh čerpadla podlahy, teploty, denostupně,
odhad tepla a elektřiny. Hodinové kbelíky se drží 21 dní, starší se sloučí do denních.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from statistics import median
from typing import Any, Callable

from .energy import START_KWH, el_kw, heat_kw

KEEP_HOURS_DAYS = 21
KEEP_DAYS = 1200
MAX_GAP_S = 900            # delší výpadek dat (restart HA) se nepočítá
ON_PCT = 0.5               # kompresor běží, když je výkon nad touto hodnotou
BELOW_K = 0.25             # "pod požadovanou" = o víc než 0,25 °C níž
OVER_K = 0.35
AN_MERGE_S = 60            # kratší přestávka ohřev AN nepřeruší, kratší ohřev se nepočítá
AN_EVENTS = 300
AN_WRONG_S = 120           # o tolik sekund za hodinu smí ohřev AN přesáhnout běh kompresoru a elektrokotle
TUV_MERGE_S = 600          # kratší přerušení ohřevu TUV = pořád jeden ohřev (stejně jako dhw.py)


def new_bucket() -> dict[str, Any]:
    return {
        "s": 0.0, "comp_s": 0.0, "comp_pct_s": 0.0, "heat_s": 0.0, "dhw_s": 0.0,
        "starts_h": 0, "starts_d": 0, "run_h_s": 0.0, "run_d_s": 0.0, "run_h_min": None,
        "pump_s": 0.0, "pump_starts": 0, "pump_run_s": 0.0, "pump_runs": 0,
        "biv_h_s": 0.0, "biv_d_s": 0.0,
        "house_sum": 0.0, "house_n": 0.0, "house_min": None, "house_max": None,
        "dev_sum": 0.0, "sp_n": 0.0, "below_s": 0.0, "over_s": 0.0,
        "out_sum": 0.0, "out_n": 0.0, "dd": 0.0,
        "tank_sum": 0.0, "tank_n": 0.0, "tank_min": None, "tank_max": None,
        "target_sum": 0.0, "target_n": 0.0, "kor_sum": 0.0, "kor_n": 0.0, "cap_s": 0.0,
        "q_h": 0.0, "q_d": 0.0, "e_h": 0.0, "e_d": 0.0, "e_biv_h": 0.0, "e_biv_d": 0.0,
        "er_h": 0.0, "er_d": 0.0, "er_n": 0.0,
        "an_n": 0.0, "an_s": 0.0, "an_starts": 0, "an_run_s": 0.0,   # ohřev akumulační nádrže
        "an_rise": 0.0, "an_rise_s": 0.0,        # o kolik °C a za jak dlouho se nádrž při ohřevech ohřála
        "tuv_starts": 0, "circ_s": 0.0,
        "prof": {},
    }


def merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        if k == "prof":
            p = dict(a.get("prof", {}))
            for pk, pv in v.items():
                p[pk] = p.get(pk, 0.0) + pv
            out["prof"] = p
        elif k.endswith("_min"):
            out[k] = v if a.get(k) is None else (a[k] if v is None else min(a[k], v))
        elif k.endswith("_max"):
            out[k] = v if a.get(k) is None else (a[k] if v is None else max(a[k], v))
        else:
            out[k] = a.get(k, 0) + v
    return out


def _div(a: float, b: float) -> float | None:
    return a / b if b else None


def summarize(b: dict) -> dict[str, Any]:
    """Odvozené ukazatele z (sloučeného) kbelíku."""
    dd = b["dd"]
    e_h = (b["er_h"] if b["er_n"] > 0.9 * b["s"] and b["s"] else b["e_h"]) + b["e_biv_h"]
    e_d = (b["er_d"] if b["er_n"] > 0.9 * b["s"] and b["s"] else b["e_d"]) + b["e_biv_d"]
    s = {
        "hours": b["s"] / 3600,
        "starts_h": b["starts_h"], "starts_d": b["starts_d"],
        "run_h_avg": _div(b["run_h_s"] / 60, b["starts_h"]),
        "run_h_min": None if b["run_h_min"] is None else b["run_h_min"] / 60,
        "comp_h": b["heat_s"] / 3600, "comp_d": b["dhw_s"] / 3600,
        "comp_frac": _div(b["comp_s"], b["s"]),
        "pct_avg": _div(b["comp_pct_s"], b["comp_s"]),
        "pump_duty": _div(b["pump_s"], b["s"]), "pump_starts": b["pump_starts"],
        "pump_run_avg": _div(b["pump_run_s"] / 60, b["pump_runs"]),
        "house_mean": _div(b["house_sum"], b["house_n"]),
        "house_min": b["house_min"], "house_max": b["house_max"],
        "dev_mean": _div(b["dev_sum"], b["sp_n"]),
        "below_frac": _div(b["below_s"], b["sp_n"]) or 0.0,
        "over_frac": _div(b["over_s"], b["sp_n"]) or 0.0,
        "out_mean": _div(b["out_sum"], b["out_n"]),
        "tank_mean": _div(b["tank_sum"], b["tank_n"]), "tank_min": b["tank_min"], "tank_max": b["tank_max"],
        "target_mean": _div(b["target_sum"], b["target_n"]),
        "kor_mean": _div(b["kor_sum"], b["kor_n"]),
        "cap_frac": _div(b["cap_s"], b["s"]) or 0.0,
        "biv_h_min": b["biv_h_s"] / 60, "biv_d_min": b["biv_d_s"] / 60,
        "dd": dd,
        "q_h": b["q_h"], "q_d": b["q_d"],
        "e_h": e_h, "e_d": e_d, "e_tot": e_h + e_d,
        "an_h": b["an_s"] / 3600, "an_frac": _div(b["an_s"], b["an_n"]), "an_starts": b["an_starts"],
        "tuv_starts": b["tuv_starts"], "circ_h": b["circ_s"] / 3600,
        "an_per_day": _div(b["an_starts"] * 86400, b["an_n"]),
        "an_rate": _div(b["an_rise"] * 60, b["an_rise_s"]),
        "an_run_avg": _div(b["an_run_s"] / 60, b["an_starts"]),
        "an_per_dd": _div(b["an_starts"], dd) if dd >= 0.5 else None,
        "real": bool(b["er_n"] > 0.9 * b["s"] and b["s"]),
        "cop_h": _div(b["q_h"], b["e_h"]),
        "starts_per_dd": _div(b["starts_h"], dd) if dd >= 0.5 else None,
        "e_per_dd": _div(e_h, dd) if dd >= 0.5 else None,
        "comp_per_dd": _div(b["heat_s"] / 3600, dd) if dd >= 0.5 else None,
        "biv_per_dd": _div(b["biv_h_s"] / 60, dd) if dd >= 0.5 else None,
    }
    return s


class Tracker:
    def __init__(self, tz, biv_kw: float = 3.0) -> None:
        self.tz = tz
        self.biv_kw = biv_kw
        self.cur: dict[str, Any] = {}
        self.hours: dict[str, dict] = {}
        self.days: dict[str, dict] = {}
        self.run: dict | None = None
        self.pump_t0: datetime | None = None
        self.last: datetime | None = None
        self.profile = "base"
        self.vent: set[str] = set()          # hodiny ovlivněné větráním (zadává uživatel), do zkoušek topení se nepočítají
        self.totals = {"e": 0.0, "q": 0.0}
        # ohřev akumulační nádrže (AN)
        self.an_on: bool | None = None
        self.an_run: dict | None = None
        self.an_events: list[dict] = []
        self.an_prev_end: str | None = None
        self.an_back: str | None = None         # kdy se vrátila data po výpadku
        self.dhw_end: str | None = None         # konec posledního ohřevu TUV
        self.an_dhw = False                     # v pauze mezi ohřevy AN se ohřívala TUV

    # ------------------------------------------------------------ uložení
    def to_dict(self) -> dict:
        return {
            "cur": self.cur, "hours": self.hours, "days": self.days, "totals": self.totals,
            "run": None if not self.run else {**self.run, "t0": self.run["t0"].isoformat()},
            "pump_t0": self.pump_t0.isoformat() if self.pump_t0 else None,
            "last": self.last.isoformat() if self.last else None,
            "an": {"on": self.an_on, "run": self.an_run, "events": self.an_events, "prev_end": self.an_prev_end,
                   "back": self.an_back, "dhw": self.an_dhw, "dhw_end": self.dhw_end},
        }

    def load(self, d: dict | None) -> None:
        if not d:
            return
        self.cur = d.get("cur", {})
        self.hours = d.get("hours", {})
        self.days = d.get("days", {})
        self.totals = d.get("totals", self.totals)
        old = {k for k, b in self.hours.items() if "an_rise" not in b}      # rychlost ohřevu starší verze neukládaly
        for b in list(self.hours.values()) + list(self.days.values()):
            if "an_n" not in b:                 # data ze starší verze: ohřev AN ≈ běh kompresoru mimo TUV
                b.update(an_n=b.get("s", 0.0), an_s=b.get("heat_s", 0.0), an_starts=b.get("starts_h", 0),
                         an_run_s=b.get("run_h_s", 0.0), tuv_starts=b.get("starts_d", 0))
            for k, v in new_bucket().items():
                b.setdefault(k, v)
        # pomocník AN hlásil ohřev, i když kompresor ani elektrokotel neběžely: slité ohřevy nahradit běhy kompresoru
        wrong = {k for k, b in self.hours.items() if b["an_s"] - b["heat_s"] - b["biv_h_s"] > AN_WRONG_S}
        for k in wrong:
            b = self.hours[k]
            b.update(an_starts=b["starts_h"], an_s=b["heat_s"] + b["biv_h_s"], an_run_s=b["run_h_s"])
        a = d.get("an") or {}
        self.an_on, self.an_run = a.get("on"), a.get("run")
        self.an_events = [e for e in a.get("events", []) if self.hkey(datetime.fromisoformat(e["t0"])) not in wrong]
        for e in self.an_events:
            k = self.hkey(datetime.fromisoformat(e["t0"]))
            if k in old:
                self._rise(self.hours[k], e.get("tank0"), e.get("tank1"), e["dur"] * 60)
        self.an_prev_end, self.an_back, self.an_dhw = a.get("prev_end"), a.get("back"), a.get("dhw", False)
        self.dhw_end = a.get("dhw_end")
        r = d.get("run")
        self.run = {**r, "t0": datetime.fromisoformat(r["t0"])} if r else None
        self.pump_t0 = datetime.fromisoformat(d["pump_t0"]) if d.get("pump_t0") else None
        self.last = datetime.fromisoformat(d["last"]) if d.get("last") else None

    # ------------------------------------------------------------ čas
    def local(self, ts: datetime) -> datetime:
        return ts.astimezone(self.tz)

    def hkey(self, ts: datetime) -> str:
        return self.local(ts).strftime("%Y-%m-%d %H")

    def bucket(self, key: str) -> dict:
        b = self.hours.get(key)
        if b is None:
            b = self.hours[key] = new_bucket()
        return b

    # ------------------------------------------------------------ vstupy
    def set(self, ts: datetime, key: str, value: Any) -> None:
        self.advance(ts)
        old = self.cur.get(key)
        self.cur[key] = value
        if key in ("an", "power", "dhw", "biv", "biv2"):
            self._an_update(ts)
        if key == "dhw" and value is not None and old is not None and bool(value) != bool(old):
            if not value:
                self.dhw_end = ts.isoformat()
            elif not self.dhw_end or (ts - datetime.fromisoformat(self.dhw_end)).total_seconds() > TUV_MERGE_S:
                self.bucket(self.hkey(ts))["tuv_starts"] += 1
        if key == "power":
            was = old is not None and old > ON_PCT
            now = value is not None and value > ON_PCT
            if value is None or old is None and not now:
                return
            if now and not was:
                self.run = {"t0": ts, "dhw": bool(self.cur.get("dhw")), "hk": self.hkey(ts)}
            elif was and not now and self.run:
                self._end_run(ts)
        elif key == "dhw" and value and self.run:
            self.run["dhw"] = True
        elif key == "pump" and value is not None and old is not None and bool(value) != bool(old):
            if value:
                self.pump_t0 = ts
                self.bucket(self.hkey(ts))["pump_starts"] += 1
            elif self.pump_t0:
                b = self.bucket(self.hkey(self.pump_t0))
                b["pump_run_s"] += (ts - self.pump_t0).total_seconds()
                b["pump_runs"] += 1
                self.pump_t0 = None

    def _end_run(self, ts: datetime) -> None:
        run = self.run
        self.run = None
        dur = (ts - run["t0"]).total_seconds()
        if dur <= 0 or dur > 24 * 3600:
            return
        b = self.bucket(run["hk"])
        if run["dhw"]:
            b["starts_d"] += 1
            b["run_d_s"] += dur
            b["e_d"] += START_KWH
        else:
            b["starts_h"] += 1
            b["run_h_s"] += dur
            b["run_h_min"] = dur if b["run_h_min"] is None else min(b["run_h_min"], dur)
            b["e_h"] += START_KWH
        self.totals["e"] += START_KWH

    # ------------------------------------------------------------ ohřev akumulační nádrže
    def _an_now(self) -> bool | None:
        """Běží ohřev AN? Pomocník to může jen upřesnit: bez běžícího kompresoru nebo elektrokotle a při ohřevu TUV
        se AN neohřívá, i kdyby hlásil zapnuto. None = chybí data z TČ."""
        c = self.cur
        if c.get("power") is None or c.get("dhw") is None:
            return None
        runs = not c["dhw"] and bool(c["power"] > ON_PCT or c.get("biv") or c.get("biv2"))
        return runs and (c.get("an") is None or bool(c["an"]))

    def _an_update(self, ts: datetime) -> None:
        if self.cur.get("dhw"):
            self.an_dhw = True
        old, new = self.an_on, self._an_now()
        if new is old:
            return
        self.an_on = new
        c = self.cur
        if old is None:
            self.an_back = ts.isoformat()
        if new:
            if self.an_run:                     # přestávka kratší než AN_MERGE_S: ohřev pokračuje
                self.an_run.update(off=None, lost=False)
                return
            # začátek hned po výpadku dat není skutečný start
            partial = bool(self.an_back) and (ts - datetime.fromisoformat(self.an_back)).total_seconds() < AN_MERGE_S
            gap = None
            if self.an_prev_end and not self.an_dhw:
                gap = (ts - datetime.fromisoformat(self.an_prev_end)).total_seconds() / 60
            self.an_run = {"t0": ts.isoformat(), "hk": self.hkey(ts), "off": None, "lost": False, "partial": partial,
                           "gap": gap, "tank0": c.get("tank"), "target0": c.get("target"), "out": c.get("out"),
                           "biv_s": 0.0}
            self.an_dhw = False
        elif self.an_run and not self.an_run["off"]:
            self.an_run.update(off=ts.isoformat(), lost=new is None, tank1=c.get("tank"), target1=c.get("target"))

    @staticmethod
    def _rise(b: dict, t0: float | None, t1: float | None, dur: float) -> None:
        if t0 is not None and t1 is not None:
            b["an_rise"] += t1 - t0
            b["an_rise_s"] += dur

    def _an_finish(self) -> None:
        r, self.an_run = self.an_run, None
        if r["lost"]:                           # konec neznámý (výpadek dat)
            self.an_prev_end = None
            return
        dur = (datetime.fromisoformat(r["off"]) - datetime.fromisoformat(r["t0"])).total_seconds()
        if dur < AN_MERGE_S:
            return
        self.an_prev_end = r["off"]
        if r["partial"]:
            return
        b = self.bucket(r["hk"])
        b["an_starts"] += 1
        b["an_run_s"] += dur
        self._rise(b, r.get("tank0"), r.get("tank1"), dur)
        self.an_events = (self.an_events + [{
            "t0": r["t0"], "dur": dur / 60, **{k: r.get(k) for k in ("gap", "tank0", "tank1", "target0", "target1", "out", "biv_s")},
        }])[-AN_EVENTS:]

    def an_recent(self, now: datetime, hours: int = 24) -> list[dict]:
        since = now - timedelta(hours=hours)
        return [e for e in self.an_events if datetime.fromisoformat(e["t0"]) >= since]

    def an_stats(self, now: datetime, hours: int = 24) -> dict[str, Any]:
        """Souhrn ohřevů AN; on_diff / off_diff = o kolik se nádrž liší od vypočtené teploty při zapnutí / vypnutí."""
        ev = self.an_recent(now, hours)

        def med(vals) -> float | None:
            v = [x for x in vals if x is not None]
            return median(v) if v else None

        def diff(e: dict, i: str) -> float | None:
            t, g = e.get("tank" + i), e.get("target" + i)
            return None if t is None or g is None else t - g

        return {"n": len(ev), "run": med(e["dur"] for e in ev), "gap": med(e["gap"] for e in ev),
                "on_diff": med(diff(e, "0") for e in ev), "off_diff": med(diff(e, "1") for e in ev)}

    def advance(self, ts: datetime) -> None:
        self._advance(ts)
        r = self.an_run
        if r and r["off"] and (ts - datetime.fromisoformat(r["off"])).total_seconds() >= AN_MERGE_S:
            self._an_finish()

    def _advance(self, ts: datetime) -> None:
        if self.last is None or ts <= self.last:
            self.last = self.last or ts
            return
        if (ts - self.last).total_seconds() > MAX_GAP_S:
            self.last = ts
            self.an_on = self.an_run = self.an_prev_end = None
            return
        t = self.last
        while t < ts:
            lt = self.local(t)
            nxt = (lt.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)).astimezone(ts.tzinfo)
            end = min(ts, nxt)
            self._integrate(self.bucket(self.hkey(t)), (end - t).total_seconds())
            t = end
        self.last = ts

    def _integrate(self, b: dict, dt: float) -> None:
        if dt <= 0:
            return
        c = self.cur
        b["s"] += dt
        prof = b["prof"]
        prof[self.profile] = prof.get(self.profile, 0.0) + dt
        p = c.get("power")
        dhw = bool(c.get("dhw"))
        out = c.get("out")
        if p is not None and p > ON_PCT:
            b["comp_s"] += dt
            b["comp_pct_s"] += p * dt
            tw = (c.get("dhw_temp") or 45.0) + 5.0 if dhw else (c.get("tank") or 35.0)
            q = heat_kw(p, out if out is not None else 2.0) * dt / 3600
            e = el_kw(p, out if out is not None else 2.0, tw) * dt / 3600
            self.totals["q"] += q
            self.totals["e"] += e
            if dhw:
                b["dhw_s"] += dt
                b["q_d"] += q
                b["e_d"] += e
            else:
                b["heat_s"] += dt
                b["q_h"] += q
                b["e_h"] += e
        elp = c.get("el_power")
        if elp is not None:
            kw = elp / 1000.0 if elp > 50 else elp
            b["er_n"] += dt
            b["er_d" if dhw else "er_h"] += kw * dt / 3600
        if self.an_on is not None:
            b["an_n"] += dt
            if self.an_on:
                b["an_s"] += dt
                if self.an_run and (c.get("biv") or c.get("biv2")):
                    self.an_run["biv_s"] += dt
        if c.get("circ") or c.get("circ2"):
            b["circ_s"] += dt
        if c.get("pump"):
            b["pump_s"] += dt
        if c.get("biv") or c.get("biv2"):
            kw = self.biv_kw * (2 if c.get("biv2") else 1)
            e = kw * dt / 3600
            self.totals["e"] += e
            if dhw:
                b["biv_d_s"] += dt
                b["e_biv_d"] += e
            else:
                b["biv_h_s"] += dt
                b["e_biv_h"] += e
        h = c.get("house")
        sp = c.get("setpoint")
        if h is not None:
            b["house_sum"] += h * dt
            b["house_n"] += dt
            b["house_min"] = h if b["house_min"] is None else min(b["house_min"], h)
            b["house_max"] = h if b["house_max"] is None else max(b["house_max"], h)
            if sp is not None:
                b["sp_n"] += dt
                b["dev_sum"] += (h - sp) * dt
                if h < sp - BELOW_K:
                    b["below_s"] += dt
                if h > sp + OVER_K:
                    b["over_s"] += dt
        if out is not None:
            b["out_sum"] += out * dt
            b["out_n"] += dt
            b["dd"] += max(0.0, (sp if sp is not None else 22.0) - out) * dt / 86400
        tank = c.get("tank")
        if tank is not None:
            b["tank_sum"] += tank * dt
            b["tank_n"] += dt
            b["tank_min"] = tank if b["tank_min"] is None else min(b["tank_min"], tank)
            b["tank_max"] = tank if b["tank_max"] is None else max(b["tank_max"], tank)
        tg = c.get("target")
        if tg is not None and (c.get("korekce") or 0) > -9:      # při stání v bloku je vypočtená teplota snížená schválně
            b["target_sum"] += tg * dt
            b["target_n"] += dt
        k = c.get("korekce")
        if k is not None:
            b["kor_sum"] += k * dt
            b["kor_n"] += dt
        if c.get("night_active"):
            b["cap_s"] += dt

    def pause(self, now: datetime) -> None:
        """Přeruší měření (optimalizace byla vypnutá): čas od posledního údaje se nezapočítá."""
        self.last = now
        self.run = self.pump_t0 = self.dhw_end = None
        self.an_on = self.an_run = self.an_prev_end = None
        self.cur = {}

    # ------------------------------------------------------------ úklid
    def prune(self, now: datetime) -> None:
        limit = self.local(now - timedelta(days=KEEP_HOURS_DAYS)).strftime("%Y-%m-%d %H")
        for k in [k for k in self.hours if k < limit]:
            d = k[:10]
            self.days[d] = merge(self.days.get(d, new_bucket()), self.hours.pop(k))
        dlimit = self.local(now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
        for d in [d for d in self.days if d < dlimit]:
            del self.days[d]

    # ------------------------------------------------------------ dotazy
    def agg_hours(self, keys) -> dict:
        b = new_bucket()
        for k in keys:
            if k in self.hours:
                b = merge(b, self.hours[k])
        return b

    def hour_keys(self, start: datetime, end: datetime) -> list[str]:
        a, z = self.hkey(start), self.hkey(end)
        return sorted(k for k in self.hours if a <= k <= z)

    def window(self, start: datetime, end: datetime, pred: Callable[[str, dict], bool] | None = None) -> dict:
        keys = [k for k in self.hour_keys(start, end) if pred is None or pred(k, self.hours[k])]
        return self.agg_hours(keys)

    def idle_start(self, keys: list[str]) -> int:
        """Kolik hodin od začátku se v domě vyhřátém na požadovanou teplotu netopilo (ani ohřev AN, ani čerpadlo podlahy)."""
        n = 0
        for b in (self.hours[k] for k in keys):
            if b["an_s"] or b["pump_s"] or not b["sp_n"] or b["dev_sum"] < 0:
                break
            n += 1
        return n

    def last_hours(self, now: datetime, n: int) -> dict:
        return self.window(now - timedelta(hours=n - 1), now)

    def out_avg(self, now: datetime, hours: int = 24) -> float | None:
        b = self.last_hours(now, hours)
        v = _div(b["out_sum"], b["out_n"])
        return v if v is not None else self.cur.get("out")

    def by_out(self, now: datetime, days: int = 21) -> list[dict]:
        """Provoz podle AKTUÁLNÍ venkovní teploty (po 3 °C), z hodinových dat."""
        groups: dict[int, dict] = {}
        for k in self.hour_keys(now - timedelta(days=days), now):
            b = self.hours[k]
            o = _div(b["out_sum"], b["out_n"])
            if o is None or b["s"] < 1800:
                continue
            g = int(o // 3) * 3
            groups[g] = merge(groups.get(g, new_bucket()), b)
        out = []
        for g, b in sorted(groups.items()):
            s = summarize(b)
            if s["hours"] >= 3:
                out.append({"from": g, "to": g + 3, "hours": s["hours"], "an": s["an_per_day"], "an_run": s["an_run_avg"],
                            "an_frac": s["an_frac"], "e_h": s["e_h"] / s["hours"] * 24, "cop": s["cop_h"],
                            "target": s["target_mean"], "pump": s["pump_duty"]})
        return out

    def day_buckets(self) -> dict[str, dict]:
        out = {d: dict(b) for d, b in self.days.items()}
        for k, b in self.hours.items():
            d = k[:10]
            out[d] = merge(out[d], b) if d in out else merge(new_bucket(), b)
        return dict(sorted(out.items()))

    def profile_bucket(self, tag: str, start: datetime, end: datetime, share: float = 0.9) -> dict:
        """Hodiny, ve kterých byl aspoň z 90 % daný profil (pro srovnání zkouška / bez změny)."""
        return self.window(start, end, lambda k, b: self.in_profile(tag, k, b, share))

    def in_profile(self, tag: str, key: str, b: dict, share: float = 0.9) -> bool:
        if key in self.vent and not tag.startswith("dhw_"):      # ohřev TUV větrání neovlivní
            return False
        return b["s"] > 0 and b["prof"].get(tag, 0.0) >= share * b["s"]
