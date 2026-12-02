"""DJI Power Local: read DJI Power stations over Bluetooth or the DJI cloud."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .entity import supports
from .const import CONF_MODE, CONF_MODEL_CODE, CONF_PAIR_KEY, MODE_CLOUD

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.SWITCH, Platform.LIGHT, Platform.SELECT]

type DjiPowerConfigEntry = ConfigEntry


async def async_setup_entry(hass: HomeAssistant, entry: DjiPowerConfigEntry) -> bool:
    if entry.data.get(CONF_MODE) == MODE_CLOUD:
        from .cloud_manager import CloudAccountManager

        account = CloudAccountManager(hass, entry)
        await account.async_setup()
        entry.runtime_data = account
        _remove_unsupported_entities(hass, entry)
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        account.async_start()
        return True

    from .manager import StationManager

    manager = StationManager(
        hass,
        entry.data[CONF_ADDRESS],
        entry.data[CONF_PAIR_KEY],
        entry.data[CONF_MODEL_CODE],
        entry.title,
    )
    entry.runtime_data = manager
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await manager.async_start()
    return True


def _remove_unsupported_entities(hass: HomeAssistant, entry: DjiPowerConfigEntry) -> None:
    """Earlier versions created Bluetooth-only entities for cloud stations."""
    registry = er.async_get(hass)
    sources = {source.unique_key: source for source in entry.runtime_data.sources}
    for reg in er.async_entries_for_config_entry(registry, entry.entry_id):
        key_prefix, _, key = reg.unique_id.partition("_")
        source = sources.get(key_prefix)
        if source is not None and not supports(source, key):
            registry.async_remove(reg.entity_id)


async def async_unload_entry(hass: HomeAssistant, entry: DjiPowerConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded
