"""DJI cloud client: account login, device list, MQTT credentials, decoding.

No Home Assistant imports. Unofficial and reverse engineered; references:
- account login and signing: github.com/zuyan9/ha-dji-power-ble (0BSD), and
  github.com/sleikang/dji_power_ble docs/protocol.md;
- home API and MQTT topics/payloads: github.com/meinmotion/dji-power
  (Apache-2.0).
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import hmac
import time
import uuid

import aiohttp

ACCOUNT_BASE = "https://account.dji.com/apis/apprest/v1"
# The member token is region scoped: vg = Europe, main = global, hz = China.
HOME_API_HOSTS = (
    "https://home-api-vg.djigate.com",
    "https://home-api.djigate.com",
    "https://home-api-hz.djigate.com",
)
DEVICES_PATHS = ("/dy/app/api/v1/users/devices/list", "/app/api/v1/users/devices/list")
AUTH_TOKEN_PATH = "/app/api/v1/users/auth/token"
SETTINGS_PATH = "/dy/app/api/v1/devices/{sn}/settings"
PRODUCT_LINE = "dy"

SIGN_KEY = "43421d0a-c0bf-4467-9542-3159cc6000cb"
APP_VERSION = "1.7.5"
USER_AGENT = f"DJI-Home/{APP_VERSION} (Android)"

CODE_OK = 0
TWO_FACTOR_CODES = frozenset({553, 556})
RATE_LIMIT_CODES = frozenset({508, 554})
CAPTCHA_ERROR_CODES = frozenset({523, 524, 601, 604, 605})
TOKEN_EXPIRED_CODES = frozenset({121010, 121011})
# DJI often answers "device response timeout" although the change is applied.
DEVICE_TIMEOUT_CODE = 121804

# settings.power_sw: 1 = on, 2 = off (meinmotion/dji-power, core/model.py).
PORT_ON, PORT_OFF = 1, 2
PORT_NAMES = {1: "DC principale", 2: "AC", 3: "USB-A", 4: "USB-C", 5: "SDC",
              6: "DC voiture", 7: "XT60"}
# settings.light.state: 1 = off, 2 = on (brightness pwm_v 10-100 %), 3 = SOS.
LIGHT_OFF, LIGHT_ON, LIGHT_SOS = 1, 2, 3

# settings.display, in seconds; 0 = never (options as in the DJI Home app,
# per github.com/zuyan9/ha-dji-power-ble duml.py).
_STANDBY = {"30 min": 1800, "1 h": 3600, "3 h": 10800, "5 h": 18000, "12 h": 43200,
            "Jamais": 0}
DISPLAY_OPTIONS = {
    "screen_off_time": {"10 s": 10, "30 s": 30, "1 min": 60, "5 min": 300,
                        "30 min": 1800, "Jamais": 0},
    "standby_time": _STANDBY,
    "ac_standby_time": _STANDBY,
}


class CloudError(Exception):
    """Network or unexpected answer from DJI."""


class CloudAuthError(CloudError):
    """Bad credentials, or the member token is no longer valid."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class CaptchaError(CloudAuthError):
    """The typed captcha was wrong or the ticket expired."""


class TwoFactorRequired(CloudAuthError):
    """DJI wants an e-mail verification code."""


class RateLimited(CloudAuthError):
    """Too many attempts; wait before retrying."""


@dataclass(slots=True)
class CloudDevice:
    sn: str
    name: str
    device_type: int | None = None
    online: bool | None = None
    pair_key: str | None = None
    extra: dict = field(default_factory=dict)


@dataclass(slots=True)
class MqttCredentials:
    host: str
    port: int
    username: str
    password: str
    client_id: str
    expires_in: int


def _signed_headers(client_name: str, device_id: str) -> dict[str, str]:
    timestamp = str(int(time.time()))
    invoke_id = f"DeviceId-Mc{timestamp}{uuid.uuid4().hex[:6]}"
    material = (
        "AppId-Mccr-app"
        f"ClientName-Mc{client_name}"
        f"DeviceId-Mc{device_id}"
        f"InvokeId-Mc{invoke_id}"
        f"Timestamp-Mc{timestamp}"
    )
    sign = base64.b64encode(
        hmac.new(SIGN_KEY.encode(), material.encode(), hashlib.sha1).digest()
    ).decode()
    return {
        "ClientName-Mc": client_name,
        "DeviceId-Mc": device_id,
        "AppId-Mc": "cr-app",
        "Timestamp-Mc": timestamp,
        "InvokeId-Mc": invoke_id,
        "Sign-Mc": sign,
        "X-Risk-Version": "1.0",
        "X-DJI-SDK-Version": "1.0.0",
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    }


def _result_code(body: object) -> int | None:
    if not isinstance(body, dict):
        return None
    result = body.get("result")
    code = result.get("code") if isinstance(result, dict) else None
    if code is None:
        code = body.get("code")
    try:
        return int(code) if code is not None else None
    except (TypeError, ValueError):
        return None


class DjiCloud:
    """Async client. One instance per account."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        token: str | None = None,
        host: str | None = None,
    ) -> None:
        self._session = session
        self.token = token
        self.host = host
        self._timeout = aiohttp.ClientTimeout(total=20)
        self._client_name = f"android-{APP_VERSION}"
        self._device_id = f"dji-home-{uuid.uuid4().hex[:16]}"

    # ------------------------------------------------------------ account

    async def get_captcha(self) -> tuple[str, bytes]:
        """Return (srandom, png) for DJI's image captcha."""
        srandom = uuid.uuid4().hex
        try:
            async with self._session.get(
                f"{ACCOUNT_BASE}/vcode?srandom={srandom}",
                headers=_signed_headers(self._client_name, self._device_id),
                timeout=self._timeout,
            ) as resp:
                resp.raise_for_status()
                return srandom, await resp.read()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CloudError("captcha DJI indisponible") from err

    async def _account_post(self, action: str, data: dict[str, str]) -> dict:
        headers = _signed_headers(self._client_name, self._device_id)
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            async with self._session.post(
                f"{ACCOUNT_BASE}/{action}", headers=headers, data=data,
                timeout=self._timeout,
            ) as resp:
                resp.raise_for_status()
                body = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise CloudError("serveur de compte DJI injoignable") from err
        if not isinstance(body, dict):
            raise CloudError("réponse inattendue du serveur de compte DJI")
        return body

    async def login(
        self,
        email: str,
        password: str,
        srandom: str,
        captcha: str,
        email_code: str | None = None,
    ) -> str:
        """Solve the captcha, log in and keep the member token."""
        body = await self._account_post(
            "validate_captcha",
            {
                "captchaType": "imageCaptcha",
                "captchaModule": "AppLogin",
                "verificationCode": captcha.strip(),
                "srandom": srandom,
            },
        )
        if body.get("code") != CODE_OK or not (body.get("data") or {}).get("captchaTicket"):
            raise CaptchaError(body.get("message") or "captcha refusé", body.get("code"))
        ticket = body["data"]["captchaTicket"]

        form = {"userName": email.strip(), "password": password, "captchaTicket": ticket}
        if email_code:
            form["emailCode"] = email_code.strip()
            form["verificationCode"] = email_code.strip()
        body = await self._account_post("user_login", form)
        code = body.get("code")
        message = body.get("message") or ""
        if code in TWO_FACTOR_CODES:
            raise TwoFactorRequired(message or "code e-mail requis", code)
        if code in RATE_LIMIT_CODES:
            raise RateLimited(message or "trop de tentatives", code)
        if code in CAPTCHA_ERROR_CODES:
            raise CaptchaError(message or "captcha expiré", code)
        if code != CODE_OK:
            raise CloudAuthError(message or f"connexion refusée ({code})", code)
        token = (body.get("data") or {}).get("token")
        if not isinstance(token, str) or not token:
            raise CloudAuthError("pas de jeton dans la réponse DJI", code)
        self.token = token
        self.host = None
        return token

    # ---------------------------------------------------------- home API

    def _home_headers(self) -> dict[str, str]:
        if not self.token:
            raise CloudAuthError("pas de jeton DJI")
        return {
            "x-member-token": self.token,
            "User-Agent": USER_AGENT,
            "X-DJI-locale": "fr",
            "Accept": "application/json",
        }

    async def _home_get(self, host: str, path: str, params: dict | None = None) -> dict:
        try:
            async with self._session.get(
                host + path, headers=self._home_headers(), params=params,
                timeout=self._timeout,
            ) as resp:
                if resp.status in (401, 403):
                    raise CloudAuthError("jeton DJI refusé", resp.status)
                resp.raise_for_status()
                body = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise CloudError(f"API DJI injoignable ({path})") from err
        code = _result_code(body)
        if code in TOKEN_EXPIRED_CODES:
            raise CloudAuthError("jeton DJI expiré", code)
        if not isinstance(body, dict):
            raise CloudError("réponse inattendue de l'API DJI")
        return body

    async def list_devices(self) -> list[CloudDevice]:
        """Return the DJI Power stations bound to the account; finds the region."""
        hosts = (self.host,) if self.host else HOME_API_HOSTS
        last: Exception | None = None
        for host in hosts:
            for path in DEVICES_PATHS:
                try:
                    body = await self._home_get(host, path)
                except CloudAuthError:
                    raise
                except CloudError as err:
                    last = err
                    continue
                devices = parse_device_list(body.get("data"))
                if devices:
                    self.host = host
                    return devices
        if last and not self.host:
            raise last
        return []

    async def get_mqtt_credentials(self) -> MqttCredentials:
        host = self.host or HOME_API_HOSTS[0]
        body = await self._home_get(host, AUTH_TOKEN_PATH, {"reason": "mqtt"})
        data = body.get("data", body)
        try:
            username = str(data["user_uuid"])
            return MqttCredentials(
                host=str(data["mqtt_domain"]),
                port=int(data["mqtt_port"]),
                username=username,
                password=str(data["user_token"]),
                client_id=str(data.get("client_id") or f"dji-{username}"),
                expires_in=int(data.get("expire") or 14000),
            )
        except (KeyError, TypeError, ValueError) as err:
            raise CloudError("identifiants MQTT DJI incomplets") from err

    async def get_settings(self, sn: str) -> dict:
        host = self.host or HOME_API_HOSTS[0]
        body = await self._home_get(host, SETTINGS_PATH.format(sn=sn))
        data = body.get("data")
        return data if isinstance(data, dict) else {}

    async def put_settings(self, sn: str, settings: dict) -> int | None:
        """Send the WHOLE settings object back (DJI refuses partial ones).

        Returns DJI's result code; the caller reads the settings again to know
        whether the station applied the change.
        """
        host = self.host or HOME_API_HOSTS[0]
        try:
            async with self._session.put(
                host + SETTINGS_PATH.format(sn=sn),
                headers=self._home_headers(),
                json={"double_check": False, "param": settings},
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                if resp.status in (401, 403):
                    raise CloudAuthError("jeton DJI refusé", resp.status)
                body = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise CloudError("API DJI injoignable (réglages)") from err
        code = _result_code(body)
        if code in TOKEN_EXPIRED_CODES:
            raise CloudAuthError("jeton DJI expiré", code)
        return code


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #


def parse_device_list(data: object) -> list[CloudDevice]:
    devices: list[CloudDevice] = []
    if not isinstance(data, dict):
        return devices
    for row in data.get("dy_devices") or []:
        base = row.get("base_info") or {}
        pair = row.get("pair_info") or {}
        sn = base.get("sn")
        if not sn:
            continue
        devices.append(
            CloudDevice(
                sn=str(sn),
                name=str(base.get("name") or "DJI Power"),
                device_type=base.get("device_type"),
                online=bool(base["online_status"]) if "online_status" in base else None,
                pair_key=pair.get("pair_key") or None,
            )
        )
    return devices


def property_topic(sn: str) -> str:
    return f"forward/{PRODUCT_LINE}/thing/product/{sn}/property"


def sn_from_topic(topic: str) -> str | None:
    parts = topic.split("/")
    if len(parts) >= 6 and parts[2:4] == ["thing", "product"]:
        return parts[4]
    return None


def parse_osd(host: dict) -> dict[str, object]:
    """``device_osd`` (about once per second) → our state keys."""
    out: dict[str, object] = {}
    battery = host.get("battery") or {}
    power = host.get("power_info") or {}
    if "charge_pct" in battery:
        out["battery"] = round(battery["charge_pct"] / 100, 1)
    if "temp" in battery:
        out["temperature"] = round(battery["temp"] / 100, 1)
    if "output" in power:
        out["output_w"] = power["output"]
    if "input" in power:
        out["input_w"] = power["input"]
    if isinstance(interfaces := power.get("interfaces"), list):
        out.update(_parse_interfaces(interfaces))
    # Same fields as the Bluetooth 0x3020 record: time_type 1 = recharging.
    time_type = battery.get("time_type")
    if time_type is not None:
        recharging = time_type == 1
        out["charging"] = recharging and bool(power.get("input") or 0)
    elif "input" in power or "charge_type" in battery:
        recharging = bool(power.get("input") or 0) or bool(battery.get("charge_type") or 0)
        out["charging"] = recharging
    else:
        recharging = None
    if recharging is not None and "remain_time" in battery:
        minutes = battery["remain_time"]
        out["recharge_time_min"] = minutes if recharging else None
        out["remaining_time_min"] = None if recharging else minutes
    return out


# Port groups, same numbering as the Bluetooth 0x3032 record.
GROUP_POWER_IN = 1
GROUP_AC = 2
GROUP_USB = 3
GROUP_SDC = 4
GROUP_CAR = 5
GROUP_XT60 = 6


def _parse_interfaces(interfaces: list) -> dict[str, object]:
    """``power_info.interfaces`` → per-port-type watts (absent group = 0 W)."""
    out_by_group: dict[int, int] = {}
    in_by_group: dict[int, int] = {}
    for group in interfaces:
        if not isinstance(group, dict):
            continue
        group_type = group.get("group_type")
        for port in group.get("list") or []:
            if not isinstance(port, dict):
                continue
            out_by_group[group_type] = out_by_group.get(group_type, 0) + (port.get("output") or 0)
            in_by_group[group_type] = in_by_group.get(group_type, 0) + (port.get("input") or 0)
    return {
        "ac_output_w": out_by_group.get(GROUP_AC, 0),
        "usb_output_w": out_by_group.get(GROUP_USB, 0),
        "dc_output_w": sum(
            out_by_group.get(g, 0) for g in (GROUP_USB, GROUP_CAR, GROUP_XT60)
        ),
        "ac_input_w": in_by_group.get(GROUP_POWER_IN, 0),
        "sdc_input_w": in_by_group.get(GROUP_SDC, 0),
    }


def parse_state(host: dict) -> dict[str, object]:
    """``device_state`` push or the settings object → our state keys."""
    out: dict[str, object] = {}

    def section(name: str):
        value = host.get(name)
        return value.get("data") if isinstance(value, dict) else None

    if isinstance(info := section("base_info"), dict):
        if info.get("firm_ver"):
            out["firmware"] = info["firm_ver"]
        if info.get("wireless_firm_ver"):
            out["wireless_firmware"] = info["wireless_firm_ver"]
        if isinstance(info.get("cycle_cnt"), int):
            out["cycle_count"] = info["cycle_cnt"]
        if info.get("capacity"):
            out["capacity_wh"] = info["capacity"]
    if isinstance(switches := section("power_sw"), list):
        for row in switches:
            if not isinstance(row, dict):
                continue
            on = row.get("sw") == PORT_ON
            out[port_key(row.get("type"), row.get("seq"))] = on
            if row.get("type") == 2 and "ac_enabled" not in out:
                out["ac_enabled"] = on
    if isinstance(light := section("light"), dict) and "state" in light:
        out["light_state"] = light["state"]
        out["light_pct"] = light.get("pwm_v")
    if isinstance(display := section("display"), dict):
        for field in DISPLAY_OPTIONS:
            if field in display:
                out[field] = display[field]
    if isinstance(limits := section("charge_limit"), dict):
        # *_low / *_up are the allowed range, *_v the value set by the user.
        if "chg_v" in limits:
            out["charge_limit"] = limits["chg_v"]
        elif "chg_up" in limits:
            out["charge_limit"] = limits["chg_up"]
        if "dchg_v" in limits:
            out["discharge_limit"] = limits["dchg_v"]
    return out


def port_key(ptype: object, seq: object) -> str:
    return f"port_{ptype}_{seq}"


def ports(settings: dict) -> list[tuple[int, int, str]]:
    """Switchable outputs listed in the settings: (type, seq, French name)."""
    rows = (settings.get("power_sw") or {}).get("data")
    if not isinstance(rows, list):
        return []
    rows = [r for r in rows if isinstance(r, dict) and "type" in r and "seq" in r]
    out = []
    for row in rows:
        ptype, seq = row["type"], row["seq"]
        name = f"Sortie {PORT_NAMES.get(ptype, f'type {ptype}')}"
        if sum(r["type"] == ptype for r in rows) > 1:
            name += f" {seq}"
        out.append((ptype, seq, name))
    return out


def set_port(settings: dict, ptype: int, seq: int, on: bool) -> None:
    for row in settings["power_sw"]["data"]:
        if row.get("type") == ptype and row.get("seq") == seq:
            row["sw"] = PORT_ON if on else PORT_OFF


def set_light(settings: dict, state: int, pct: int | None = None) -> None:
    light = settings["light"]["data"]
    light["state"] = state
    if pct is not None:
        light["pwm_v"] = max(int(light.get("pwm_low") or 10), min(100, int(pct)))
    elif state == LIGHT_ON and (light.get("pwm_v") or 0) < 10:
        light["pwm_v"] = 100


def has_lamp(settings: dict) -> bool:
    """Stations without a lamp still list ``light``, all zeros."""
    light = (settings.get("light") or {}).get("data")
    return isinstance(light, dict) and bool(light.get("pwm_up")) and bool(light.get("state"))


def display_fields(settings: dict) -> list[str]:
    display = (settings.get("display") or {}).get("data")
    if not isinstance(display, dict):
        return []
    return [f for f in DISPLAY_OPTIONS if f in display]


def set_display(settings: dict, field: str, seconds: int) -> None:
    settings["display"]["data"][field] = seconds
