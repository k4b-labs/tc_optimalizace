"""Pozorování nočního režimu TČ: jak se spouští, čím končí, co omezí a co dalšího mění.

Sleduje se vždy (i v režimu Jen měřit, třeba když noční režim zapnete ručně). Každá změna stavu
„noční režim aktivní“ se zapíše s okolnostmi (přepínač, časy od/do, kolik minut od času OD / DO / přepnutí,
skok teploty vody a požadované teploty). Z toho se skládají zjištění pro panel.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

ON_PCT = 0.5
MAX_EVENTS = 60


def _mins(hhmm: Any) -> int | None:
    try:
        h, m = str(hhmm).split(":")[:2]
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


def _in_window(cur: int, a: int, b: int) -> bool:
    return a <= cur < b if a < b else (cur >= a or cur < b)


def _new_stats() -> dict:
    return {"s": 0.0, "run_s": 0.0, "pct_sum": 0.0, "pct_max": None, "pcts": {}}


def observe(n: dict, now: datetime, tz, vals: dict) -> None:
    o = n.setdefault("obs", {})
    o.setdefault("events", [])
    o.setdefault("on", _new_stats())
    o.setdefault("off", _new_stats())
    act, sw = vals.get("night_active"), vals.get("night")
    last = o.get("last")
    if last and last.get("t"):
        dt = (now - datetime.fromisoformat(last["t"])).total_seconds()
        if 0 < dt <= 900 and last.get("active") is not None:
            st = o["on" if last["active"] else "off"]
            st["s"] += dt
            p = last.get("power")
            if p is not None and p > ON_PCT and not last.get("dhw"):
                st["run_s"] += dt
                st["pct_sum"] += p * dt
                st["pct_max"] = p if st["pct_max"] is None else max(st["pct_max"], p)
                b = str(int(min(100, p) // 10 * 10))
                st["pcts"][b] = st["pcts"].get(b, 0.0) + dt
    if act is None:
        o["last"] = {"t": now.isoformat(), "active": None}
        return
    lt = now.astimezone(tz)
    cur = lt.hour * 60 + lt.minute
    if last and last.get("switch") is not None and sw is not None and bool(last["switch"]) != bool(sw):
        o["switch_t"] = now.isoformat()
    if last and last.get("active") is not None and bool(last["active"]) != bool(act):
        fm, tm = _mins(vals.get("night_from")), _mins(vals.get("night_to"))
        ev: dict[str, Any] = {"t": now.isoformat(), "active": bool(act), "switch": sw,
                              "from": vals.get("night_from"), "to": vals.get("night_to")}
        if fm is not None and tm is not None:
            ev["in_window"] = _in_window(cur, fm, tm)
            ev["since_from"] = (cur - fm) % 1440
            ev["since_to"] = (cur - tm) % 1440
        if o.get("switch_t"):
            ev["since_switch"] = round((now - datetime.fromisoformat(o["switch_t"])).total_seconds() / 60)
        for k in ("target", "setpoint"):
            if vals.get(k) is not None and last.get(k) is not None:
                ev[f"d_{k}"] = round(vals[k] - last[k], 1)
        o["events"] = (o["events"] + [ev])[-MAX_EVENTS:]
    o["last"] = {"t": now.isoformat(), "active": bool(act), "switch": sw, "power": vals.get("power"),
                 "dhw": bool(vals.get("dhw")), "target": vals.get("target"), "setpoint": vals.get("setpoint")}


def _med(xs: list[float]) -> float:
    xs = sorted(xs)
    return xs[len(xs) // 2]


def findings(n: dict) -> list[str]:
    """Srozumitelná zjištění o nočním režimu (co je ověřené daty)."""
    out: list[str] = []
    o = n.get("obs") or {}
    ev = o.get("events") or []
    on_ev = [e for e in ev if e["active"]]
    off_ev = [e for e in ev if not e["active"]]
    # spuštění
    if n.get("method") == "window":
        out.append(f"Spouští se, když je přepínač zapnutý a aktuální čas je v rozmezí od–do (projeví se asi za {n.get('delay', 0)} min).")
    elif n.get("method") == "edge":
        out.append(f"Spouští se až v okamžiku času OD (asi {n.get('delay', 0)} min po něm). Když je čas už uvnitř "
                   "rozmezí, nespustí se. Integrace proto čas OD nastavuje na nejbližší půlhodinu.")
    elif n.get("stage") == "broken":
        out.append("Noční režim se nepodařilo spustit (ani v okně, ani časem OD).")
    elif on_ev:
        near = [e for e in on_ev if e.get("since_from") is not None and e["since_from"] <= 30]
        if near and len(near) == len(on_ev):
            out.append(f"Zatím se vždy spustil krátce po čase OD (medián {_med([e['since_from'] for e in near])} min).")
    # konec
    by_sw = [e for e in off_ev if e.get("switch") is False and e.get("since_switch") is not None and e["since_switch"] <= 30]
    by_to = [e for e in off_ev if e.get("switch") and e.get("since_to") is not None and e["since_to"] <= 30]
    if by_sw and not n.get("off_needs_do"):
        out.append(f"Vypnutím přepínače se ukončí (medián {_med([e['since_switch'] for e in by_sw])} min).")
    if n.get("off_needs_do"):
        out.append("Vypnutí přepínače ho neukončí. Integrace ho ukončuje posunutím času DO.")
    if by_to:
        out.append(f"Při zapnutém přepínači skončí v čase DO (medián {_med([e['since_to'] for e in by_to])} min po něm).")
    # omezení výkonu
    on, off = o.get("on") or {}, o.get("off") or {}
    if on.get("run_s", 0) >= 1800:
        avg_on = on["pct_sum"] / on["run_s"]
        txt = f"Při nočním režimu kompresor jel nejvýš na {on['pct_max']:.0f} % (průměr {avg_on:.0f} %)"
        if off.get("run_s", 0) >= 1800:
            txt += f", bez něj nejvýš na {off['pct_max']:.0f} % (průměr {off['pct_sum'] / off['run_s']:.0f} %)"
        out.append(txt + ".")
        if on["pct_max"] > 60:
            out.append("Pozor: výkon se při nočním režimu neomezil na 50 %.")
    # vedlejší účinky při spuštění / ukončení
    for k, name in (("d_target", "vypočtenou teplotu vody"), ("d_setpoint", "požadovanou teplotu v domě")):
        jumps = [e[k] for e in ev if abs(e.get(k) or 0) >= 1]
        if len(jumps) >= 2:
            out.append(f"Při přepnutí mění {name} (o {_med(jumps):+.0f} °C).")
        elif len([e for e in ev if k in e]) >= 4 and not jumps:
            out.append(f"Nemění {name}.")
    if not out:
        out.append("Zatím nic: noční režim se ještě nezapnul. Integrace ho začne zkoumat při testu omezení výkonu, "
                   "nebo když ho zapnete ručně.")
    return out
