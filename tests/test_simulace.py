"""Simulace domu s podlahovým topením, nádrží 200 l a TČ; ověří měření i celé rozhodování optimalizace.

Model je zjednodušený (není to váš dům), slouží k ověření logiky: výchozí stav → test omezení výkonu →
test hystereze → ladění teploty vody, pojistky, ukládání a načtení stavu.
Spuštění: py -3 tests/test_simulace.py
"""
from __future__ import annotations

import importlib.util
import json
import math
import os
import sys
import types
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "custom_components", "tc_optimalizace")
pkg = types.ModuleType("tco")
pkg.__path__ = [PKG]
sys.modules["tco"] = pkg
for mod in ("const", "energy", "tracker", "optimizer"):
    spec = importlib.util.spec_from_file_location("tco." + mod, os.path.join(PKG, mod + ".py"))
    m = importlib.util.module_from_spec(spec)
    sys.modules["tco." + mod] = m
    spec.loader.exec_module(m)
from tco.energy import heat_kw  # noqa: E402
from tco.optimizer import Optimizer  # noqa: E402
from tco.tracker import Tracker, summarize  # noqa: E402

TZ = ZoneInfo("Europe/Prague")
DT = 60.0


class House:
    """Dům + podlaha + nádrž + TČ řízené jako PLC (zapne pod cílem −4 K, vypne nad +2 K)."""

    def __init__(self, ua=0.17, cold=0.0, swing=3.5, night_sem="window", night_delay=0, night_off="switch", dhw_auto=False, clock=0, plc_start=3.0, plc_stop=2.0) -> None:
        self.dhw_auto, self.clock, self.plc_start, self.plc_stop = dhw_auto, clock, plc_start, plc_stop
        self.dhw_on = True
        self.night_sem, self.night_delay, self.night_off = night_sem, night_delay, night_off
        self.n_active, self.n_arm, self.prev_min = False, None, None
        self.ua, self.cold, self.swing = ua, cold, swing
        self.th, self.tf, self.tt = 22.5, 26.0, 30.0
        self.on = False
        self.on_s = 0
        self.pct = 0.0
        self.pump = False
        self.pump_t = 0
        self.dhw = False
        self.biv = False
        self.low_s = 0
        self.korekce = 0
        self.night = False
        self.night_from, self.night_to = "22:00", "06:00"
        self.setpoint = 22.5
        self.w_hi, self.w_lo, self.o_lo, self.o_hi = 39.0, 26.0, -20.0, 17.0
        self.heat = True
        self.pump_on_t = 0
        self.dhw_t, self.dhw_set = 44.0, 44.0
        self.summer_temp, self.out_hist = 21.0, []

    def tout(self, t: datetime) -> float:
        h = t.astimezone(TZ).hour + t.minute / 60
        day = (t - START).total_seconds() / 86400
        return self.cold + 1.0 + 3.0 * math.sin(2 * math.pi * (h - 9) / 24) + self.swing * math.sin(2 * math.pi * day / 11)

    def target(self, to: float) -> float:
        o = min(self.o_hi, max(self.o_lo, to))
        base = self.w_hi + (self.w_lo - self.w_hi) * (o - self.o_lo) / (self.o_hi - self.o_lo)
        return round(base + self.korekce)

    def _night_update(self, t: datetime) -> None:
        """Možná chování PLC: window = stačí čas v rozmezí, edge = spustí se jen při průchodu časem OD;
        night_delay = zpoždění spuštění; night_off = "switch" (vypnutí přepínače ukončí) / "do" (jen čas DO)."""
        m = t.astimezone(TZ) + timedelta(minutes=self.clock)
        cur = m.hour * 60 + m.minute
        a = int(self.night_from[:2]) * 60 + int(self.night_from[3:])
        b = int(self.night_to[:2]) * 60 + int(self.night_to[3:])
        inwin = a <= cur < b if a < b else (cur >= a or cur < b)
        prev = self.prev_min if self.prev_min is not None else cur
        crossed = lambda x: (prev < x <= cur) if prev <= cur else (x > prev or x <= cur)  # noqa: E731
        self.prev_min = cur
        if self.n_active:
            if crossed(b) or (not self.night and self.night_off == "switch") or (self.night_sem == "window" and not inwin and self.night_off == "switch"):
                self.n_active, self.n_arm = False, None
            return
        start = self.night and (inwin if self.night_sem == "window" else crossed(a))
        if start and self.n_arm is None:
            self.n_arm = t + timedelta(minutes=self.night_delay)
        if self.n_arm is not None:
            if not self.night or (self.night_sem == "window" and not inwin):
                self.n_arm = None
            elif t >= self.n_arm:
                self.n_active, self.n_arm = True, None

    def night_active(self, t: datetime) -> bool:
        return self.n_active

    def step(self, t: datetime) -> None:
        self._night_update(t)
        to = self.tout(t)
        self.out_hist = (self.out_hist + [to])[-int(86400 / DT):]
        self.summer = sum(self.out_hist) / len(self.out_hist) > self.summer_temp
        tg = self.target(to)
        lt = t.astimezone(TZ)
        if self.dhw_auto:                        # TUV jako skutečné PLC: pod požadovanou −3,6 zapne, nad +1,5 vypne
            self.dhw = self.dhw_on and (self.dhw_t <= self.dhw_set - 3.6 or self.dhw and self.dhw_t < self.dhw_set + 1.5)
        else:
            self.dhw = lt.hour in (7, 13, 19) and lt.minute < 25
        # zásobník TUV: ohřev, odběr ráno a večer, ztráty (víc při cirkulaci 6–8 a 18–21 h)
        self.circ = 5 <= lt.hour < 20 if self.dhw_auto else lt.hour in (6, 7, 18, 19, 20)
        if self.dhw:
            self.dhw_t = min(self.dhw_set + 2, self.dhw_t + 0.35 * DT / 60)
        else:
            self.dhw_t -= (0.3 + ((1.0 if self.dhw_auto else 0.6) if self.circ else 0.0)) * DT / 3600
            if lt.hour in (6, 18) and lt.minute >= 50:
                self.dhw_t -= (0.35 if self.dhw_auto else 0.6) * DT / 60
        cap = 50 if self.night_active(t) else 100
        if self.dhw:
            self.on, self.pct, self.was_dhw = True, float(cap), True
        else:
            if getattr(self, "was_dhw", False):
                self.on, self.was_dhw = False, False
            if self.summer:
                self.on = False
            elif not self.on and self.tt < tg - 1 - self.plc_start:
                self.on, self.on_s = True, 0
            elif self.on and self.tt > tg + self.plc_stop:
                self.on = False
            if self.on:
                self.on_s += DT
                want = 100.0 if self.on_s < 240 else max(80.0, min(100.0, 80 + 10 * (tg + 2 - self.tt)))
                self.pct = min(want, cap)
            else:
                self.pct = 0.0
        q = 0.0 if self.dhw else heat_kw(self.pct, to)
        # elektrokotel, když nádrž dlouho nestíhá
        self.low_s = self.low_s + DT if self.tt < tg - 8 else 0
        self.biv = self.low_s > 1800 or (self.biv and self.tt < tg)
        q += 3.0 if self.biv and not self.dhw else 0.0
        # čerpadlo podlahy (jako skutečné PLC): pod požadovanou běží, nad ní stojí,
        # na požadované běží ~26 min a 3 min stojí; vypínač Topení ho vypne úplně
        ths = round(self.th, 1)
        self.pump_t += DT
        was = self.pump
        if not self.heat or self.summer:
            self.pump = False
        elif ths < self.setpoint:
            self.pump = True
        elif ths > self.setpoint:
            self.pump = False
        else:
            self.pump = (self.pump_t % 1740) < 1560
        if self.pump and not was:
            self.pump_on_t += 1
        qf = 0.9 * (self.tt - self.tf) if self.pump else 0.0
        sun = max(0.0, 0.8 * math.sin(math.pi * (lt.hour + lt.minute / 60 - 8) / 8)) if 8 <= lt.hour < 16 else 0.0
        self.tt += (q - qf) * DT / 3600 / 0.08   # efektivní objem nádrže (čidlo nahoře, vrstvení)
        self.tf += (qf - 1.6 * (self.tf - self.th)) * DT / 3600 / 25.0
        self.th += (1.6 * (self.tf - self.th) + sun + 0.3 - self.ua * (self.th - to)) * DT / 3600 / 8.0

    def readings(self, t: datetime) -> dict:
        to = self.tout(t)
        return {
            "power": round(self.pct), "pump": self.pump, "dhw": self.dhw, "biv": self.biv, "biv2": False,
            "tank": round(self.tt, 1), "house": round(self.th, 1), "out": round(to, 1),
            "setpoint": self.setpoint, "target": float(self.target(to)), "dhw_temp": round(self.dhw_t, 1),
            "dhw_set": self.dhw_set, "circ": self.circ, "summer_active": self.summer, "summer_temp": self.summer_temp,
            "night_active": self.night_active(t), "korekce": float(self.korekce), "night": self.night,
            "night_from": self.night_from, "night_to": self.night_to,
            "w_hi": self.w_hi, "w_lo": self.w_lo, "o_lo": self.o_lo, "o_hi": self.o_hi, "heat": self.heat,
            "plc_time": (t.astimezone(TZ) + timedelta(minutes=self.clock)).strftime("%H:%M"),
            **({"dhw_on": self.dhw_on} if self.dhw_auto else {}),
        }

    def apply(self, d: dict) -> int:
        n = 0
        if d.get("korekce") is not None and d["korekce"] != self.korekce:
            self.korekce, n = int(d["korekce"]), n + 1
        for k in ("night", "night_from", "night_to", "w_hi", "w_lo", "o_lo", "o_hi", "heat", "summer_temp", "dhw_on"):
            if k in d and d[k] is not None and getattr(self, k) != d[k]:
                setattr(self, k, d[k])
                n += 1
        return n


START = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)


def run(days: int, mode: str, house: House, approve_all: bool = False, cfg: dict | None = None,
        reload_at: int | None = None, on_day=None) -> tuple[Optimizer, Tracker, House, dict]:
    tr = Tracker(TZ)
    opt = Optimizer({"mode": mode, **(cfg or {})}, TZ)
    t = START
    last: dict = {}
    stats = {"writes": 0}
    for i in range(int(days * 86400 / DT)):
        house.step(t)
        vals = house.readings(t)
        for k, v in vals.items():
            if last.get(k) != v:
                tr.set(t, k, v)
        last = vals
        tr.advance(t)
        d = opt.tick(t, tr, vals)
        if d:
            w = house.apply(d)
            stats["writes"] += w
            for _ in range(w):
                opt.note_write(t)
        if opt.st["restore"] and d is not None and house.apply(d) == 0:
            opt.restored()
        if approve_all and opt.st["pending"]:
            opt.approve(t)
        if i % 360 == 0:
            tr.prune(t)
        if reload_at is not None and i == int(reload_at * 86400 / DT):
            # uložení a načtení stavu (restart HA)
            blob = json.loads(json.dumps({"tracker": tr.to_dict(), "opt": opt.to_dict()}))
            tr = Tracker(TZ)
            tr.load(blob["tracker"])
            opt2 = Optimizer({"mode": mode, **(cfg or {})}, TZ)
            opt2.load(blob["opt"])
            opt = opt2
        if on_day and i % 1440 == 0:
            on_day(i // 1440, opt, house, t)
        t += timedelta(seconds=DT)
    return opt, tr, house, stats


def day_table(tr: Tracker) -> None:
    for d, b in tr.day_buckets().items():
        s = summarize(b)
        print(f"  {d}  starty {s['starts_h']:3d}+{s['starts_d']}  běh {s['run_h_avg'] or 0:5.1f} min  "
              f"čerp {(s['pump_duty'] or 0) * 100:3.0f} %  dům {s['house_mean'] or 0:5.2f}  venku {s['out_mean'] or 0:5.1f}  "
              f"kWh {s['e_tot']:5.1f}  kWh/°Cd {s['e_per_dd'] or 0:.3f}  kor {s['kor_mean'] or 0:+.1f}  omez {s['cap_frac'] * 100:3.0f} %")


def test_an() -> None:
    """Ohřev AN: pomocník i výpočet bez něj, přechod na TUV, krátké přerušení, výpadek dat, starší data."""
    def play(helper: bool, steps) -> Tracker:
        tr, last = Tracker(TZ), {}
        for m, st in steps:
            t = START + timedelta(minutes=m)
            tr.advance(t)
            for k, v in st.items():
                tr.set(t, k, v)
            last.update(st)
            if helper:                           # šablona z HA: při výpadku hlásí vypnuto
                tr.set(t, "an", not last.get("dhw") and ((last.get("power") or 0) > 0 or bool(last.get("biv"))))
        return tr

    base = [(0, {"power": 0, "dhw": False, "biv": False, "tank": 27.0, "target": 30.0, "out": 5.0}), (5, {})]
    for helper in (True, False):
        # dva ohřevy po 6 min s pauzou 11 min; druhý přejde bez zastavení kompresoru do TUV
        tr = play(helper, base + [(10, {"power": 100}), (16, {"tank": 31.5, "power": 0}), (20, {}), (27, {"tank": 27.0, "power": 100}),
                                  (33, {"dhw": True}), (45, {}), (58, {"power": 0, "dhw": False}), (65, {})])
        s = summarize(tr.window(START, START + timedelta(hours=2)))
        assert s["an_starts"] == 2 and abs(s["an_h"] * 60 - 12) < 0.01 and abs(s["an_run_avg"] - 6) < 0.01, s
        assert s["tuv_starts"] == 1 and s["starts_h"] == 1, s     # běh AN → TUV: ohřev AN i TUV, start TČ jen TUV
        st = tr.an_stats(START + timedelta(minutes=65))
        assert st["gap"] == 11 and st["on_diff"] == -3 and tr.an_events[0]["tank1"] - 30 == 1.5, (st, tr.an_events)
        # jen elektrokotel = také ohřev AN
        tr = play(helper, base + [(10, {"biv": True}), (20, {"biv": False}), (25, {})])
        assert len(tr.an_events) == 1 and tr.an_events[0]["biv_s"] == 600, tr.an_events
        # přestávka pod minutu ohřev nerozdělí
        tr = play(helper, base + [(10, {"power": 100}), (14, {"power": 0}), (14.5, {"power": 80}), (20, {"power": 0}), (22, {})])
        assert [e["dur"] for e in tr.an_events] == [10], tr.an_events
        # výpadek dat uprostřed ohřevu nevyrobí falešné ohřevy
        tr = play(helper, base + [(10, {"power": 100}), (13, {"power": None}), (18, {"power": 100}), (22, {"power": 0}), (25, {})])
        assert tr.an_events == [], tr.an_events
        # dlouhá mezera (HA neběžel) a uložení uprostřed ohřevu
        tr = play(helper, base + [(10, {"power": 100}), (12, {})])
        t2 = Tracker(TZ)
        t2.load(json.loads(json.dumps(tr.to_dict())))
        t2.set(START + timedelta(minutes=16), "an" if helper else "power", False if helper else 0)
        t2.advance(START + timedelta(minutes=18))
        assert [e["dur"] for e in t2.an_events] == [6], t2.an_events
        tr.advance(START + timedelta(hours=3))
        assert tr.an_run is None and tr.an_on is None and tr.an_events == []
    # pomocník hlásí ohřev i při běhu čerpadla: nesmí se započítat a uložené slité ohřevy se opraví
    tr = play(False, base + [(9, {"an": True}), (10, {"power": 100}), (16, {"power": 0}), (20, {}), (27, {"power": 100}), (33, {"power": 0}), (45, {})])
    assert [e["dur"] for e in tr.an_events] == [6, 6], tr.an_events
    d = json.loads(json.dumps(tr.to_dict()))
    k, h = next((k, h) for k, h in d["hours"].items() if h["heat_s"])
    h.update(an_starts=1, an_s=2400.0, an_run_s=2400.0)
    t4 = Tracker(TZ)
    t4.load(d)
    assert t4.hours[k]["an_starts"] == 2 and t4.hours[k]["an_s"] == 720 and t4.an_events == [], t4.hours[k]
    # rychlost ohřevu nádrže se u starších dat doplní z uložených ohřevů
    d = json.loads(json.dumps(play(False, base + [(10, {"power": 100}), (16, {"tank": 30.0, "power": 0}), (20, {})]).to_dict()))
    for h in d["hours"].values():
        assert h.pop("an_rise") == 3 and h.pop("an_rise_s") == 360, h
    t5 = Tracker(TZ)
    t5.load(d)
    assert summarize(next(iter(t5.hours.values())))["an_rate"] == 0.5, t5.hours
    # data z verze bez ohřevu AN se doplní z běhů kompresoru
    old = tr.to_dict()
    old.pop("an")
    b = {k: v for k, v in summarize_src().items() if not k.startswith("an_")}
    t3 = Tracker(TZ)
    t3.load({**old, "hours": {"2026-12-01 01": b}})
    s = summarize(t3.hours["2026-12-01 01"])
    assert s["an_starts"] == 3 and s["an_per_day"] == 72 and s["an_run_avg"] == 6, s
    print("[0] Ohřev AN: pomocník, výpočet, TUV, výpadek, starší data  OK")


def summarize_src() -> dict:
    from tco.tracker import new_bucket
    return {**new_bucket(), "s": 3600.0, "heat_s": 1080.0, "starts_h": 3, "run_h_s": 1080.0}


def test_dhw_clock() -> None:
    """Méně časté ohřevy TUV (požadovaná teplota se nemění, legionela se neblokuje), hodiny PLC o hodinu napřed,
    hlavní vypínač a zálohy."""
    cfg = {"baseline_days": 2}
    holds = []

    def legio(day, opt, house, t):
        if day == 1:
            opt.st["dhw"]["legio"] = ["2026-12-02"]              # středa
            for k in ("cap", "hyst", "pump"):
                opt.st["levers"][k]["status"] = "not_needed"
            opt.st["resp"]["status"] = "skipped"
    opt, tr, h, st = run(24, "auto", House(dhw_auto=True, clock=60, night_sem="edge"), cfg=cfg, on_day=legio)
    s = next(x for x in opt.st["steps"] if x["key"] == "dhw")
    print(f"[9] TUV: {s['title']}: {s['ref']['tuv']:.1f} → {s['m']['tuv']:.1f} ohřevů denně, {s['res']['reason']} → {s['note']}")
    # skutečný účinek při trvalém zapnutí je v simulaci −12 % ohřevů (5,0 → 4,4); zkouška ho musí naměřit aspoň přibližně
    assert 0.78 <= s["m"]["tuv"] / s["ref"]["tuv"] <= 0.98 and h.dhw_set == 44.0
    assert abs(s["ref"]["tuv"] - 5.0) < 0.4, s["ref"]["tuv"]
    assert opt.st["dhwc"]["n"] >= 3 and opt.st["levers"]["dhw"]["status"] in ("accepted", "rejected"), opt.st["levers"]["dhw"]
    from tco.dhw import legio_weekdays
    assert legio_weekdays(opt.st["dhw"]) == {2}
    # hodiny PLC o hodinu napřed: noční režim spouštěný časem OD se musí trefit
    opt, tr, h, st = run(9, "auto", House(clock=60, night_sem="edge", night_delay=5, plc_start=2.0, plc_stop=1.3), cfg=cfg)
    from tco import dyn
    assert dyn.clock_offset(opt.st["dyn"]) == 60
    assert opt.st["night"]["method"] == "edge" and opt.st["night"]["delay"] <= 10, opt.st["night"]
    # vypnutí uprostřed zkoušky: dočasné zásahy se vrátí, dál se nic neměří ani nemění
    state = {}

    def off(day, opt, house, t):
        if day == 6:
            assert opt.st["exp"], opt.st["phase"]
            opt.set_enabled(False, t, 1.0)
        if day == 7:
            state.update(kor=house.korekce, night=house.night, heat=house.heat, log=len(opt.st["log"]))
            house.korekce = 3                                    # ruční změna při vypnuté optimalizaci zůstane
        if day == 9:
            assert house.korekce == 3 and len(opt.st["log"]) == state["log"]
            opt.set_enabled(True, t)
    opt, tr, h, st = run(12, "auto", House(plc_start=2.0, plc_stop=1.3), cfg=cfg, on_day=off)
    assert state["kor"] == 0 and not state["night"] and state["heat"], state
    assert opt.st["enabled"] and opt.st["exp"], "po zapnutí se má zkoušet dál"
    # záloha a obnovení
    now = START + timedelta(days=12)
    opt.st["levers"]["hyst"].update(value=2, status="accepted")
    b = opt.add_backup(now, "Test", {"number.tc_ekv_korekce": {"v": 1.0, "name": "K", "unit": "°C"}, "switch.tc_provoz": {"v": True, "name": "P", "unit": ""}})
    opt.st["levers"]["hyst"].update(value=4)
    opt.st["cfit"]["pts"] = [37, 25, -20, 17]
    json.dumps(opt.to_dict())
    assert opt.restore_backup(b["id"], now, ("tc_provoz",)) and opt.mode == "measure"
    assert opt.st["job"]["vals"] == {"number.tc_ekv_korekce": 1.0} and opt.st["levers"]["hyst"]["value"] == 2
    assert opt.st["cfit"]["pts"] is None and not opt.st["exp"]
    assert not opt.restore_backup(999, now) and opt.delete_backup(b["id"], now) is True
    print("[9] Hodiny PLC, vypínač a zálohy  OK")


def test_score() -> None:
    """Teplo půjčené z podlahy nesmí vypadat jako úspora; opakovaný chlad vrátí přijatou úpravu."""
    from tco import score
    ref = {"dd": 18.0, "e_h": 16.0, "e_d": 5.0, "cop": 4.0, "an": 50.0, "tuv": 4.0, "starts": 54.0, "pump": 30.0,
           "below": 0.0, "dev": 0.0, "biv": 0.0}
    r = score.evaluate({**ref, "e_h": 14.4, "an": 45.0, "starts": 48.6}, ref, "hyst")   # o 10 % míň tepla, jinak stejné
    assert abs(r["changes"]["e"]) < 0.001 and abs(r["changes"]["an"]) < 0.001 and not r["accept"], r
    r = score.evaluate({**ref, "e_h": 10.0, "cop": 4.2, "an": 20.0, "starts": 24.0}, ref, "hyst")
    assert r["short"] and not r["accept"], r
    r = score.evaluate({**ref, "cop": 4.0, "an": 25.0, "starts": 27.0}, ref, "hyst")
    assert r["accept"] and abs(r["gain"] - 0.10) < 0.001, r
    # ohřevů AN ubylo, ale startů kompresoru ne → bez bodů
    r = score.evaluate({**ref, "an": 25.0}, ref, "hyst")
    assert not r["accept"] and abs(r["gain"]) < 0.001, r
    # omezený výkon: TČ hlásí polovinu, teplo je ale stejné → žádná falešná úspora ani „málo tepla“
    full, half = {**ref, "cap": 0.0}, {**ref, "cap": 1.0, "e_h": 8.0, "an": 40.0, "starts": 43.2}
    r = score.evaluate(half, full, "cap")
    assert not r["short"] and abs(r["changes"]["e"]) < 0.001 and abs(r["changes"]["an"] + 0.2) < 0.001 and r["accept"], r
    assert abs(score.changes(half, full)["e"]) < 0.001
    r = score.evaluate({**half, "real": True}, {**full, "real": True}, "cap")      # s elektroměrem se teplo počítá dál
    assert r["short"], r
    # rychlost ohřevu nádrže pozná, jestli tepla opravdu ubylo
    full.update(pct=100.0, rate=0.6)
    r = score.evaluate({**half, "pct": 50.0, "rate": 0.57}, full, "cap")
    assert not r["short"] and abs(score.heat_ratio({**half, "pct": 50.0, "rate": 0.57}, full) - 0.95) < 0.001, r
    assert score.evaluate({**half, "pct": 50.0, "rate": 0.25}, full, "cap")["short"]
    # tepleji: topení startuje úměrně méně, TUV stejně → žádná změna
    a = {**ref, "dd": 20.0, "starts_h": 10.0, "starts_d": 4.0, "starts": 14.0}
    b = {**ref, "dd": 16.0, "starts_h": 8.0, "starts_d": 4.0, "starts": 12.0}
    assert abs(score.changes(b, a)["starts"]) < 1e-9
    opt = Optimizer({"mode": "auto"}, TZ)
    opt.st["phase"], opt.st["kept"] = "curve", ["hyst"]
    opt.st["levers"]["hyst"].update(value=2, status="accepted")
    for h in (0, 20):
        opt._trip(START + timedelta(hours=h), "test", False, 3.0)
    assert opt.st["levers"]["hyst"]["value"] == 1 and ["hyst", 2] in opt.st["failed"], opt.st["levers"]["hyst"]
    # stav ze starší verze se načte
    old = Optimizer({"mode": "suggest"}, TZ)
    d = json.loads(json.dumps(old.to_dict()))
    for k in ("enabled", "backups", "steps", "round", "dyn", "resp", "dhwc", "trips", "kept", "failed", "cap_slow"):
        d["st"].pop(k, None)
    for v in d["st"]["levers"].values():
        v.pop("value"), v.pop("trial")
    old.load(d)
    assert old.st["enabled"] and old.st["levers"]["hyst"]["value"] == 0
    # počty startů podle venkovní teploty: +8 % na °C, jiné nastavení v druhé skupině sklon nezmění
    from tco.tracker import new_bucket

    def wday(out: float, n: float) -> dict:
        return {**new_bucket(), "s": 86400.0, "out_n": 86400.0, "out_sum": out * 86400, "an_starts": n, "starts_h": n}
    line = lambda o: 40 * (1 + 0.08 * (o - 3))  # noqa: E731
    wx = score.weather([[wday(o, line(o)) for o in (0, 1, 2, 4, 5, 6)], [wday(o, 0.5 * line(o)) for o in (1, 5)]])
    assert abs(wx["an"] - 0.08) < 0.002 and wx["pump"] is None, wx
    assert score.weather([[wday(3, 40)] * 9])["an"] is None and score.weather([])["an"] is None
    a, b = {**ref, "out": 1.0, "dd": 21.5, "an": line(1)}, {**ref, "out": 5.0, "dd": 17.5, "an": line(5)}
    assert abs(score.changes(b, a, wx=wx)["an"]) < 0.02 < 0.5 < score.changes(b, a)["an"], score.changes(b, a, wx=wx)
    # zkouška topení: den jen z večera a stání na začátku dne z tepla předchozího dne se nepočítají, stání během dne ano
    tr, opt2 = Tracker(TZ), Optimizer({}, TZ)
    t0 = datetime(2026, 12, 1, 0, 0, tzinfo=TZ)
    opt2.st["exp"] = {"lever": "cap", "value": 1, "start": t0.isoformat(), "date": "2026-12-01"}
    for h in range(96):
        t, idle = t0 + timedelta(hours=h), 48 <= h < 54 or 80 <= h < 86
        if h < 17:
            continue
        tr.hours[tr.hkey(t)] = {**new_bucket(), "s": 3600.0, "prof": {f"cap_{'ctrl' if h // 24 % 2 else 'test'}": 3600.0}, "sp_n": 3600.0,
                                "dev_sum": 360.0, "an_s": 0.0 if idle else 900.0, "pump_s": 0.0 if idle else 1800.0}
    got = {a: {d: b["s"] / 3600 for d, b in x.items()} for a, x in opt2._exp_days(t0 + timedelta(hours=95), tr, t0, "cap").items()}
    assert got == {"test": {"2026-12-03": 18.0}, "ctrl": {"2026-12-02": 24.0, "2026-12-04": 24.0}}, got
    print("[10] Skóre, půjčené teplo, návrat úpravy, starší stav  OK")


def test_writes() -> None:
    """Přehled zápisů: počet platí jen pro dnešek, rozdělaný zápis po restartu nemá výsledek."""
    opt = Optimizer({"mode": "auto"}, TZ)
    rec = opt.note_write(START, {"eid": "number.x", "name": "X", "unit": "", "from": 1.0, "to": 2.0, "why": "test"})
    rec["ok"] = True
    opt.note_write(START, {"eid": "number.y", "name": "Y", "unit": "", "from": 1.0, "to": 2.0, "why": "test"})
    assert opt.writes_today(START)["n"] == 2 and opt.writes_today(START + timedelta(days=1))["n"] == 0
    new = Optimizer({"mode": "auto"}, TZ)
    new.load(json.loads(json.dumps(opt.to_dict())))
    assert [w["ok"] for w in new.st["writelog"]] == [True, "unknown"]
    old = opt.to_dict()
    del old["st"]["writelog"]                        # data z verze 0.5.0
    new.load(json.loads(json.dumps(old)))
    assert new.st["writelog"] == [] and new.writes_today(START)["n"] == 2
    print("[11] Přehled zápisů do PLC  OK")


def test_dyn_overlap() -> None:
    """Podlaha se zastaví dřív, než se dům vrátí na teplotu z minula: nové stání se nesmí ztratit."""
    from tco import dyn
    opt = Optimizer({"mode": "auto"}, TZ)
    d = opt.st["dyn"]

    def house(m: int) -> float:
        return 22.7 - 0.1 * (m > 450) if m < 828 else 22.6 - 0.1 * (m > 1000) - 0.1 * (m > 1060) + 0.1 * (m > 1300)
    # stojí 1–468, topí, krátce stojí 600–620, topí, měření 828–1128, zase topí
    for m in range(1400):
        t = START + timedelta(minutes=m)
        dyn.observe(d, t, TZ, {"pump": m < 1 or 468 <= m < 600 or 620 <= m < 828 or m >= 1128, "house": round(house(m), 1), "out": 2.0}, False, None)
        if m == 1000:
            assert opt.dyn_rows(t)[0]["live"] and opt.dyn_rows(t)[0]["on"] is None
    c = d["cur"]
    assert len(d["events"]) == 1 and c and c["t0"] == (START + timedelta(minutes=828)).isoformat(), (d["events"], c)
    assert (c["d1"], c["d2"]) == (173, 233) and c["r1"] == 173 and d["nxt"] is None, c
    opt.st["resp"].update(status="done", t0=c["t0"], on=c["on"])
    rows = opt.dyn_rows(START + timedelta(minutes=1400))
    assert [r["resp"] for r in rows] == [True, False] and rows[0]["live"], rows
    opt.dyn_mark(c["t0"], True, START + timedelta(minutes=1400))      # vyřadit jde i nedokončené
    assert c["bad"] == "user" and opt.st["resp"]["again"] == "ask"
    # hotové měření, které v tabulce chybí (zápis ze starší verze), se podle času větrání zopakuje taky
    d.update(cur=None, events=[])
    opt.st["resp"].update(status="done", again=None)
    opt.vent(START + timedelta(minutes=1400), 7)
    assert opt.st["resp"]["again"] == "ask" and "ovlivnilo větrání" in opt.st["resp"]["why"], opt.st["resp"]
    print("[odezva] navazující stání podlahy se zapíše  OK")


def test_block() -> None:
    """Topení v blocích: méně ohřevů AN bez vyšší spotřeby a chladu, po bloku se vše vrátí, vypnutí a přechod ze starší verze."""
    from tco import insight, score
    res, off = {}, {}
    for v in (0, 1):
        seen = {"n": 0, "bad": 0}

        def day(d, opt, house, t, v=v):
            if d == 0:
                opt.st["phase"], opt.st["originals"] = "hold", None
                opt.st["resp"]["status"] = "done"
                opt.st["levers"]["block"].update(status="accepted" if v else "rejected", value=v)
                opt.st["pump"]["bt"] = {"d1": 450, "r1": 240}
                step = house.step

                def watch(t2):
                    step(t2)
                    if house.korekce == -10:
                        seen["n"] += 1
                        seen["bad"] += house.heat        # snížená korekce jen když podlaha stojí
                house.step = watch
        opt, tr, h, _ = run(10, "auto", House(), on_day=day)
        now = START + timedelta(days=10)
        res[v] = score.metrics(summarize(tr.window(START + timedelta(days=2), now)))
        off[v] = seen
        assert len(insight.findings(tr, now, h.readings(now), opt.st["dyn"])) >= 4
        assert insight.findings(Tracker(TZ), now, {}, Optimizer({}, TZ).st["dyn"]), "bez dat nesmí spadnout"
    a, b = res[0], res[1]
    print(f"[bloky] ohřevy AN {a['an']:.1f} → {b['an']:.1f}, spotřeba {a['e_h']:.1f} → {b['e_h']:.1f} kWh, dům {a['dev']:+.2f} → {b['dev']:+.2f}")
    assert b["an"] < 0.75 * a["an"] and b["e_h"] / b["dd"] <= 1.02 * a["e_h"] / a["dd"], (a, b)
    assert b["dev"] > a["dev"] - 0.1 and b["below"] < 0.03, (a, b)
    assert off[0]["n"] == 0 and off[1]["n"] > 100 and off[1]["bad"] <= 60, off
    # vypnutí uprostřed bloku: topení i korekce zpět
    t = now
    opt.st["pump"].update(pause=t.isoformat(), owned=True, block=1)
    assert opt.blocking(t) and "Topení v blocích" in opt.why("korekce", -10, t)
    h.heat, h.korekce = False, -10
    assert opt.settled(h.readings(t), 0.0)["korekce"] == 0
    opt.set_enabled(False, t, 0.0)
    d = opt.tick(t, tr, h.readings(t))
    assert d["heat"] is True and d["korekce"] == 0 and not opt.blocking(t), d
    # starší verze s nalezeným nejlepším nastavením bloky ještě vyzkouší
    old = opt.to_dict()
    old["st"]["levers"].pop("block")
    old["st"].update(phase="curve", best={"t": t.isoformat(), "round": 1, "config": {}})
    new = Optimizer({}, TZ)
    new.load(json.loads(json.dumps(old)))
    assert new.st["phase"] == "levers" and not new.st["best"] and new.st["levers"]["block"]["status"] == "untested"
    assert len(new.plan(t, tr)) == 6


def test_watch() -> None:
    """Po nalezení nejlepšího nastavení se topí podle něj dál; hledá se znovu, jen když se provoz opravdu zhorší."""
    from tco.tracker import new_bucket

    def play(worse_e: float, worse_an: float, colder: float = 0.0, warm: float = 0.0, days: int = 20) -> tuple:
        opt, tr = Optimizer({"mode": "auto"}, TZ), Tracker(TZ)
        opt.st.update(phase="curve", best={"t": START.isoformat(), "round": 2, "config": {}})
        opt.st["levers"]["block"].update(status="accepted", value=1)
        opt.st["curve"] = {"x": {"state": "found", "base": -1, "low": -1, "since": START.isoformat()}}
        for i in range(1, days + 1):
            t, late = START + timedelta(days=i), i >= 10
            out = 1.0 + (i * 7 % 5) * 0.6 + (warm if late else 0.0)
            dd, noise = 22.0 - out, 1 + 0.03 * ((i * 3 % 5) - 2)
            tr.days[t.strftime("%Y-%m-%d")] = {
                **new_bucket(), "s": 86400.0, "heat_s": 30000.0, "e_h": dd * noise * (1 + worse_e * late), "q_h": 3.6 * dd * noise,
                "an_n": 86400.0, "an_starts": round(dd * 0.4 * noise * (1 + worse_an * late)), "an_run_s": 9000.0, "e_d": 3.0 + i % 3,
                "tuv_starts": 2, "dd": dd, "out_sum": out * 86400, "out_n": 86400.0, "sp_n": 86400.0,
                "dev_sum": -colder * late * 86400, "prof": {"curve": 86400.0}}
            if opt._watch(t + timedelta(days=1, hours=1), tr):
                return i, opt
        return None, opt
    ok, opt = play(0.0, 0.0)
    assert ok is None and opt.st["best"] and opt.st["watch"]["res"]["ok"], opt.st["watch"]
    assert "V pořádku" in opt._watch_text() and opt._value("block", START) == 1, "nejlepší nastavení se má dál používat"
    assert play(0.0, 0.0, warm=2.0)[0] is None, "jiné počasí není zhoršení"
    assert play(0.0, 0.0, warm=9.0)[1].st["watch"]["res"]["ok"] is False, "jiné počasí se neporovnává"
    for a in ((0.2, 0.0), (0.0, 0.8), (0.0, 0.0, 0.4)):
        n, opt = play(*a)
        assert n and 12 <= n <= 18, (a, n, opt.st["watch"])
        assert opt.st["phase"] == "levers" and not opt.st["best"] and opt.st["curve"]["x"]["recheck"], opt.st["phase"]
        assert "zhoršil" in opt.st["log"][-1]["msg"] and opt._value("block", START) == 1, opt.st["log"][-1]
        print("[hlídání]", a, "den", n, opt.st["log"][-1]["msg"])


def test_vent() -> None:
    _vent(False)


def test_vent_auto() -> None:
    _vent(True)


def _vent(auto: bool) -> None:
    """Větrání: měření odezvy se vyřadí a zopakuje, ovlivněné hodiny nejdou do zkoušek, pojistka nemění křivku."""
    from tco import dyn
    seen: dict = {"aired": None, "stages": []}
    house = House()
    orig = house.step

    def step(t):
        orig(t)
        r = seen["opt"].st["resp"] if seen.get("opt") else {}
        if r.get("stage") == "off" and not seen["aired"] and t - datetime.fromisoformat(r["t0"]) > timedelta(minutes=60):
            seen["aired"] = t
            if not auto:
                house.th -= 0.9
                seen["opt"].vent(t, 0)
                assert r["bad"]
        if auto and seen["aired"] and t - seen["aired"] < timedelta(minutes=30):
            house.th -= 0.9 * DT / 1800                      # půl hodiny otevřená okna
        if seen["aired"] and t - seen["aired"] == timedelta(minutes=20 if auto else 1):
            assert house.heat, "po větrání se topení hned zapne"
    house.step = step
    old_init = Optimizer.__init__

    def init(self, *a, **k):
        old_init(self, *a, **k)
        seen["opt"] = self
    Optimizer.__init__ = init
    try:
        opt, tr, h, _ = run(12, "auto", house)
    finally:
        Optimizer.__init__ = old_init
    msgs = [e["msg"] for e in opt.st["log"]]
    print("[větrání]", *msgs, sep="\n    ")
    assert seen["aired"] and any("neplatí, navrhne se znovu" in m for m in msgs)
    assert any("Změřit odezvu domu znovu" in m and "přerušilo větrání" in m for m in msgs), "u opakování má být důvod"
    assert len(opt.st["vents"]) == 1 and bool(opt.st["vnote"]) == auto, (opt.st["vents"], opt.st["vnote"])
    assert not any("teplota vody v pásmu" in m for m in msgs), "kvůli větrání se křivka nezvedá"
    r, evs = opt.st["resp"], opt.st["dyn"]["events"]
    assert r["status"] == "done" and datetime.fromisoformat(r["t0"]) > seen["aired"] + timedelta(hours=6), r
    assert any(e.get("bad") == opt.st["vents"][0] for e in evs), evs
    # zpětné vyřazení hotového měření: nabídne se znovu; vrácení návrh zase stáhne
    now = START + timedelta(days=12)
    ev = next(e for e in evs if opt._resp_event(e))
    n = dyn.stats(opt.st["dyn"])["n"]
    opt.dyn_mark(ev["t0"], True, now)
    assert r["status"] == "untested" and r["again"] == "ask" and dyn.stats(opt.st["dyn"])["n"] == n - 1
    opt.dyn_mark(ev["t0"], False, now)
    assert r["status"] == "done" and dyn.stats(opt.st["dyn"])["n"] == n
    # větrání zadané zpětně a jeho zrušení
    e = opt.st["exp"]
    assert e, "po odezvě má běžet zkouška"
    tags = [f"{e['lever']}_{a}" for a in ("test", "ctrl")]
    hours = lambda: sum(tr.profile_bucket(x, START, now)["s"] for x in tags) / 3600  # noqa: E731
    h0 = hours()
    v0 = list(opt.st["vents"])
    opt.vent(now, 9)
    tr.vent = opt.vent_hours(tr)
    assert h0 - 7 <= hours() < h0 - 4, (h0, hours())
    opt.unvent(next(v for v in opt.st["vents"] if v not in v0), now)
    tr.vent = opt.vent_hours(tr)
    assert hours() == h0
    # ruční zopakování: v Navrhovat zahodí čekající návrh zkoušky a po schválení se už neptá
    opt.resp_again(now)
    assert r["status"] == "untested" and r["again"] == "go"
    # opakování i ve fázi ladění křivky
    opt._cancel(now)
    opt.st["phase"] = "curve"
    v = h.readings(now)
    opt._strategy(now, tr, {**v, "heat": True, "summer_active": False}, 3.0)
    assert opt.st["resp"]["status"] == "running" and opt.st["phase"] == "curve", opt.st["resp"]
    # jedna chybná hodnota čidla ani pomalé chladnutí větrání není
    o2 = Optimizer({"mode": "auto"}, TZ)
    for i in range(600):
        o2._vent_detect(START + timedelta(minutes=i), {"house": 0.0 if i == 100 else 21.0 if i in (200, 201) else round(22.5 - i / 600, 1)})
    assert not o2.st["vents"], o2.st["vnote"]
    json.dumps(opt.to_dict())
    print("[větrání]", "samo" if auto else "ručně", "OK")


def test_baseline_untouched() -> None:
    """Při měření výchozího stavu se nic nezapisuje a ruční změna platí jako nové původní nastavení."""
    def manual(day, opt, house, t):
        if day == 1:
            house.korekce, house.night, house.w_hi = 2, True, 41.0
    opt, tr, h, st = run(3, "auto", House(), on_day=manual)
    assert opt.st["phase"] == "baseline" and st["writes"] == 0, (opt.st["phase"], st)
    assert h.korekce == 2 and h.night and opt.st["originals"]["korekce"] == 2 and opt.st["originals"]["w_hi"] == 41.0
    # postupné přestavování = jeden záznam, vrácení zpět = žádný
    for i, (a, b) in enumerate(((0.0, 1.0), (1.0, 2.0), (2.0, 3.0))):
        opt.note_manual(START + timedelta(seconds=20 * i), {"eid": "number.x", "name": "X", "unit": "", "from": a, "to": b, "by": "plc"})
    assert [(m["from"], m["to"]) for m in opt.st["manlog"]] == [(0.0, 3.0)], opt.st["manlog"]
    opt.note_manual(START + timedelta(seconds=90), {"eid": "number.x", "name": "X", "unit": "", "from": 3.0, "to": 0.0, "by": "plc"})
    assert opt.st["manlog"] == []
    print("[12] Výchozí stav bez zápisů, ruční změny  OK")


def test_report() -> None:
    """Srovnání před a po: stejný provoz = nic průkazného, skutečná úspora se pozná i přes jiné počasí, dny s jiným počasím se vynechají."""
    from tco import report
    from tco.tracker import new_bucket

    def day(out: float, e: float, starts: int, prof: str = "x", real: bool = False) -> dict:
        dd = 22.5 - out
        return {**new_bucket(), "s": 86400.0, "out_sum": out * 86400, "out_n": 86400.0, "dd": dd, "e_h": e * dd, "q_h": 4 * e * dd, "e_d": 4.0,
                "starts_h": starts, "an_starts": starts, "an_n": 86400.0, "an_run_s": starts * 1800.0, "tuv_starts": 3, "pump_starts": 10,
                "house_sum": 22.5 * 86400, "house_n": 86400.0, "sp_n": 86400.0, "prof": {prof: 86400.0},
                **({"er_h": 2 * e * dd, "er_d": 5.0, "er_n": 86400.0} if real else {})}

    def rep(e1: float, best: bool = True, n0: int = 10, real0: bool = False, real1: bool = False) -> dict:
        tr, opt = Tracker(TZ), Optimizer({}, TZ)
        key = lambda i: (START + timedelta(days=i)).astimezone(TZ).strftime("%Y-%m-%d")  # noqa: E731
        for i in range(n0):
            tr.days[key(i)] = day(i % 5, 1.0 + 0.02 * (i % 3), 15 + i % 3, "base", real0)
        for i in range(30, 45):
            tr.days[key(i)] = day(i % 5 - 0.5, e1 + 0.02 * (i % 3), 10 + i % 3, real=real1)
        tr.days[key(45)] = day(-15.0, 3.0, 40)                       # mráz, který „před“ nebyl
        tr.days[key(46)] = day(2.0, 3.0, 40, "measure")              # Jen měřit = původní nastavení
        opt.st.update(baseline_start=START.isoformat(), baseline_end=(START + timedelta(days=n0, hours=1)).isoformat())
        if best:
            opt.st["best"] = {"t": (START + timedelta(days=29, hours=12)).isoformat()}
        return json.loads(json.dumps(report.build(tr, opt.st, START + timedelta(days=47, hours=12))))
    r = rep(0.8)
    assert r["ok"] and r["stage"] == "final" and (r["base"]["used"], r["after"]["used"], r["after"]["n"]) == (10, 15, 16), r["after"]
    e = r["changes"]["e"]
    assert e["sure"] and -0.20 < e["v"] < -0.13 and r["changes"]["starts"]["sure"] and not r["changes"]["tuv"]["sure"], r["changes"]
    assert not rep(1.0)["changes"]["e"]["sure"]
    assert rep(0.8, best=False)["stage"] == "running"
    r = rep(0.8, n0=2)
    assert not r["ok"] and r["base"]["used"] == 2 and "changes" not in r
    # měřák jen v jednom období se nesmí porovnat s odhadem
    r = rep(0.8, real1=True)
    assert not r["real"] and r["changes"]["e"]["v"] == e["v"], r["changes"]["e"]
    assert rep(0.8, real0=True, real1=True)["real"]
    assert report.build(Tracker(TZ), Optimizer({}, TZ).st, START)["stage"] == "baseline"
    print("[13] Srovnání před a po  OK")


def main() -> None:
    ok = True
    test_writes()
    test_dyn_overlap()
    test_block()
    test_watch()
    test_vent()
    test_vent_auto()
    test_baseline_untouched()
    test_report()
    test_an()
    test_score()
    test_dhw_clock()

    # 1) režim Jen měřit: nic se nemění
    opt, tr, h, st = run(3, "measure", House())
    assert st["writes"] == 0 and h.korekce == 0 and not h.night, "Jen měřit nesmí nic měnit"
    s = summarize(tr.window(START, START + timedelta(days=3)))
    print(f"[1] Jen měřit 3 dny: {s['starts_h']} startů topení, {s['starts_d']} TUV, běh {s['run_h_avg']:.1f} min, "
          f"čerpadlo {s['pump_duty'] * 100:.0f} %, odhad {s['e_tot']:.1f} kWh, COP {s['cop_h']:.2f}  OK")
    assert s["starts_d"] == 9, s["starts_d"]
    assert s["starts_h"] > 20

    # 2) automaticky 60 dní, s uložením a načtením stavu uprostřed
    opt, tr, h, st = run(90, "auto", House(), reload_at=17)
    print("[2] Automaticky 90 dní – záznam:")
    for e in opt.st["log"]:
        print(f"    {e['t'][:16]} [{e['kind']}] {e['msg']}")
    day_table(tr)
    lev = opt.st["levers"]
    print("    páky:", {k: v["status"] for k, v in lev.items()}, " křivka:", opt.st["curve"], " zápisů:", st["writes"])
    assert lev["cap"]["status"] != "untested" and lev["cap"]["result"], lev["cap"]
    assert lev["hyst"]["status"] in ("accepted", "rejected"), lev["hyst"]
    assert lev["block"]["status"] in ("accepted", "rejected"), lev["block"]
    # čerpadlo se nezkouší, když se používají bloky
    assert lev["pump"]["status"] in ("accepted", "rejected", "not_needed") or lev["block"]["value"], lev["pump"]
    print("    čerpadlo:", lev["pump"].get("result", {}) and lev["pump"]["result"].get("reason"), " pauz:", opt.st["pump"]["n"])
    print("    křivka PLC ověřena:", opt.curve_verified(), " proložení:", opt.st["cfit"]["result"],
          f" body teď {h.w_hi:.0f}/{h.w_lo:.0f}, korekce {h.korekce}")
    assert opt.curve_verified(), opt.st["cfit"]
    assert h.heat or opt.st["pump"]["pause"], "topení nesmí zůstat vypnuté"
    assert opt.st["resp"]["status"] == "done", opt.st["resp"]
    from tco import dyn
    print("    odezva:", dyn.findings(opt.st["dyn"])[:2])
    assert dyn.stats(opt.st["dyn"])["d1"] and dyn.stats(opt.st["dyn"])["back"], opt.st["dyn"]["events"]
    done = [s for s in opt.st["steps"] if s["m"]]
    print("    změny:")
    for s in opt.st["steps"]:
        print(f"      č. {s['id']} kolo {s['round']} {s['title']}: {(s['res'] or {}).get('reason')} skóre {(s['res'] or {}).get('gain')} → {s['note']} | proti předchozí {s['vs_prev']}")
    assert len(done) >= 4 and done[-1]["vs_prev"], "změny se mají porovnávat mezi sebou"
    for s in done:
        if s["kind"] == "lever":
            assert bool(s["used"]) == bool(s["res"]["accept"]), s
    print("    nejlepší:", opt.st["best"] and (opt.st["best"]["t"][:10], opt.st["best"]["config"]), "kolo", opt.st["round"]["n"])
    assert opt.st["curve"], "ladění křivky mělo začít"
    days = list(tr.day_buckets().items())
    first = summarize(days[1][1])
    lastw = summarize(tr.window(START + timedelta(days=83), START + timedelta(days=90)))
    print(f"    starty topení / den: začátek {first['starts_h']}, posledních 7 dní {lastw['starts_h'] / 7:.1f}; "
          f"čerpadlo: začátek {first['pump_starts']}, posledních 7 dní {lastw['pump_starts'] / 7:.1f}")
    assert lastw["below_frac"] < 0.1, "dům má držet teplotu"

    # 3) režim Navrhovat: bez schválení se nic neprovede, jen návrh
    kinds = []

    def skip_resp(day, opt, house, t):
        p = opt.st["pending"]
        if p and p["kind"] == "resp":
            kinds.append("resp")
            assert house.heat
            opt.reject(t)
    opt, tr, h, st = run(8, "suggest", House(), on_day=skip_resp)
    assert kinds == ["resp"], "první návrh má být změření odezvy domu, po zamítnutí se neopakuje"
    assert opt.st["pending"] and opt.st["pending"]["kind"] == "start_exp", opt.st["pending"]
    assert h.korekce == 0 and not h.night
    print(f"[3] Navrhovat: čeká návrh „{opt.st['pending']['title']}“, nic nezměněno  OK")

    # 4) obnovení původního nastavení
    def flip(day, opt, house, t):
        if day == 20:
            opt.restore_originals(t)
    opt, tr, h, st = run(22, "auto", House(), on_day=flip)
    assert opt.mode == "measure" and not opt.st["restore"], opt.st["restore"]
    assert h.korekce == 0 and h.night is False and h.night_from == "22:00" and h.night_to == "06:00", vars(h)
    assert h.w_hi == 39 and h.w_lo == 26 and h.heat, vars(h)
    print("[4] Obnovit původní: korekce 0, noční režim vypnut, časy 22:00–06:00 vráceny  OK")

    # 5) mráz: omezení výkonu nesmí zapnout elektrokotel natrvalo / pojistka
    opt, tr, h, st = run(40, "auto", House(cold=-9.0))
    print(f"[5] Mráz: páky {({k: v['status'] for k, v in opt.st['levers'].items()})}, hranice omezení "
          f"{opt.cap_min_out():.0f} °C, pojistky: {sum(1 for e in opt.st['log'] if e['kind'] == 'safety')}")
    for e in opt.st["log"]:
        if e["kind"] in ("experiment", "safety", "curve"):
            print(f"    {e['t'][:16]} [{e['kind']}] {e['msg']}")
    assert opt.st["levers"]["cap"]["status"] != "testing" or opt.st["exp"], "test v mrazu nemá viset"
    assert opt.st["levers"]["hyst"]["status"] != "untested", "hystereze se má otestovat i v mrazu"
    lastw = summarize(tr.window(START + timedelta(days=33), START + timedelta(days=40)))
    print(f"    posledních 7 dní: pod požadovanou {lastw['below_frac'] * 100:.1f} % času, elektrokotel {lastw['biv_h_min']:.0f} min")
    # 7) proměnlivé počasí (−7 až +9 °C): proložení celé křivky, opatrně a bez ujetí
    seen = {"hi": [], "lo": []}
    def watch(day, opt, house, t):
        seen["hi"].append(house.w_hi)
        seen["lo"].append(house.w_lo)
    hot = House(swing=8.0)
    hot.w_hi, hot.w_lo = 44.0, 30.0              # zbytečně teplá voda, je co ladit
    opt, tr, h, st = run(135, "auto", hot, on_day=watch)
    fits = [e["msg"] for e in opt.st["log"] if "Ekvitermní křivka" in e["msg"]]
    print(f"[7] Proměnlivé počasí: pásma {({k: (v['base'], v['state']) for k, v in opt.st['curve'].items()})}")
    for m in fits:
        print("     -", m)
    lastw = summarize(tr.window(START + timedelta(days=128), START + timedelta(days=135)))
    print(f"    body teď {h.w_hi:.0f}/{h.w_lo:.0f} (rozsah horní {min(seen['hi']):.0f}–{max(seen['hi']):.0f}), korekce {h.korekce}, "
          f"pod požadovanou {lastw['below_frac'] * 100:.1f} % času")
    assert fits, "křivka se měla proložit"
    assert max(seen["hi"]) <= 45 and min(seen["lo"]) >= 24, seen
    assert len(fits) <= 6, "křivka se nemá přepisovat pořád dokola"
    assert lastw["below_frac"] < 0.1
    # 8) jaro: teplota pro letní režim se naučí z dat, TUV statistiky
    from tco.dhw import findings as dhw_findings, stats as dhw_stats
    opt, tr, h, st = run(60, "auto", House(cold=8.0, swing=6.0))
    sm = opt.st["summer"]
    print(f"[8] Jaro: letní režim {h.summer_temp:.0f} °C (odhad bez topení nad {sm['tb']} °C, R² {sm['r2']}, dní {sm['n']})")
    for f in opt.summer_findings():
        print("     -", f)
    t_end = START + timedelta(days=60)
    ds = dhw_stats(opt.st["dhw"], t_end)
    print(f"    TUV: {ds['n']} ohřevů, {ds['per_day']:.1f}/den, start {ds['temp0_med']} °C, ztráty {ds['loss_nocirc']} / {ds['loss_circ']} K/h")
    for f in dhw_findings(opt.st["dhw"], t_end):
        print("     -", f)
    lastw = summarize(tr.window(START + timedelta(days=53), t_end))
    assert 12 <= h.summer_temp < 21, h.summer_temp
    assert h.dhw_set == 44.0, "požadovaná TUV se nesmí měnit"
    assert ds["n"] >= 40 and abs(ds["per_day"] - 3) < 0.3, ds
    # krátké přerušení ohřevu (do 10 min) se počítá jako jeden ohřev s přerušením
    from tco.dhw import new_state, observe
    dd, t0 = new_state(), START
    for m, on in ((0, False), (1, True), (6, False), (9, True), (20, False), (45, False)):
        observe(dd, t0 + timedelta(minutes=m), TZ, {"dhw": on, "dhw_temp": 40.0 + m / 5, "out": 3.0, "power": 60 if on else 0})
    assert len(dd["events"]) == 1 and dd["events"][0]["restarts"] == 1, dd["events"]
    assert lastw["below_frac"] < 0.1, lastw["below_frac"]
    # 6) noční režim: integrace sama zjistí, jak se spouští a čím končí
    from tco.night import findings
    for sem, delay, off, expect in (("window", 0, "switch", "window"), ("edge", 15, "switch", "edge"),
                                    ("edge", 5, "do", "edge"), ("window", 12, "do", "window")):
        opt, tr, h, st = run(12, "auto", House(night_sem=sem, night_delay=delay, night_off=off))
        n = opt.st["night"]
        print(f"[6] PLC {sem}, zpoždění {delay} min, konec {off}: zjištěno {n['method']} "
              f"(zpoždění {n['delay']} min, vypnutí jen časem DO: {n['off_needs_do']}), páka {opt.st['levers']['cap']['status']}")
        for f in findings(n):
            print("     -", f)
        assert n["method"] == expect, n
        if off == "do" and not n["off_needs_do"]:    # režim pokaždé skončil sám časem DO, nebylo co zjistit
            assert all(e["since_to"] <= 2 for e in n["obs"]["events"] if not e["active"]), n
        else:
            assert n["off_needs_do"] == (off == "do"), n
        cap_days = [summarize(b)["cap_frac"] for b in tr.day_buckets().values()]
        assert max(cap_days) > 0.5, cap_days
    print("VŠE OK" if ok else "CHYBA")


if __name__ == "__main__":
    main()
