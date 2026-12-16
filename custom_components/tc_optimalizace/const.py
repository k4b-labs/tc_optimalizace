"""Konstanty integrace TČ Optimalizace."""
from __future__ import annotations

DOMAIN = "tc_optimalizace"
NAME = "TČ Optimalizace"
PANEL_URL = "tc-optimalizace"
PANEL_COMPONENT = "tc-optimalizace-panel"
STATIC_URL = "/tc_optimalizace_static"
STORAGE_VERSION = 1

TICK_SECONDS = 60          # jak často se vyhodnocuje stav
SAVE_SECONDS = 300         # jak často se ukládají data na disk

# --- vstupy (klíč -> výchozí entity_id z integrace Teco WEB s předponou tc_)
INPUTS: dict[str, str] = {
    "power": "sensor.tc_vykon",                                  # výkon kompresoru %
    "pump": "binary_sensor.tc_topeni_okruh_1_aktivni",           # čerpadlo podlahového topení běží
    "dhw": "binary_sensor.tc_tuv_ohrev",                         # ohřev TUV běží
    "biv": "binary_sensor.tc_bivalent_stupen_1",                 # bivalentní zdroj (elektrokotel) běží
    "biv2": "binary_sensor.tc_bivalent_stupen_2",
    "an": "binary_sensor.tc_stav_zobrazeni_an",                  # ohřev akumulační nádrže běží (pomocník; bez něj se dopočítá)
    "tank": "sensor.tc_akumulacni_nadrz_teplota",
    "house": "sensor.tc_dum_teplota",
    "out": "sensor.tc_venkovni_teplota",
    "setpoint": "number.tc_topeni_uspora_teplota",               # požadovaná teplota v domě
    "target": "sensor.tc_ekv_voda_vypocet",                      # teplota vody podle ekvitermy
    "dhw_temp": "sensor.tc_tuv_teplota",
    "night_active": "binary_sensor.tc_nocni_rezim_aktivni",
    # ovládané entity
    "korekce": "number.tc_ekv_korekce",
    "night": "switch.tc_nocni_rezim",
    "night_from": "select.tc_nocni_rezim_od",
    "night_to": "select.tc_nocni_rezim_do",
    "w_hi": "number.tc_ekv_voda_horni",                          # křivka: voda při spodní venkovní
    "w_lo": "number.tc_ekv_voda_spodni",                         # křivka: voda při horní venkovní
    "o_lo": "number.tc_ekv_venkovni_spodni",                     # křivka: spodní venkovní teplota
    "o_hi": "number.tc_ekv_venkovni_horni",                      # křivka: horní venkovní teplota
    "heat": "switch.tc_topeni",                                  # topení zapnuto (test pauz čerpadla)
    "dhw_set": "number.tc_tuv_pozadovana_teplota",               # jen čtení – integrace TUV nemění
    "dhw_on": "switch.tc_tuv_zapnuto",                           # vypínač ohřevu TUV (méně časté ohřevy; teplota se nemění)
    "circ": "binary_sensor.tc_cirkulace_bezi",
    "circ2": "switch.cirkulace_tuv_zasuvka",                     # cirkulace řízená mimo PLC (zásuvka), jen čtení
    "plc_time": "sensor.tc_cas_plc",                             # hodiny PLC (kontrola posunu)
    "summer_active": "binary_sensor.tc_letni_rezim",
    "summer_temp": "number.tc_letni_rezim_teplota",              # teplota pro letní režim (ovládá se)
    "out24_plc": "sensor.tc_venkovni_prumer_24h",
}
REQUIRED_INPUTS = ("power", "pump", "dhw", "tank", "house", "out", "setpoint", "korekce", "night")
CONTROL_KEYS = ("korekce", "night", "night_from", "night_to", "w_hi", "w_lo", "o_lo", "o_hi", "summer_temp")
CONF_EL_POWER = "el_power"      # volitelně skutečný příkon TČ (W nebo kW)

# --- režimy
MODE_MEASURE = "measure"
MODE_SUGGEST = "suggest"
MODE_AUTO = "auto"
MODES = [MODE_MEASURE, MODE_SUGGEST, MODE_AUTO]
MODE_NAMES = {MODE_MEASURE: "Jen měřit", MODE_SUGGEST: "Navrhovat (se schválením)", MODE_AUTO: "Automaticky"}

# --- nastavení (Možnosti integrace) a výchozí hodnoty
CONF_MODE = "mode"
CONF_BASELINE_DAYS = "baseline_days"
CONF_EXP_HOURS = "exp_hours"
CONF_CAP_MIN_OUT = "cap_min_out"
CONF_HYST = "hyst"
CONF_KOR_MIN = "kor_min"
CONF_KOR_MAX = "kor_max"
CONF_WATER_MIN = "water_min"
CONF_GUARD_DROP = "guard_drop"
CONF_SETTLE_DAYS = "settle_days"
CONF_MAX_WRITES = "max_writes"
CONF_BIV_KW = "biv_kw"

DEFAULTS = {
    CONF_MODE: MODE_MEASURE,
    CONF_BASELINE_DAYS: 4,      # dní měření výchozího stavu
    CONF_EXP_HOURS: 60,         # hodin v každé větvi testu (zkouška i srovnání)
    CONF_CAP_MIN_OUT: -2.0,     # omezení výkonu jen nad touto průměrnou venkovní teplotou (24 h)
    CONF_HYST: 2,               # o kolik °C korekce rozšíří hysterezi nádrže
    CONF_KOR_MIN: -8,           # meze korekce ekvitermy
    CONF_KOR_MAX: 6,
    CONF_WATER_MIN: 24.0,       # nejnižší povolená teplota vody
    CONF_GUARD_DROP: 0.5,       # pojistka: pokles teploty v domě pod požadovanou
    CONF_SETTLE_DAYS: 3,        # dní mezi změnami křivky (setrvačnost podlahy)
    CONF_MAX_WRITES: 120,       # nejvýše zápisů do PLC za den
    CONF_BIV_KW: 3.0,           # příkon bivalentního zdroje (1. stupeň)
}

# pásma průměrné venkovní teploty za 24 h, pro která se učí teplota vody
BANDS = [(-99, -8, "pod −8 °C"), (-8, -3, "−8 až −3 °C"), (-3, 2, "−3 až 2 °C"), (2, 7, "2 až 7 °C"), (7, 99, "nad 7 °C")]
