"""Tlačítka: schválit / zamítnout návrh, obnovit původní nastavení TČ."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import TcEntity

BUTTONS = {
    "schvalit": ("mdi:check-circle-outline", "approve"),
    "zamitnout": ("mdi:close-circle-outline", "reject"),
    "obnovit_puvodni": ("mdi:restore", "restore"),
}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add(TcButton(entry.runtime_data, k, icon, fn) for k, (icon, fn) in BUTTONS.items())


class TcButton(TcEntity, ButtonEntity):
    def __init__(self, rt, key: str, icon: str, fn: str) -> None:
        super().__init__(rt, key)
        self._attr_icon = icon
        self._fn = fn

    async def async_press(self) -> None:
        getattr(self.rt, self._fn)()
