"""Cloud mode: one DJI account, several stations, live data over DJI's MQTT."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import copy
import json
import logging
import ssl
import time

import paho.mqtt.client as mqtt

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.util.ssl import get_default_context, get_default_no_verify_context

from . import cloud as c
from .const import CONF_CLOUD_HOST, CONF_TOKEN

_LOGGER = logging.getLogger(__name__)

PUBLISH_INTERVAL = 5  # seconds; DJI pushes about once per second
STALE_AFTER = 300  # seconds without data before a station is unavailable
SETTINGS_INTERVAL = 300
DEVICE_LIST_INTERVAL = 600
VERIFY_DELAY = 1.5  # seconds before reading the settings back after a change


class CloudStation:
    """One station seen through the account; same interface as StationManager."""

    # What device_osd / device_state carry; other entities are not created.
    base_keys = frozenset({
        "battery", "input_w", "output_w", "remaining_time_min", "recharge_time_min",
        "temperature", "charge_limit", "firmware", "charging", "ac_enabled",
        "cycle_count", "capacity_wh", "discharge_limit",
        "connection_status", "connected",
        "ac_output_w", "dc_output_w", "usb_output_w", "ac_input_w", "sdc_input_w",
        *c.DISPLAY_OPTIONS,
    })
    # Keys built from the settings object (one per output).
    supported_prefixes = ("port_",)

    @property
    def supported_keys(self) -> frozenset[str]:
        if c.has_lamp(self.settings):
            return self.base_keys | {"light"}
        return self.base_keys

    def __init__(self, account: CloudAccountManager, device: c.CloudDevice) -> None:
        self.account = account
        self.sn = device.sn
        self.name = device.name
        self.online = device.online
        self.unique_key = device.sn
        self.connections: set[tuple[str, str]] = set()
        self.data: dict[str, object] = {}
        self._listeners: set[Callable[[], None]] = set()
        self._last_data = 0.0
        self._last_publish = 0.0
        self._pending: CALLBACK_TYPE | None = None
        self._logged_methods: set[str] = set()
        self.settings: dict = {}
        self._write_lock = asyncio.Lock()

    @property
    def model_name(self) -> str:
        return "DJI Power (cloud)"

    @property
    def serial(self) -> str:
        return self.sn

    @property
    def available(self) -> bool:
        return (
            self.account.mqtt_connected
            and self.online is not False
            and time.monotonic() - self._last_data < STALE_AFTER
        )

    @property
    def last_error(self) -> str | None:
        if self.account.last_error:
            return self.account.last_error
        if self.online is False:
            return "station hors ligne dans le cloud DJI (Wi-Fi ?)"
        if not self.available:
            return "en attente de données du cloud DJI"
        return None

    @callback
    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(cb)
        return lambda: self._listeners.discard(cb)

    @callback
    def update(self, values: dict[str, object], *, live: bool = True) -> None:
        if live:
            self._last_data = time.monotonic()
            self.online = True
        self.data.update(values)
        self.schedule_publish()

    @callback
    def log_payload_once(self, method: str, host: dict) -> None:
        """Debug log: the first full payload of each message type."""
        if method in self._logged_methods or not _LOGGER.isEnabledFor(logging.DEBUG):
            return
        self._logged_methods.add(method)
        _LOGGER.debug(
            "%s: first %s payload: %s", self.sn, method,
            json.dumps(host, ensure_ascii=False, sort_keys=True),
        )

    @callback
    def set_settings(self, settings: dict) -> None:
        if settings and not self.settings and _LOGGER.isEnabledFor(logging.DEBUG):
            _LOGGER.debug(
                "%s: settings: %s", self.sn,
                json.dumps(settings, ensure_ascii=False, sort_keys=True),
            )
        self.settings = settings
        self.update(c.parse_state(settings), live=False)

    async def async_change_settings(
        self, mutate: Callable[[dict], None], check: Callable[[dict], bool]
    ) -> None:
        """Read-modify-write of the whole settings object, then read it back."""
        cloud = self.account.cloud
        async with self._write_lock:
            try:
                fresh = await cloud.get_settings(self.sn)
                wanted = copy.deepcopy(fresh)
                mutate(wanted)
                code = await cloud.put_settings(self.sn, wanted)
                await asyncio.sleep(VERIFY_DELAY)
                after = await cloud.get_settings(self.sn)
            except c.CloudAuthError as err:
                self.account._auth_failed(err)
                raise HomeAssistantError("jeton DJI expiré : reconnecte le compte") from err
            except (c.CloudError, KeyError, TypeError) as err:
                raise HomeAssistantError(f"réglage DJI impossible : {err}") from err
            self.set_settings(after)
            if not check(after):
                raise HomeAssistantError(
                    f"la station n'a pas appliqué le réglage (code DJI {code})"
                )

    @callback
    def schedule_publish(self) -> None:
        """Publish at most every PUBLISH_INTERVAL seconds, trailing edge included."""
        if self._pending is not None:
            return
        wait = PUBLISH_INTERVAL - (time.monotonic() - self._last_publish)
        if wait <= 0:
            self._publish()
        else:
            self._pending = async_call_later(self.account.hass, wait, self._publish_later)

    @callback
    def _publish_later(self, _now) -> None:
        self._pending = None
        self._publish()

    @callback
    def _publish(self) -> None:
        self._last_publish = time.monotonic()
        for cb in tuple(self._listeners):
            cb()

    @callback
    def cancel(self) -> None:
        if self._pending is not None:
            self._pending()
            self._pending = None


class CloudAccountManager:
    """Keeps the MQTT stream for every station of one DJI account."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.cloud = c.DjiCloud(
            async_get_clientsession(hass),
            token=entry.data[CONF_TOKEN],
            host=entry.data.get(CONF_CLOUD_HOST),
        )
        self.stations: dict[str, CloudStation] = {}
        self.mqtt_connected = False
        self.last_error: str | None = None
        self._client: mqtt.Client | None = None
        self._tasks: list[asyncio.Task] = []
        self._insecure_tls = False
        self._renew = asyncio.Event()

    @property
    def sources(self) -> list[CloudStation]:
        return list(self.stations.values())

    # ---------------------------------------------------------------- setup

    async def async_setup(self) -> None:
        try:
            devices = await self.cloud.list_devices()
        except c.CloudAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except c.CloudError as err:
            raise ConfigEntryNotReady(str(err)) from err
        if not devices:
            raise ConfigEntryNotReady("aucune station DJI Power sur ce compte")
        if self.cloud.host != self.entry.data.get(CONF_CLOUD_HOST):
            self.hass.config_entries.async_update_entry(
                self.entry, data={**self.entry.data, CONF_CLOUD_HOST: self.cloud.host}
            )
        for device in devices:
            self.stations[device.sn] = CloudStation(self, device)
        await self._refresh_settings()

    @callback
    def async_start(self) -> None:
        for coro, name in (
            (self._mqtt_loop(), "mqtt"),
            (self._poll_loop(), "poll"),
        ):
            self._tasks.append(
                self.entry.async_create_background_task(
                    self.hass, coro, f"dji_power_local cloud {name}"
                )
            )

    async def async_stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._tasks.clear()
        await self._disconnect()
        for station in self.stations.values():
            station.cancel()

    # ------------------------------------------------------------- polling

    async def _refresh_settings(self) -> None:
        for station in self.stations.values():
            try:
                settings = await self.cloud.get_settings(station.sn)
            except c.CloudAuthError:
                raise
            except c.CloudError as err:
                _LOGGER.debug("%s: settings read failed: %s", station.sn, err)
                continue
            station.set_settings(settings)

    async def _refresh_devices(self) -> None:
        for device in await self.cloud.list_devices():
            if (station := self.stations.get(device.sn)) is not None:
                station.online = device.online
                station.schedule_publish()

    async def _poll_loop(self) -> None:
        last_list = time.monotonic()
        while True:
            await asyncio.sleep(SETTINGS_INTERVAL)
            try:
                await self._refresh_settings()
                if time.monotonic() - last_list >= DEVICE_LIST_INTERVAL:
                    last_list = time.monotonic()
                    await self._refresh_devices()
            except c.CloudAuthError as err:
                self._auth_failed(err)
                return
            except c.CloudError as err:
                _LOGGER.debug("cloud poll failed: %s", err)

    # ---------------------------------------------------------------- MQTT

    async def _mqtt_loop(self) -> None:
        while True:
            try:
                creds = await self.cloud.get_mqtt_credentials()
            except c.CloudAuthError as err:
                self._auth_failed(err)
                return
            except c.CloudError as err:
                self._set_error(f"cloud DJI injoignable : {err}")
                await asyncio.sleep(60)
                continue

            try:
                await self._connect(creds)
            except (OSError, ssl.SSLError, mqtt.WebsocketConnectionError) as err:
                self._set_error(f"connexion MQTT DJI impossible : {err}")
                await self._disconnect()
                await asyncio.sleep(60)
                continue

            # Renew the dynamic password a few minutes before it expires, or
            # sooner if the broker refuses it.
            self._renew.clear()
            try:
                async with asyncio.timeout(max(60, creds.expires_in - 300)):
                    await self._renew.wait()
                await asyncio.sleep(10)
            except TimeoutError:
                pass
            await self._disconnect()

    async def _connect(self, creds: c.MqttCredentials) -> None:
        def _blocking_connect(insecure: bool) -> mqtt.Client:
            client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=creds.client_id,
            )
            client.username_pw_set(creds.username, creds.password)
            client.tls_set_context(
                get_default_no_verify_context() if insecure else get_default_context()
            )
            client.reconnect_delay_set(min_delay=5, max_delay=120)
            client.on_connect = self._on_connect
            client.on_disconnect = self._on_disconnect
            client.on_message = self._on_message
            client.connect(creds.host, creds.port, keepalive=60)
            client.loop_start()
            return client

        try:
            self._client = await self.hass.async_add_executor_job(
                _blocking_connect, self._insecure_tls
            )
        except ssl.SSLCertVerificationError:
            if self._insecure_tls:
                raise
            _LOGGER.warning(
                "Le certificat du serveur MQTT DJI n'a pas pu être vérifié ; "
                "connexion chiffrée sans vérification du certificat"
            )
            self._insecure_tls = True
            self._client = await self.hass.async_add_executor_job(_blocking_connect, True)

    async def _disconnect(self) -> None:
        client, self._client = self._client, None
        if client is None:
            return

        def _stop() -> None:
            client.disconnect()
            client.loop_stop()

        await self.hass.async_add_executor_job(_stop)
        self._set_connected(False)

    # paho callbacks run in paho's thread: hop back to the event loop.

    def _on_connect(self, client, _userdata, _flags, reason_code, _props) -> None:
        if reason_code.is_failure:
            self.hass.loop.call_soon_threadsafe(
                self._set_error, f"MQTT DJI refusé : {reason_code}"
            )
            self.hass.loop.call_soon_threadsafe(self._renew.set)
            return
        for sn in list(self.stations):
            client.subscribe(c.property_topic(sn), qos=0)
        self.hass.loop.call_soon_threadsafe(self._set_connected, True)

    def _on_disconnect(self, _client, _userdata, _flags, _reason_code, _props) -> None:
        self.hass.loop.call_soon_threadsafe(self._set_connected, False)

    def _on_message(self, _client, _userdata, msg) -> None:
        self.hass.loop.call_soon_threadsafe(self._handle_message, msg.topic, msg.payload)

    @callback
    def _handle_message(self, topic: str, payload: bytes) -> None:
        station = self.stations.get(c.sn_from_topic(topic) or "")
        if station is None:
            return
        try:
            message = json.loads(payload)
        except ValueError:
            return
        method = message.get("method")
        host = (message.get("data") or {}).get("host") or {}
        if not isinstance(host, dict):
            return
        station.log_payload_once(str(method), host)
        if method == "device_osd":
            station.update(c.parse_osd(host))
        elif method == "device_state":
            station.update(c.parse_state(host))

    # -------------------------------------------------------------- status

    @callback
    def _set_connected(self, connected: bool) -> None:
        self.mqtt_connected = connected
        if connected:
            self.last_error = None
            _LOGGER.info("Cloud DJI connecté (%d station(s))", len(self.stations))
        for station in self.stations.values():
            station.schedule_publish()

    @callback
    def _set_error(self, message: str) -> None:
        if message != self.last_error:
            _LOGGER.warning(message)
        self.last_error = message
        for station in self.stations.values():
            station.schedule_publish()

    @callback
    def _auth_failed(self, err: Exception) -> None:
        self._set_error("jeton DJI expiré : reconnecte le compte (Réparer)")
        self.entry.async_start_reauth(self.hass)
