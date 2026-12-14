"""Statistiky ohřevu TUV a vyhodnocení, co by pomohlo. Požadovanou teplotu TUV integrace NIKDY nemění.

Sleduje každý ohřev (začátek, délka, teplota na začátku a na konci, venkovní teplota, odhad spotřeby,
elektrokotel, krátká přerušení) a chladnutí zásobníku mezi ohřevy (s cirkulací a bez ní).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .energy import cop, el_kw

MERGE_MIN = 10          # nový start do 10 min po konci = pokračování téhož ohřevu (přerušení)
MAX_EVENTS = 400
ON_PCT = 0.5
DAYS = 14               # vyhodnocuje se posledních 14 dní


def new_state() -> dict:
    return {"cur": None, "events": [], "last": None, "out_max": {}, "loss": {"circ": [0.0, 0.0], "nocirc": [0.0, 0.0]}}


def _f(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def observe(d: dict, now: datetime, tz, vals: dict) -> None:
    for k, v in new_state().items():
        d.setdefault(k, v)
    on, temp, out, p = bool(vals.get("dhw")), _f(vals.get("dhw_temp")), _f(vals.get("out")), _f(vals.get("power"))
    biv = bool(vals.get("biv") or vals.get("biv2"))
    day = now.astimezone(tz).strftime("%Y-%m-%d")
    if out is not None:
        d["out_max"][day] = max(d["out_max"].get(day, out), out)
        if len(d["out_max"]) > 40:
            for k in sorted(d["out_max"])[:-40]:
                del d["out_max"][k]
    last = d["last"]
    dt = 0.0
    if last:
        dt = (now - datetime.fromisoformat(last["t"])).total_seconds()
        if not 0 < dt <= 900:
            dt = 0.0
    cur = d["cur"]
    # průběh ohřevu
    if cur and dt:
        if last.get("p") and last["p"] > ON_PCT:
            tw = (last.get("temp") or 45.0) + 5.0
            cur["comp_s"] += dt
            cur["e"] += el_kw(last["p"], last.get("out") if last.get("out") is not None else 5.0, tw) * dt / 3600
        if last.get("biv"):
            cur["biv_s"] += dt
            cur["e"] += 3.0 * dt / 3600       # elektrokotel – odhad 3 kW (přesněji jen s měřákem)
        if temp is not None:
            cur["tmax"] = max(cur["tmax"] or temp, temp)
    # chladnutí mezi ohřevy (v noci, kdy se skoro neodebírá): K/h s cirkulací a bez ní
    if not on and not cur and last and dt and temp is not None and last.get("temp") is not None:
        h = now.astimezone(tz).hour
        if 0 <= h < 5 and temp <= last["temp"]:
            key = "circ" if vals.get("circ") else "nocirc"
            d["loss"][key][0] += last["temp"] - temp
            d["loss"][key][1] += dt / 3600
    # začátek / konec
    if on and not cur:
        prev = d["events"][-1] if d["events"] else None
        if prev and (now - datetime.fromisoformat(prev["end"])) <= timedelta(minutes=MERGE_MIN) and not prev.get("closed"):
            d["events"].pop()
            cur = {**prev, "restarts": prev["restarts"] + 1}
        else:
            lt = now.astimezone(tz)
            cur = {"t0": now.isoformat(), "date": day, "hour": lt.hour, "temp0": temp, "tmax": temp, "out": out,
                   "set": _f(vals.get("dhw_set")), "comp_s": 0.0, "biv_s": 0.0, "e": 0.0, "restarts": 0}
        d["cur"] = cur
    elif not on and cur:
        cur["end"] = now.isoformat()
        cur["temp1"] = temp
        cur["dur"] = round((now - datetime.fromisoformat(cur["t0"])).total_seconds() / 60, 1)
        d["events"] = (d["events"] + [cur])[-MAX_EVENTS:]
        d["cur"] = None
    # starší ohřevy už se nespojují
    if d["events"] and not d["cur"]:
        ev = d["events"][-1]
        if not ev.get("closed") and now - datetime.fromisoformat(ev["end"]) > timedelta(minutes=MERGE_MIN):
            ev["closed"] = True
    d["last"] = {"t": now.isoformat(), "temp": temp, "out": out, "p": p, "biv": biv}


def _med(xs: list[float]) -> float | None:
    xs = sorted(x for x in xs if x is not None)
    return xs[len(xs) // 2] if xs else None


def stats(d: dict, now: datetime) -> dict:
    since = now - timedelta(days=DAYS)
    ev = [e for e in d.get("events", []) if datetime.fromisoformat(e["t0"]) >= since]
    if not ev:
        return {"n": 0}
    first = min(datetime.fromisoformat(e["t0"]) for e in ev)
    days = max(1.0, (now - first).total_seconds() / 86400)
    hours = [0] * 24
    for e in ev:
        hours[e["hour"]] += 1
    e_tot = sum(e["e"] for e in ev)
    # úspora, kdyby se stejné ohřevy dělaly v nejteplejší části dne (lepší COP)
    e_warm = 0.0
    for e in ev:
        out, omax = e.get("out"), d.get("out_max", {}).get(e["date"])
        tw = (e.get("temp0") or 40.0) + 8.0
        if out is None or omax is None or e["e"] <= 0 or e.get("biv_s", 0) > 0:
            e_warm += e["e"]
            continue
        e_warm += e["e"] * cop(60, out, tw) / cop(60, omax, tw)
    loss = d.get("loss", {})
    rate = {k: (v[0] / v[1] if v[1] >= 3 else None) for k, v in loss.items()}
    return {
        "n": len(ev), "days": days, "per_day": len(ev) / days,
        "restarts": sum(e["restarts"] for e in ev), "restart_events": sum(1 for e in ev if e["restarts"]),
        "dur_med": _med([e.get("dur") for e in ev]), "temp0_med": _med([e.get("temp0") for e in ev]),
        "temp1_med": _med([e.get("tmax") for e in ev]), "set": _med([e.get("set") for e in ev]),
        "e_day": e_tot / days, "e_tot": e_tot, "save_warm": (1 - e_warm / e_tot) if e_tot > 0 else None,
        "biv_n": sum(1 for e in ev if e.get("biv_s", 0) > 60), "hours": hours,
        "loss_circ": rate.get("circ"), "loss_nocirc": rate.get("nocirc"),
        "cold_share": sum(1 for e in ev if e.get("out") is not None and e["out"] < 0) / len(ev),
    }


def findings(d: dict, now: datetime) -> list[str]:
    s = stats(d, now)
    if s["n"] < 5:
        return ["Zatím málo ohřevů TUV na vyhodnocení (potřeba aspoň 5)."]
    out = []
    out.append(f"Za posledních {s['days']:.0f} dní {s['n']} ohřevů, tj. {s['per_day']:.1f} denně; ohřev trvá typicky "
               f"{s['dur_med']:.0f} min, odhad {s['e_day']:.1f} kWh elektřiny denně.")
    if s["temp0_med"] is not None and s["set"] is not None:
        out.append(f"Ohřev začíná při TUV kolem {s['temp0_med']:.0f} °C (o {s['set'] - s['temp0_med']:.0f} °C pod požadovanou "
                   f"{s['set']:.0f} °C) a končí kolem {s['temp1_med']:.0f} °C.")
    if s["restart_events"]:
        share = s["restart_events"] / s["n"]
        out.append(f"{s['restart_events']} ohřevů ({share * 100:.0f} %) se přerušilo a do {MERGE_MIN} min znovu rozběhlo "
                   f"(celkem {s['restarts']} přerušení). Každý rozběh kompresoru stojí energii navíc; příčinou bývá "
                   "malá hystereze TUV nebo odběr vody během ohřevu.")
    peak = sorted(range(24), key=lambda h: -s["hours"][h])[:3]
    out.append("Nejčastěji se ohřívá kolem " + ", ".join(f"{h}:00" for h in sorted(peak) if s["hours"][h]) +
               f"; {s['cold_share'] * 100:.0f} % ohřevů probíhá při mrazu.")
    if s["save_warm"] is not None and s["save_warm"] >= 0.05:
        out.append(f"Kdyby se TUV ohřívala v nejteplejší části dne, potřebovala by asi o {s['save_warm'] * 100:.0f} % "
                   f"méně elektřiny (≈ {s['e_day'] * s['save_warm'] * 30:.0f} kWh za měsíc). Šlo by to časovým oknem "
                   "pro ohřev TUV, požadovaná teplota by zůstala stejná.")
    if s["biv_n"]:
        out.append(f"{s['biv_n']}× ohřev s elektrokotlem (např. legionela) – ten je nejdražší, kontrolujte, jak často běží.")
    lc, ln = s["loss_circ"], s["loss_nocirc"]
    if lc is not None and ln is not None:
        out.append(f"Zásobník v noci chladne o {ln:.1f} °C/h bez cirkulace a o {lc:.1f} °C/h při cirkulaci." +
                   (" Cirkulace ztráty výrazně zvyšuje – kratší doba cirkulace by ušetřila ohřevy." if lc > 1.5 * ln + 0.1 else ""))
    elif ln is not None:
        out.append(f"Zásobník v noci chladne o {ln:.1f} °C/h.")
    return out
