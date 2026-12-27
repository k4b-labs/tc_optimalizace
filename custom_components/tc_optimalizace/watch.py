"""Hlídání po nalezení nejlepšího nastavení: není provoz v posledních dnech horší než v prvních dnech s ním?

Porovnávají se jen dny s podobnou venkovní teplotou, přepočtené na stejné počasí. Zhoršení musí být znatelné, větší než
náhodné rozdíly mezi dny a musí se potvrdit i další den. Ohřev TUV se hodnotí zvlášť, protože záleží na odběru vody.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .report import MIN_DD, MIN_HOURS, OUT_TOL, _metrics, _merge, _with_ci
from .score import pct, weather
from .tracker import Tracker

RECENT = 7              # posledních topných dní, které se posuzují
MIN_DAYS = 5            # nejméně srovnatelných dní na každé straně
MAX_REF = 30
CONFIRM = 2             # tolik dní po sobě se zhoršení musí ukázat
E_WORSE, AN_WORSE, TUV_WORSE = 0.08, 0.30, 0.40
AN_MORE, TUV_MORE = 3.0, 1.0      # a zároveň aspoň o tolik ohřevů za den víc
COLDER = 0.25


def compare(tr: Tracker, since: str, now: datetime) -> dict:
    """ok = dá se porovnat; e / an / tuv = změna proti prvním dnům, worse = co se zhoršilo."""
    day = lambda t: t.astimezone(tr.tz).strftime("%Y-%m-%d")  # noqa: E731
    first, today = day(datetime.fromisoformat(since)), day(now)
    aired = {k[:10] for k in tr.vent}
    days = [{**b, "e_d": 0.0, "er_d": 0.0, "e_biv_d": 0.0} for d, b in tr.day_buckets().items()
            if first < d < today and d not in aired and b["s"] >= MIN_HOURS * 3600 and b["dd"] >= MIN_DD and b["out_n"]
            and b["prof"].get("measure", 0.0) < 0.1 * b["s"]]
    new, ref = days[-RECENT:], days[:-RECENT][:MAX_REF]
    out = {"ok": False, "n": len(days), "e": None, "an": None, "tuv": None, "worse": []}
    temp = lambda b: b["out_sum"] / b["out_n"]  # noqa: E731

    def near(a: list, b: list) -> list:
        t = [temp(x) for x in b]
        return [x for x in a if t and min(t) - OUT_TOL <= temp(x) <= max(t) + OUT_TOL]
    new, ref = near(new, ref), near(ref, new)
    if len(new) < MIN_DAYS or len(ref) < MIN_DAYS:
        return out
    if not all(b["er_n"] > 0.9 * b["s"] for b in new + ref):       # měřák jen v části dní: porovnat odhad s odhadem
        new, ref = ([{**b, "er_n": 0.0} for b in g] for g in (new, ref))
    ch, m, r = _with_ci(ref, new, weather([ref, new])), _metrics(_merge(new)), _metrics(_merge(ref))
    out.update(ok=True, **{k: ch[k]["v"] for k in ("e", "an", "tuv")})
    more = lambda k: (m[k] or 0) - (r[k] or 0)  # noqa: E731
    bad = lambda k, lim: ch[k]["sure"] and ch[k]["v"] >= lim  # noqa: E731
    if bad("e", E_WORSE):
        out["worse"].append(f"spotřeba topení {pct(ch['e']['v'])}")
    if bad("an", AN_WORSE) and more("an") >= AN_MORE:
        out["worse"].append(f"ohřevy AN {pct(ch['an']['v'])}")
    if bad("tuv", TUV_WORSE) and more("tuv") >= TUV_MORE:
        out["worse"].append(f"ohřevy TUV {pct(ch['tuv']['v'])}")
    if m["dev"] is not None and r["dev"] is not None and m["dev"] < min(0.0, r["dev"]) - COLDER:
        out["worse"].append(f"v domě o {r['dev'] - m['dev']:.1f} °C chladněji".replace(".", ","))
    return out
