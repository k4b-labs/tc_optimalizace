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
custom_components.__path__.insert(0, os.path.join(ROOT, "custom_components"))
from custom_components.tc_optimalizace import runtime as R  # noqa: E402

DAYS = 40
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
vals = house.readings(dt_util.utcnow())
rt.values = lambda: vals
rt.snap = rt.snapshot(dt_util.utcnow(), vals)
data = json.loads(json.dumps(rt.panel_data(), default=str))

out = os.path.join(HERE, "panel_demo")
os.makedirs(out, exist_ok=True)
shutil.copy(os.path.join(ROOT, "custom_components", "tc_optimalizace", "frontend", "tc-optimalizace-panel.js"), out)
with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
    f.write(f"""<!DOCTYPE html><html lang="cs"><head><meta charset="utf-8"><title>Ukázka panelu</title>
<style>:root{{--primary-color:#03a9f4;--primary-background-color:#fafafa;--card-background-color:#fff;
--primary-text-color:#212121;--secondary-text-color:#727272;--divider-color:#e0e0e0;--secondary-background-color:#f0f0f0;
--accent-color:#ff9800;--error-color:#db4437;--success-color:#43a047;--warning-color:#ffa600;--info-color:#039be5}}
body{{margin:0}}</style></head><body>
<tc-optimalizace-panel></tc-optimalizace-panel>
<script type="module">
import "./tc-optimalizace-panel.js";
const data = {json.dumps(data, ensure_ascii=False)};
const el = document.querySelector("tc-optimalizace-panel");
el.hass = {{ user: {{ is_admin: true }}, callWS: async (m) => {{ console.log("WS", m); return data; }} }};
</script></body></html>""")
print("hotovo:", os.path.join(out, "index.html"), "dní:", len(data["days"]), "návrh:", bool(data["pending"]))
