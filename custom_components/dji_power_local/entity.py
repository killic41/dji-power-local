"""Base entity."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity import Entity, EntityDescription

from .const import DOMAIN
from .manager import StationManager


class DjiPowerEntity(Entity):
    """Entity fed by a StationManager push."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self, manager: StationManager, title: str, description: EntityDescription
    ) -> None:
        self.manager = manager
        self.entity_description = description
        self._attr_unique_id = f"{manager.address}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, manager.address)},
            connections={(CONNECTION_BLUETOOTH, manager.address)},
            name=title,
            manufacturer="DJI",
            model=manager.model_name,
            sw_version=manager.data.get("firmware"),
        )

    @property
    def available(self) -> bool:
        return self.manager.available

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.manager.add_listener(self.async_write_ha_state))
