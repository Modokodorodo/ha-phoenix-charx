"""Async client for Phoenix Contact CHARX SEC-3xxx charging controllers.

This package only depends on ``pymodbus``, and on ``aiohttp`` for the names of the
charging points. It does not import Home Assistant, so it can be published as a
standalone library later.
"""

from .client import CharxClient
from .const import (
    MAX_CURRENT,
    MIN_CURRENT,
    WATCHDOG_DISABLED,
    ChargerError,
    ChargingInterface,
    EnergyMeterType,
    ReleaseMode,
)
from .exceptions import (
    CharxConnectionError,
    CharxError,
    CharxNoResponseError,
    CharxRequestError,
    CharxUnsupportedDeviceError,
)
from .models import ChargingPoint, ChargingPointConfig, ChargingPointStatus, Controller
from .rest import get_point_names

__all__ = [
    "MAX_CURRENT",
    "MIN_CURRENT",
    "WATCHDOG_DISABLED",
    "ChargerError",
    "ChargingInterface",
    "ChargingPoint",
    "ChargingPointConfig",
    "ChargingPointStatus",
    "CharxClient",
    "CharxConnectionError",
    "CharxError",
    "CharxNoResponseError",
    "CharxRequestError",
    "CharxUnsupportedDeviceError",
    "Controller",
    "EnergyMeterType",
    "ReleaseMode",
    "get_point_names",
]
