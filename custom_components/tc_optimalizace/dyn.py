"""Odezvy domu a regulace: co trvá jak dlouho (bez závislosti na Home Assistant).

Sleduje:
  * za jak dlouho po zastavení podlahy dům klesne o 0,1 / 0,2 °C a za jak dlouho po zapnutí zase stoupne,
  * za jak dlouho po rozběhu čerpadla podlahy se začne nahřívat nádrž,
  * o kolik jdou jinak hodiny v PLC (kvůli časům nočního režimu),
  * jestli průměrná venkovní teplota z PLC odpovídá vlastnímu průměru z naměřených hodnot.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from statistics import median
from typing import Any

MIN_OFF = 45            # kratší stání podlahy o setrvačnosti domu nic neřekne (min)
HOLD = 10               # změna teploty se počítá, až když vydrží 10 min (čidlo přeskakuje mezi desetinami)
RISE_MAX = 24 * 60
MAX_EVENTS = 60


def new_state() -> dict:
    return {"pump": None, "pump_t": None, "off_t": None, "cur": None, "nxt": None, "events": [], "an": None, "lag": [],
            "clock": [], "clock_h": None, "outchk": []}


def _min(a: datetime, b_iso: str) -> float:
    return (a - datetime.fromisoformat(b_iso)).total_seconds() / 60


def _held(cur: dict, key: str, cond: bool, now: datetime) -> str | None:
    """Vrátí začátek podmínky, když platí aspoň HOLD minut v kuse."""
    k = "_" + key
    if not cond:
        cur[k] = None
        return None
    cur[k] = cur.get(k) or now.isoformat()
    return cur[k] if _min(now, cur[k]) >= HOLD else None


def _finish(d: dict) -> None:
    c, d["cur"] = d["cur"], None
    if c and c.get("on") and (c["d1"] is not None or _min(datetime.fromisoformat(c["on"]), c["t0"]) >= MIN_OFF):
        d["events"] = (d["events"] + [{k: v for k, v in c.items() if not k.startswith("_")}])[-MAX_EVENTS:]


def _stop(now: datetime, vals: dict, h: float) -> dict:
    return {"t0": now.isoformat(), "out": vals.get("out"), "h0": h, "d1": None, "d2": None,
            "on": None, "h_on": None, "low": h, "low_t": None, "r1": None, "back": None}


def _cooling(c: dict, h: float, now: datetime) -> None:
    """Podlaha stojí: nejnižší teplota a za jak dlouho dům klesl."""
    c["low"] = min(c["low"], h)
    for k, drop in (("d1", 0.1), ("d2", 0.2)):
        if c[k] is None:
            t = _held(c, k, h <= c["h0"] - drop + 1e-6, now)
            if t:
                c[k] = round(_min(datetime.fromisoformat(t), c["t0"]))


def observe(d: dict, now: datetime, tz, vals: dict, an_on: bool | None, out_avg: float | None) -> None:
    for k, v in new_state().items():
        d.setdefault(k, v)
    pump, h = vals.get("pump"), vals.get("house")
    prev, c = d["pump"], d["cur"]
    if pump is not None and h is not None and not vals.get("summer_active"):
        if prev and not pump:
            d["off_t"] = now.isoformat()
            if not c:
                c = d["cur"] = _stop(now, vals, h)
            elif c["on"]:                               # dům se ještě ohřívá z minula: nové stání se sleduje souběžně
                d["nxt"] = _stop(now, vals, h)
        if pump:
            d["nxt"] = None                             # krátké stání, pokračuje se v původní řadě
        elif d["nxt"]:
            _cooling(d["nxt"], h, now)
        if c and not c["on"]:
            _cooling(c, h, now)
            if pump:
                for k in ("d1", "d2"):                  # regulace zapne podlahu hned po poklesu, tím je pokles potvrzený
                    if c[k] is None and c.get("_" + k) and _min(now, c["t0"]) >= MIN_OFF:
                        c[k] = round(_min(datetime.fromisoformat(c["_" + k]), c["t0"]))
                if _min(now, c["t0"]) < MIN_OFF and c["d1"] is None:
                    c = d["cur"] = None
                else:
                    c.update(on=now.isoformat(), h_on=h, low=h, low_t=now.isoformat())
        elif c:
            if h < c["low"] - 1e-6:
                c.update(low=h, low_t=now.isoformat(), _r1=None)
            if c["r1"] is None:
                t = _held(c, "r1", h >= c["low"] + 0.1 - 1e-6, now)
                if t:
                    c["r1"] = round(_min(datetime.fromisoformat(t), c["on"]))
            t = _held(c, "back", h >= c["h0"] - 1e-6, now)
            if t:
                c["back"] = round(_min(datetime.fromisoformat(t), c["on"]))
            if c["back"] is not None or _min(now, c["on"]) > RISE_MAX:
                _finish(d)
            elif not pump and d["off_t"] and _min(now, d["off_t"]) > MIN_OFF:
                _finish(d)                              # zase dlouho stojí: tahle řada končí a začíná nová
            if d["cur"] is None:
                d["cur"], d["nxt"] = d["nxt"], None
    if pump is not None:
        if pump and prev is False:
            d["pump_t"] = now.isoformat() if an_on is False else None
        elif not pump:
            d["pump_t"] = None
        d["pump"] = bool(pump)
    if an_on and d["an"] is False and d["pump_t"]:
        d["lag"] = (d["lag"] + [round(_min(now, d["pump_t"]), 1)])[-60:]
        d["pump_t"] = None
    d["an"] = an_on
    hour = now.strftime("%Y-%m-%d %H")
    if d["clock_h"] == hour:
        return
    # jednou za hodinu: hodiny PLC a kontrola venkovního průměru
    plc = vals.get("plc_time")
    if isinstance(plc, str) and len(plc) >= 5 and plc[2] == ":" and (plc[:2] + plc[3:5]).isdigit():
        lt = now.astimezone(tz)
        diff = int(plc[:2]) * 60 + int(plc[3:5]) - lt.hour * 60 - lt.minute
        d["clock"] = (d["clock"] + [(diff + 720) % 1440 - 720])[-5:]
    if vals.get("out24_plc") is not None and out_avg is not None:
        d["outchk"] = (d["outchk"] + [round(vals["out24_plc"] - out_avg, 2)])[-24 * 14:]
    d["clock_h"] = hour


def clock_offset(d: dict) -> int:
    """O kolik minut jdou hodiny PLC napřed (rozdíl do 3 min se zanedbá)."""
    c = d.get("clock") or []
    o = int(round(median(c))) if c else 0
    if abs(o) < 3:
        return 0
    return int(round(o / 5) * 5)


def overlaps(e: dict, start: datetime, end: datetime) -> bool:
    """Zasahuje období do události odezvy (od zastavení podlahy po návrat na teplotu)?"""
    if datetime.fromisoformat(e["t0"]) > end:
        return False
    return not e.get("on") or start <= datetime.fromisoformat(e["on"]) + timedelta(minutes=e.get("back") or e.get("r1") or 0)


def _med(ev: list[dict], k: str) -> float | None:
    v = [e[k] for e in ev if e.get(k) is not None]
    return median(v) if v else None


def stats(d: dict) -> dict[str, Any]:
    ev = [e for e in d.get("events") or [] if not e.get("bad")]     # vyřazené (větrání, ručně) se nepočítají
    fell = [e for e in ev if e.get("d1") is not None]        # ohřátí má smysl, jen když dům opravdu vychladl
    lag = d.get("lag") or []
    chk = d.get("outchk") or []
    return {"n": len(ev), "d1": _med(ev, "d1"), "d2": _med(ev, "d2"), "r1": _med(fell, "r1"), "back": _med(fell, "back"),
            "pump_an": median(lag) if len(lag) >= 3 else None, "clock": clock_offset(d),
            "out_diff": sum(chk) / len(chk) if len(chk) >= 6 else None,
            "out_abs": max(abs(x) for x in chk) if len(chk) >= 6 else None, "out_n": len(chk)}


def _hm(m: float) -> str:
    return f"{m:.0f} min" if m < 90 else f"{m / 60:.1f} h".replace(".", ",")


def findings(d: dict) -> list[str]:
    s, out = stats(d), []
    if s["d1"] is not None:
        t = f"Když podlaha stojí, dům klesne o 0,1 °C asi za {_hm(s['d1'])}"
        out.append(t + (f" a o 0,2 °C za {_hm(s['d2'])}." if s["d2"] is not None else "."))
    if s["r1"] is not None:
        t = f"Po zapnutí podlahy začne teplota v domě stoupat asi za {_hm(s['r1'])}"
        out.append(t + (f", na původní hodnotu se vrátí za {_hm(s['back'])}." if s["back"] is not None else "."))
    if not out:
        out.append("Odezva domu se zatím nezměřila: podlaha zatím nestála dost dlouho na to, aby se teplota v domě změnila.")
    if s["pump_an"] is not None:
        out.append(f"Po rozběhu čerpadla podlahy se nádrž začne nahřívat obvykle za {_hm(s['pump_an'])}.")
    if s["out_diff"] is not None:
        ok = abs(s["out_diff"]) <= 1.0
        out.append(f"Průměrná venkovní teplota z PLC {'souhlasí' if ok else 'NESOUHLASÍ'} s vlastním průměrem za 24 h "
                   f"(průměrný rozdíl {s['out_diff']:+.1f} °C). Integrace počítá se svým průměrem i s aktuální teplotou.")
    if s["clock"]:
        c = s["clock"]
        out.append(f"Hodiny v PLC jdou o {abs(c)} min {'napřed' if c > 0 else 'pozadu'}"
                   + (" (nejspíš zůstal letní čas)" if 55 <= c <= 65 else "")
                   + ". Časové programy v PLC, třeba cirkulace, se proto spouštějí jindy, než je nastaveno. "
                     "Časy nočního režimu si integrace o rozdíl opravuje.")
    return out
