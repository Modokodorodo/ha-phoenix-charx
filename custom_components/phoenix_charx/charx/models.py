"""Typed models, decoded from raw Modbus registers."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import IntEnum
import struct
from typing import Self

from . import const as c


class RegisterBlock:
    """A block of consecutive registers, addressed by register number."""

    def __init__(self, start: int, registers: Sequence[int]) -> None:
        """Initialize the block."""
        self._start = start
        self._raw = struct.pack(f">{len(registers)}H", *registers)

    def _bytes(self, address: int, words: int) -> bytes:
        offset = (address - self._start) * 2
        return self._raw[offset : offset + words * 2]

    def uint16(self, address: int) -> int:
        """Return an unsigned 16-bit value."""
        return int.from_bytes(self._bytes(address, 1))

    def uint32(self, address: int) -> int:
        """Return an unsigned 32-bit value, most significant word first."""
        return int.from_bytes(self._bytes(address, 2))

    def int32(self, address: int) -> int:
        """Return a signed 32-bit value, most significant word first."""
        return int.from_bytes(self._bytes(address, 2), signed=True)

    def int64(self, address: int) -> int:
        """Return a signed 64-bit value, most significant word first."""
        return int.from_bytes(self._bytes(address, 4), signed=True)

    def milli(self, address: int) -> float:
        """Return a signed 32-bit value in thousandths."""
        return self.int32(address) / 1000

    def milli_or_none(self, address: int) -> float | None:
        """Return a value in thousandths, or None for the "invalid" marker (-1)."""
        return None if self.int32(address) == -1 else self.milli(address)

    def three_phases(
        self, address: int
    ) -> tuple[float | None, float | None, float | None]:
        """Return the values of L1, L2 and L3."""
        return (
            self.milli_or_none(address),
            self.milli_or_none(address + 2),
            self.milli_or_none(address + 4),
        )

    def text(self, address: int, words: int) -> str:
        """Return an ASCII value without padding."""
        raw = self._bytes(address, words).split(b"\x00", 1)[0]
        return raw.decode("ascii", errors="ignore").strip()

    def mac(self, address: int) -> str | None:
        """Return a MAC address, or None when it is not set."""
        raw = self._bytes(address, 3)
        return raw.hex(":") if any(raw) else None


def _enum_or_none[E: IntEnum](enum: type[E], value: int) -> E | None:
    """Return the enum member, or None for values added by newer firmware."""
    try:
        return enum(value)
    except ValueError:
        return None


@dataclass(frozen=True, kw_only=True)
class Controller:
    """The head controller, and the totals of the installation."""

    designation: str
    software_version: str
    charging_point_count: int
    mac_eth0: str | None
    mac_eth1: str | None
    occupied_count: int
    charging_count: int
    total_power: float

    @classmethod
    def from_registers(cls, registers: Sequence[int]) -> Self:
        """Decode the installation block."""
        block = RegisterBlock(c.CONTROLLER_BLOCK, registers)
        return cls(
            designation=block.text(c.REG_DESIGNATION, 10),
            software_version=block.text(c.REG_SOFTWARE_VERSION, 4),
            charging_point_count=block.uint16(c.REG_CHARGING_POINT_COUNT),
            mac_eth0=block.mac(c.REG_MAC_ETH0),
            mac_eth1=block.mac(c.REG_MAC_ETH1),
            occupied_count=block.uint16(c.REG_COUNT_OCCUPIED),
            charging_count=block.uint16(c.REG_COUNT_CHARGING),
            total_power=block.milli(c.REG_TOTAL_POWER),
        )

    @property
    def model(self) -> str:
        """Return the product name, e.g. "CHARX SEC-3000".

        The controllers report an internal name such as "ev3000". Anything else
        is returned as is, because it can be set by the charger manufacturer.
        """
        name = self.designation.lower()
        if len(name) == 6 and name.startswith("ev3") and name[2:].isdigit():
            return f"CHARX SEC-{name[2:]}"
        return self.designation


@dataclass(frozen=True, kw_only=True)
class ChargingPointConfig:
    """Settings of a charging point. These rarely change."""

    uid: str
    charging_interface: c.ChargingInterface | None
    configured_min_current: int
    configured_max_current: int
    energy_meter_type: int
    backplane_position: int
    release_mode: c.ReleaseMode | None

    @classmethod
    def from_registers(cls, registers: Sequence[int]) -> Self:
        """Decode the configuration block of a charging point."""
        block = RegisterBlock(c.CONFIG_BLOCK, registers)
        return cls(
            uid=block.text(c.OFF_UID, 3),
            charging_interface=_enum_or_none(
                c.ChargingInterface, block.uint16(c.OFF_CHARGING_INTERFACE)
            ),
            configured_min_current=block.uint16(c.OFF_CONFIGURED_MIN_CURRENT),
            configured_max_current=block.uint16(c.OFF_CONFIGURED_MAX_CURRENT),
            energy_meter_type=block.uint16(c.OFF_ENERGY_METER_TYPE),
            backplane_position=block.uint16(c.OFF_BACKPLANE_POSITION),
            release_mode=_enum_or_none(c.ReleaseMode, block.uint16(c.OFF_RELEASE_MODE)),
        )

    @property
    def has_energy_meter(self) -> bool:
        """Return whether an energy meter is configured."""
        return self.energy_meter_type not in (
            c.EnergyMeterType.NONE,
            c.EnergyMeterType.UNKNOWN,
        )


@dataclass(frozen=True, kw_only=True)
class ChargingPointStatus:
    """Live values and control registers of a charging point."""

    voltage: tuple[float | None, float | None, float | None]
    current: tuple[float | None, float | None, float | None]
    active_power: float
    reactive_power: float
    apparent_power: float
    energy: int | None
    """Meter reading in Wh, or None when it cannot be trusted."""
    session_energy: int
    evcc_id: str
    rfid: str
    connected_time: int
    charging_time: int
    errors: c.ChargerError
    duty_cycle: int
    offered_current: int
    cable_capacity: int
    vehicle_status: str
    charging_release: bool
    max_current: int
    available: bool
    watchdog_current: int
    watchdog_timeout: int

    @classmethod
    def from_registers(cls, registers: Sequence[int]) -> Self:
        """Decode the status and control block of a charging point."""
        block = RegisterBlock(c.STATUS_BLOCK, registers)
        return cls(
            voltage=block.three_phases(c.OFF_VOLTAGE),
            current=block.three_phases(c.OFF_CURRENT),
            active_power=block.milli(c.OFF_ACTIVE_POWER),
            reactive_power=block.milli(c.OFF_REACTIVE_POWER),
            apparent_power=block.milli(c.OFF_APPARENT_POWER),
            energy=block.int64(c.OFF_ENERGY),
            session_energy=block.int64(c.OFF_SESSION_ENERGY),
            evcc_id=block.text(c.OFF_EVCC_ID, 10),
            rfid=block.text(c.OFF_RFID, 10),
            connected_time=block.uint32(c.OFF_CONNECTED_TIME),
            charging_time=block.uint32(c.OFF_CHARGING_TIME),
            errors=c.ChargerError(block.uint32(c.OFF_ERROR_CODE)),
            duty_cycle=block.uint16(c.OFF_DUTY_CYCLE),
            offered_current=block.uint16(c.OFF_OFFERED_CURRENT),
            cable_capacity=block.uint16(c.OFF_CABLE_CAPACITY),
            vehicle_status=block.text(c.OFF_VEHICLE_STATUS, 1).upper(),
            charging_release=block.uint16(c.OFF_CHARGING_RELEASE) == 1,
            max_current=block.uint16(c.OFF_MAX_CURRENT),
            available=block.uint16(c.OFF_AVAILABILITY) == 1,
            watchdog_current=block.uint16(c.OFF_WATCHDOG_CURRENT),
            watchdog_timeout=block.uint16(c.OFF_WATCHDOG_TIMEOUT),
        )

    def with_reversed_meter(self) -> Self:
        """Return the values for a meter that measures in the wrong direction.

        Power gets the opposite sign. Not every meter gives a sign to the current,
        and a counter only has one if it runs backwards, so those become positive.
        """
        l1, l2, l3 = (None if i is None else abs(i) for i in self.current)
        return replace(
            self,
            # Subtracting from zero prevents a negative zero.
            active_power=0 - self.active_power,
            reactive_power=0 - self.reactive_power,
            current=(l1, l2, l3),
            energy=None if self.energy is None else abs(self.energy),
            session_energy=abs(self.session_energy),
        )

    @property
    def is_valid(self) -> bool:
        """Return whether the controller really reported this charging point.

        Registers that are not assigned read as zero instead of returning an
        error. The vehicle status is never empty for an existing charging point.

        While the controller starts, the vehicle status is there about two seconds
        before the control registers. Those are never all zero after that.
        """
        return bool(self.vehicle_status) and any(
            (self.max_current, self.watchdog_current, self.watchdog_timeout)
        )


@dataclass(frozen=True, kw_only=True)
class ChargingPoint:
    """A charging point, and the number that determines its register block."""

    number: int
    config: ChargingPointConfig
    status: ChargingPointStatus
