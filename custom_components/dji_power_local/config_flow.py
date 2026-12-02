"""Config flow for DJI Power Local."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from . import protocol as p
from .const import CONF_MODEL_CODE, CONF_PAIR_KEY, DOMAIN, LEGACY_DOMAIN
from .station import AuthError, DjiPowerStation, StationError

_LOGGER = logging.getLogger(__name__)


class DjiPowerLocalConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._address: str | None = None
        self._model_code: int | None = None
        self._name: str | None = None

    # ---------------------------------------------------------------- helpers

    def _legacy_entries(self) -> dict[str, Any]:
        """Stations already set up with the dji_power_ble integration."""
        found = {}
        for entry in self.hass.config_entries.async_entries(LEGACY_DOMAIN):
            address = entry.data.get(CONF_ADDRESS)
            key = entry.data.get(CONF_PAIR_KEY)
            if address and key:
                found[format_mac(address)] = entry
        return found

    def _legacy_model_code(self, entry) -> int | None:
        model = str(entry.data.get("model", ""))
        for code, name in p.MODELS.items():
            if model == name:
                return code
        return None

    # ------------------------------------------------------------ discovery

    async def async_step_bluetooth(
        self, discovery_info: bluetooth.BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        code = p.model_code_from_manufacturer_data(discovery_info.manufacturer_data)
        if code is None:
            return self.async_abort(reason="not_supported")
        await self.async_set_unique_id(format_mac(discovery_info.address))
        self._abort_if_unique_id_configured()
        self._address = discovery_info.address
        self._model_code = code
        self._name = discovery_info.name or p.MODELS[code]
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_pair_key()

    # ------------------------------------------------------------------ user

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        configured = self._async_current_ids(include_ignore=False)
        choices: dict[str, tuple[str, int, str]] = {}

        for info in bluetooth.async_discovered_service_info(self.hass, connectable=True):
            code = p.model_code_from_manufacturer_data(info.manufacturer_data)
            if code is not None and format_mac(info.address) not in configured:
                choices[format_mac(info.address)] = (
                    info.address, code, f"{info.name or p.MODELS[code]} ({info.address}) — détectée",
                )
        for mac, entry in self._legacy_entries().items():
            if mac not in configured and mac not in choices:
                code = self._legacy_model_code(entry) or 0x97
                choices[mac] = (
                    entry.data[CONF_ADDRESS], code,
                    f"{entry.title} ({entry.data[CONF_ADDRESS]}) — déjà dans DJI Power BLE",
                )

        if user_input is not None:
            selected = user_input[CONF_ADDRESS]
            if selected == "manual":
                return await self.async_step_manual()
            address, code, label = choices[selected]
            await self.async_set_unique_id(selected)
            self._abort_if_unique_id_configured()
            self._address, self._model_code = address, code
            self._name = label.split(" (")[0]
            return await self.async_step_pair_key()

        options = [
            SelectOptionDict(value=mac, label=label)
            for mac, (_a, _c, label) in choices.items()
        ]
        options.append(SelectOptionDict(value="manual", label="Saisir l'adresse à la main"))
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                    )
                }
            ),
        )

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip().upper()
            if len(address.split(":")) != 6:
                errors[CONF_ADDRESS] = "invalid_address"
            else:
                await self.async_set_unique_id(format_mac(address))
                self._abort_if_unique_id_configured()
                self._address = address
                self._model_code = int(user_input[CONF_MODEL_CODE])
                self._name = p.MODELS[self._model_code]
                return await self.async_step_pair_key()
        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): str,
                    vol.Required(CONF_MODEL_CODE, default=str(0x97)): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value=str(code), label=name)
                                for code, name in p.MODELS.items()
                            ]
                        )
                    ),
                }
            ),
            errors=errors,
        )

    # -------------------------------------------------------------- pair key

    async def async_step_pair_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._address and self._model_code is not None
        errors: dict[str, str] = {}
        legacy = self._legacy_entries().get(format_mac(self._address))
        default_key = legacy.data[CONF_PAIR_KEY] if legacy else ""
        if legacy and not self._name:
            self._name = legacy.title

        if user_input is not None:
            name = user_input[CONF_NAME].strip() or p.MODELS[self._model_code]
            try:
                p.normalize_pair_key(user_input[CONF_PAIR_KEY])
            except p.ProtocolError:
                errors[CONF_PAIR_KEY] = "invalid_pair_key"
            else:
                error = await self._test_connection(user_input[CONF_PAIR_KEY])
                if error is None or (error == "not_reachable" and user_input.get("skip_test")):
                    return self.async_create_entry(
                        title=name,
                        data={
                            CONF_ADDRESS: self._address,
                            CONF_PAIR_KEY: user_input[CONF_PAIR_KEY].strip().lower(),
                            CONF_MODEL_CODE: self._model_code,
                        },
                    )
                errors["base"] = error

        return self.async_show_form(
            step_id="pair_key",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default=self._name or ""): str,
                    vol.Required(CONF_PAIR_KEY, default=default_key): str,
                    vol.Optional("skip_test", default=False): bool,
                }
            ),
            description_placeholders={
                "address": self._address,
                "model": p.MODELS.get(self._model_code, "?"),
                "legacy": "oui, clé reprise automatiquement" if legacy else "non",
            },
            errors=errors,
        )

    async def _test_connection(self, pair_key: str) -> str | None:
        ble_device = bluetooth.async_ble_device_from_address(
            self.hass, self._address, connectable=True
        )
        if ble_device is None:
            return "not_reachable"
        station = DjiPowerStation(ble_device, pair_key, self._model_code)
        try:
            await station.connect()
        except AuthError:
            return "invalid_auth"
        except StationError as err:
            _LOGGER.debug("Test connection failed: %s", err)
            return "cannot_connect"
        finally:
            await station.disconnect()
        return None
