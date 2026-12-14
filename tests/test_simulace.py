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

    def __init__(self, ua=0.17, cold=0.0, swing=3.5, night_sem="window", night_delay=0, night_off="switch") -> None:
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
        m = t.astimezone(TZ)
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
        self.dhw = lt.hour in (7, 13, 19) and lt.minute < 25
        # zásobník TUV: ohřev, odběr ráno a večer, ztráty (víc při cirkulaci 6–8 a 18–21 h)
        self.circ = lt.hour in (6, 7, 18, 19, 20)
        if self.dhw:
            self.dhw_t = min(self.dhw_set + 1, self.dhw_t + 0.35 * DT / 60)
        else:
            self.dhw_t -= (0.3 + (0.6 if self.circ else 0.0)) * DT / 3600
            if lt.hour in (6, 18) and lt.minute >= 50:
                self.dhw_t -= 0.6 * DT / 60
        cap = 50 if self.night_active(t) else 100
        if self.dhw:
            self.on, self.pct, self.was_dhw = True, float(cap), True
        else:
            if getattr(self, "was_dhw", False):
                self.on, self.was_dhw = False, False
            if self.summer:
                self.on = False
            elif not self.on and self.tt < tg - 4:
                self.on, self.on_s = True, 0
            elif self.on and self.tt > tg + 2:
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
        }

    def apply(self, d: dict) -> int:
        n = 0
        if d.get("korekce") is not None and d["korekce"] != self.korekce:
            self.korekce, n = int(d["korekce"]), n + 1
        for k in ("night", "night_from", "night_to", "w_hi", "w_lo", "heat", "summer_temp"):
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


def main() -> None:
    ok = True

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
    assert lev["cap"]["status"] in ("accepted", "rejected"), lev["cap"]
    assert lev["hyst"]["status"] in ("accepted", "rejected"), lev["hyst"]
    assert lev["pump"]["status"] in ("accepted", "rejected", "not_needed"), lev["pump"]
    print("    čerpadlo:", lev["pump"].get("result", {}) and lev["pump"]["result"].get("reason"), " pauz:", opt.st["pump"]["n"])
    print("    křivka PLC ověřena:", opt.curve_verified(), " proložení:", opt.st["cfit"]["result"],
          f" body teď {h.w_hi:.0f}/{h.w_lo:.0f}, korekce {h.korekce}")
    assert opt.curve_verified(), opt.st["cfit"]
    assert h.heat or opt.st["pump"]["pause"], "topení nesmí zůstat vypnuté"
    assert opt.st["phase"] == "curve"
    assert opt.st["curve"], "ladění křivky mělo začít"
    days = list(tr.day_buckets().items())
    first = summarize(days[1][1])
    lastw = summarize(tr.window(START + timedelta(days=83), START + timedelta(days=90)))
    print(f"    starty topení / den: začátek {first['starts_h']}, posledních 7 dní {lastw['starts_h'] / 7:.1f}; "
          f"čerpadlo: začátek {first['pump_starts']}, posledních 7 dní {lastw['pump_starts'] / 7:.1f}")
    assert lastw["below_frac"] < 0.1, "dům má držet teplotu"

    # 3) režim Navrhovat: bez schválení se nic neprovede, jen návrh
    opt, tr, h, st = run(8, "suggest", House())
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
    opt, tr, h, st = run(100, "auto", House(swing=8.0), on_day=watch)
    fits = [e["msg"] for e in opt.st["log"] if "Ekvitermní křivka" in e["msg"]]
    print(f"[7] Proměnlivé počasí: pásma {({k: (v['base'], v['state']) for k, v in opt.st['curve'].items()})}")
    for m in fits:
        print("     -", m)
    lastw = summarize(tr.window(START + timedelta(days=93), START + timedelta(days=100)))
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
        assert n["off_needs_do"] == (off == "do"), n
        cap_days = [summarize(b)["cap_frac"] for b in tr.day_buckets().values()]
        assert max(cap_days) > 0.5, cap_days
    print("VŠE OK" if ok else "CHYBA")


if __name__ == "__main__":
    main()
