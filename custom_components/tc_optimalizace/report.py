"""Srovnání před a po optimalizaci z denních dat (bez závislosti na Home Assistant).

Před = celé dny měření výchozího stavu. Po = celé dny od nalezení nejlepšího nastavení; dokud hledání běží,
posledních 14 dní (průběžný výsledek). Srovnávají se jen dny s podobnou venkovní teplotou a hodnoty závislé
na počasí se přepočítají (teplo na denostupně, počty startů podle toho, jak se v tomto domě mění s venkovní teplotou). Nejistota je 95% interval z rozdílů mezi dny (jackknife po dnech).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from . import score
from .tracker import Tracker, merge, new_bucket, summarize

MIN_DAYS = 3            # nejméně srovnatelných dní v každém období
MIN_HOURS = 20          # den s kratším měřením se nepočítá
MIN_DD = 3.0            # topný den
OUT_TOL = 1.0           # o kolik °C smí den přesahovat rozsah venkovních teplot druhého období
RUNNING_DAYS = 14
MAX_AFTER = 90
WX_TOL = 3.0            # pro vliv venkovní teploty na počty stačí dny o něco vzdálenější
CAP_DAY = 0.1           # den s větším podílem omezeného výkonu: spotřebu nejde z výkonu v % odhadnout


def _merge(days: list[dict]) -> dict:
    out = new_bucket()
    for b in days:
        out = merge(out, b)
    return out


def _leave_one_out(days: list[dict]) -> list[dict]:
    """Součty vždy bez jednoho dne."""
    pre = [new_bucket()]
    for b in days:
        pre.append(merge(pre[-1], b))
    out, suf = [], new_bucket()
    for i in range(len(days) - 1, -1, -1):
        out.append(merge(pre[i], suf))
        suf = merge(days[i], suf)
    return out


def _t95(df: int) -> float:
    return 1.96 + 2.4 / df + 3 / df ** 2


def _metrics(b: dict) -> dict:
    return score.metrics(summarize(b))


def _changes(m: dict, ref: dict, wx: dict | None) -> dict[str, float | None]:
    ch = score.changes(m, ref, wx=wx)
    for k in ("an_run", "cop"):
        ch[k] = m[k] / ref[k] - 1 if m.get(k) and ref.get(k) else None
    return ch


def _with_ci(base: list[dict], after: list[dict], wx: dict | None = None) -> dict[str, dict]:
    m0, m1 = _metrics(_merge(base)), _metrics(_merge(after))
    main = _changes(m1, m0, wx)
    var = {k: 0.0 for k in main}
    for group, make in ((base, lambda b: _changes(m1, _metrics(b), wx)), (after, lambda b: _changes(_metrics(b), m0, wx))):
        n = len(group)
        vals = [make(b) for b in _leave_one_out(group)]
        for k in main:
            v = [x[k] for x in vals]
            if var[k] is None or any(x is None for x in v):
                var[k] = None
                continue
            avg = sum(v) / n
            var[k] += (n - 1) / n * sum((x - avg) ** 2 for x in v)
    t = _t95(len(base) + len(after) - 2)
    out = {}
    for k, v in main.items():
        ci = None if v is None or var[k] is None else t * var[k] ** 0.5
        out[k] = {"v": v, "ci": ci, "sure": ci is not None and abs(v) > ci and abs(v) >= 0.01}
    return out


def build(tr: Tracker, st: dict, now: datetime) -> dict[str, Any]:
    day = lambda iso: datetime.fromisoformat(iso).astimezone(tr.tz).strftime("%Y-%m-%d")  # noqa: E731
    out: dict[str, Any] = {"stage": "baseline", "ok": False, "need": MIN_DAYS, "base": None, "after": None}
    if not st["baseline_start"] or not st["baseline_end"]:
        return out
    today = now.astimezone(tr.tz).strftime("%Y-%m-%d")
    b0, b1 = day(st["baseline_start"]), day(st["baseline_end"])
    full = {d: b for d, b in tr.day_buckets().items() if d < today and b["s"] >= MIN_HOURS * 3600 and b["dd"] >= MIN_DD}
    base = {d: b for d, b in full.items() if b0 <= d < b1}
    final = bool(st["best"])
    start = day(st["best"]["t"]) if final else (now - timedelta(days=RUNNING_DAYS)).astimezone(tr.tz).strftime("%Y-%m-%d")
    # dny v režimu Jen měřit běží s původním nastavením, do „po“ nepatří
    after = {d: b for d, b in full.items() if d > max(start, b1) and b["prof"].get("measure", 0.0) < 0.1 * b["s"]}
    after = dict(list(after.items())[-MAX_AFTER:])
    out["stage"] = "final" if final else "running"

    temp = lambda b: b["out_sum"] / b["out_n"] if b["out_n"] else None  # noqa: E731
    base, after = ({d: b for d, b in g.items() if temp(b) is not None} for g in (base, after))

    def near(group: dict, other: dict, tol: float = OUT_TOL) -> dict:
        if not other:
            return {}
        t = [temp(b) for b in other.values()]
        return {d: b for d, b in group.items() if min(t) - tol <= temp(b) <= max(t) + tol}
    ub, ua = near(base, after), near(after, base)

    wx = score.weather([list(near(base, ub, WX_TOL).values()), list(near(after, ub, WX_TOL).values())])

    # měřák příkonu se použije, jen když měřil v obou obdobích, jinak se porovnává odhad s odhadem
    used = [*ub.values(), *ua.values()]
    real = bool(used) and all(b["er_n"] > 0.9 * b["s"] for b in used)
    if not real:
        base, after, ub, ua = ({d: {**b, "er_n": 0.0} for d, b in g.items()} for g in (base, after, ub, ua))

    def side(group: dict, pick: dict) -> dict:
        pts = []
        for d, b in group.items():
            m = _metrics(b)
            if not real and (m["cap"] or 0) > CAP_DAY:
                m["e"] = None
            pts.append({"date": d, "used": d in pick, **{k: m[k] for k in ("out", "dd", "an", "tuv", "starts", "e", "house", "dev", "cop")}})
        return {"from": min(group, default=None), "to": max(group, default=None), "n": len(group), "used": len(pick), "days": pts,
                "m": _metrics(_merge(list(pick.values()))) if pick else None}
    out.update(base=side(base, ub), after=side(after, ua), real=real)
    if len(ub) < MIN_DAYS or len(ua) < MIN_DAYS:
        return out
    m0, m1 = out["base"]["m"], out["after"]["m"]
    dd = (m0["dd"] + m1["dd"]) / 2
    norm = {k: [score.at_weather(x, o, k, wx) for x, o in ((m0, m1), (m1, m0))] for k in ("an", "pump", "e_h", "starts_h")}
    norm["starts"] = [h + x["starts_d"] for h, x in zip(norm.pop("starts_h"), (m0, m1))]   # starty s TUV na počasí nezávisí
    norm["tuv"] = [m0["tuv"], m1["tuv"]]
    norm["e"] = [(x["e_h"] or 0) / x["dd"] * dd + (x["e_d"] or 0) for x in (m0, m1)]
    changes = _with_ci(list(ub.values()), list(ua.values()), wx)
    guess = score.blind(m1, m0)
    if guess and changes["e"]["v"] is not None:
        norm["e"][1] = norm["e"][0] * (1 + changes["e"]["v"])
    out.update(ok=True, dd=dd, norm=norm, changes=changes, guess=guess)
    return out
