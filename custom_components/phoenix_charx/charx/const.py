"""Register map of the CHARX SEC-3xxx charging controllers.

Source: Phoenix Contact user manual "UM EN CHARX SEC" (109999_en_04), appendix
B 1 (error codes) and B 3 (Modbus communication and register overview).

Registers below 1000 describe the whole installation. Every charging point has
its own block of 1000 registers: charging point 1 starts at 1000, charging point
2 at 2000, and so on.
"""

from enum import IntEnum, IntFlag
from typing import Final

DEFAULT_PORT: Final = 502
DEFAULT_UNIT_ID: Final = 1

# The register address is 16 bits wide, so charging point 64 is the last one
# with a complete block.
MAX_CHARGING_POINTS: Final = 64
POINT_STRIDE: Final = 1000

# The charging release is withdrawn when a current outside this range is written.
MIN_CURRENT: Final = 6
MAX_CURRENT: Final = 80

# Writing this value to the watchdog timer switches the watchdog off.
WATCHDOG_DISABLED: Final = 65535

# --- Installation -----------------------------------------------------------
CONTROLLER_BLOCK: Final = 100
CONTROLLER_BLOCK_LENGTH: Final = 68

REG_DESIGNATION: Final = 100  # 10 words, ASCII
REG_SOFTWARE_VERSION: Final = 110  # 4 words, ASCII
REG_CHARGING_POINT_COUNT: Final = 114
REG_MAC_ETH0: Final = 115  # 3 words
REG_MAC_ETH1: Final = 118  # 3 words
REG_COUNT_OCCUPIED: Final = 150
REG_COUNT_CHARGING: Final = 151
REG_TOTAL_POWER: Final = 152  # 2 words, mW

# --- Charging point, configuration (offsets) --------------------------------
CONFIG_BLOCK: Final = 100
CONFIG_BLOCK_LENGTH: Final = 21

OFF_CHARGING_INTERFACE: Final = 100
OFF_CONFIGURED_MAX_CURRENT: Final = 101
OFF_CONFIGURED_MIN_CURRENT: Final = 102
OFF_ENERGY_METER_TYPE: Final = 112
OFF_UID: Final = 113  # 3 words, ASCII
OFF_BACKPLANE_POSITION: Final = 119
OFF_RELEASE_MODE: Final = 120

# --- Charging point, status and control (offsets) ---------------------------
STATUS_BLOCK: Final = 232
STATUS_BLOCK_LENGTH: Final = 76

OFF_VOLTAGE: Final = 232  # 3 x 2 words, mV
OFF_CURRENT: Final = 238  # 3 x 2 words, mA
OFF_ACTIVE_POWER: Final = 244  # 2 words, mW
OFF_REACTIVE_POWER: Final = 246  # 2 words, mvar
OFF_APPARENT_POWER: Final = 248  # 2 words, mVA
OFF_ENERGY: Final = 250  # 4 words, Wh
OFF_EVCC_ID: Final = 265  # 10 words, ASCII
OFF_RFID: Final = 275  # 10 words, ASCII
OFF_CONNECTED_TIME: Final = 285  # 2 words, s
OFF_CHARGING_TIME: Final = 287  # 2 words, s
OFF_SESSION_ENERGY: Final = 289  # 4 words, Wh
OFF_ERROR_CODE: Final = 293  # 2 words, bit field
OFF_DUTY_CYCLE: Final = 296  # %
OFF_OFFERED_CURRENT: Final = 297  # A
OFF_CABLE_CAPACITY: Final = 298  # A
OFF_VEHICLE_STATUS: Final = 299  # ASCII

OFF_CHARGING_RELEASE: Final = 300
OFF_MAX_CURRENT: Final = 301  # A
OFF_AVAILABILITY: Final = 304
OFF_FORCE_UNLOCK: Final = 305
OFF_WATCHDOG_CURRENT: Final = 306  # A
OFF_WATCHDOG_TIMEOUT: Final = 307  # s


class ChargingInterface(IntEnum):
    """How the vehicle is connected to the charging point."""

    SOCKET = 0
    ATTACHED_CABLE = 1


class ReleaseMode(IntEnum):
    """Who decides whether a vehicle may charge."""

    DASHBOARD = 0
    LOCAL_ALLOWLIST = 1
    EXTERNAL_CONTROL = 2
    PERMANENT = 3
    OCPP = 4
    MODBUS = 5


class EnergyMeterType(IntEnum):
    """Energy meter configured for a charging point."""

    NONE = 0
    EEM_350_D_MCB = 1
    EEM_EM357 = 2
    CARLO_GAVAZZI_EM24 = 3
    EEM_EM357_EE = 4
    CARLO_GAVAZZI_EM340 = 6
    ISKRA_WM3M4 = 11
    INEPRO_PRO380 = 12
    UNKNOWN = 65535


class ChargerError(IntFlag):
    """Error bits. The manual counts from 1, so error 1 is the lowest bit."""

    TEMPERATURE_TOO_HIGH = 1 << 0
    TEMPERATURE_DERATING = 1 << 1
    CONFIGURATION = 1 << 3
    PAUSED_BY_LOAD_MANAGEMENT = 1 << 4
    EVENT_ACTIONS = 1 << 5
    RFID_READER = 1 << 6
    CABLE_13A_20A_REJECTED = 1 << 16
    CABLE_13A_REJECTED = 1 << 17
    PROXIMITY_PILOT = 1 << 18
    CONTROL_PILOT = 1 << 19
    VEHICLE = 1 << 20
    LOCKING = 1 << 21
    UNLOCKING = 1 << 22
    LOCK_STATE_UNKNOWN = 1 << 23
    OVERCURRENT = 1 << 24
    ENERGY_METER_COMMUNICATION = 1 << 25
    VENTILATION_REJECTED = 1 << 26
    CONTACTOR = 1 << 27
    VEHICLE_DIODE = 1 << 28
    POWER_SUPPLY = 1 << 29
    RESIDUAL_CURRENT = 1 << 30
    RESIDUAL_CURRENT_SELF_TEST = 1 << 31
