"""DJI Power Local: read DJI Power stations over local Bluetooth."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import HomeAssistant

from .const import CONF_MODEL_CODE, CONF_PAIR_KEY
from .manager import StationManager

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]

type DjiPowerConfigEntry = ConfigEntry[StationManager]


async def async_setup_entry(hass: HomeAssistant, entry: DjiPowerConfigEntry) -> bool:
    manager = StationManager(
        hass,
        entry.data[CONF_ADDRESS],
        entry.data[CONF_PAIR_KEY],
        entry.data[CONF_MODEL_CODE],
    )
    entry.runtime_data = manager
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await manager.async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DjiPowerConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded
