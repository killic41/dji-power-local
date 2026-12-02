"""Home Assistant level tests with a fake station (no Bluetooth needed).

Run with pytest-homeassistant-custom-component installed.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.dji_power_local import protocol as p
from custom_components.dji_power_local.const import (
    CONF_MODEL_CODE,
    CONF_PAIR_KEY,
    DOMAIN,
    LEGACY_DOMAIN,
)

ADDRESS = "AA:BB:CC:DD:EE:01"
KEY = "0123456789abcdef0123456789abcdef"

from tests.test_protocol import CAPTURED_KEYED_CONFIG, CAPTURED_REPORT  # noqa: E402


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations, hass: HomeAssistant):
    hass.config.components.add("bluetooth_adapters")
    hass.config.components.add("bluetooth")
    yield


class FakeStation:
    instances: list[FakeStation] = []

    def __init__(self, ble_device, pair_key, model_code):
        self.data: dict = {}
        self._listeners = set()
        self._disconnect = set()
        self.connected = False
        FakeStation.instances.append(self)

    is_connected = property(lambda self: self.connected)

    def set_ble_device(self, dev):
        pass

    def add_listener(self, cb):
        self._listeners.add(cb)
        return lambda: self._listeners.discard(cb)

    def add_disconnect_listener(self, cb):
        self._disconnect.add(cb)
        return lambda: self._disconnect.discard(cb)

    async def connect(self):
        self.connected = True
        self.push(p.parse_config(CAPTURED_KEYED_CONFIG))

    async def refresh(self):
        pass

    async def disconnect(self):
        self.connected = False

    def push(self, update):
        self.data.update(update)
        for cb in tuple(self._listeners):
            cb()


async def test_setup_creates_entities(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Station Test",
        unique_id="aa:bb:cc:dd:ee:01",
        data={CONF_ADDRESS: ADDRESS, CONF_PAIR_KEY: KEY, CONF_MODEL_CODE: 0x97},
    )
    entry.add_to_hass(hass)
    FakeStation.instances.clear()
    with (
        patch("custom_components.dji_power_local.manager.DjiPowerStation", FakeStation),
        patch(
            "custom_components.dji_power_local.manager.bluetooth.async_ble_device_from_address",
            return_value=MagicMock(address=ADDRESS),
        ),
        patch(
            "custom_components.dji_power_local.manager.bluetooth.async_register_callback",
            return_value=lambda: None,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        station = FakeStation.instances[0]
        station.push(p.parse_report(CAPTURED_REPORT))
        await hass.async_block_till_done()

        assert hass.states.get("sensor.station_test_batterie").state == "47.0"
        assert hass.states.get("sensor.station_test_temperature_batterie").state == "25.1"
        assert hass.states.get("sensor.station_test_firmware").state == "01.00.1100"
        assert hass.states.get("sensor.station_test_etat_de_la_connexion").state == "Connectée"
        assert hass.states.get("binary_sensor.station_test_sortie_ac_activee").state == "off"
        assert hass.states.get("binary_sensor.station_test_en_charge").state == "off"

        # Expansion pack appears dynamically.
        row = (
            bytes((1,)) + (8150).to_bytes(2, "little") + bytes(4)
            + (2048).to_bytes(4, "little") + (3).to_bytes(4, "little")
            + b"SN9".ljust(16, b"\x00")
        )
        station.push({"expansion": p.parse_expansion(
            (0x100F).to_bytes(2, "little") + len(row).to_bytes(2, "little") + row
        )})
        await hass.async_block_till_done()
        assert hass.states.get("sensor.station_test_batterie_d_extension_1").state == "81.5"

        # Disconnection makes live entities unavailable, status stays readable.
        station.connected = False
        station.push({})
        entry.runtime_data._set_error("connexion perdue")
        await hass.async_block_till_done()
        assert hass.states.get("sensor.station_test_batterie").state == "unavailable"
        assert hass.states.get("binary_sensor.station_test_connectee").state == "off"
        assert hass.states.get("sensor.station_test_etat_de_la_connexion").state == "connexion perdue"

        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_user_flow_reuses_legacy_key(hass: HomeAssistant) -> None:
    MockConfigEntry(
        domain=LEGACY_DOMAIN,
        title="Station Test",
        unique_id="aa:bb:cc:dd:ee:01",
        data={CONF_ADDRESS: ADDRESS, CONF_PAIR_KEY: KEY, "model": "DJI Power 2000"},
    ).add_to_hass(hass)

    with patch(
        "custom_components.dji_power_local.config_flow.bluetooth.async_discovered_service_info",
        return_value=[],
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        assert result["type"] is FlowResultType.MENU and result["step_id"] == "user"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "ble"}
        )
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "ble"

    with patch(
        "custom_components.dji_power_local.config_flow.bluetooth.async_discovered_service_info",
        return_value=[],
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: "aa:bb:cc:dd:ee:01"}
        )
    assert result["step_id"] == "pair_key"
    schema = {str(k): k.default() for k in result["data_schema"].schema if hasattr(k, "default") and callable(k.default)}
    assert schema[CONF_PAIR_KEY] == KEY
    assert schema[CONF_NAME] == "Station Test"

    with patch(
        "custom_components.dji_power_local.config_flow.bluetooth.async_ble_device_from_address",
        return_value=None,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_NAME: "Station Test", CONF_PAIR_KEY: KEY, "skip_test": False}
        )
        assert result["errors"] == {"base": "not_reachable"}
        with patch("custom_components.dji_power_local.async_setup_entry", return_value=True):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_NAME: "Station Test", CONF_PAIR_KEY: KEY, "skip_test": True}
            )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_MODEL_CODE] == 0x94
