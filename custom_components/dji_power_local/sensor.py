"""Sensors for DJI Power Local."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DjiPowerConfigEntry
from .entity import DjiPowerEntity, supports


@dataclass(frozen=True, kw_only=True)
class DjiSensorDescription(SensorEntityDescription):
    value: Callable[[dict[str, object]], object]


def _key(name: str) -> Callable[[dict[str, object]], object]:
    return lambda data: data.get(name)


def _power(key: str, name: str, enabled: bool = True) -> DjiSensorDescription:
    return DjiSensorDescription(
        key=key,
        name=name,
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=enabled,
        value=_key(key),
    )


SENSORS: tuple[DjiSensorDescription, ...] = (
    DjiSensorDescription(
        key="battery",
        name="Batterie",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=_key("battery"),
    ),
    _power("input_w", "Puissance d'entrée"),
    _power("output_w", "Puissance de sortie"),
    _power("ac_output_w", "Sortie AC"),
    _power("dc_output_w", "Sortie DC"),
    _power("usb_output_w", "Sortie USB", enabled=False),
    _power("ac_input_w", "Entrée secteur"),
    _power("sdc_input_w", "Entrée SDC", enabled=False),
    _power("solar_input_w", "Entrée solaire"),
    DjiSensorDescription(
        key="remaining_time_min",
        name="Autonomie restante",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
        value=_key("remaining_time_min"),
    ),
    DjiSensorDescription(
        key="recharge_time_min",
        name="Temps de recharge",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
        value=_key("recharge_time_min"),
    ),
    DjiSensorDescription(
        key="temperature",
        name="Température batterie",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value=_key("temperature"),
    ),
    DjiSensorDescription(
        key="cycle_count",
        name="Cycles de charge",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=_key("cycle_count"),
    ),
    DjiSensorDescription(
        key="capacity_wh",
        name="Capacité nominale",
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=_key("capacity_wh"),
    ),
    DjiSensorDescription(
        key="charge_limit",
        name="Limite de charge",
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=_key("charge_limit"),
    ),
    DjiSensorDescription(
        key="discharge_limit",
        name="Limite de décharge",
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=_key("discharge_limit"),
    ),
    DjiSensorDescription(
        key="firmware",
        name="Firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=_key("firmware"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DjiPowerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    for source in entry.runtime_data.sources:
        async_add_entities(DjiSensor(source, d) for d in SENSORS if supports(source, d.key))
        async_add_entities([ConnectionStatusSensor(source)])
        _track_expansion_packs(entry, source, async_add_entities)


def _track_expansion_packs(entry, source, async_add_entities) -> None:
    """Expansion batteries appear once the station has reported them."""
    known: set[str] = set()

    @callback
    def _add_packs() -> None:
        new = []
        for pack in source.data.get("expansion") or []:
            serial = str(pack["serial"])
            if serial not in known:
                known.add(serial)
                new.append(ExpansionBatterySensor(source, serial, pack["seq"]))
        if new:
            async_add_entities(new)

    entry.async_on_unload(source.add_listener(_add_packs))


class DjiSensor(DjiPowerEntity, SensorEntity):
    entity_description: DjiSensorDescription

    @property
    def native_value(self):
        return self.entity_description.value(self.manager.data)


class ConnectionStatusSensor(DjiPowerEntity, SensorEntity):
    """Explains why the station is (not) reachable; always available."""

    def __init__(self, source) -> None:
        super().__init__(
            source,
            SensorEntityDescription(
                key="connection_status",
                name="État de la connexion",
                entity_category=EntityCategory.DIAGNOSTIC,
                icon="mdi:bluetooth-connect",
            ),
        )

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> str:
        if self.manager.available:
            return "Connectée"
        return (self.manager.last_error or "Connexion en cours")[:255]


class ExpansionBatterySensor(DjiPowerEntity, SensorEntity):
    def __init__(self, source, serial: str, seq) -> None:
        super().__init__(
            source,
            SensorEntityDescription(
                key=f"expansion_{serial}_battery",
                name=f"Batterie d'extension {seq}",
                native_unit_of_measurement=PERCENTAGE,
                device_class=SensorDeviceClass.BATTERY,
                state_class=SensorStateClass.MEASUREMENT,
                suggested_display_precision=0,
            ),
        )
        self._serial = serial

    def _pack(self) -> dict | None:
        for pack in self.manager.data.get("expansion") or []:
            if pack["serial"] == self._serial:
                return pack
        return None

    @property
    def available(self) -> bool:
        return super().available and self._pack() is not None

    @property
    def native_value(self):
        pack = self._pack()
        return pack["battery"] if pack else None

    @property
    def extra_state_attributes(self):
        pack = self._pack() or {}
        return {
            "cycles": pack.get("cycle_count"),
            "capacite_wh": pack.get("capacity_wh"),
            "temperature": pack.get("temperature"),
        }
