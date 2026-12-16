"""Senzory: přehled provozu a stavu optimalizace."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfEnergy, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import MODE_NAMES
from .entity import TcEntity


def _r(v: float | None, n: int = 1) -> float | None:
    return None if v is None else round(v, n)


def _pct(v: float | None) -> float | None:
    return None if v is None else round(v * 100, 0)


@dataclass(frozen=True, kw_only=True)
class TcSensorDescription(SensorEntityDescription):
    value: Callable[[dict], Any]
    attrs: Callable[[dict], dict] | None = None


SENSORS: list[TcSensorDescription] = [
    TcSensorDescription(
        key="stav", icon="mdi:heat-pump-outline", value=lambda s: (s.get("status") or "")[:250],
        attrs=lambda s: {"rezim": MODE_NAMES.get(s.get("mode"), s.get("mode")), "faze": s.get("phase"),
                         "pasmo_venkovni_teploty": s.get("band"), "venkovni_prumer_24h": _r(s.get("out24")),
                         "pozadovane_hodnoty": s.get("desired")}),
    TcSensorDescription(
        key="navrh", icon="mdi:lightbulb-question-outline",
        value=lambda s: (s["pending"]["title"][:250] if s.get("pending") else "Žádný"),
        attrs=lambda s: {"popis": s["pending"]["detail"]} if s.get("pending") else {}),
    TcSensorDescription(
        key="posledni_akce", icon="mdi:history",
        value=lambda s: (s["last"]["msg"][:250] if s.get("last") else "—"),
        attrs=lambda s: {"cas": s["last"]["t"]} if s.get("last") else {}),
    TcSensorDescription(key="starty_dnes_topeni", icon="mdi:counter", state_class=SensorStateClass.MEASUREMENT,
                        value=lambda s: s["today"]["starts_h"]),
    TcSensorDescription(key="starty_dnes_tuv", icon="mdi:counter", state_class=SensorStateClass.MEASUREMENT,
                        value=lambda s: s["today"]["starts_d"]),
    TcSensorDescription(key="an_ohrevy_dnes", icon="mdi:storage-tank", state_class=SensorStateClass.MEASUREMENT,
                        value=lambda s: s["today"]["an_starts"]),
    TcSensorDescription(key="an_doba_dnes", icon="mdi:timer-outline", state_class=SensorStateClass.MEASUREMENT,
                        native_unit_of_measurement=UnitOfTime.MINUTES, value=lambda s: _r(s["today"]["an_h"] * 60, 0)),
    TcSensorDescription(key="an_delka_24h", icon="mdi:timer-outline", state_class=SensorStateClass.MEASUREMENT,
                        native_unit_of_measurement=UnitOfTime.MINUTES, value=lambda s: _r(s["h24"]["an_run_avg"])),
    TcSensorDescription(key="an_pauza_24h", icon="mdi:timer-pause-outline", state_class=SensorStateClass.MEASUREMENT,
                        native_unit_of_measurement=UnitOfTime.MINUTES, value=lambda s: _r(s["an"]["gap"])),
    TcSensorDescription(key="starty_24h", icon="mdi:counter", state_class=SensorStateClass.MEASUREMENT,
                        value=lambda s: s["h24"]["starts_h"] + s["h24"]["starts_d"]),
    TcSensorDescription(key="beh_prumer_24h", icon="mdi:timer-outline", state_class=SensorStateClass.MEASUREMENT,
                        native_unit_of_measurement=UnitOfTime.MINUTES, value=lambda s: _r(s["h24"]["run_h_avg"])),
    TcSensorDescription(key="cerpadlo_podlahy_24h", icon="mdi:pump", state_class=SensorStateClass.MEASUREMENT,
                        native_unit_of_measurement=PERCENTAGE, value=lambda s: _pct(s["h24"]["pump_duty"])),
    TcSensorDescription(key="spotreba_dnes", device_class=SensorDeviceClass.ENERGY,
                        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR, value=lambda s: _r(s["today"]["e_tot"], 2)),
    TcSensorDescription(key="spotreba_celkem", device_class=SensorDeviceClass.ENERGY,
                        state_class=SensorStateClass.TOTAL_INCREASING,
                        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR, value=lambda s: _r(s["totals"]["e"], 2)),
    TcSensorDescription(key="teplo_celkem", device_class=SensorDeviceClass.ENERGY,
                        state_class=SensorStateClass.TOTAL_INCREASING,
                        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR, value=lambda s: _r(s["totals"]["q"], 2)),
    TcSensorDescription(key="spotreba_na_denostupen_7d", icon="mdi:chart-line", state_class=SensorStateClass.MEASUREMENT,
                        native_unit_of_measurement="kWh/°Cd", value=lambda s: _r(s["d7"]["e_per_dd"], 3)),
    TcSensorDescription(key="cop_7d", icon="mdi:approximately-equal", state_class=SensorStateClass.MEASUREMENT,
                        value=lambda s: _r(s["d7"]["cop_h"], 2)),
    TcSensorDescription(key="korekce_ucena", icon="mdi:tune-vertical", device_class=SensorDeviceClass.TEMPERATURE,
                        native_unit_of_measurement=UnitOfTemperature.CELSIUS, value=lambda s: s.get("korekce_base")),
]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add(TcSensor(entry.runtime_data, d) for d in SENSORS)


class TcSensor(TcEntity, SensorEntity):
    entity_description: TcSensorDescription

    def __init__(self, rt, description: TcSensorDescription) -> None:
        super().__init__(rt, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        if not self.rt.snap:
            return None
        try:
            return self.entity_description.value(self.rt.snap)
        except (KeyError, TypeError):
            return None

    @property
    def extra_state_attributes(self) -> dict | None:
        if not self.rt.snap or not self.entity_description.attrs:
            return None
        try:
            return self.entity_description.attrs(self.rt.snap)
        except (KeyError, TypeError):
            return None
