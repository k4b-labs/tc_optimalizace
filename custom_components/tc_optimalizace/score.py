"""Hodnocení změn: převod měření na srovnatelné ukazatele, celkové skóre a slovní porovnání."""
from __future__ import annotations

from math import exp
from typing import Any

from .tracker import merge, new_bucket, summarize

# úprava se přijme, jen když v domě není znatelně chladněji: průměr nejvýš o 0,1 °C níž, čas pod
# požadovanou (o víc než 0,25 °C) nejvýš o 3 % delší než bez úpravy
COMFORT_DEV = 0.10
COMFORT_BELOW = 0.03
MIN_GAIN = 0.03         # nejmenší celkové zlepšení, aby se změna nechala
MIN_HEAT = 0.85         # se změnou musí TČ dodat aspoň tolik tepla (na stejné počasí) co bez ní, jinak si ho půjčuje z podlahy
CAP_DIFF = 0.1          # o tolik se musí lišit podíl času s omezeným výkonem, aby nešlo teplo odhadnout z výkonu v %
MAX_E_WORSE = 0.03      # spotřeba se nesmí zhoršit o víc
# skóre = úspora spotřeby + váha × úbytek zapínání (100 % zapínání méně má cenu tolika % spotřeby)
W_AN, W_TUV, W_PUMP = 0.20, 0.10, 0.05

# (klíč, název, práh, od kterého jde o změnu)
CHANGES = [("e", "spotřeba", 0.02), ("an", "ohřevy AN", 0.05), ("tuv", "ohřevy TUV", 0.05),
           ("starts", "starty TČ", 0.05), ("pump", "starty čerpadla podlahy", 0.05)]


def metrics(s: dict) -> dict[str, Any]:
    """Ukazatele období (za den) z výstupu summarize()."""
    days = s["hours"] / 24 if s["hours"] else None
    day = lambda v: None if not days or v is None else v / days  # noqa: E731
    return {
        "hours": s["hours"], "dd": day(s["dd"]), "out": s["out_mean"],
        "an": s["an_per_day"], "an_run": s["an_run_avg"], "an_h": None if s["an_frac"] is None else s["an_frac"] * 24,
        "tuv": day(s["tuv_starts"]), "starts": day(s["starts_h"] + s["starts_d"]),
        "starts_h": day(s["starts_h"]), "starts_d": day(s["starts_d"]), "cap": s["cap_frac"], "real": s["real"],
        "pct": s["pct_avg"], "rate": s["an_rate"],
        "e": day(s["e_tot"]), "e_h": day(s["e_h"]), "e_d": day(s["e_d"]), "cop": s["cop_h"],
        "pump": day(s["pump_starts"]), "pump_h": None if s["pump_duty"] is None else s["pump_duty"] * 24,
        "circ": day(s["circ_h"]), "biv": day(s["biv_h_min"]), "tank": s["tank_mean"],
        "house": s["house_mean"], "dev": s["dev_mean"], "below": s["below_frac"],
    }


def _rel(a: float | None, b: float | None) -> float | None:
    return None if a is None or not b else a / b - 1


# co která úprava může ovlivnit (zbytek je při porovnání jen náhodný rozdíl dnů, do skóre se nebere)
SCOPE = {"dhw": ("e", "tuv"), "hyst": ("e", "an", "starts", "pump"), "pump": ("e", "an", "starts", "pump"),
         "cap": ("e", "an", "starts", "pump"), "block": ("e", "an", "starts", "pump")}


HEAT_LEVERS = ("hyst", "pump", "cap", "block")


WX = {"an": "an_starts", "starts_h": "starts_h", "pump": "pump_starts"}
WX_DAYS, WX_SPREAD, WX_MAX = 5, 10.0, 0.25     # nejméně volných dní, rozptyl teplot (součet čtverců, °C²), největší změna na °C


def weather(groups: list[list[dict]]) -> dict[str, float | None]:
    """O kolik (relativně na 1 °C venku) se v tomto domě mění počet ohřevů AN, startů a spuštění čerpadla. Počty nejsou
    úměrné denostupňům: při mírnějším počasí TČ často startuje víc. groups = celé dny se stejným nastavením, sklon se
    počítá jen uvnitř skupin, aby se do něj nepletl vliv změny. None = málo dat, použijí se denostupně."""
    gs = [g for g in ([b for b in g if b["out_n"] and b["s"]] for g in groups) if len(g) > 1]
    out: dict[str, float | None] = {}
    for key, src in WX.items():
        xx = xy = 0.0
        free = 0
        for g in gs:
            t = [b["out_sum"] / b["out_n"] for b in g]
            y = [b[src] * 86400 / b["s"] for b in g]
            tm, ym = sum(t) / len(t), sum(y) / len(y)
            if not ym:
                continue
            free += len(g) - 1
            xx += sum((a - tm) ** 2 for a in t)
            xy += sum((a - tm) * (v / ym - 1) for a, v in zip(t, y))
        out[key] = max(-WX_MAX, min(WX_MAX, xy / xx)) if free >= WX_DAYS and xx >= WX_SPREAD else None
    return out


def at_weather(x: dict, other: dict, key: str, wx: dict | None) -> float | None:
    """Hodnota období x (za den) přepočtená na počasí uprostřed mezi oběma obdobími."""
    v, k = x.get(key), (wx or {}).get(key)
    if v is None or not x.get("dd"):
        return None
    if k is None or x.get("out") is None or other.get("out") is None:
        return v / x["dd"] * (x["dd"] + other["dd"]) / 2
    return v * exp(k * (other["out"] - x["out"]) / 2)


def blind(m: dict, ref: dict) -> bool:
    """Teplo a spotřeba z odhadu se nedají porovnat: jen v jednom období byl omezený výkon. TČ pak hlásí asi poloviční
    výkon v %, ale nádrž ohřívá skoro stejně rychle, takže odhad by ukázal úsporu, která není. Kolik tepla opravdu dodalo, viz heat_ratio()."""
    return not (m.get("real") and ref.get("real")) and abs((m.get("cap") or 0) - (ref.get("cap") or 0)) > CAP_DIFF


def heat_ratio(m: dict, ref: dict) -> float | None:
    """Kolik tepla na stejné počasí dodalo TČ v m proti ref. Když byl jen v jednom období omezený výkon, opraví se odhad
    podle toho, jak rychle se skutečně ohřívala nádrž; bez toho údaje None."""
    fix = 1.0
    if blind(m, ref):
        if not all((x.get("pct") or 0) > 0 and (x.get("rate") or 0) > 0 for x in (m, ref)):
            return None
        said, seen = m["pct"] / ref["pct"], m["rate"] / ref["rate"]
        fix = max(min(said, 1.0), min(max(said, 1.0), seen)) / said
    q = [(x["e_h"] or 0) * (x["cop"] or 0) / x["dd"] if (x.get("dd") or 0) >= 0.5 else 0 for x in (m, ref)]
    return q[0] / q[1] * fix if q[0] and q[1] else None


def changes(m: dict, ref: dict, lever: str | None = None, same_heat: bool = False,
            wx: dict | None = None) -> dict[str, float | None]:
    """Relativní změny m proti ref přepočtené na stejné počasí (teplo na denostupně, počty podle wx z weather()); TUV na počasí nezávisí.
    Zkoušky topení (lever) střídají dny a podlaha si mezi nimi teplo půjčuje, proto se u nich porovnává
    stejné množství dodaného tepla: spotřeba podle COP, ohřevy a starty na kWh tepla. Když teplo nejde odhadnout (blind),
    bere se v obou obdobích stejné. U zkoušek topení se počítají jen starty pro topení."""
    d1, d0 = m.get("dd"), ref.get("dd")
    if not d1 or not d0 or d1 < 0.5 or d0 < 0.5:
        return {k: None for k, _, _ in CHANGES}
    guess = blind(m, ref)
    r = heat_ratio(m, ref) if lever in HEAT_LEVERS or same_heat else None
    dd = (d1 + d0) / 2
    heat = lambda x: (x["e_h"] or 0) / x["dd"] * dd  # noqa: E731
    tuv = lambda x: x["e_d"] or 0  # noqa: E731
    total = heat(ref) + tuv(ref)
    if lever == "dhw":
        de = (tuv(m) - tuv(ref)) / total if total else None
    elif guess:
        td = tuv(ref) * (m["tuv"] / ref["tuv"] if lever is None and m.get("tuv") and ref.get("tuv") else 1)
        de = (heat(ref) * ref["cop"] / m["cop"] + td) / total - 1 if total and m.get("cop") and ref.get("cop") else None
    elif r:
        de = (heat(ref) * ref["cop"] / m["cop"] + (tuv(m) if same_heat else tuv(ref))) / total - 1
    else:
        de = (heat(m) + tuv(m)) / total - 1 if total else None
    per = lambda k: _rel(at_weather(m, ref, k, wx), at_weather(ref, m, k, wx))  # noqa: E731
    an = per("an")
    if m.get("starts_h") is None or ref.get("starts_h") is None:       # uložené výsledky starších verzí
        starts = per("starts")
        starts = None if starts is None else (1 + starts) / (r or 1) - 1
    else:
        # na počasí závisí jen starty pro topení, starty s ohřevem TUV ne
        total_s = lambda x, o, q: at_weather(x, o, "starts_h", wx) / q + (0 if lever else x["starts_d"])  # noqa: E731
        starts = _rel(total_s(m, ref, r or 1), total_s(ref, m, 1))
    out = {"e": de, "an": None if an is None else (1 + an) / (r or 1) - 1, "tuv": _rel(m.get("tuv"), ref.get("tuv")),
           "starts": starts, "pump": per("pump")}
    return {k: v if k in SCOPE.get(lever or "", out) else None for k, v in out.items()}


def uncertainty(pairs: list[tuple[dict, dict]], lever: str, wx: dict | None = None) -> float | None:
    """Nejistota skóre (směrodatná chyba) z rozdílů mezi dny: skóre se přepočítá pokaždé bez jedné dvojice dnů.
    pairs = [(den se změnou, den bez ní)] jako kbelíky z trackeru."""
    n = len(pairs)
    if n < 3:
        return None
    g = []
    for i in range(n):
        a = b = new_bucket()
        for j, (x, y) in enumerate(pairs):
            if j != i:
                a, b = merge(a, x), merge(b, y)
        v = evaluate(metrics(summarize(a)), metrics(summarize(b)), lever, wx)["gain"]
        if v is None:
            return None
        g.append(v)
    avg = sum(g) / n
    return ((n - 1) / n * sum((x - avg) ** 2 for x in g)) ** 0.5


def pct(v: float) -> str:
    return f"{'+' if v >= 0 else '−'}{abs(v) * 100:.0f} %"


def describe(ch: dict, lower: bool) -> list[str]:
    """Slovně, co se zlepšilo (lower) / zhoršilo; u všech ukazatelů je méně lépe."""
    out = []
    for k, name, thr in CHANGES:
        v = ch.get(k)
        if v is not None and (v <= -thr if lower else v >= thr):
            out.append(f"{name} {pct(v)}")
    return out


def evaluate(m: dict, ref: dict, lever: str | None = None, wx: dict | None = None) -> dict[str, Any]:
    """Porovná období se změnou (m) a bez ní (ref): skóre, pohodlí, co je lepší a horší, jestli změnu nechat."""
    ch = changes(m, ref, lever, wx=wx)
    if ch["e"] is None or ch["an"] is None and lever != "dhw":
        return {"accept": False, "gain": None, "changes": ch, "better": [], "worse": [], "comfort": True,
                "reason": "málo dat (chybí topná sezóna)"}
    comfort = (m["below"] or 0) <= (ref["below"] or 0) + COMFORT_BELOW and (m["dev"] or 0) >= (ref["dev"] or 0) - COMFORT_DEV
    biv = (m["biv"] or 0) <= (ref["biv"] or 0) + 10
    heat = heat_ratio(m, ref) if lever in HEAT_LEVERS else None
    short = heat is not None and heat < MIN_HEAT         # při trvalém používání by dům vychladl
    lim = lambda v: max(-1.0, min(1.0, v or 0.0))  # noqa: E731
    # rozhoduje horší z obou: ohřev přerušovaný zastavením kompresoru je jeden, ale startů stojí víc
    cycles = max((v for v in (ch["an"], ch["starts"]) if v is not None), default=None)
    gain = -(lim(ch["e"]) + W_AN * lim(cycles) + W_TUV * lim(ch["tuv"]) + W_PUMP * lim(ch["pump"]))
    better, worse = describe(ch, True), describe(ch, False)
    if not comfort:
        worse.append("v domě chladněji")
    if short:
        worse.append(f"TČ dodalo o {(1 - heat) * 100:.0f} % méně tepla, než dům potřebuje")
    if not biv:
        worse.append("častěji elektrokotel")
    reason = "; ".join(x for x in ("lepší: " + ", ".join(better) if better else "",
                                   "horší: " + ", ".join(worse) if worse else "") if x) or "bez znatelné změny"
    return {"accept": comfort and biv and not short and gain >= MIN_GAIN and ch["e"] <= MAX_E_WORSE, "gain": gain, "changes": ch,
            "better": better, "worse": worse, "comfort": comfort, "short": short, "biv": not biv, "reason": reason}
