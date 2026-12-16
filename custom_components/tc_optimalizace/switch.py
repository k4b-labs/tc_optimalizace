"""Hlavní vypínač optimalizace."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import TcEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([EnabledSwitch(entry.runtime_data, "zapnuto")])


class EnabledSwitch(TcEntity, SwitchEntity):
    _attr_icon = "mdi:power"

    @property
    def is_on(self) -> bool:
        return self.rt.opt.st["enabled"]

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.rt.set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.rt.set_enabled(False)
