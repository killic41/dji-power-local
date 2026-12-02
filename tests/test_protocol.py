"""Offline tests for the DJI Power protocol module.

Run: python -m pytest tests  (needs `cryptography` and `pytest`).
Captured frames come from a DJI Power 1000 V2 and are reused from the 0BSD
test suite of github.com/zuyan9/ha-dji-power-ble.
"""

import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "protocol", ROOT / "custom_components/dji_power_local/protocol.py"
)
p = importlib.util.module_from_spec(_spec)
sys.modules["protocol"] = p
_spec.loader.exec_module(p)

CAPTURED_KEYED_CONFIG = bytes.fromhex(
    "02000000000010005bf2f2779e0100000000000000103500434e00000f010130312e3030"
    "2e313130300000000000000130332e30332e303030300000000000000004000000000084"
    "03000000000210010001051018006400000046000000640000000f000000000000000000"
    "00000610040000025000071016000002002003000000000000c800000000000000050104"
    "09100400000200000a1000000b1000000c100d000000000000000000c0a80000000d1007"
    "0014100300020102151002005cfe"
)
CAPTURED_V2_BASE_INFO = bytes.fromhex(
    "434e00000f010130312e30302e313230300000000000000130332e30332e30303030"
    "00000000000000040000130000840300000001"
)
CAPTURED_REPORT = bytes.fromhex(
    "0100100059f2f2779e010000000000004030090007003035303031330010302600"
    "0000343931353037622d616435382d346164372d626539322d3264323138306430"
    "333862640020300c005c123417025c120000ce0901303025000100000031301d00"
    "3230190003333014003430100001040001000000003830000035300000"
)
POWER_1000_AUTH_FRAME = bytes.fromhex(
    "551d04dfab020110865a6a5748f5445a84623c2347b1f9fcbde0f5bb2e"
)


def test_frame_roundtrip_and_known_answer():
    frame = p.Frame(0xAB, 0x02, 0x1001, 0x86, 0x5A, 0x6A, p.encrypt(bytes.fromhex("0011223344")))
    assert frame.encode() == POWER_1000_AUTH_FRAME
    decoded = p.Frame.decode(POWER_1000_AUTH_FRAME)
    assert decoded == frame
    assert decoded.is_response and decoded.encryption == p.AES_ENCRYPTION
    assert p.decrypt(decoded.payload) == bytes.fromhex("0011223344")


def test_stream_reassembles_split_and_noisy_chunks():
    a = p.Frame(2, 0xAB, 1, 0x20, 0x5A, 0x60, b"\x00\x05\x10").encode()
    b = p.Frame(0xAB, 2, 2, 0x00, 0x5A, 0x61, CAPTURED_REPORT).encode()
    stream = p.FrameStream()
    data = b"\x55\x01garbage" + a + b
    out = []
    for i in range(0, len(data), 7):
        out += stream.feed(data[i : i + 7])
    assert [f.command_id for f in out] == [0x60, 0x61]
    assert out[1].payload == CAPTURED_REPORT


def test_auth_payloads():
    key = p.normalize_pair_key("ABCDEF0123456789abcdef0123456789")
    check = p.auth_check_payload(bytes.fromhex("0011223344"), key)
    assert check == b"\x01" + bytes.fromhex("11223344") + key + b"\x00"
    try:
        p.normalize_pair_key("short")
    except p.ProtocolError:
        pass
    else:
        raise AssertionError("short key accepted")


def test_get_payload():
    assert p.get_payload(0x00, 0x05) == bytes.fromhex("0000100510")


def test_captured_config():
    data = p.parse_config(CAPTURED_KEYED_CONFIG)
    assert data["firmware"] == "01.00.1100"
    assert data["wireless_firmware"] == "03.03.0000"
    assert data["cloud_connected"] is True
    assert data["charge_limit"] == 100
    assert data["discharge_limit"] == 0
    assert data["ac_enabled"] is False


def test_captured_base_info():
    data = p.parse_base_info(CAPTURED_V2_BASE_INFO)
    assert data["firmware"] == "01.00.1200"
    assert data["cycle_count"] == 19
    assert data["capacity_wh"] == 1024
    assert data["maintenance_charging"] is False


def test_captured_report():
    data = p.parse_report(CAPTURED_REPORT)
    assert data["battery"] == 47
    assert data["time_type"] == 2
    assert data["remaining_time_min"] == 5940
    assert data["recharge_time_min"] is None
    assert data["temperature"] == 25.1
    assert data["output_w"] == 1
    assert data["usb_output_w"] == 1
    assert data["dc_output_w"] == 1
    assert data["input_w"] == 0
    assert data["charging"] is False


def _tlv(tag, value):
    return tag.to_bytes(2, "little") + len(value).to_bytes(2, "little") + value


def test_synthetic_report_with_ports_and_solar():
    battery = bytes.fromhex("1027") + (90).to_bytes(2, "little") + b"\x01" + bytes(4)
    port_ac_in = bytes((1, 1, 1)) + (0).to_bytes(2, "little") + (400).to_bytes(2, "little") + b"\x00"
    port_ac_out = bytes((1, 2, 1)) + (120).to_bytes(2, "little") + (0).to_bytes(2, "little") + b"\x00"
    solar_row = bytes((1,)) + (0).to_bytes(2, "little") + (150).to_bytes(2, "little") + bytes(8)
    accessory = bytes(16) + b"\x02" + _tlv(0x3039, _tlv(0x303A, solar_row))
    port_sdc = (
        bytes((1, 5, 1)) + (0).to_bytes(2, "little") + (150).to_bytes(2, "little") + b"\x00"
        + _tlv(0x3038, accessory)
    )

    def group(kind, port):
        return _tlv(0x3032, bytes((kind,)) + _tlv(0x3033, _tlv(0x3034, port)))

    groups = group(1, port_ac_in) + group(2, port_ac_out) + group(4, port_sdc)
    power = (120).to_bytes(2, "little") + (550).to_bytes(2, "little") + _tlv(0x3031, groups)
    payload = p.keyed_header() + _tlv(0x3020, battery) + _tlv(0x3030, power)

    data = p.parse_report(payload)
    assert data["battery"] == 100
    assert data["recharge_time_min"] == 90
    assert data["charging"] is True
    assert data["ac_input_w"] == 400
    assert data["ac_output_w"] == 120
    assert data["sdc_input_w"] == 150
    assert data["solar_input_w"] == 150


def test_expansion_pack():
    row = (
        bytes((1,)) + (8150).to_bytes(2, "little") + bytes(4)
        + (2048).to_bytes(4, "little") + (12).to_bytes(4, "little")
        + b"SN123".ljust(16, b"\x00") + (2310).to_bytes(2, "little", signed=True) + b"\x01"
    )
    inactive = bytes(31)
    packs = p.parse_expansion(_tlv(0x100F, row) + _tlv(0x100F, inactive))
    assert packs == [
        {"seq": 1, "serial": "SN123", "battery": 81.5, "capacity_wh": 2048,
         "cycle_count": 12, "temperature": 23.1}
    ]


def test_model_from_advertisement():
    assert p.model_code_from_manufacturer_data({0x08AA: b"\x97\x10"}) == 0x97
    assert p.model_code_from_manufacturer_data({0x08AA: b"\x10"}) is None
    assert p.model_code_from_manufacturer_data({}) is None
