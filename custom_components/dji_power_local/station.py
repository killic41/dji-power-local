"""Bluetooth client for one DJI Power station."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
import logging

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from . import protocol as p

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT = 8.0


class StationError(Exception):
    """Communication with the station failed."""


class AuthError(StationError):
    """The station refused the pair key."""


class DjiPowerStation:
    """Keeps one authenticated BLE session and decoded live state."""

    def __init__(self, ble_device: BLEDevice, pair_key: str, model_code: int) -> None:
        self._ble_device = ble_device
        self._pair_key = p.normalize_pair_key(pair_key)
        self.model_code = model_code
        self._encrypted = model_code in p.ENCRYPTED_MODELS
        self._client: BleakClient | None = None
        self._write_char: str | None = None
        self._stream = p.FrameStream()
        self._sequence = 0
        self._pending: dict[int, tuple[int, asyncio.Future[p.Frame]]] = {}
        self._write_lock = asyncio.Lock()
        self._listeners: set[Callable[[], None]] = set()
        self._disconnect_listeners: set[Callable[[], None]] = set()
        self._background: set[asyncio.Task] = set()
        self.data: dict[str, object] = {}

    # ------------------------------------------------------------------ public

    @property
    def address(self) -> str:
        return self._ble_device.address

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    def set_ble_device(self, ble_device: BLEDevice) -> None:
        self._ble_device = ble_device

    def add_listener(self, callback: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(callback)
        return lambda: self._listeners.discard(callback)

    def add_disconnect_listener(
        self, callback: Callable[[], None]
    ) -> Callable[[], None]:
        self._disconnect_listeners.add(callback)
        return lambda: self._disconnect_listeners.discard(callback)

    async def connect(self) -> None:
        """Connect, authenticate and read the initial configuration."""
        if self.is_connected:
            return
        self._stream.clear()
        try:
            client = await establish_connection(
                BleakClientWithServiceCache,
                self._ble_device,
                self._ble_device.name or self.address,
                disconnected_callback=self._on_disconnect,
                max_attempts=3,
            )
        except (BleakError, TimeoutError) as err:
            raise StationError(f"connexion impossible: {err}") from err
        self._client = client
        try:
            notify_char = self._select_layout(client)
            await client.start_notify(notify_char, self._on_notify)
            await self._authenticate()
            await self.refresh()
        except BaseException:
            await self.disconnect()
            raise

    async def refresh(self) -> None:
        """Re-read configuration records (cycles, limits, expansion packs…)."""
        keys = [p.KEY_BASE_INFO, p.KEY_NETWORK, p.KEY_CHARGE_LIMITS, p.KEY_POWER_SWITCHES]
        reply = await self._request(p.CMD_GET, p.get_payload(*keys))
        self._merge(p.parse_config(self._decode(reply)))
        if self.model_code in p.EXPANSION_MODELS:
            try:
                reply = await self._request(p.CMD_GET, p.get_payload(p.KEY_EXPANSION))
                self._merge(p.parse_config(self._decode(reply)))
            except (StationError, p.ProtocolError) as err:
                _LOGGER.debug("%s: expansion read failed: %s", self.address, err)

    async def disconnect(self) -> None:
        client, self._client = self._client, None
        for _, future in self._pending.values():
            if not future.done():
                future.set_exception(StationError("déconnecté"))
        self._pending.clear()
        for task in tuple(self._background):
            task.cancel()
        if client is not None:
            with contextlib.suppress(BleakError, TimeoutError):
                await client.disconnect()

    # --------------------------------------------------------------- internals

    def _select_layout(self, client: BleakClient) -> str:
        services = client.services
        for service_uuid, notify_uuid, write_uuid in p.GATT_LAYOUTS:
            service = services.get_service(service_uuid)
            if service is None:
                continue
            if service.get_characteristic(notify_uuid) and service.get_characteristic(
                write_uuid
            ):
                self._write_char = write_uuid
                return notify_uuid
        raise StationError("services Bluetooth DJI introuvables")

    async def _authenticate(self) -> None:
        for attempt in range(2):
            reply = await self._request(p.CMD_AUTH, p.auth_start_payload())
            try:
                check = p.auth_check_payload(self._decode(reply), self._pair_key)
            except p.ProtocolError as err:
                raise AuthError("défi d'authentification invalide") from err
            result = self._decode(await self._request(p.CMD_AUTH, check))
            if result[:1] == b"\x00":
                _LOGGER.debug("%s: authenticated", self.address)
                return
            if result[:1] == b"\x03" and attempt == 0:
                continue  # the station sometimes wants a fresh challenge
            raise AuthError(
                f"clé refusée (statut {result[:1].hex() or '?'}) ; si la clé est "
                "bonne, éteins puis rallume la station"
            )

    def _next_sequence(self) -> int:
        self._sequence = (self._sequence + 1) & 0xFFFF or 1
        return self._sequence

    def _decode(self, frame: p.Frame) -> bytes:
        if frame.encryption == 0:
            return frame.payload
        if frame.encryption == p.AES_ENCRYPTION and self._encrypted:
            return p.decrypt(frame.payload)
        raise p.ProtocolError(f"chiffrement inconnu {frame.encryption}")

    def _encode(self, payload: bytes, flags: int) -> tuple[bytes, int]:
        if self._encrypted:
            return p.encrypt(payload), flags | p.AES_ENCRYPTION
        return payload, flags

    async def _write(self, frame: p.Frame) -> None:
        client = self._client
        if client is None or not client.is_connected or self._write_char is None:
            raise StationError("non connecté")
        async with self._write_lock:
            await client.write_gatt_char(self._write_char, frame.encode(), response=True)

    async def _request(self, command_id: int, payload: bytes) -> p.Frame:
        sequence = self._next_sequence()
        body, flags = self._encode(payload, 0x20)
        frame = p.Frame(
            p.APP_ADDRESS, p.STATION_ADDRESS, sequence, flags, p.COMMAND_SET,
            command_id, body,
        )
        future: asyncio.Future[p.Frame] = asyncio.get_running_loop().create_future()
        self._pending[sequence] = (command_id, future)
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                await self._write(frame)
                return await future
        except TimeoutError as err:
            raise StationError(f"pas de réponse à 0x{command_id:02x}") from err
        except BleakError as err:
            raise StationError(f"erreur Bluetooth: {err}") from err
        finally:
            self._pending.pop(sequence, None)

    def _on_notify(self, _char: object, data: bytearray) -> None:
        for frame in self._stream.feed(data):
            try:
                self._handle(frame)
            except p.ProtocolError as err:
                _LOGGER.debug("%s: ignored frame 0x%02x: %s", self.address,
                              frame.command_id, err)

    def _handle(self, frame: p.Frame) -> None:
        pending = self._pending.get(frame.sequence)
        if (
            pending is not None
            and frame.is_response
            and frame.command_id == pending[0]
            and not pending[1].done()
        ):
            pending[1].set_result(frame)
            return
        if frame.command_set != p.COMMAND_SET or frame.is_response:
            return
        if frame.command_id == p.CMD_REPORT:
            self._merge(p.parse_report(self._decode(frame)))
        elif frame.command_id == p.CMD_SETTINGS:
            if frame.destination == p.APP_ADDRESS and frame.wants_ack:
                self._spawn(self._ack(frame))
            self._merge(p.parse_config(self._decode(frame)))

    async def _ack(self, report: p.Frame) -> None:
        """Acknowledge a settings push, as DJI Home does."""
        body, flags = self._encode(b"\x01", 0x80)
        ack = p.Frame(
            report.destination, report.source, report.sequence, flags,
            report.command_set, report.command_id, body,
        )
        with contextlib.suppress(StationError, BleakError, TimeoutError):
            async with asyncio.timeout(REQUEST_TIMEOUT):
                await self._write(ack)

    def _spawn(self, coro) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    def _merge(self, update: dict[str, object]) -> None:
        if not update:
            return
        self.data.update(update)
        for callback in tuple(self._listeners):
            callback()

    def _on_disconnect(self, _client: BleakClient) -> None:
        _LOGGER.debug("%s: disconnected", self.address)
        self._client = None
        for _, future in self._pending.values():
            if not future.done():
                future.set_exception(StationError("déconnecté"))
        for callback in tuple(self._disconnect_listeners):
            callback()
