"""Base entity, shared by Bluetooth stations and cloud stations."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity, EntityDescription

from .const import DOMAIN


class DjiPowerEntity(Entity):
    """Entity fed by a source (StationManager or CloudStation) push."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, source: Any, description: EntityDescription) -> None:
        self.manager = source
        self.entity_description = description
        self._attr_unique_id = f"{source.unique_key}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, source.unique_key)},
            connections=source.connections,
            name=source.name,
            manufacturer="DJI",
            model=source.model_name,
            serial_number=source.serial,
        )

    @property
    def available(self) -> bool:
        return self.manager.available

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.manager.add_listener(self.async_write_ha_state))


def supports(source, key: str) -> bool:
    """Cloud stations only report part of what Bluetooth gives."""
    keys = getattr(source, "supported_keys", None)
    if keys is None or key in keys:
        return True
    return key.startswith(getattr(source, "supported_prefixes", ()) or ("\0",))
