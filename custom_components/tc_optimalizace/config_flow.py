"""Přidání a nastavení integrace v UI."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector

from .support import CONF_SUPPORT_REMINDER
from .const import (
    CONF_BASELINE_DAYS, CONF_BIV_KW, CONF_CAP_MIN_OUT, CONF_EL_POWER, CONF_EXP_HOURS, CONF_GUARD_DROP, CONF_HYST,
    CONF_KOR_MAX, CONF_KOR_MIN, CONF_MAX_WRITES, CONF_MODE, CONF_SETTLE_DAYS, CONF_WATER_MIN, DEFAULTS, DOMAIN,
    INPUTS, MODE_NAMES, MODES, NAME, REQUIRED_INPUTS,
)

DOMAINS = {
    "power": ["sensor"], "pump": ["binary_sensor", "switch"], "dhw": ["binary_sensor", "switch"],
    "biv": ["binary_sensor"], "biv2": ["binary_sensor"], "an": ["binary_sensor", "input_boolean"],
    "tank": ["sensor"], "house": ["sensor"],
    "out": ["sensor"], "setpoint": ["number", "sensor", "input_number"], "target": ["sensor"],
    "dhw_temp": ["sensor"], "night_active": ["binary_sensor"], "korekce": ["number"],
    "night": ["switch"], "night_from": ["select"], "night_to": ["select"],
    "w_hi": ["number"], "w_lo": ["number"], "o_lo": ["number"], "o_hi": ["number"], "heat": ["switch"],
    "dhw_set": ["number"], "circ": ["binary_sensor", "switch"], "dhw_on": ["switch"],
    "circ2": ["switch", "binary_sensor", "input_boolean"], "plc_time": ["sensor"],
    "summer_active": ["binary_sensor"],
    "summer_temp": ["number"], "out24_plc": ["sensor"],
}


def _entities_schema(hass: HomeAssistant, cur: dict) -> vol.Schema:
    fields: dict[Any, Any] = {}
    for key, default in INPUTS.items():
        val = cur.get(key)
        if val is None and hass.states.get(default):
            val = default
        sel = selector.EntitySelector(selector.EntitySelectorConfig(domain=DOMAINS[key]))
        if key in REQUIRED_INPUTS:
            fields[vol.Required(key, description={"suggested_value": val})] = sel
        else:
            fields[vol.Optional(key, description={"suggested_value": val})] = sel
    fields[vol.Optional(CONF_EL_POWER, description={"suggested_value": cur.get(CONF_EL_POWER)})] = \
        selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor", device_class="power"))
    return vol.Schema(fields)


def _num(lo: float, hi: float, step: float, unit: str | None = None) -> selector.NumberSelector:
    cfg = selector.NumberSelectorConfig(min=lo, max=hi, step=step, mode=selector.NumberSelectorMode.BOX)
    if unit is not None:        # HA nepřijme unit_of_measurement=None, formulář by se neotevřel
        cfg["unit_of_measurement"] = unit
    return selector.NumberSelector(cfg)


def _settings_schema(cur: dict) -> vol.Schema:
    g = lambda k: cur.get(k, DEFAULTS[k])  # noqa: E731
    return vol.Schema({
        vol.Required(CONF_BASELINE_DAYS, default=g(CONF_BASELINE_DAYS)): _num(2, 21, 1, "dní"),
        vol.Required(CONF_EXP_HOURS, default=g(CONF_EXP_HOURS)): _num(24, 240, 12, "h"),
        vol.Required(CONF_CAP_MIN_OUT, default=g(CONF_CAP_MIN_OUT)): _num(-15, 15, 1, "°C"),
        vol.Required(CONF_HYST, default=g(CONF_HYST)): _num(1, 4, 1, "°C"),
        vol.Required(CONF_KOR_MIN, default=g(CONF_KOR_MIN)): _num(-10, 0, 1, "°C"),
        vol.Required(CONF_KOR_MAX, default=g(CONF_KOR_MAX)): _num(0, 10, 1, "°C"),
        vol.Required(CONF_WATER_MIN, default=g(CONF_WATER_MIN)): _num(20, 35, 1, "°C"),
        vol.Required(CONF_GUARD_DROP, default=g(CONF_GUARD_DROP)): _num(0.3, 2.0, 0.1, "°C"),
        vol.Required(CONF_SETTLE_DAYS, default=g(CONF_SETTLE_DAYS)): _num(2, 10, 1, "dní"),
        vol.Required(CONF_MAX_WRITES, default=g(CONF_MAX_WRITES)): _num(20, 400, 10),
        vol.Required(CONF_BIV_KW, default=g(CONF_BIV_KW)): _num(0, 12, 0.5, "kW"),
        vol.Optional(CONF_SUPPORT_REMINDER, default=cur.get(CONF_SUPPORT_REMINDER, True)): bool,
    })


def _missing(hass: HomeAssistant, data: dict) -> dict[str, str]:
    return {k: "entity_missing" for k in REQUIRED_INPUTS if not data.get(k) or not hass.states.get(data[k])}


class TcOptimalizaceConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _missing(self.hass, user_input)
            if not errors:
                return self.async_create_entry(title=NAME, data=user_input)
        schema = _entities_schema(self.hass, user_input or {}).extend({
            vol.Required(CONF_MODE, default=(user_input or {}).get(CONF_MODE, DEFAULTS[CONF_MODE])):
                selector.SelectSelector(selector.SelectSelectorConfig(
                    options=[selector.SelectOptionDict(value=m, label=MODE_NAMES[m]) for m in MODES],
                    translation_key="mode")),
        })
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return TcOptimalizaceOptionsFlow()


class TcOptimalizaceOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["settings", "entities"])

    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        cur = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None:
            return self.async_create_entry(data={**self.config_entry.options, **user_input})
        return self.async_show_form(step_id="settings", data_schema=_settings_schema(cur))

    async def async_step_entities(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        cur = {**self.config_entry.data, **self.config_entry.options}
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _missing(self.hass, user_input)
            if not errors:
                opts = {**self.config_entry.options}
                for k in list(INPUTS) + [CONF_EL_POWER]:
                    opts[k] = user_input.get(k)
                return self.async_create_entry(data=opts)
        return self.async_show_form(step_id="entities", data_schema=_entities_schema(self.hass, cur), errors=errors)
