"""Společný základ entit."""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, NAME
from .runtime import Runtime


class TcEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, rt: Runtime, key: str) -> None:
        self.rt = rt
        self._attr_unique_id = f"{rt.entry.entry_id}_{key}"
        self._attr_translation_key = key
        # pevné entity_id nezávislé na jazyce HA (např. sensor.tc_optimalizace_stav)
        self.entity_id = f"{self._platform_domain()}.tc_optimalizace_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, rt.entry.entry_id)}, name=NAME, manufacturer="K4B Labs",
            model="Optimalizace tepelného čerpadla", entry_type=DeviceEntryType.SERVICE)

    def _platform_domain(self) -> str:
        for base, dom in (("SensorEntity", "sensor"), ("SelectEntity", "select"), ("ButtonEntity", "button"), ("SwitchEntity", "switch")):
            if any(c.__name__ == base for c in type(self).__mro__):
                return dom
        return "sensor"

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, self.rt.signal, self.async_write_ha_state))
