"""TČ Optimalizace: měří provoz tepelného čerpadla, zkouší úpravy a sama je vyhodnocuje.

Vše je v integraci: entity, panel v postranním menu, uložená data. Po odebrání integrace se vrátí
původní nastavení TČ a data se smažou.
"""
from __future__ import annotations

import logging
import os

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN, MODES, NAME, PANEL_COMPONENT, PANEL_URL, STATIC_URL
from .runtime import Runtime, async_restore_on_remove
from .support import async_setup_support

_LOGGER = logging.getLogger(__name__)
PLATFORMS = ["sensor", "select", "button", "switch"]
VERSION = "0.10.2"
MODULE_URL = f"{STATIC_URL}/tc-optimalizace-panel.js?v={VERSION}"
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    websocket_api.async_register_command(hass, ws_data)
    websocket_api.async_register_command(hass, ws_action)
    return True


def _runtime(hass: HomeAssistant) -> Runtime | None:
    for entry in hass.config_entries.async_entries(DOMAIN):
        rt = getattr(entry, "runtime_data", None)
        if isinstance(rt, Runtime):
            return rt
    return None


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/data"})
@callback
def ws_data(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    rt = _runtime(hass)
    if not rt:
        connection.send_error(msg["id"], "not_loaded", "Integrace TČ Optimalizace není načtená")
        return
    connection.send_result(msg["id"], rt.panel_data())


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/action",
    vol.Required("action"): vol.In(["approve", "reject", "restore", "mode", "enable", "disable", "backup", "restore_backup", "delete_backup",
                                     "vent", "unvent", "dyn_bad", "dyn_ok", "resp_again"]),
    vol.Optional("mode"): vol.In(MODES),
    vol.Optional("backup_id"): int,
    vol.Optional("hours"): vol.All(vol.Coerce(float), vol.Range(min=0, max=48)),
    vol.Optional("t"): vol.All(str, vol.Length(max=40)),
    vol.Optional("name"): vol.All(str, vol.Length(max=80)),
})
@websocket_api.require_admin
@callback
def ws_action(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    rt = _runtime(hass)
    if not rt:
        connection.send_error(msg["id"], "not_loaded", "Integrace TČ Optimalizace není načtená")
        return
    a = msg["action"]
    if a == "approve":
        rt.approve()
    elif a == "reject":
        rt.reject()
    elif a == "restore":
        rt.restore()
    elif a == "mode" and msg.get("mode"):
        rt.set_mode(msg["mode"])
    elif a in ("enable", "disable"):
        rt.set_enabled(a == "enable")
    elif a == "backup":
        rt.create_backup(msg.get("name"))
    elif a == "restore_backup" and "backup_id" in msg:
        rt.restore_backup(msg["backup_id"])
    elif a == "delete_backup" and "backup_id" in msg:
        rt.delete_backup(msg["backup_id"])
    elif a == "vent":
        rt.vent(msg.get("hours", 0))
    elif a == "unvent" and "t" in msg:
        rt.unvent(msg["t"])
    elif a in ("dyn_bad", "dyn_ok") and "t" in msg:
        rt.dyn_mark(msg["t"], a == "dyn_bad")
    elif a == "resp_again":
        rt.resp_again()
    connection.send_result(msg["id"], rt.panel_data())


async def _register_panel(hass: HomeAssistant) -> None:
    from homeassistant.components import panel_custom
    from homeassistant.components.http import StaticPathConfig

    if not hass.data.get(f"{DOMAIN}_static"):
        path = os.path.join(os.path.dirname(__file__), "frontend")
        await hass.http.async_register_static_paths([StaticPathConfig(STATIC_URL, path, False)])
        hass.data[f"{DOMAIN}_static"] = True
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL,
        webcomponent_name=PANEL_COMPONENT,
        sidebar_title=NAME,
        sidebar_icon="mdi:heat-pump-outline",
        module_url=MODULE_URL,
        embed_iframe=False,
        require_admin=False,
    )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    await async_setup_support(hass, DOMAIN, NAME)
    rt = Runtime(hass, entry)
    entry.runtime_data = rt
    await rt.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    try:
        await _register_panel(hass)
    except Exception:                       # panel je jen přehled, integrace funguje i bez něj
        _LOGGER.exception("TČ Optimalizace: panel se nepodařilo zaregistrovat")
    try:
        from homeassistant.components.frontend import add_extra_js_url
        add_extra_js_url(hass, MODULE_URL)  # karta tc-optimalizace-card do libovolného dashboardu, bez ručního přidání zdroje
    except Exception:
        _LOGGER.exception("TČ Optimalizace: kartu pro dashboardy se nepodařilo zaregistrovat")
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    return True


async def _options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    rt: Runtime = entry.runtime_data
    await rt.async_stop()
    from homeassistant.components.frontend import async_remove_panel, remove_extra_js_url
    async_remove_panel(hass, PANEL_URL)
    try:
        remove_extra_js_url(hass, MODULE_URL)
    except Exception:                       # karta se nezaregistrovala
        _LOGGER.debug("TČ Optimalizace: karta nebyla zaregistrovaná")
    return ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await async_restore_on_remove(hass, entry)
