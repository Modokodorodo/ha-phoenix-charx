"""A fake CHARX controller: a real Modbus/TCP server with the real register map.

The default registers are based on a CHARX SEC-3000 with firmware 1.9.1, with one
single-phase charging point and an attached cable. Identifiers are made up.
"""

import asyncio
from collections.abc import Callable, Iterator
import contextlib
import struct
from typing import Self

MAC_ETH0 = "a8:74:1d:00:00:01"
MAC_ETH1 = "a8:74:1d:00:00:02"


def words(value: int, count: int) -> list[int]:
    """Split a number into registers, most significant word first."""
    raw = value.to_bytes(count * 2, signed=value < 0)
    return list(struct.unpack(f">{count}H", raw))


def text(value: str, count: int) -> list[int]:
    """Split text into registers."""
    raw = value.encode().ljust(count * 2, b"\x00")
    return list(struct.unpack(f">{count}H", raw))


class FakeCharx:
    """A fake CHARX controller."""

    def __init__(self) -> None:
        """Initialize the registers."""
        self.registers: dict[int, int] = {}
        self.writes: list[tuple[int, int]] = []
        self.reads: list[tuple[int, int]] = []
        self.refuse: set[int] = set()
        """Addresses that are answered with a Modbus exception."""
        """Addresses for which a write is applied, but never answered."""
        self.short_answer = False
        self.silent = False
        self.port = 0
        self.clock: Callable[[], float] = lambda: 0.0
        self._watchdogs: dict[int, tuple[int, float]] = {}
        """Last value written to each watchdog timer, and when."""
        self._server: asyncio.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()

        self.set_text(100, "ev3000", 10)
        self.set_text(110, "1.9.1", 4)
        self.set_words(115, bytes.fromhex(MAC_ETH0.replace(":", "")))
        self.set_words(118, bytes.fromhex(MAC_ETH1.replace(":", "")))
        self.registers[114] = 0
        self.registers[164] = 1
        self.registers[167] = 65535
        self.add_point(1, "AB12CD")

    def add_point(self, number: int, uid: str, *, count: bool = True) -> None:
        """Add a charging point in the state the real controller reports at rest."""
        base = number * 1000
        if count:
            self.registers[114] += 1
        self.registers |= {
            base + 100: 1,  # Attached cable
            base + 101: 20,
            base + 102: 6,
            base + 112: 4,  # EEM-EM357-EE
            base + 119: number,  # Position on the backplane bus
            base + 120: 5,  # Release mode Modbus
            base + 296: 100,
            base + 300: 1,
            base + 301: 16,
            base + 304: 1,
            base + 306: 16,
            base + 307: 65535,
        }
        self.set_text(base + 113, uid, 3)
        self.set_text(base + 299, "A1", 1)
        self.set_number(base + 232, 235_700, 2)
        self.set_number(base + 250, 43_210, 4)
        self.set_number(base + 289, 12_340, 4)

    def remove_point(self, number: int) -> None:
        """Remove a charging point. Its registers read as zero from now on."""
        for address in list(self.registers):
            if address // 1000 == number:
                del self.registers[address]

    def set_number(self, address: int, value: int, count: int) -> None:
        """Set a number that takes more than one register."""
        for offset, word in enumerate(words(value, count)):
            self.registers[address + offset] = word

    def set_text(self, address: int, value: str, count: int) -> None:
        """Set a text value."""
        for offset, word in enumerate(text(value, count)):
            self.registers[address + offset] = word

    def set_words(self, address: int, raw: bytes) -> None:
        """Set raw bytes."""
        for offset, (word,) in enumerate(struct.iter_unpack(">H", raw)):
            self.registers[address + offset] = word

    def start_charging(self, number: int = 1) -> None:
        """Charge a vehicle with 16 A on one phase."""
        base = number * 1000
        self.set_text(base + 299, "C2", 1)
        self.set_number(base + 238, 15_900, 2)
        self.set_number(base + 244, 3_747_000, 2)
        self.set_number(base + 246, -120_000, 2)
        self.set_number(base + 248, 3_749_000, 2)
        self.set_number(base + 285, 700, 2)
        self.set_number(base + 287, 600, 2)
        self.set_number(base + 289, 620, 4)
        self.registers[base + 296] = 27
        self.registers[base + 297] = 16
        self.registers[base + 298] = 32

    def read(self, address: int) -> int:
        """Return a register. The watchdog timer counts down to zero."""
        value = self.registers.get(address, 0)
        if address not in self._watchdogs or value == 65535:
            return value
        return max(0, value - int(self.clock() - self._watchdogs[address][1]))

    def write(self, address: int, value: int) -> None:
        """Write a register.

        The real controller ignores a write to the watchdog timer when the value
        is the same as the last one that was written, even after it expired.
        """
        self.writes.append((address, value))
        if address > 1000 and address % 1000 == 307:
            if self._watchdogs.get(address, (None, 0))[0] == value:
                return
            self._watchdogs[address] = (value, self.clock())
        self.registers[address] = value

    # --- Server -------------------------------------------------------------

    async def start(self, port: int = 0) -> None:
        """Start listening."""
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", port)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        """Stop listening and drop all connections."""
        if self._server is None:
            return
        self._server.close()
        for writer in list(self._writers):
            writer.close()
        await self._server.wait_closed()
        self._server = None

    async def __aenter__(self) -> Self:
        """Start the server."""
        await self.start()
        return self

    async def __aexit__(self, *_: object) -> None:
        """Stop the server."""
        await self.stop()

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self._writers.add(writer)
        with contextlib.suppress(asyncio.IncompleteReadError, ConnectionError):
            while True:
                transaction, _, length, unit = struct.unpack(
                    ">HHHB", await reader.readexactly(7)
                )
                answer = self._answer(await reader.readexactly(length - 1))
                if answer is None or self.silent:
                    continue
                writer.write(
                    struct.pack(">HHHB", transaction, 0, len(answer) + 1, unit) + answer
                )
                await writer.drain()
        self._writers.discard(writer)
        writer.close()

    def _answer(self, request: bytes) -> bytes | None:
        function, address, count = struct.unpack(">BHH", request[:5])
        if address in self.refuse:
            return bytes((function | 0x80, 2))
        if function == 3:
            self.reads.append((address, count))
            if self.short_answer:
                count -= 1
            values = [self.read(address + i) for i in range(count)]
            return struct.pack(f">BB{count}H", 3, count * 2, *values)
        assert function == 16, f"Unexpected function {function}"
        assert count == 1, "Only single registers should be written"
        for offset, (value,) in enumerate(self._values(request)):
            self.write(address + offset, value)
        return request[:5]

    @staticmethod
    def _values(request: bytes) -> Iterator[tuple[int]]:
        return struct.iter_unpack(">H", request[6:])
