"""Tests for the CHARX client."""

from collections.abc import AsyncIterator, Awaitable, Callable

import pytest

from custom_components.phoenix_charx.charx import (
    ChargerError,
    ChargingInterface,
    CharxClient,
    CharxConnectionError,
    CharxNoResponseError,
    CharxRequestError,
    CharxUnsupportedDeviceError,
    ReleaseMode,
)

from .fake_charx import MAC_ETH0, MAC_ETH1, FakeCharx


@pytest.fixture
async def client(charx: FakeCharx) -> AsyncIterator[CharxClient]:
    """Return a client that is connected to the fake controller."""
    async with CharxClient("127.0.0.1", charx.port) as client:
        yield client


async def test_controller(client: CharxClient) -> None:
    """Test decoding the installation block."""
    controller = await client.get_controller()
    assert controller.model == "CHARX SEC-3000"
    assert controller.software_version == "1.9.1"
    assert controller.charging_point_count == 1
    assert controller.mac_eth0 == MAC_ETH0
    assert controller.mac_eth1 == MAC_ETH1


@pytest.mark.parametrize(
    ("designation", "model"),
    [
        ("ev3150", "CHARX SEC-3150"),
        ("EV3050", "CHARX SEC-3050"),
        ("Wallbox Pro", "Wallbox Pro"),
        ("ev30000", "ev30000"),
    ],
)
async def test_model(
    charx: FakeCharx, client: CharxClient, designation: str, model: str
) -> None:
    """Test that only known internal names are translated."""
    charx.set_text(100, designation, 10)
    assert (await client.get_controller()).model == model


async def test_point_config(charx: FakeCharx, client: CharxClient) -> None:
    """Test decoding the settings of a charging point."""
    config = await client.get_point_config(1)
    assert config.uid == "AB12CD"
    assert config.charging_interface is ChargingInterface.ATTACHED_CABLE
    assert config.configured_min_current == 6
    assert config.configured_max_current == 20
    assert config.release_mode is ReleaseMode.MODBUS
    assert config.has_energy_meter

    charx.registers[1112] = 65535
    charx.registers[1120] = 42
    config = await client.get_point_config(1)
    assert not config.has_energy_meter
    assert config.release_mode is None


async def test_point_status(charx: FakeCharx, client: CharxClient) -> None:
    """Test decoding the live values of a charging point."""
    charx.start_charging()
    charx.set_number(1240, -1, 2)
    charx.set_text(1275, "04A1B2C3", 10)
    status = await client.get_point_status(1)
    assert status.is_valid
    assert status.vehicle_status == "C2"
    assert status.voltage == (235.7, 0, 0)
    assert status.current == (15.9, None, 0)
    assert status.active_power == 3747
    assert status.reactive_power == -120
    assert status.apparent_power == 3749
    assert status.energy == 43210
    assert status.session_energy == 620
    assert status.connected_time == 700
    assert status.charging_time == 600
    assert status.duty_cycle == 27
    assert status.offered_current == 16
    assert status.cable_capacity == 32
    assert status.rfid == "04A1B2C3"
    assert status.evcc_id == ""
    assert status.charging_release
    assert status.max_current == 16
    assert status.watchdog_timeout == 65535


async def test_error_bits(charx: FakeCharx, client: CharxClient) -> None:
    """Test the example of the manual: 0x0000 0x0040 is an RFID reader error."""
    charx.registers[1293] = 0x0000
    charx.registers[1294] = 0x0040
    assert (await client.get_point_status(1)).errors is ChargerError.RFID_READER
    charx.registers[1293] = 0x8000
    charx.registers[1294] = 0x0001
    assert (await client.get_point_status(1)).errors == (
        ChargerError.RESIDUAL_CURRENT_SELF_TEST | ChargerError.TEMPERATURE_TOO_HIGH
    )


async def test_unassigned_point(client: CharxClient) -> None:
    """Test that a block of zeros is not mistaken for a charging point."""
    assert not (await client.get_point_status(7)).is_valid


async def test_discover_points(charx: FakeCharx, client: CharxClient) -> None:
    """Test finding charging points that are not numbered consecutively."""
    charx.add_point(4, "EF34GH")
    charx.refuse.add(2100)
    points = await client.discover_points(2)
    assert {number: config.uid for number, config in points.items()} == {
        1: "AB12CD",
        4: "EF34GH",
    }
    # Stops as soon as everything is found, and never reads past the last block.
    assert max(address for address, _ in charx.reads) == 4100
    await client.discover_points(3)
    assert max(address for address, _ in charx.reads) == 64100


@pytest.mark.parametrize(
    ("write", "expected"),
    [
        (lambda c: c.set_max_current(2, 10), (2301, 10)),
        (lambda c: c.set_charging_release(1, True), (1300, 1)),
        (lambda c: c.set_charging_release(1, False), (1300, 0)),
        (lambda c: c.set_available(1, False), (1304, 0)),
        (lambda c: c.unlock_connector(1), (1305, 1)),
        (lambda c: c.set_watchdog_current(1, 6), (1306, 6)),
        (lambda c: c.disable_watchdog(1), (1307, 65535)),
    ],
)
async def test_writes(
    charx: FakeCharx,
    client: CharxClient,
    write: Callable[[CharxClient], Awaitable[None]],
    expected: tuple[int, int],
) -> None:
    """Test that every request writes exactly one register."""
    await write(client)
    assert charx.writes == [expected]


@pytest.mark.parametrize(
    "write",
    [
        # These make the controller withdraw the charging release.
        lambda c: c.set_max_current(1, 0),
        lambda c: c.set_max_current(1, 5),
        lambda c: c.set_max_current(1, 81),
        lambda c: c.set_watchdog_current(1, 0),
        # This would switch the watchdog off.
        lambda c: c.restart_watchdog(1, 65535),
        lambda c: c.restart_watchdog(1, 65534),
        lambda c: c.restart_watchdog(1, 0),
    ],
)
async def test_refuses_unsafe_values(
    charx: FakeCharx,
    client: CharxClient,
    write: Callable[[CharxClient], Awaitable[None]],
) -> None:
    """Test that unsafe values never reach the controller."""
    with pytest.raises(ValueError, match=r"must be|Invalid"):
        await write(client)
    assert charx.writes == []


async def test_restart_watchdog(charx: FakeCharx, client: CharxClient) -> None:
    """Test restarting with the same time-out, which the controller ignores."""
    time = {"now": 0.0}
    charx.clock = lambda: time["now"]
    for time["now"] in (0.0, 40.0, 500.0):
        await client.restart_watchdog(1, 60)
        assert (await client.get_point_status(1)).watchdog_timeout == 60


async def test_errors(charx: FakeCharx, client: CharxClient) -> None:
    """Test that every failure has its own exception."""
    charx.refuse |= {1232, 1301}
    with pytest.raises(CharxRequestError):
        await client.get_point_status(1)
    with pytest.raises(CharxRequestError):
        await client.set_max_current(1, 10)

    charx.short_answer = True
    with pytest.raises(CharxRequestError):
        await client.get_point_config(1)
    charx.short_answer = False

    charx.set_text(100, "", 10)
    with pytest.raises(CharxUnsupportedDeviceError):
        await client.get_controller()


async def test_recovers_after_silence(charx: FakeCharx, client: CharxClient) -> None:
    """Test that the client works again after the controller did not answer."""
    charx.silent = True
    with pytest.raises(CharxNoResponseError):
        await client.get_controller()
    with pytest.raises(CharxNoResponseError):
        await client.set_max_current(1, 10)
    charx.silent = False
    assert (await client.get_controller()).charging_point_count == 1


async def test_recovers_after_restart(charx: FakeCharx, client: CharxClient) -> None:
    """Test that the client reconnects after the controller restarted."""
    await client.get_controller()
    await charx.stop()
    with pytest.raises(CharxConnectionError):
        await client.get_controller()
    with pytest.raises(CharxConnectionError):
        await client.get_controller()
    await charx.start(charx.port)
    assert (await client.get_controller()).charging_point_count == 1
