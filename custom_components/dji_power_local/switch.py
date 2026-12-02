"""Output switches (cloud mode): the AC, DC and USB outputs of each station."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DjiPowerConfigEntry
from . import cloud as c
from .entity import DjiPowerEntity

ICONS = {2: "mdi:power-socket-eu", 3: "mdi:usb", 4: "mdi:usb-port", 6: "mdi:car"}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DjiPowerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    for source in entry.runtime_data.sources:
        settings = getattr(source, "settings", None)
        if settings:
            async_add_entities(
                PortSwitch(source, ptype, seq, name)
                for ptype, seq, name in c.ports(settings)
            )


class PortSwitch(DjiPowerEntity, SwitchEntity):
    def __init__(self, source, ptype: int, seq: int, name: str) -> None:
        super().__init__(
            source,
            SwitchEntityDescription(
                key=c.port_key(ptype, seq),
                name=name,
                icon=ICONS.get(ptype, "mdi:power-plug"),
            ),
        )
        self._ptype = ptype
        self._seq = seq

    @property
    def is_on(self) -> bool | None:
        return self.manager.data.get(self.entity_description.key)

    async def _set(self, on: bool) -> None:
        key = self.entity_description.key
        await self.manager.async_change_settings(
            lambda s: c.set_port(s, self._ptype, self._seq, on),
            lambda s: c.parse_state(s).get(key) is on,
        )

    async def async_turn_on(self, **kwargs) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._set(False)
