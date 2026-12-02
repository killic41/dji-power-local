"""Keeps a station connected and tells entities when data changes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH

from .const import AUTH_FAILURE_DELAY, RECONNECT_DELAY, REFRESH_INTERVAL
from .station import AuthError, DjiPowerStation, StationError
from . import protocol as p

_LOGGER = logging.getLogger(__name__)


class StationManager:
    """Connection loop for one config entry."""

    def __init__(
        self,
        hass: HomeAssistant,
        address: str,
        pair_key: str,
        model_code: int,
        name: str = "DJI Power",
    ) -> None:
        self.hass = hass
        self.address = address
        self.name = name
        self.unique_key = address
        self.serial: str | None = None
        self.connections = {(CONNECTION_BLUETOOTH, address)}
        self.pair_key = pair_key
        self.model_code = model_code
        self.station: DjiPowerStation | None = None
        self._listeners: set[Callable[[], None]] = set()
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._unsubs: list[Callable[[], None]] = []
        self.last_error: str | None = None

    @property
    def sources(self) -> list[StationManager]:
        return [self]

    @property
    def model_name(self) -> str:
        return p.MODELS.get(self.model_code, "DJI Power")

    @property
    def available(self) -> bool:
        return self.station is not None and self.station.is_connected

    @property
    def data(self) -> dict[str, object]:
        return self.station.data if self.station else {}

    @callback
    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(cb)
        return lambda: self._listeners.discard(cb)

    @callback
    def _notify(self) -> None:
        for cb in tuple(self._listeners):
            cb()

    async def async_start(self) -> None:
        self._unsubs.append(
            bluetooth.async_register_callback(
                self.hass,
                self._on_advertisement,
                bluetooth.BluetoothCallbackMatcher(address=self.address, connectable=True),
                bluetooth.BluetoothScanningMode.PASSIVE,
            )
        )
        self._task = self.hass.async_create_background_task(
            self._run(), f"dji_power_local {self.address}"
        )

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self.station:
            await self.station.disconnect()

    @callback
    def _on_advertisement(
        self, info: bluetooth.BluetoothServiceInfoBleak, _change: bluetooth.BluetoothChange
    ) -> None:
        if self.station:
            self.station.set_ble_device(info.device)
        if not self.available:
            self._wake.set()

    async def _sleep(self, seconds: float) -> None:
        """Wait, but wake early when the station advertises again."""
        self._wake.clear()
        try:
            async with asyncio.timeout(seconds):
                await self._wake.wait()
        except TimeoutError:
            pass

    async def _run(self) -> None:
        while True:
            ble_device = bluetooth.async_ble_device_from_address(
                self.hass, self.address, connectable=True
            )
            if ble_device is None:
                self._set_error("station introuvable en Bluetooth (pas d'annonce reçue)")
                await self._sleep(RECONNECT_DELAY)
                continue

            if self.station is None:
                self.station = DjiPowerStation(ble_device, self.pair_key, self.model_code)
                self.station.add_listener(self._notify)
            else:
                self.station.set_ble_device(ble_device)

            lost = asyncio.Event()
            unsub = self.station.add_disconnect_listener(lost.set)
            try:
                await self.station.connect()
            except AuthError as err:
                unsub()
                self._set_error(str(err))
                await self._sleep(AUTH_FAILURE_DELAY)
                continue
            except (StationError, TimeoutError) as err:
                unsub()
                self._set_error(str(err))
                await self._sleep(RECONNECT_DELAY)
                continue

            _LOGGER.info("%s: connecté et authentifié", self.address)
            self.last_error = None
            self._notify()
            try:
                while self.station.is_connected:
                    try:
                        async with asyncio.timeout(REFRESH_INTERVAL):
                            await lost.wait()
                    except TimeoutError:
                        try:
                            await self.station.refresh()
                        except (StationError, p.ProtocolError) as err:
                            _LOGGER.debug("%s: refresh failed: %s", self.address, err)
            finally:
                unsub()
            await self.station.disconnect()
            self._set_error("connexion perdue")
            await asyncio.sleep(5)

    def _set_error(self, message: str) -> None:
        if message != self.last_error:
            _LOGGER.warning("%s: %s", self.address, message)
        self.last_error = message
        self._notify()
