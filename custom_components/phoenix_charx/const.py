"""Constants for the Phoenix Contact CHARX integration."""

from datetime import timedelta
import logging
from typing import Final

DOMAIN: Final = "phoenix_charx"
LOGGER = logging.getLogger(__package__)

# Unique ID of the config entry that divides the power between all controllers.
LOAD_MANAGEMENT: Final = "load_management"

MANUFACTURER: Final = "Phoenix Contact"

SCAN_INTERVAL: Final = timedelta(seconds=5)
# Settings such as the release mode are only changed by an installer.
CONFIG_REFRESH_INTERVAL: Final = 60.0

CONF_UNIT_ID: Final = "unit_id"
CONF_CURRENT_LIMIT: Final = "current_limit"
CONF_GRID_SENSOR: Final = "grid_sensor"
CONF_GRID_EXPORT_SENSOR: Final = "grid_export_sensor"
CONF_GRID_LIMIT: Final = "grid_limit"
CONF_GRID_LIMIT_ENABLED: Final = "grid_limit_enabled"
CONF_PAUSE_OCPP: Final = "pause_ocpp"
CONF_RESERVED_POWER: Final = "reserved_power"
CONF_REVERSED_METERS: Final = "reversed_meters"
CONF_RESTORE_SETTINGS: Final = "restore_settings"
CONF_WATCHDOG_ENABLED: Final = "watchdog_enabled"
CONF_WATCHDOG_CURRENT: Final = "watchdog_current"
CONF_WATCHDOG_TIMEOUT: Final = "watchdog_timeout"

DEFAULT_GRID_LIMIT: Final = 2.5  # kW
DEFAULT_WATCHDOG_CURRENT: Final = 6
DEFAULT_WATCHDOG_TIMEOUT: Final = 120
MIN_WATCHDOG_TIMEOUT: Final = 30
MAX_WATCHDOG_TIMEOUT: Final = 3600
# Restart the watchdog three times per interval, so one lost request is harmless.
WATCHDOG_RESTARTS_PER_INTERVAL: Final = 3

ISSUE_MISSING_CHARGING_POINTS: Final = "missing_charging_points"
