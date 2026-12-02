"""Tests for the DJI cloud mode (no network: DJI is mocked)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.dji_power_local import cloud as c
from custom_components.dji_power_local.const import (
    CONF_CLOUD_HOST,
    CONF_EMAIL,
    CONF_MODE,
    CONF_TOKEN,
    DOMAIN,
    MODE_CLOUD,
)

SN = "TESTSN0001"
DEVICES = [c.CloudDevice(sn=SN, name="Station Cloud", online=True)]
EMAIL = "someone@example.com"


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations, hass: HomeAssistant):
    hass.config.components.add("bluetooth_adapters")
    hass.config.components.add("bluetooth")
    yield


# ------------------------------------------------------------------ parsing


def test_parse_device_list():
    data = {
        "dy_devices": [
            {"base_info": {"sn": SN, "name": "Power 2000", "online_status": 1},
             "pair_info": {"pair_key": "ab" * 16}},
            {"base_info": {"name": "no sn"}},
        ]
    }
    devices = c.parse_device_list(data)
    assert [(d.sn, d.name, d.online, d.pair_key) for d in devices] == [
        (SN, "Power 2000", True, "ab" * 16)
    ]


def test_parse_osd_discharging_and_charging():
    discharging = c.parse_osd(
        {"battery": {"charge_pct": 4710, "temp": 2510, "remain_time": 300, "time_type": 2},
         "power_info": {"output": 120, "input": 0}}
    )
    assert discharging == {
        "battery": 47.1, "temperature": 25.1, "output_w": 120, "input_w": 0,
        "charging": False, "recharge_time_min": None, "remaining_time_min": 300,
    }
    charging = c.parse_osd(
        {"battery": {"charge_pct": 5000, "remain_time": 45, "time_type": 1},
         "power_info": {"output": 0, "input": 800}}
    )
    assert charging["charging"] is True
    assert charging["recharge_time_min"] == 45 and charging["remaining_time_min"] is None
    # Older payloads without time_type fall back on input power.
    assert c.parse_osd({"power_info": {"input": 0}}) == {"input_w": 0, "charging": False}


def test_parse_osd_interfaces():
    # Payload captured from a DJI Power 2000 on mains (AC in, AC out).
    out = c.parse_osd({"power_info": {"output": 292, "input": 311, "interfaces": [
        {"group_type": 1, "list": [{"seq": 1, "type": 1, "sw": 0, "output": 0, "input": 311}]},
        {"group_type": 2, "list": [{"seq": 1, "type": 2, "sw": 0, "output": 292, "input": 0}]},
        {"group_type": 3, "list": [{"seq": 1, "type": 3, "sw": 0, "output": 12, "input": 0},
                                   {"seq": 2, "type": 3, "sw": 0, "output": 5, "input": 0}]},
        {"group_type": 5, "list": [{"seq": 1, "output": 30}]},
        "junk",
    ]}})
    assert out["ac_input_w"] == 311 and out["ac_output_w"] == 292
    assert out["usb_output_w"] == 17 and out["dc_output_w"] == 47
    assert out["sdc_input_w"] == 0
    # Without interfaces, the per-port keys are left untouched.
    assert "ac_output_w" not in c.parse_osd({"power_info": {"output": 1}})


def test_parse_state():
    state = c.parse_state(
        {"base_info": {"data": {"firm_ver": "01.00.1500"}},
         "power_sw": {"data": [{"type": 4, "seq": 1, "sw": 1}, {"type": 2, "seq": 1, "sw": 2}]},
         "charge_limit": {"data": {"chg_up": 90}}}
    )
    assert state == {
        "firmware": "01.00.1500", "ac_enabled": False, "charge_limit": 90,
        "port_4_1": True, "port_2_1": False,
    }


SETTINGS = {
    "base_info": {"data": {"firm_ver": "01.00.1500", "cycle_cnt": 33, "capacity": 2048}},
    "charge_limit": {"data": {"chg_low": 70, "chg_up": 100, "chg_v": 90,
                              "dchg_low": 0, "dchg_up": 15, "dchg_v": 10}},
    "power_sw": {"data": [
        {"type": 2, "seq": 1, "sw": 1},
        {"type": 4, "seq": 1, "sw": 2},
        {"type": 4, "seq": 2, "sw": 1},
    ]},
    "light": {"data": {"state": 1, "pwm_v": 0, "pwm_low": 10, "pwm_up": 100}},
    "display": {"data": {"screen_off_time": 300, "standby_time": 0, "temp_unit": 1}},
}
# Stations without a lamp still list it, all zeros (captured on a Power 2000).
NO_LAMP = {"light": {"data": {"pwm_low": 0, "pwm_up": 0, "pwm_v": 0, "state": 0}}}


def test_ports_and_setters():
    assert c.ports(SETTINGS) == [
        (2, 1, "Sortie AC"), (4, 1, "Sortie USB-C 1"), (4, 2, "Sortie USB-C 2"),
    ]
    assert c.ports({}) == []
    import copy
    s = copy.deepcopy(SETTINGS)
    c.set_port(s, 2, 1, False)
    assert s["power_sw"]["data"][0]["sw"] == c.PORT_OFF
    assert s["power_sw"]["data"][1:] == SETTINGS["power_sw"]["data"][1:]
    c.set_light(s, c.LIGHT_ON)
    assert s["light"]["data"]["state"] == 2 and s["light"]["data"]["pwm_v"] == 100
    c.set_light(s, c.LIGHT_ON, 3)
    assert s["light"]["data"]["pwm_v"] == 10
    state = c.parse_state(s)
    assert state["light_state"] == 2 and state["port_2_1"] is False
    assert c.has_lamp(SETTINGS) and not c.has_lamp(NO_LAMP) and not c.has_lamp({})
    assert c.display_fields(SETTINGS) == ["screen_off_time", "standby_time"]
    assert state["screen_off_time"] == 300
    assert (state["cycle_count"], state["capacity_wh"]) == (33, 2048)
    assert (state["charge_limit"], state["discharge_limit"]) == (90, 10)


def test_topics():
    assert c.property_topic(SN) == f"forward/dy/thing/product/{SN}/property"
    assert c.sn_from_topic(c.property_topic(SN)) == SN
    assert c.sn_from_topic("other") is None


def test_signed_headers_are_complete():
    headers = c._signed_headers("android-1.7.5", "dev")
    for key in ("Sign-Mc", "Timestamp-Mc", "InvokeId-Mc", "AppId-Mc"):
        assert headers[key]


# --------------------------------------------------------------- HA level


async def test_cloud_entry_creates_stations_and_handles_mqtt(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=f"DJI Cloud ({EMAIL})",
        unique_id=f"cloud_{EMAIL}",
        data={CONF_MODE: MODE_CLOUD, CONF_EMAIL: EMAIL, CONF_TOKEN: "tok",
              CONF_CLOUD_HOST: c.HOME_API_HOSTS[0]},
    )
    entry.add_to_hass(hass)
    # An entity left by an earlier version that the cloud never fills.
    from homeassistant.helpers import entity_registry as er
    registry = er.async_get(hass)
    orphan = registry.async_get_or_create(
        "sensor", DOMAIN, f"{SN}_solar_input_w", config_entry=entry
    )
    base = "custom_components.dji_power_local.cloud_manager"
    import copy
    stored = copy.deepcopy(SETTINGS)
    applied = {"ok": True}

    async def get_settings(self, sn):
        return copy.deepcopy(stored)

    async def put_settings(self, sn, settings):
        if applied["ok"]:
            stored.clear()
            stored.update(copy.deepcopy(settings))
        return c.DEVICE_TIMEOUT_CODE
    with (
        patch.object(c.DjiCloud, "list_devices", AsyncMock(return_value=DEVICES)),
        patch.object(c.DjiCloud, "get_settings", get_settings),
        patch.object(c.DjiCloud, "put_settings", put_settings),
        patch(f"{base}.VERIFY_DELAY", 0),
        patch(f"{base}.CloudAccountManager._mqtt_loop", AsyncMock()),
        patch(f"{base}.CloudAccountManager._poll_loop", AsyncMock()),
        patch(f"{base}.PUBLISH_INTERVAL", 0),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        account = entry.runtime_data
        assert registry.async_get(orphan.entity_id) is None
        assert hass.states.get("sensor.station_cloud_entree_solaire") is None
        assert hass.states.get("sensor.station_cloud_sortie_ac") is not None
        assert hass.states.get("sensor.station_cloud_temps_de_recharge") is not None
        assert hass.states.get("sensor.station_cloud_entree_solaire") is None

        # Before MQTT is up, the station is unavailable but explains why.
        assert hass.states.get("sensor.station_cloud_batterie").state == "unavailable"
        assert hass.states.get("sensor.station_cloud_firmware").state == "unavailable"
        assert hass.states.get("binary_sensor.station_cloud_connectee").state == "off"

        account._set_connected(True)
        payload = json.dumps({
            "method": "device_osd",
            "data": {"host": {"battery": {"charge_pct": 8150, "temp": 2300,
                                          "remain_time": 600, "time_type": 2},
                              "power_info": {"output": 230, "input": 0, "interfaces": [
                                  {"group_type": 2, "list": [{"output": 230, "input": 0}]}]}}},
        }).encode()
        account._handle_message(c.property_topic(SN), payload)
        account._handle_message("forward/dy/thing/product/UNKNOWN/property", payload)
        account._handle_message(c.property_topic(SN), b"not json")
        await hass.async_block_till_done()

        assert hass.states.get("sensor.station_cloud_batterie").state == "81.5"
        assert hass.states.get("sensor.station_cloud_puissance_de_sortie").state == "230"
        assert hass.states.get("sensor.station_cloud_sortie_ac").state == "230"
        assert hass.states.get("sensor.station_cloud_entree_secteur").state == "0"
        assert hass.states.get("sensor.station_cloud_firmware").state == "01.00.1500"
        assert hass.states.get("binary_sensor.station_cloud_sortie_ac_activee").state == "on"
        assert hass.states.get("sensor.station_cloud_etat_de_la_connexion").state == "Connectée"
        assert hass.states.get("binary_sensor.station_cloud_connectee").state == "on"

        # Output switches and lamp come from the settings object.
        assert hass.states.get("switch.station_cloud_sortie_ac").state == "on"
        assert hass.states.get("switch.station_cloud_sortie_usb_c_1").state == "off"
        assert hass.states.get("light.station_cloud_lampe").state == "off"
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": "switch.station_cloud_sortie_ac"},
            blocking=True,
        )
        assert stored["power_sw"]["data"][0]["sw"] == c.PORT_OFF
        await hass.async_block_till_done()
        await hass.services.async_call(
            "light", "turn_on",
            {"entity_id": "light.station_cloud_lampe", "brightness": 128}, blocking=True,
        )
        assert stored["light"]["data"]["state"] == 2 and stored["light"]["data"]["pwm_v"] == 50

        # Standby timers.
        assert hass.states.get("select.station_cloud_veille_de_l_ecran").state == "5 min"
        assert hass.states.get("select.station_cloud_veille_de_la_station").state == "Jamais"
        assert hass.states.get("select.station_cloud_veille_de_la_sortie_ac") is None
        await hass.services.async_call(
            "select", "select_option",
            {"entity_id": "select.station_cloud_veille_de_l_ecran", "option": "30 s"},
            blocking=True,
        )
        assert stored["display"]["data"]["screen_off_time"] == 30

        # A change the station ignores is reported as an error.
        from homeassistant.exceptions import HomeAssistantError
        applied["ok"] = False
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(
                "switch", "turn_on", {"entity_id": "switch.station_cloud_sortie_ac"},
                blocking=True,
            )
        assert registry.async_get("switch.station_cloud_sortie_ac") is not None

        # Token expiry starts a reauth flow.
        account._auth_failed(c.CloudAuthError("expired"))
        await hass.async_block_till_done()
        flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        assert any(f["context"]["source"] == "reauth" for f in flows)

        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_cloud_flow_with_captcha_and_email_code(hass: HomeAssistant) -> None:
    login = AsyncMock(side_effect=[c.CaptchaError("bad"), c.TwoFactorRequired("code"), "tok"])

    async def _login(self, *args):
        result = await login(*args)
        self.token = result
        self.host = None
        return result

    async def _list(self):
        self.host = c.HOME_API_HOSTS[0]
        return DEVICES

    with (
        patch.object(c.DjiCloud, "get_captcha", AsyncMock(return_value=("rnd", b"\x89PNG"))),
        patch.object(c.DjiCloud, "login", _login),
        patch.object(c.DjiCloud, "list_devices", _list),
        patch("custom_components.dji_power_local.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "cloud"}
        )
        assert result["step_id"] == "cloud"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_EMAIL: EMAIL}
        )
        assert result["errors"] == {"password": "password_required"}
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_EMAIL: EMAIL, "password": "pw"}
        )
        assert result["step_id"] == "captcha"
        assert "data:image/png;base64," in result["description_placeholders"]["image"]

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"captcha": "wrong"}
        )
        assert result["errors"] == {"captcha": "captcha_wrong"}
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"captcha": "abcd"}
        )
        assert result["errors"] == {"base": "email_code_required"}
        assert "email_code" in {str(k) for k in result["data_schema"].schema}
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"captcha": "efgh", "email_code": "123456"}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_MODE: MODE_CLOUD, CONF_EMAIL: EMAIL, CONF_TOKEN: "tok",
        CONF_CLOUD_HOST: c.HOME_API_HOSTS[0],
    }
    assert "pw" not in json.dumps(result["data"])
    assert login.await_args_list[-1].args == (EMAIL, "pw", "rnd", "efgh", "123456")


async def test_cloud_flow_with_pasted_token(hass: HomeAssistant) -> None:
    with (
        patch.object(c.DjiCloud, "list_devices", AsyncMock(return_value=DEVICES)),
        patch("custom_components.dji_power_local.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "cloud"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_EMAIL: EMAIL, CONF_TOKEN: " EU_tok "}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_TOKEN] == "EU_tok"


async def test_cloud_station_without_lamp(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="cloud_x",
        data={CONF_MODE: MODE_CLOUD, CONF_EMAIL: EMAIL, CONF_TOKEN: "tok",
              CONF_CLOUD_HOST: c.HOME_API_HOSTS[0]},
    )
    entry.add_to_hass(hass)
    from homeassistant.helpers import entity_registry as er
    registry = er.async_get(hass)
    # v0.3.0 created a lamp for every station.
    stale = registry.async_get_or_create("light", DOMAIN, f"{SN}_light", config_entry=entry)
    base = "custom_components.dji_power_local.cloud_manager"
    with (
        patch.object(c.DjiCloud, "list_devices", AsyncMock(return_value=DEVICES)),
        patch.object(c.DjiCloud, "get_settings", AsyncMock(return_value=NO_LAMP)),
        patch(f"{base}.CloudAccountManager._mqtt_loop", AsyncMock()),
        patch(f"{base}.CloudAccountManager._poll_loop", AsyncMock()),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert registry.async_get(stale.entity_id) is None
        assert not hass.states.async_entity_ids("light")
        assert await hass.config_entries.async_unload(entry.entry_id)
