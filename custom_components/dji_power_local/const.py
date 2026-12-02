"""Constants for DJI Power Local."""

DOMAIN = "dji_power_local"

CONF_PAIR_KEY = "pair_key"
CONF_MODEL_CODE = "model_code"
CONF_MODE = "mode"
CONF_TOKEN = "token"
CONF_EMAIL = "email"
CONF_CLOUD_HOST = "cloud_host"

MODE_BLUETOOTH = "bluetooth"
MODE_CLOUD = "cloud"

# Integration whose stored pair keys can be reused during setup.
LEGACY_DOMAIN = "dji_power_ble"

RECONNECT_DELAY = 30  # seconds between connection attempts
AUTH_FAILURE_DELAY = 300  # longer wait after the key was refused
REFRESH_INTERVAL = 60  # seconds between configuration re-reads
