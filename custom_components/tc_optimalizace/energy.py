"""Odhad tepla a spotřeby elektřiny TČ Mitsubishi PUHZ-SW100YHA (Power Inverter, R410A).

Body z technického listu (topný výkon / COP při výstupu vody 35 °C):
  A7/W35: 11,2 kW / 4,45    A2/W35: 8,0 kW / 3,62    A−7/W35: 8,5 kW / 2,89
  maximální příkon 5,08 kW, topný výkon dle EN 14511 10,48 kW.
Krajní body (−15 a +15 °C) jsou odhad (protažení křivky). Výkon 100 % se bere jako výkon z tabulky.

Úpravy:
  * teplota vody: COP klesá asi o 2,5 % na každý °C nad 35 °C (a roste pod 35 °C),
  * částečný výkon: invertor je při nižším výkonu účinnější, až o 15 % při malém výkonu,
  * start: každé spuštění kompresoru stojí navíc asi 0,05 kWh (rozběh, vyrovnání tlaků).

Je to ODHAD (přesnost asi ±20–30 %). Pro srovnání stejného domu před a po změně stačí,
protože chyba modelu je v obou obdobích podobná. S měřákem příkonu (volba v nastavení) se použije
skutečná spotřeba.
"""
from __future__ import annotations

COP_W35 = [(-15.0, 2.30), (-7.0, 2.89), (2.0, 3.62), (7.0, 4.45), (15.0, 5.20)]
CAP_KW = [(-15.0, 7.2), (-7.0, 8.5), (2.0, 8.0), (7.0, 11.2), (15.0, 12.0)]
MAX_EL_KW = 5.08
START_KWH = 0.05
COP_PER_K = 0.025
PARTLOAD_GAIN = 0.15


def interp(table: list[tuple[float, float]], x: float) -> float:
    if x <= table[0][0]:
        return table[0][1]
    for (x0, y0), (x1, y1) in zip(table, table[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return table[-1][1]


def heat_kw(pct: float, t_out: float) -> float:
    """Topný výkon [kW] při výkonu kompresoru pct (0–100 %)."""
    return max(0.0, min(pct, 100.0)) / 100.0 * interp(CAP_KW, t_out)


def cop(pct: float, t_out: float, t_water: float) -> float:
    c = interp(COP_W35, t_out)
    c *= 1.0 - COP_PER_K * (t_water - 35.0)
    c *= 1.0 + PARTLOAD_GAIN * (1.0 - max(0.0, min(pct, 100.0)) / 100.0)
    return max(1.5, min(c, 6.5))


def el_kw(pct: float, t_out: float, t_water: float) -> float:
    """Odhad elektrického příkonu [kW]."""
    if pct <= 0:
        return 0.0
    return min(MAX_EL_KW, heat_kw(pct, t_out) / cop(pct, t_out, t_water))
