"""Async Modbus/TCP client for the CHARX SEC-3xxx charging controllers."""

import asyncio
from typing import Self

from pymodbus.client import AsyncModbusTcpClient
from pymodbus.exceptions import ConnectionException, ModbusException
from pymodbus.pdu import ModbusPDU

from . import const as c
from .exceptions import (
    CharxConnectionError,
    CharxNoResponseError,
    CharxRequestError,
    CharxUnsupportedDeviceError,
)
from .models import ChargingPointConfig, ChargingPointStatus, Controller


class CharxClient:
    """Talk to one CHARX SEC-3xxx controller and the modules attached to it.

    The connection is opened on first use, and opened again after an error.
    Requests are serialized, so the client can be shared.
    """

    def __init__(
        self,
        host: str,
        port: int = c.DEFAULT_PORT,
        unit_id: int = c.DEFAULT_UNIT_ID,
        *,
        timeout: float = 5,
    ) -> None:
        """Initialize the client."""
        self.host = host
        self.port = port
        self._unit_id = unit_id
        self._lock = asyncio.Lock()
        self._client = AsyncModbusTcpClient(
            host,
            port=port,
            timeout=timeout,
            retries=0,
            # Reconnecting is done on demand, not in the background.
            reconnect_delay=0,
        )

    async def __aenter__(self) -> Self:
        """Enter the context manager."""
        return self

    async def __aexit__(self, *_: object) -> None:
        """Close the connection when leaving the context manager."""
        self.close()

    def close(self) -> None:
        """Close the connection."""
        self._client.close()

    # --- Transport ----------------------------------------------------------

    async def _ensure_connected(self) -> None:
        if self._client.connected:
            return
        try:
            connected = await self._client.connect()
        except (ModbusException, OSError) as err:
            raise CharxConnectionError(str(err)) from err
        if not connected:
            raise CharxConnectionError(f"Cannot connect to {self.host}:{self.port}")

    def _check(self, response: ModbusPDU, action: str) -> None:
        if response.isError():
            raise CharxRequestError(f"{action} was refused: {response}")

    async def _read(self, address: int, count: int) -> list[int]:
        action = f"Reading {count} registers at {address}"
        async with self._lock:
            await self._ensure_connected()
            try:
                response = await self._client.read_holding_registers(
                    address, count=count, device_id=self._unit_id
                )
            except ConnectionException as err:
                self.close()
                raise CharxConnectionError(f"{action} failed: {err}") from err
            except (ModbusException, OSError) as err:
                # Never reuse the connection: a late answer would be mistaken
                # for the answer to the next request.
                self.close()
                raise CharxNoResponseError(f"{action} failed: {err}") from err
        self._check(response, action)
        if len(response.registers) != count:
            raise CharxRequestError(
                f"{action} returned {len(response.registers)} registers"
            )
        return response.registers

    async def _write(self, address: int, value: int) -> None:
        """Write one register with function 16 (write multiple registers)."""
        action = f"Writing {value} to {address}"
        async with self._lock:
            await self._ensure_connected()
            try:
                response = await self._client.write_registers(
                    address, [value], device_id=self._unit_id
                )
            except ConnectionException as err:
                self.close()
                raise CharxConnectionError(f"{action} failed: {err}") from err
            except (ModbusException, OSError) as err:
                self.close()
                raise CharxNoResponseError(f"{action} failed: {err}") from err
        self._check(response, action)

    # --- Reading ------------------------------------------------------------

    async def get_controller(self) -> Controller:
        """Return the controller details and the totals of the installation."""
        controller = Controller.from_registers(
            await self._read(c.CONTROLLER_BLOCK, c.CONTROLLER_BLOCK_LENGTH)
        )
        if not controller.designation or not controller.software_version:
            raise CharxUnsupportedDeviceError("The device does not identify itself")
        return controller

    async def get_point_config(self, number: int) -> ChargingPointConfig:
        """Return the settings of a charging point."""
        return ChargingPointConfig.from_registers(
            await self._read(
                number * c.POINT_STRIDE + c.CONFIG_BLOCK, c.CONFIG_BLOCK_LENGTH
            )
        )

    async def get_point_status(self, number: int) -> ChargingPointStatus:
        """Return the live values of a charging point."""
        return ChargingPointStatus.from_registers(
            await self._read(
                number * c.POINT_STRIDE + c.STATUS_BLOCK, c.STATUS_BLOCK_LENGTH
            )
        )

    async def discover_points(self, count: int) -> dict[int, ChargingPointConfig]:
        """Return the charging points by number, looking for at most `count`.

        Start registers can be assigned by hand, so the numbers do not have to be
        consecutive. Blocks that are not assigned read as zero, or are refused.
        """
        points: dict[int, ChargingPointConfig] = {}
        for number in range(1, c.MAX_CHARGING_POINTS + 1):
            if len(points) >= count:
                break
            try:
                config = await self.get_point_config(number)
            except CharxRequestError:
                continue
            if config.uid:
                points[number] = config
        return points

    # --- Control ------------------------------------------------------------

    async def _write_point(self, number: int, offset: int, value: int) -> None:
        await self._write(number * c.POINT_STRIDE + offset, value)

    async def set_max_current(self, number: int, current: int) -> None:
        """Set the maximum charging current in A."""
        _validate_current(current)
        await self._write_point(number, c.OFF_MAX_CURRENT, current)

    async def pause(self, number: int) -> None:
        """Withdraw the charging release without changing who decides about it.

        This works in every release mode, because the controller withdraws the
        release when the current is too low. Setting a normal current ends it.
        """
        await self._write_point(number, c.OFF_MAX_CURRENT, 0)

    async def set_charging_release(self, number: int, released: bool) -> None:
        """Allow or stop charging. Needs release mode Modbus."""
        await self._write_point(number, c.OFF_CHARGING_RELEASE, int(released))

    async def set_available(self, number: int, available: bool) -> None:
        """Put a charging point in or out of service. Needs release mode Modbus."""
        await self._write_point(number, c.OFF_AVAILABILITY, int(available))

    async def unlock_connector(self, number: int) -> None:
        """Release the charging connector from the socket."""
        await self._write_point(number, c.OFF_FORCE_UNLOCK, 1)

    async def set_watchdog_current(self, number: int, current: int) -> None:
        """Set the current in A that applies after the watchdog expires."""
        _validate_current(current)
        await self._write_point(number, c.OFF_WATCHDOG_CURRENT, current)

    async def restart_watchdog(self, number: int, seconds: int) -> None:
        """Start the watchdog, or restart it before it expires.

        The controller falls back to the watchdog current when the watchdog is
        not restarted within `seconds`.

        The controller ignores a value that is equal to the last one that was
        written, even when the watchdog has expired. That last value can come from
        an earlier connection, so always write two different ones.
        """
        if not 0 < seconds < c.WATCHDOG_DISABLED - 1:
            raise ValueError(f"Invalid watchdog timeout: {seconds}")
        await self._write_point(number, c.OFF_WATCHDOG_TIMEOUT, seconds + 1)
        await self._write_point(number, c.OFF_WATCHDOG_TIMEOUT, seconds)

    async def disable_watchdog(self, number: int) -> None:
        """Switch the watchdog off."""
        await self._write_point(number, c.OFF_WATCHDOG_TIMEOUT, c.WATCHDOG_DISABLED)


def _validate_current(current: int) -> None:
    """Refuse values that make the controller withdraw the charging release."""
    if not c.MIN_CURRENT <= current <= c.MAX_CURRENT:
        raise ValueError(
            f"Current must be {c.MIN_CURRENT}-{c.MAX_CURRENT} A, got {current}"
        )
