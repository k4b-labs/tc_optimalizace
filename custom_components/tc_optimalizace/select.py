"""Volba režimu optimalizace."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import MODES
from .entity import TcEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([TcModeSelect(entry.runtime_data, "rezim")])


class TcModeSelect(TcEntity, SelectEntity):
    _attr_icon = "mdi:robot-outline"
    _attr_options = MODES

    @property
    def current_option(self) -> str:
        return self.rt.opt.mode

    async def async_select_option(self, option: str) -> None:
        self.rt.set_mode(option)
