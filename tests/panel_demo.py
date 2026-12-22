"""Vytvoří ukázková data panelu ze simulace (40 dní, Automaticky) a stránku tests/panel_demo/index.html,
na které jde panel zobrazit bez Home Assistant. Potřebuje balík homeassistant (venv).
Spuštění: python tests/panel_demo.py  → otevřít tests/panel_demo/index.html přes jednoduchý server.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

import test_simulace as T  # noqa: E402
from homeassistant.util import dt as dt_util  # noqa: E402

import custom_components  # noqa: E402  (ve venv může existovat jiný balík custom_components)
custom_components.__path__ = [os.path.join(ROOT, "custom_components"), *custom_components.__path__]
from custom_components.tc_optimalizace import runtime as R  # noqa: E402

DAYS = 60
T.START = (dt_util.utcnow() - timedelta(days=DAYS)).replace(minute=0, second=0, microsecond=0)
dt_util.set_default_time_zone(T.TZ)
opt, tr, house, _ = T.run(DAYS, "suggest", T.House(), approve_all=True)
opt.mode = "suggest"
if not opt.st["pending"]:
    opt.st["pending"] = {"id": 999, "kind": "curve_step", "title": "Snížit teplotu vody o 1 °C (pásmo −3 až 2 °C)",
                         "detail": "Posledních dní dům držel teplotu (odchylka +0.02 °C, čerpadlo běželo 45 % času).",
                         "data": {"band": "−3 až 2 °C", "delta": -1}, "created": dt_util.utcnow().isoformat()}

rt = object.__new__(R.Runtime)
rt.tracker, rt.opt, rt.desired = tr, opt, {"korekce": house.korekce, "night": house.night}
rt.ents = {k: v for k, v in R.INPUTS.items()}
rt.cfg = R.DEFAULTS
NAMES = {"number.tc_ekv_voda_horni": ("Ekviterm – horní teplota vody", "°C"), "number.tc_ekv_voda_spodni": ("Ekviterm – spodní teplota vody", "°C"),
         "number.tc_ekv_venkovni_spodni": ("Ekviterm – spodní venkovní teplota", "°C"), "number.tc_ekv_venkovni_horni": ("Ekviterm – horní venkovní teplota", "°C"),
         "number.tc_ekv_korekce": ("Korekce ekvitermní teploty", "°C"), "number.tc_tuv_pozadovana_teplota": ("TUV požadovaná teplota", "°C"),
         "switch.tc_tuv_zapnuto": ("Ohřev TUV", ""), "switch.tc_nocni_rezim": ("Noční režim", ""), "select.tc_nocni_rezim_od": ("Noční režim od", ""),
         "select.tc_nocni_rezim_do": ("Noční režim do", ""), "switch.tc_topeni": ("Topení", ""), "number.tc_topeni_uspora_teplota": ("Topení teplota úspora", "°C"),
         "number.tc_letni_rezim_teplota": ("Teplota pro letní režim", "°C"), "switch.tc_provoz": ("Hlavní vypínač TČ", "")}


def items(old: bool) -> dict:
    v = [39.0, 26.0, -20.0, 17.0, 0.0, 44.0, True, False, "22:00", "07:00", True, 22.5, 21.0, True]
    if not old:
        v[0], v[4], v[7] = house.w_hi - 1, float(house.korekce), house.night
    return {e: {"v": x, "name": n, "unit": u, "info": e.endswith("provoz")} for (e, (n, u)), x in zip(NAMES.items(), v)}


opt.add_backup(T.START, "Před optimalizací (automatická)", items(True), auto=True)
opt.add_backup(dt_util.utcnow() - timedelta(days=3), "Ruční záloha", items(False))
rt.current_items = lambda settled=True: items(False)
now = dt_util.utcnow()
for h, eid, a, b, key, ok in ((30, "number.tc_ekv_voda_horni", 39.0, 38.0, "w_hi", True), (3, "number.tc_ekv_korekce", 0.0, 2.0, "korekce", True),
                              (2, "switch.tc_nocni_rezim", False, True, "night", False), (0, "select.tc_nocni_rezim_od", "22:00", "00:00", "night_from", None)):
    rec = opt.note_write(now - timedelta(hours=h), {"eid": eid, "name": NAMES[eid][0], "unit": NAMES[eid][1], "from": a, "to": b,
                                                    "why": opt.why(key, b, now)})
    rec.update(ok=ok, err="Časový limit" if ok is False else "")
for h, eid, a, b, by in ((26, "number.tc_ekv_voda_spodni", 26.0, 25.0, "plc"), (1, "number.tc_ekv_korekce", 2.0, 1.0, "ha")):
    opt.note_manual(now - timedelta(hours=h), {"eid": eid, "name": NAMES[eid][0], "unit": NAMES[eid][1], "from": a, "to": b, "by": by})
opt.vent(now, 30)
opt._vent(now - timedelta(hours=5), now, "dům náhle klesl o 0,4 °C za 25 min, obvykle klesne o 0,1 °C za 6,5 h")
if len(opt.st["dyn"]["events"]) > 2:
    opt.st["dyn"]["events"][-2]["bad"] = "user"
vals = house.readings(dt_util.utcnow())
rt.values = lambda: vals
rt.snap = rt.snapshot(dt_util.utcnow(), vals)
data = json.loads(json.dumps(rt.panel_data(), default=str))

out = os.path.join(HERE, "panel_demo")
os.makedirs(out, exist_ok=True)
shutil.copy(os.path.join(ROOT, "custom_components", "tc_optimalizace", "frontend", "tc-optimalizace-panel.js"), out)
with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
    f.write(f"""<!DOCTYPE html><html lang="cs"><head><meta charset="utf-8"><title>Ukázka panelu</title>
<meta name="viewport" content="width=device-width">
<style>:root{{--primary-color:#03a9f4;--primary-background-color:#fafafa;--card-background-color:#fff;
--primary-text-color:#212121;--secondary-text-color:#727272;--divider-color:#e0e0e0;--secondary-background-color:#f0f0f0;
--accent-color:#ff9800;--error-color:#db4437;--success-color:#43a047;--warning-color:#ffa600;--info-color:#039be5}}
.dark{{--primary-background-color:#111;--card-background-color:#1c1c1c;--primary-text-color:#e1e1e1;
--secondary-text-color:#9b9b9b;--divider-color:#333;--secondary-background-color:#2a2a2a;--app-header-background-color:#1c1c1c;background:#111}}
body{{margin:0}}</style></head><body>
<script type="module">
import "./tc-optimalizace-panel.js";
const data = {json.dumps(data, ensure_ascii=False)};
// ?card = karta do dashboardu, ?dark = tmavý motiv
const q = new URLSearchParams(location.search);
document.documentElement.classList.toggle("dark", q.has("dark"));
const el = document.createElement(q.has("card") ? "tc-optimalizace-card" : "tc-optimalizace-panel");
if (q.has("card")) el.setConfig({{ type: "custom:tc-optimalizace-card" }});
document.body.append(el);
const mq = matchMedia("(max-width: 870px)");
el.narrow = mq.matches;
mq.onchange = () => {{ el.narrow = mq.matches; }};
el.addEventListener("hass-toggle-menu", () => console.log("hass-toggle-menu"));
el.hass = {{ user: {{ is_admin: true }}, callWS: async (m) => {{ console.log("WS", m); return data; }} }};
</script></body></html>""")
print("hotovo:", os.path.join(out, "index.html"), "dní:", len(data["days"]), "návrh:", bool(data["pending"]))
