"""Zkouška v opravdovém Home Assistant (bez webového rozhraní): přidání integrace přes průvodce,
entity, zápisy do „TČ“ (falešné entity Teco WEB), websocket pro panel, obnovení a odebrání.

Potřebuje balík homeassistant (např. ve venv): python tests/ha_smoke.py
"""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
from datetime import timedelta
from types import SimpleNamespace

from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOMAIN = "tc_optimalizace"

STATES = {
    "sensor.tc_vykon": "0", "binary_sensor.tc_topeni_okruh_1_aktivni": "on", "binary_sensor.tc_tuv_ohrev": "off",
    "binary_sensor.tc_bivalent_stupen_1": "off", "binary_sensor.tc_bivalent_stupen_2": "off",
    "binary_sensor.tc_stav_zobrazeni_an": "off",
    "sensor.tc_akumulacni_nadrz_teplota": "30.1", "sensor.tc_dum_teplota": "22.5", "sensor.tc_venkovni_teplota": "1.7",
    "number.tc_topeni_uspora_teplota": "22.5", "sensor.tc_ekv_voda_vypocet": "31", "sensor.tc_tuv_teplota": "44.7",
    "binary_sensor.tc_nocni_rezim_aktivni": "off", "number.tc_ekv_korekce": "0.0", "switch.tc_nocni_rezim": "off",
    "select.tc_nocni_rezim_od": "22:00", "select.tc_nocni_rezim_do": "07:00",
    "number.tc_ekv_voda_horni": "39.0", "number.tc_ekv_voda_spodni": "26.0",
    "number.tc_ekv_venkovni_spodni": "-20.0", "number.tc_ekv_venkovni_horni": "17.0", "switch.tc_topeni": "on",
    "number.tc_tuv_pozadovana_teplota": "44.0", "binary_sensor.tc_cirkulace_bezi": "off", "binary_sensor.tc_letni_rezim": "off",
    "number.tc_letni_rezim_teplota": "21.0", "switch.tc_tuv_zapnuto": "on", "switch.cirkulace_tuv_zasuvka": "off", "sensor.tc_cas_plc": "12:00",
    "sensor.tc_venkovni_prumer_24h": "2.1",
}
TIMES = [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 30)]
calls: list = []


async def main() -> None:
    cfg = tempfile.mkdtemp(prefix="ha_tco_")
    shutil.copytree(os.path.join(ROOT, "custom_components"), os.path.join(cfg, "custom_components"))
    open(os.path.join(cfg, "custom_components", "__init__.py"), "w").close()   # přednost před jinými custom_components
    sys.path.insert(0, cfg)
    hass = core.HomeAssistant(cfg)
    await hass.config.async_set_time_zone("Europe/Prague")
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await bootstrap.async_load_base_functionality(hass)
    await async_setup_component(hass, "homeassistant", {})
    # webové části HA nejsou v této zkoušce: označit jako načtené a podstrčit náhradu http
    for c in ("http", "frontend", "panel_custom", "websocket_api", "logbook"):
        hass.config.components.add(c)

    class FakeHttp:
        async def async_register_static_paths(self, configs):
            calls.append(("static", [c.url_path for c in configs]))
    hass.http = FakeHttp()
    from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
    cards = hass.data[DATA_EXTRA_MODULE_URL] = set()         # skripty, které frontend načte na každé stránce
    await async_setup_component(hass, "persistent_notification", {})
    hass.set_state(core.CoreState.running)

    for eid, st in STATES.items():
        attrs = {"options": TIMES} if eid.startswith("select.") else {}
        hass.states.async_set(eid, st, attrs)

    async def set_value(call):
        calls.append(("number", call.data["entity_id"], call.data["value"]))
        assert isinstance(call.data["value"], float)
        hass.states.async_set(call.data["entity_id"], str(call.data["value"]))

    async def sw(call, on):
        for eid in [call.data["entity_id"]] if isinstance(call.data["entity_id"], str) else call.data["entity_id"]:
            calls.append(("switch", eid, on))
            hass.states.async_set(eid, "on" if on else "off")

    async def sel(call):
        calls.append(("select", call.data["entity_id"], call.data["option"]))
        hass.states.async_set(call.data["entity_id"], call.data["option"], {"options": TIMES})

    hass.services.async_register("number", "set_value", set_value)
    async def sw_on(c):
        await sw(c, True)

    async def sw_off(c):
        await sw(c, False)

    hass.services.async_register("switch", "turn_on", sw_on)
    hass.services.async_register("switch", "turn_off", sw_off)
    hass.services.async_register("select", "select_option", sel)

    # --- průvodce přidáním (časovače zrychlené, aby se ověřil skutečný běh a uložení)
    import custom_components.tc_optimalizace.runtime as rtmod  # noqa: E402
    rtmod.TICK_SECONDS, rtmod.SAVE_SECONDS = 1, 2
    import threading
    ticks = {"n": 0, "bad": 0}
    orig_tick = rtmod.Runtime._tick
    def counted(self, now):
        ticks["n"] += 1
        if threading.current_thread() is not threading.main_thread():
            ticks["bad"] += 1
        return orig_tick(self, now)
    rtmod.Runtime._tick = counted
    assert await async_setup_component(hass, DOMAIN, {})
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert r["type"] == "form", r
    data = {k: v for k, v in [(k, None) for k in ()]}
    from custom_components.tc_optimalizace.const import INPUTS  # noqa: E402 (cesta z config_dir)
    data = dict(INPUTS)
    data["mode"] = "measure"
    r = await hass.config_entries.flow.async_configure(r["flow_id"], data)
    assert r["type"] == "create_entry", r
    await hass.async_block_till_done(wait_background_tasks=True)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.state is config_entries.ConfigEntryState.LOADED, entry.state
    assert len(cards) == 1 and "tc-optimalizace-panel.js" in next(iter(cards)), cards      # karta pro dashboardy
    ents = sorted(s.entity_id for s in hass.states.async_all() if "optimalizace" in s.entity_id)
    print("entity:", len(ents))
    for e in ents:
        print("  ", e, "=", hass.states.get(e).state)
    assert hass.states.get("select.tc_optimalizace_rezim").state == "measure"

    # --- nastavení (ozubené kolečko): oba formuláře se musí otevřít a uložit
    for step in ("settings", "entities"):
        r = await hass.config_entries.options.async_init(entry.entry_id)
        assert r["type"] == "menu" and step in r["menu_options"], r
        r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": step})
        assert r["type"] == "form" and r["step_id"] == step, r
        values = {"max_writes": 100} if step == "settings" else dict(INPUTS)
        r = await hass.config_entries.options.async_configure(r["flow_id"], values)
        assert r["type"] == "create_entry", r
        await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.options["max_writes"] == 100 and entry.options["power"] == INPUTS["power"], entry.options
    assert entry.state is config_entries.ConfigEntryState.LOADED, entry.state

    # --- skutečný běh: minutový krok v hlavním vlákně a uložení dat na disk
    n0 = ticks["n"]
    await asyncio.sleep(4.5)
    await hass.async_block_till_done(wait_background_tasks=True)
    print("kroků za 4,5 s:", ticks["n"] - n0, "· mimo hlavní vlákno:", ticks["bad"])
    assert ticks["n"] - n0 >= 3 and ticks["bad"] == 0, ticks
    import json as _json
    sp = os.path.join(cfg, ".storage", f"{DOMAIN}.{entry.entry_id}")
    for _ in range(30):
        if os.path.exists(sp):
            break
        await asyncio.sleep(0.2)
    assert os.path.exists(sp), "data se neuložila na disk"
    saved = _json.load(open(sp, encoding="utf-8"))["data"]
    assert saved["tracker"]["cur"] is not None and saved["opt"]["st"]["baseline_start"], saved.keys()
    print("uloženo na disk:", os.path.getsize(sp), "B")
    # --- znovunačtení (jako restart): naměřená data a stav zůstanou
    bs = entry.runtime_data.opt.st["baseline_start"]
    secs = sum(b["s"] for b in entry.runtime_data.tracker.hours.values())
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    rt2 = entry.runtime_data
    print("po znovunačtení: začátek měření", rt2.opt.st["baseline_start"] == bs, "· naměřeno s", round(secs), "→", round(sum(b["s"] for b in rt2.tracker.hours.values())))
    assert rt2.opt.st["baseline_start"] == bs and sum(b["s"] for b in rt2.tracker.hours.values()) >= secs > 0

    # --- simulovaný provoz: kompresor běží / stojí
    rt = entry.runtime_data
    for i in range(6):
        hass.states.async_set("sensor.tc_vykon", "100" if i % 2 == 0 else "0")
        await hass.async_block_till_done(wait_background_tasks=True)
        rt.tracker.advance(dt_util.utcnow() + timedelta(minutes=10 * (i + 1)))
    assert not calls or all(c[0] == "static" for c in calls), calls      # Jen měřit nic nezapisuje

    # --- websocket data pro panel
    from custom_components.tc_optimalizace import ws_data  # noqa: E402
    sent = {}
    conn = SimpleNamespace(send_result=lambda i, d: sent.update(d=d), send_error=lambda *a: sent.update(err=a))
    ws_data.__wrapped__(hass, conn, {"id": 1}) if hasattr(ws_data, "__wrapped__") else ws_data(hass, conn, {"id": 1})
    assert "d" in sent, sent
    assert "dhw_findings" in sent["d"] and "summer_findings" in sent["d"], sorted(sent["d"])
    assert sent["d"]["an"]["helper"] == "binary_sensor.tc_stav_zobrazeni_an", sent["d"]["an"]
    assert hass.states.get("sensor.tc_optimalizace_an_ohrevy_dnes"), ents
    print("panel data klíče:", sorted(sent["d"].keys())[:12], "…")

    # --- hlavní vypínač, zálohy a jejich obnovení (přes stejné volání jako panel)
    from custom_components.tc_optimalizace import ws_action  # noqa: E402

    async def act(**kw):
        conn.user = SimpleNamespace(is_admin=True)
        ws_action.__wrapped__(hass, conn, {"id": 2, **kw}) if hasattr(ws_action, "__wrapped__") else ws_action(hass, conn, {"id": 2, **kw})
        for _ in range(3):
            await hass.async_block_till_done(wait_background_tasks=True)
            await asyncio.sleep(0.05)
        return sent["d"]
    d = await act(action="disable")
    assert d["enabled"] is False and hass.states.get("switch.tc_optimalizace_zapnuto").state == "off"
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.tc_optimalizace_zapnuto"}, blocking=True) if False else await act(action="enable")
    assert hass.states.get("switch.tc_optimalizace_zapnuto").state == "on"
    assert d["backups"] and d["backups"][-1]["auto"], "před optimalizací má vzniknout automatická záloha"
    d = await act(action="vent", hours=2)
    assert len(d["vents"]) == 1, d["vents"]
    d = await act(action="unvent", t=d["vents"][0]["t"])
    assert d["vents"] == [] and "status" in d["resp"], d["resp"]
    await act(action="dyn_bad", t="nic")
    await act(action="resp_again")
    d = await act(action="backup", name="Moje")
    bk = d["backups"][0]
    assert bk["name"] == "Moje" and bk["items"]["number.tc_ekv_voda_horni"]["v"] == 39.0, bk
    assert "switch.cirkulace_tuv_zasuvka" not in bk["items"], "zásuvka není nastavení PLC"
    hass.states.async_set("number.tc_ekv_voda_horni", "35.0")
    hass.states.async_set("select.tc_nocni_rezim_od", "20:00", {"options": TIMES})
    hass.services.async_register("select", "select_option", sel)
    hass.services.async_register("switch", "turn_on", sw_on)
    hass.services.async_register("switch", "turn_off", sw_off)
    d = await act(action="restore_backup", backup_id=bk["id"])
    for _ in range(3):
        rt._tick(dt_util.utcnow() + timedelta(minutes=5))
        await hass.async_block_till_done(wait_background_tasks=True)
    assert float(hass.states.get("number.tc_ekv_voda_horni").state) == 39.0 and hass.states.get("select.tc_nocni_rezim_od").state == "22:00"
    assert rt.opt.st["job"] is None, rt.opt.st["job"]
    wl = {w["eid"]: w for w in rt.opt.st["writelog"]}       # přehled zápisů: co, z čeho na co, proč a jak dopadly
    w = wl["number.tc_ekv_voda_horni"]
    assert (w["from"], w["to"], w["ok"]) == (35.0, 39.0, True) and "Moje" in w["why"], w
    assert rt.panel_data()["writes"]["n"] == len(rt.opt.st["writelog"]), rt.opt.st["writes"]
    print("zálohy:", [b["name"] for b in rt.opt.st["backups"]])
    calls.clear()
    rt.last_write.clear()
    from homeassistant.components.select import SERVICE_SELECT_OPTION  # noqa: F401
    rt.set_mode("measure")

    # --- režim Automaticky: hned se uloží původní hodnoty, výchozí stav se měří (zatím nic nemění)
    rt.set_mode("auto")
    await hass.async_block_till_done(wait_background_tasks=True)
    print("stav:", hass.states.get("sensor.tc_optimalizace_stav").state)
    assert rt.opt.st["originals"]["korekce"] == 0.0 and rt.opt.st["originals"]["night_from"] == "22:00"
    assert rt.opt.st["originals"]["w_hi"] == 39.0 and rt.opt.st["originals"]["w_lo"] == 26.0, rt.opt.st["originals"]

    # --- výchozí stav v režimu Automaticky: po startu HA (hodnoty nenačtené) ani potom se nic nezapisuje
    assert rt.opt.st["phase"] == "baseline"
    ctl = {e: hass.states.get(e) for e in ("number.tc_ekv_korekce", "switch.tc_nocni_rezim")}
    rt.opt.st["manlog"].clear()
    for e in ctl:
        hass.states.async_set(e, "unavailable")
    rt._tick(dt_util.utcnow() + timedelta(minutes=5))
    await hass.async_block_till_done(wait_background_tasks=True)
    rt.opt.st["phase"] = "curve"                              # mimo výchozí stav: nenačtená hodnota se také nezapisuje
    rt._tick(dt_util.utcnow() + timedelta(minutes=10))
    await hass.async_block_till_done(wait_background_tasks=True)
    rt.opt.st["phase"], rt.opt.st["curve"] = "baseline", {}
    for e, s in ctl.items():
        hass.states.async_set(e, s.state, s.attributes)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not [c for c in calls if c[0] != "static"], calls
    assert rt.opt.st["manlog"] == [], rt.opt.st["manlog"]

    # --- změny mimo integraci: na TČ, v HA uživatelem, během výpadku
    hass.states.async_set("number.tc_ekv_korekce", "1.0")
    await hass.async_block_till_done(wait_background_tasks=True)
    hass.services.async_register("number", "set_value", set_value)
    await hass.services.async_call("number", "set_value", {"entity_id": "number.tc_ekv_voda_horni", "value": 40.0},
                                   blocking=True, context=core.Context(user_id="u"))
    hass.states.async_set("number.tc_ekv_voda_spodni", "unavailable")
    hass.states.async_set("number.tc_ekv_voda_spodni", "27.0")
    await hass.async_block_till_done(wait_background_tasks=True)
    man = [(m["eid"], m["from"], m["to"], m["by"]) for m in rt.opt.st["manlog"]]
    assert man == [("number.tc_ekv_korekce", 0.0, 1.0, "plc"), ("number.tc_ekv_voda_horni", 39.0, 40.0, "ha"),
                   ("number.tc_ekv_voda_spodni", 26.0, 27.0, "plc")], man
    assert len(rt.panel_data()["manual"]) == 3 and rt.panel_data()["report"]["stage"] == "baseline"
    rt._tick(dt_util.utcnow() + timedelta(minutes=15))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert float(hass.states.get("number.tc_ekv_korekce").state) == 1.0, "ruční změna ve výchozím stavu zůstane"
    for e, v in (("number.tc_ekv_korekce", "0.0"), ("number.tc_ekv_voda_horni", "39.0"), ("number.tc_ekv_voda_spodni", "26.0")):
        hass.states.async_set(e, v)
    await hass.async_block_till_done(wait_background_tasks=True)
    rt._tick(dt_util.utcnow() + timedelta(minutes=20))
    assert rt.opt.st["originals"]["w_hi"] == 39.0 and rt.opt.st["originals"]["korekce"] == 0.0
    calls.clear()
    rt.last_write.clear()
    n_man = len(rt.opt.st["manlog"])

    # integrace načetla platformu select, ta registruje vlastní select.select_option: vrátit náhradu
    hass.services.async_register("select", "select_option", sel)

    # --- vynutit hysterezi (jako by testy už proběhly) a ověřit zápisy korekce při startu / stání
    rt.opt.st["phase"] = "curve"
    rt.opt.st["levers"]["hyst"]["status"] = "accepted"
    rt.opt.st["levers"]["cap"]["status"] = "accepted"
    rt.opt.st["cap_min_out"] = -5.0
    rt.opt.st["cfit"]["pts"] = [37, 25]
    rt.opt.st["summer"]["value"] = 18.0                     # jako by se křivka už proložila
    rt.opt.st["levers"]["pump"]["status"] = "accepted"
    hass.states.async_set("binary_sensor.tc_topeni_okruh_1_aktivni", "on")
    await hass.async_block_till_done(wait_background_tasks=True)
    hass.states.async_set("binary_sensor.tc_topeni_okruh_1_aktivni", "off")  # čerpadlo se zastavilo, dům na 22,5
    await hass.async_block_till_done(wait_background_tasks=True)
    hass.states.async_set("sensor.tc_vykon", "80")
    await hass.async_block_till_done(wait_background_tasks=True)
    await asyncio.sleep(0.1)
    await hass.async_block_till_done(wait_background_tasks=True)
    print("zápisy:", [c for c in calls if c[0] != "static"])
    assert any(c[:2] == ("number", "number.tc_ekv_korekce") and abs(c[2]) == 2.0 for c in calls), calls
    assert ("switch", "switch.tc_nocni_rezim", True) in calls, calls
    assert ("select", "select.tc_nocni_rezim_od", "00:00") in calls, calls
    assert ("select", "select.tc_nocni_rezim_do", "23:30") in calls, calls
    assert ("number", "number.tc_ekv_voda_horni", 37.0) in calls, calls
    assert ("number", "number.tc_ekv_voda_spodni", 25.0) in calls, calls
    assert ("number", "number.tc_letni_rezim_teplota", 18.0) in calls, calls
    assert not any(c[1] == "number.tc_tuv_pozadovana_teplota" for c in calls if len(c) > 1), "TUV se nesmí měnit"
    assert ("switch", "switch.tc_topeni", False) in calls, calls          # pauza čerpadla
    assert rt.opt.st["pump"]["owned"]
    assert len(rt.opt.st["manlog"]) == n_man, rt.opt.st["manlog"][n_man:]      # vlastní zápisy nejsou „vaše změna“
    assert all(w["why"] and w["ok"] is True for w in rt.opt.st["writelog"]), rt.opt.st["writelog"]
    for w in rt.opt.st["writelog"]:
        print("  ", w["name"], w["from"], "→", w["to"], "|", w["why"])
    hass.states.async_set("binary_sensor.tc_nocni_rezim_aktivni", "on")

    # --- obnovit původní nastavení
    await hass.services.async_call("button", "press", {"entity_id": "button.tc_optimalizace_obnovit_puvodni"}, blocking=True)
    for _ in range(3):
        rt._tick(dt_util.utcnow() + timedelta(minutes=5))
        await hass.async_block_till_done(wait_background_tasks=True)
        await asyncio.sleep(0.05)
    for k in ("number.tc_ekv_korekce", "switch.tc_nocni_rezim", "select.tc_nocni_rezim_od", "select.tc_nocni_rezim_do",
              "number.tc_ekv_voda_horni", "number.tc_ekv_voda_spodni", "switch.tc_topeni"):
        print("  po obnovení", k, "=", hass.states.get(k).state)
    assert hass.states.get("switch.tc_nocni_rezim").state == "off"
    assert hass.states.get("select.tc_nocni_rezim_od").state == "22:00"
    assert hass.states.get("select.tc_nocni_rezim_do").state == "07:00"
    assert float(hass.states.get("number.tc_ekv_voda_horni").state) == 39.0
    assert float(hass.states.get("number.tc_ekv_voda_spodni").state) == 26.0
    assert float(hass.states.get("number.tc_letni_rezim_teplota").state) == 21.0
    assert hass.states.get("switch.tc_topeni").state == "on", "Topení se musí zapnout zpět"
    assert rt.opt.mode == "measure"

    # --- zastavení uprostřed topení v blocích: vrátí se topení i korekce
    hass.states.async_set("number.tc_ekv_korekce", "-10.0")
    hass.states.async_set("switch.tc_topeni", "off")
    rt.opt.st["pump"].update(owned=True, pause=dt_util.utcnow().isoformat(), block=1)
    rt.opt.st["safe_until"] = None
    await rt.release_heating()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert float(hass.states.get("number.tc_ekv_korekce").state) == 0.0, "korekce se po bloku musí vrátit"
    assert hass.states.get("switch.tc_topeni").state == "on"

    # --- odebrání integrace: znovu nastavit „cizí“ hodnoty a ověřit, že se vrátí původní
    hass.states.async_set("number.tc_ekv_korekce", "3.0")
    rt.opt.st["pump"].update(owned=True, pause=dt_util.utcnow().isoformat())
    hass.states.async_set("switch.tc_topeni", "off")
    assert (await hass.config_entries.async_remove(entry.entry_id))["require_restart"] is False
    await hass.async_block_till_done(wait_background_tasks=True)
    print("po odebrání korekce =", hass.states.get("number.tc_ekv_korekce").state,
          "· entit integrace:", sum(1 for s in hass.states.async_all() if "optimalizace" in s.entity_id))
    assert float(hass.states.get("number.tc_ekv_korekce").state) == 0.0
    assert not cards, cards
    assert hass.states.get("switch.tc_topeni").state == "on", "po odebrání musí být Topení zapnuté"
    assert not os.path.exists(os.path.join(cfg, ".storage", f"{DOMAIN}.{entry.entry_id}"))
    await hass.async_stop(force=True)
    print("HA ZKOUŠKA OK")


if __name__ == "__main__":
    asyncio.run(main())
