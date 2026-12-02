"""Built-in lamp (cloud mode)."""

from __future__ import annotations

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ColorMode,
    LightEntity,
    LightEntityDescription,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DjiPowerConfigEntry
from . import cloud as c
from .entity import DjiPowerEntity

EFFECT_SOS = "SOS"
EFFECT_NORMAL = "Normal"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DjiPowerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    for source in entry.runtime_data.sources:
        light = (getattr(source, "settings", None) or {}).get("light")
        if isinstance(light, dict) and isinstance(light.get("data"), dict):
            async_add_entities([StationLight(source)])


class StationLight(DjiPowerEntity, LightEntity):
    _attr_color_mode = ColorMode.BRIGHTNESS
    _attr_supported_color_modes = {ColorMode.BRIGHTNESS}
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = [EFFECT_NORMAL, EFFECT_SOS]

    def __init__(self, source) -> None:
        super().__init__(
            source, LightEntityDescription(key="light", name="Lampe", icon="mdi:lightbulb")
        )

    @property
    def is_on(self) -> bool | None:
        state = self.manager.data.get("light_state")
        return None if state is None else state != c.LIGHT_OFF

    @property
    def brightness(self) -> int | None:
        pct = self.manager.data.get("light_pct")
        return None if pct is None else round(int(pct) * 255 / 100)

    @property
    def effect(self) -> str | None:
        state = self.manager.data.get("light_state")
        if state is None or state == c.LIGHT_OFF:
            return None
        return EFFECT_SOS if state == c.LIGHT_SOS else EFFECT_NORMAL

    async def _set(self, state: int, pct: int | None = None) -> None:
        await self.manager.async_change_settings(
            lambda s: c.set_light(s, state, pct),
            lambda s: c.parse_state(s).get("light_state") == state,
        )

    async def async_turn_on(self, **kwargs) -> None:
        if kwargs.get(ATTR_EFFECT) == EFFECT_SOS:
            await self._set(c.LIGHT_SOS)
        elif ATTR_BRIGHTNESS in kwargs:
            await self._set(c.LIGHT_ON, max(1, round(kwargs[ATTR_BRIGHTNESS] * 100 / 255)))
        else:
            await self._set(c.LIGHT_ON)

    async def async_turn_off(self, **kwargs) -> None:
        await self._set(c.LIGHT_OFF)
