"""Co se z měření dá říct o domě a o topení, srozumitelně pro panel (bez závislosti na Home Assistant)."""
from __future__ import annotations

from datetime import datetime, timedelta

from . import dyn as dyn_obs
from .energy import COP_PER_K
from .tracker import Tracker, summarize

TANK_KWH_K = 0.2326        # teplo na 1 °C v nádrži 200 l
DAYS = 14


def _cz(v: float, d: int = 1) -> str:
    return f"{v:.{d}f}".replace(".", ",")


def house_loss(tr: Tracker, now: datetime) -> float | None:
    """Tepelná ztráta domu [kW na 1 °C rozdílu] z dodaného tepla a denostupňů za poslední dny."""
    s = summarize(tr.window(now - timedelta(days=DAYS), now, lambda k, b: k not in tr.vent))
    if s["hours"] < 72 or s["dd"] < 20 or not s["q_h"]:
        return None
    return s["q_h"] / (s["dd"] * 24)


def findings(tr: Tracker, now: datetime, vals: dict, dyn: dict) -> list[dict]:
    out: list[dict] = []
    ua, sp, o24 = house_loss(tr, now), vals.get("setpoint") or 22.0, tr.out_avg(now)
    if ua:
        out.append({"k": "Ztráty domu", "v": f"asi {_cz(ua * max(0.0, sp))} kW při 0 °C venku",
                    "t": f"Při −10 °C by dům potřeboval asi {_cz(ua * (sp + 10))} kW. Odhad ±30 %, počítá i s teplem od slunce a lidí."})
    ds = dyn_obs.stats(dyn)
    if ds["d1"] is not None:
        out.append({"k": "Jak rychle dům chladne", "v": f"o 0,1 °C za {dyn_obs._hm(ds['d1'])}",
                    "t": f"Po zapnutí podlahy začne teplota stoupat asi za {dyn_obs._hm(ds['r1'])}." if ds["r1"] is not None else ""})
    else:
        out.append({"k": "Jak rychle dům chladne", "v": "zatím nezměřeno", "t": "Zjistí to měření odezvy domu."})
    s = summarize(tr.last_hours(now, 72))
    a = tr.an_stats(now, 72)
    if s["an_per_day"] is not None and s["an_per_day"] >= 1 and s["comp_h"]:
        text = ""
        kw = s["q_h"] / s["comp_h"]
        need = ua * max(0.0, sp - o24) if ua and o24 is not None else None
        if need and a["on_diff"] is not None and a["off_diff"] is not None:
            store = TANK_KWH_K * max(0.0, a["off_diff"] - a["on_diff"])
            if kw > 1.3 * need:
                text = (f"TČ při topení dodává asi {_cz(kw)} kW, ale dům teď potřebuje jen asi {_cz(need)} kW. Do nádrže se mezi "
                        f"zapnutím a vypnutím vejde jen asi {_cz(store)} kWh, takže se rychle nahřeje a TČ zase vypne.")
                if s["an_per_day"] > 10:
                    text += " Pomoct může menší výkon, širší rozmezí teplot nádrže a topení v blocích."
            else:
                text = f"TČ při topení dodává asi {_cz(kw)} kW a dům potřebuje asi {_cz(need)} kW, takže výkon zhruba odpovídá."
        run = f", jeden ohřev trvá asi {a['run']:.0f} min" if a["run"] else ""
        out.append({"k": "Proč TČ často startuje" if s["an_per_day"] > 10 else "Jak často TČ startuje",
                    "v": f"nádrž se nahřívá {s['an_per_day']:.0f}× denně{run}", "t": text})
    if s["target_mean"] is not None and s["q_h"]:
        out.append({"k": "Teplota vody do topení", "v": f"průměrně {_cz(s['target_mean'], 0)} °C",
                    "t": f"Každý °C dolů ušetří asi {_cz(COP_PER_K * 100)} % elektřiny na topení. Jak nízko může jít, zjistí ladění ekvitermní křivky."})
    return out
