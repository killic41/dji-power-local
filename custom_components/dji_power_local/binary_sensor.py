"""Binary sensors for DJI Power Local."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DjiPowerConfigEntry
from .entity import DjiPowerEntity, supports

BINARY_SENSORS = (
    BinarySensorEntityDescription(
        key="charging",
        name="En charge",
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
    ),
    BinarySensorEntityDescription(
        key="ac_enabled",
        name="Sortie AC activée",
        device_class=BinarySensorDeviceClass.POWER,
    ),
    BinarySensorEntityDescription(
        key="maintenance_charging",
        name="Charge de maintenance",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    BinarySensorEntityDescription(
        key="cloud_connected",
        name="Connectée au cloud DJI",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DjiPowerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    for source in entry.runtime_data.sources:
        async_add_entities(
            DjiBinarySensor(source, d) for d in BINARY_SENSORS if supports(source, d.key)
        )
        async_add_entities([ConnectedBinarySensor(source)])


class DjiBinarySensor(DjiPowerEntity, BinarySensorEntity):
    @property
    def is_on(self) -> bool | None:
        value = self.manager.data.get(self.entity_description.key)
        return None if value is None else bool(value)


class ConnectedBinarySensor(DjiPowerEntity, BinarySensorEntity):
    """On while the station sends data (Bluetooth link or DJI cloud); always available."""

    def __init__(self, source) -> None:
        super().__init__(
            source,
            BinarySensorEntityDescription(
                key="connected",
                name="Connectée",
                device_class=BinarySensorDeviceClass.CONNECTIVITY,
            ),
        )

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return bool(self.manager.available)
