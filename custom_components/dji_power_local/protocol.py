"""DJI Power BLE protocol: DUML framing, transport cipher and record decoding.

Pure Python, no Home Assistant imports, so it can be tested on its own.

Protocol notes come from the community reverse engineering published under the
0BSD licence by github.com/zuyan9/ha-dji-power-ble (docs/protocol.md).
Multi-byte integers are little-endian.
"""

from __future__ import annotations

import dataclasses
import time

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MANUFACTURER_ID = 0x08AA

MODELS: dict[int, str] = {
    0x91: "DJI Power 1000",
    0x94: "DJI Power 2000",
    0x97: "DJI Power 1000 V2",
    0x98: "DJI Power 1000 Mini",
    0x9E: "DJI Power Auro 2000 Elite",
}
# Only the original Power 1000 wraps its payloads with a fixed AES key.
ENCRYPTED_MODELS = frozenset({0x91})
# Models that can take expansion batteries.
EXPANSION_MODELS = frozenset({0x91, 0x94, 0x97, 0x9E})

# GATT layouts, (service, notify, write); a002 is preferred when both exist.
GATT_LAYOUTS = (
    (
        "0000a002-0000-1000-8000-00805f9b34fb",
        "0000c305-0000-1000-8000-00805f9b34fb",
        "0000c304-0000-1000-8000-00805f9b34fb",
    ),
    (
        "0000fff0-0000-1000-8000-00805f9b34fb",
        "0000fff4-0000-1000-8000-00805f9b34fb",
        "0000fff5-0000-1000-8000-00805f9b34fb",
    ),
)

APP_ADDRESS = 0x02
STATION_ADDRESS = 0xAB
COMMAND_SET = 0x5A

CMD_GET = 0x60
CMD_REPORT = 0x61
CMD_SETTINGS = 0x62
CMD_AUTH = 0x6A

AUTH_START = 0x00
AUTH_CHECK = 0x01

KEY_BASE_INFO = 0x00
KEY_EXPANSION = 0x01
KEY_NETWORK = 0x02
KEY_CHARGE_LIMITS = 0x05
KEY_POWER_SWITCHES = 0x0D

ENCRYPTION_MASK = 0x0F
AES_ENCRYPTION = 0x06

_AES_KEY = bytes.fromhex(
    "c2ffbc72909d78a160082c3c256e28365899c3d374fc3e6078ea7fbf533fdf29"
)
_AES_IV = bytes.fromhex("bf85b37e2b370a4ab754768d04e6e3d6")


class ProtocolError(ValueError):
    """Malformed or unexpected protocol data."""


# --------------------------------------------------------------------------- #
# Advertisement
# --------------------------------------------------------------------------- #


def model_code_from_manufacturer_data(data: dict[int, bytes]) -> int | None:
    """Return the DJI Power model code from advertisement data, if any."""
    payload = data.get(MANUFACTURER_ID)
    if payload and payload[0] in MODELS:
        return payload[0]
    return None


# --------------------------------------------------------------------------- #
# Checksums and framing
# --------------------------------------------------------------------------- #


def crc8(data: bytes, value: int = 0x77) -> int:
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ 0x8C if value & 1 else value >> 1
    return value


def crc16(data: bytes, value: int = 0x3692) -> int:
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ 0x8408 if value & 1 else value >> 1
    return value


@dataclasses.dataclass(frozen=True, slots=True)
class Frame:
    """One DUML v1 frame."""

    source: int
    destination: int
    sequence: int
    flags: int
    command_set: int
    command_id: int
    payload: bytes = b""

    @property
    def is_response(self) -> bool:
        return bool(self.flags & 0x80)

    @property
    def encryption(self) -> int:
        return self.flags & ENCRYPTION_MASK

    @property
    def wants_ack(self) -> bool:
        return bool(self.flags & 0x60)

    def encode(self) -> bytes:
        body = bytes((self.source, self.destination))
        body += self.sequence.to_bytes(2, "little")
        body += bytes((self.flags, self.command_set, self.command_id))
        body += self.payload
        length = len(body) + 6
        if length > 0x3FF:
            raise ProtocolError("frame too long")
        head = bytes((0x55, length & 0xFF, (1 << 2) | (length >> 8)))
        frame = head + bytes((crc8(head),)) + body
        return frame + crc16(frame).to_bytes(2, "little")

    @classmethod
    def decode(cls, raw: bytes) -> Frame:
        if len(raw) < 13 or raw[0] != 0x55:
            raise ProtocolError("not a DUML frame")
        if (raw[1] | ((raw[2] & 0x03) << 8)) != len(raw):
            raise ProtocolError("length mismatch")
        if raw[3] != crc8(raw[:3]):
            raise ProtocolError("bad CRC8")
        if raw[-2:] != crc16(raw[:-2]).to_bytes(2, "little"):
            raise ProtocolError("bad CRC16")
        return cls(
            source=raw[4],
            destination=raw[5],
            sequence=int.from_bytes(raw[6:8], "little"),
            flags=raw[8],
            command_set=raw[9],
            command_id=raw[10],
            payload=raw[11:-2],
        )


class FrameStream:
    """Reassemble frames from notifications split at any byte."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def clear(self) -> None:
        self._buffer.clear()

    def feed(self, chunk: bytes | bytearray) -> list[Frame]:
        buf = self._buffer
        buf.extend(chunk)
        frames: list[Frame] = []
        while buf:
            start = buf.find(0x55)
            if start < 0:
                buf.clear()
                break
            del buf[:start]
            if len(buf) < 4:
                break
            length = buf[1] | ((buf[2] & 0x03) << 8)
            if length < 13 or buf[3] != crc8(bytes(buf[:3])):
                del buf[0]
                continue
            if len(buf) < length:
                break
            try:
                frames.append(Frame.decode(bytes(buf[:length])))
            except ProtocolError:
                del buf[0]
                continue
            del buf[:length]
        return frames


# --------------------------------------------------------------------------- #
# Transport cipher (original Power 1000 only)
# --------------------------------------------------------------------------- #


def encrypt(payload: bytes) -> bytes:
    padder = padding.PKCS7(128).padder()
    data = padder.update(payload) + padder.finalize()
    enc = Cipher(algorithms.AES(_AES_KEY), modes.CBC(_AES_IV)).encryptor()
    return enc.update(data) + enc.finalize()


def decrypt(payload: bytes) -> bytes:
    if not payload or len(payload) % 16:
        raise ProtocolError("ciphertext is not whole AES blocks")
    dec = Cipher(algorithms.AES(_AES_KEY), modes.CBC(_AES_IV)).decryptor()
    data = dec.update(payload) + dec.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    try:
        return unpadder.update(data) + unpadder.finalize()
    except ValueError as err:
        raise ProtocolError("bad PKCS7 padding") from err


# --------------------------------------------------------------------------- #
# Requests
# --------------------------------------------------------------------------- #


def normalize_pair_key(value: str) -> bytes:
    """Validate a 32-character hexadecimal pair key."""
    key = value.strip().lower()
    if len(key) != 32 or any(c not in "0123456789abcdef" for c in key):
        raise ProtocolError("pair key must be 32 hexadecimal characters")
    return key.encode("ascii")


def auth_start_payload() -> bytes:
    return bytes((AUTH_START,))


def auth_check_payload(challenge_response: bytes, pair_key: bytes) -> bytes:
    """Build the second auth step from the station's challenge reply."""
    if len(challenge_response) < 5 or challenge_response[0] != 0:
        raise ProtocolError("invalid auth challenge")
    return bytes((AUTH_CHECK,)) + challenge_response[1:5] + pair_key + b"\x00"


def get_payload(*keys: int) -> bytes:
    """Keyed configuration GET: 00 then (key, 0x10) per key."""
    return b"\x00" + b"".join(bytes((key, 0x10)) for key in keys)


# --------------------------------------------------------------------------- #
# Keyed configuration records (0x60 replies, 0x62 pushes)
# --------------------------------------------------------------------------- #


def keyed_records(payload: bytes) -> dict[int, bytes]:
    """Parse ``key:u8, 0x10, length:u16, value`` records after the header."""
    if len(payload) >= 16 and payload[2:4] == b"\x10\x00":
        body = payload[16:]  # 0x62 push / SET: 16-byte header
    elif len(payload) >= 20 and payload[6:8] == b"\x10\x00":
        body = payload[20:]  # 0x60 reply: u32 status + header
    else:
        body = payload
    records: dict[int, bytes] = {}
    offset = 0
    while offset + 4 <= len(body):
        key, marker = body[offset], body[offset + 1]
        length = int.from_bytes(body[offset + 2 : offset + 4], "little")
        end = offset + 4 + length
        if marker != 0x10 or end > len(body):
            raise ProtocolError("malformed keyed record")
        records[key] = body[offset + 4 : end]
        offset = end
    return records


def _ascii(value: bytes) -> str | None:
    try:
        text = value.split(b"\x00", 1)[0].decode("ascii").strip()
    except UnicodeDecodeError:
        return None
    return text if text and text.isprintable() else None


def _tlvs(data: bytes) -> list[tuple[int, bytes]]:
    """Nested ``tag:u16, length:u16, value`` records."""
    out: list[tuple[int, bytes]] = []
    offset = 0
    while offset + 4 <= len(data):
        tag = int.from_bytes(data[offset : offset + 2], "little")
        length = int.from_bytes(data[offset + 2 : offset + 4], "little")
        end = offset + 4 + length
        if end > len(data):
            break
        out.append((tag, data[offset + 4 : end]))
        offset = end
    return out


def _children(data: bytes, tag: int) -> list[bytes]:
    return [value for child_tag, value in _tlvs(data) if child_tag == tag]


def parse_base_info(value: bytes) -> dict[str, object]:
    data: dict[str, object] = {}
    if len(value) >= 23:
        data["firmware"] = _ascii(value[7:23])
    if len(value) >= 40:
        data["wireless_firmware"] = _ascii(value[24:40])
    if len(value) >= 44:
        data["capacity_wh"] = int.from_bytes(value[40:44], "little") or None
    if len(value) >= 46:
        data["cycle_count"] = int.from_bytes(value[44:46], "little")
    if len(value) >= 53:
        data["maintenance_charging"] = {1: False, 2: True}.get(value[52])
    return data


def parse_expansion(value: bytes) -> list[dict[str, object]]:
    packs: list[dict[str, object]] = []
    for row in _children(value, 0x100F):
        if len(row) < 31:
            continue
        capacity = int.from_bytes(row[7:11], "little")
        serial = _ascii(row[15:31])
        if not capacity or not serial:
            continue  # inactive slot
        percent = int.from_bytes(row[1:3], "little") / 100
        pack: dict[str, object] = {
            "seq": row[0],
            "serial": serial,
            "battery": percent if percent <= 100 else None,
            "capacity_wh": capacity,
            "cycle_count": int.from_bytes(row[11:15], "little"),
            "temperature": None,
        }
        if len(row) >= 34 and row[33] in (1, 2, 3):
            pack["temperature"] = (
                int.from_bytes(row[31:33], "little", signed=True) / 100
            )
        packs.append(pack)
    return packs


def parse_charge_limits(value: bytes) -> dict[str, object]:
    if len(value) < 24:
        return {}
    v = [int.from_bytes(value[i : i + 4], "little") for i in range(0, 24, 4)]
    return {"charge_limit": v[2], "discharge_limit": v[5]}


def parse_power_switches(value: bytes) -> dict[str, object]:
    """Return AC output state from the 0x0D switch rows."""
    for _tag, row in _tlvs(value):
        if len(row) >= 3 and row[0] == 2:  # type 2 = AC
            return {"ac_enabled": {1: True, 2: False}.get(row[2])}
    return {}


def parse_config(payload: bytes) -> dict[str, object]:
    """Decode the keyed records we use from a 0x60 reply or 0x62 push."""
    records = keyed_records(payload)
    data: dict[str, object] = {}
    if KEY_BASE_INFO in records:
        data.update(parse_base_info(records[KEY_BASE_INFO]))
    if KEY_EXPANSION in records:
        data["expansion"] = parse_expansion(records[KEY_EXPANSION])
    if (net := records.get(KEY_NETWORK)) is not None and len(net) >= 1:
        data["cloud_connected"] = bool(net[0])
    if KEY_CHARGE_LIMITS in records:
        data.update(parse_charge_limits(records[KEY_CHARGE_LIMITS]))
    if KEY_POWER_SWITCHES in records:
        data.update(parse_power_switches(records[KEY_POWER_SWITCHES]))
    return data


# --------------------------------------------------------------------------- #
# Live report (0x61)
# --------------------------------------------------------------------------- #

GROUP_POWER_IN = 1
GROUP_AC = 2
GROUP_USB = 3
GROUP_SDC = 4
GROUP_CAR = 5
GROUP_XT60 = 6

ACCESSORY_FORMS = {1: "solar", 2: "car", 3: "grid"}


def parse_report(payload: bytes) -> dict[str, object]:
    """Decode a battery and power push."""
    body = payload[16:] if len(payload) >= 20 and payload[2:4] == b"\x10\x00" else payload
    top = _tlvs(body)
    data: dict[str, object] = {}

    for tag, battery in top:
        if tag != 0x3020 or len(battery) < 9:
            continue
        minutes = int.from_bytes(battery[2:4], "little")
        time_type = battery[4]
        data["battery"] = int.from_bytes(battery[0:2], "little") / 100
        data["time_type"] = time_type
        # 1 = recharging; 0 / 2 = discharging or full.
        data["recharge_time_min"] = minutes if time_type == 1 else None
        data["remaining_time_min"] = minutes if time_type in (0, 2) else None
        data["temperature"] = None
        if len(battery) >= 12 and battery[11] in (1, 2, 3):
            data["temperature"] = (
                int.from_bytes(battery[9:11], "little", signed=True) / 100
            )
        break

    power = next((v for t, v in top if t == 0x3030 and len(v) >= 4), None)
    if power is None:
        return data

    data["output_w"] = int.from_bytes(power[0:2], "little")
    data["input_w"] = int.from_bytes(power[2:4], "little")

    out_by_group: dict[int, int] = {}
    in_by_group: dict[int, int] = {}
    solar_w = 0
    for container in _children(power[4:], 0x3031):
        for group in _children(container, 0x3032):
            if not group:
                continue
            group_type = group[0]
            for wrapper in _children(group[1:], 0x3033):
                for port in _children(wrapper, 0x3034):
                    if len(port) < 7:
                        continue
                    out_w = int.from_bytes(port[3:5], "little")
                    in_w = int.from_bytes(port[5:7], "little")
                    out_by_group[group_type] = out_by_group.get(group_type, 0) + out_w
                    in_by_group[group_type] = in_by_group.get(group_type, 0) + in_w
                    solar_w += _solar_input(port)

    data["ac_output_w"] = out_by_group.get(GROUP_AC, 0)
    data["usb_output_w"] = out_by_group.get(GROUP_USB, 0)
    data["dc_output_w"] = sum(
        out_by_group.get(g, 0) for g in (GROUP_USB, GROUP_CAR, GROUP_XT60)
    )
    data["ac_input_w"] = in_by_group.get(GROUP_POWER_IN, 0)
    data["sdc_input_w"] = in_by_group.get(GROUP_SDC, 0)
    data["solar_input_w"] = solar_w
    if (charging := data.get("time_type")) is not None:
        data["charging"] = charging == 1 and data["input_w"] > 0
    return data


def _solar_input(port: bytes) -> int:
    """Sum solar input watts from an SDC accessory (0x3038 → 0x3039 → 0x303A)."""
    total = 0
    if len(port) < 8:
        return 0
    for container in _children(port[8:], 0x3038):
        if len(container) < 17:
            continue
        for rows in _children(container[17:], 0x3039):
            for row in _children(rows, 0x303A):
                if len(row) >= 5 and row[0] == 1:
                    total += int.from_bytes(row[3:5], "little")
    return total


def keyed_header() -> bytes:
    """16-byte header used by keyed payloads (kept for tests and tooling)."""
    return (
        b"\x00\x00\x10\x00"
        + int(time.time() * 1000).to_bytes(8, "little")
        + b"\x00\x00\x00\x00"
    )
