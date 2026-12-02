"""Standby timers (cloud mode): screen, station, AC output."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DjiPowerConfigEntry
from . import cloud as c
from .entity import DjiPowerEntity

NAMES = {
    "screen_off_time": ("Veille de l'écran", "mdi:monitor-off"),
    "standby_time": ("Veille de la station", "mdi:power-sleep"),
    "ac_standby_time": ("Veille de la sortie AC", "mdi:power-socket-eu"),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DjiPowerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    for source in entry.runtime_data.sources:
        settings = getattr(source, "settings", None) or {}
        async_add_entities(StandbySelect(source, f) for f in c.display_fields(settings))


class StandbySelect(DjiPowerEntity, SelectEntity):
    def __init__(self, source, field: str) -> None:
        name, icon = NAMES[field]
        super().__init__(
            source,
            SelectEntityDescription(
                key=field, name=name, icon=icon, entity_category=EntityCategory.CONFIG,
            ),
        )
        self._options = c.DISPLAY_OPTIONS[field]
        self._attr_options = list(self._options)

    @property
    def current_option(self) -> str | None:
        value = self.manager.data.get(self.entity_description.key)
        return next((k for k, v in self._options.items() if v == value), None)

    async def async_select_option(self, option: str) -> None:
        field, seconds = self.entity_description.key, self._options[option]
        await self.manager.async_change_settings(
            lambda s: c.set_display(s, field, seconds),
            lambda s: c.parse_state(s).get(field) == seconds,
        )
