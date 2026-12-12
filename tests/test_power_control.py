"""Tests for the grid limit and solar charging."""

from typing import Any
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
import pytest

from custom_components.phoenix_charx.const import (
    CONF_CHARGING_MODE,
    CONF_GRID_EXPORT_SENSOR,
    CONF_GRID_LIMIT_ENABLED,
    CONF_GRID_SENSOR,
    DOMAIN,
)

from .common import Clock, MockConfigEntry
from .fake_charx import FakeCharx

GRID = "sensor.grid_power"
EXPORT = "sensor.grid_export"
DEVICE = "charx_sec_3000"
CURRENT = f"number.{DEVICE}_charging_current"
RELEASE = f"switch.{DEVICE}_allow_charging"
LIMIT = f"number.{DEVICE}_grid_power_limit"
ENABLE = f"switch.{DEVICE}_limit_grid_power"
MODE = f"select.{DEVICE}_charging_mode"
LIMITED = f"binary_sensor.{DEVICE}_charging_limited"
VOLTAGE = 230


@pytest.fixture
def entry_options() -> dict[str, object]:
    """Choose a grid sensor."""
    return {CONF_GRID_SENSOR: GRID}


class House:
    """A house with vehicles that charge as fast as they are allowed to."""

    def __init__(self, hass: HomeAssistant, charx: FakeCharx, clock: Clock) -> None:
        """Initialize the house."""
        self.hass = hass
        self.charx = charx
        self.clock = clock
        self.load = 500.0
        self.solar = 0.0
        self.has_export_sensor = False
        self.vehicles = {1: 1}
        """Number of phases that the vehicle at each charging point uses."""
        self.charger_power = 0.0
        self.highest = 0.0

    async def step(self) -> None:
        """Let five seconds pass. The meter of the house is one step behind."""
        grid = self.load + self.charger_power - self.solar
        if self.has_export_sensor:
            self.hass.states.async_set(
                EXPORT, str(max(0, -grid)), {"unit_of_measurement": "W"}
            )
            grid = max(0, grid)
        self.hass.states.async_set(
            GRID, str(grid / 1000), {"unit_of_measurement": "kW"}
        )
        self.charger_power = 0
        for number, phases in self.vehicles.items():
            base = number * 1000
            registers = self.charx.registers
            current = registers[base + 301] if registers[base + 300] else 0
            current = min(current, 20)
            self.charx.set_text(base + 299, "C2" if current else "B1", 1)
            for phase in range(3):
                used = phase < phases
                self.charx.set_number(
                    base + 232 + 2 * phase, VOLTAGE * 1000 if used else 0, 2
                )
                self.charx.set_number(
                    base + 238 + 2 * phase, current * 1000 if used else 0, 2
                )
            power = current * phases * VOLTAGE
            self.charx.set_number(base + 244, power * 1000, 2)
            self.charger_power += power
        self.highest = max(self.highest, self.load + self.charger_power)
        await self.clock.poll()

    async def run(self, minutes: float) -> None:
        """Let time pass."""
        for _ in range(int(minutes * 12)):
            await self.step()

    def current(self, number: int = 1) -> int:
        """Return the current that the charger is told to use."""
        return self.charx.registers[number * 1000 + 301]

    def released(self, number: int = 1) -> bool:
        """Return whether the charger is allowed to charge."""
        return bool(self.charx.registers[number * 1000 + 300])


@pytest.fixture
def house(
    hass: HomeAssistant, charx: FakeCharx, clock: Clock, loaded: MockConfigEntry
) -> House:
    """Return a house with one vehicle."""
    return House(hass, charx, clock)


async def call(hass: HomeAssistant, entity_id: str, action: str, **data: Any) -> None:
    """Call an action on an entity."""
    await hass.services.async_call(
        entity_id.split(".", maxsplit=1)[0],
        action,
        {ATTR_ENTITY_ID: entity_id, **data},
        blocking=True,
    )


def state(hass: HomeAssistant, entity_id: str) -> str:
    """Return the state of an entity."""
    return hass.states.get(entity_id).state


async def enable(hass: HomeAssistant, house: House, limit: float) -> None:
    """Set the limit while the vehicle is charging, and turn it on."""
    await house.run(0.5)
    await call(hass, LIMIT, "set_value", value=limit)
    await call(hass, ENABLE, "turn_on")


async def test_off_by_default(
    hass: HomeAssistant, charx: FakeCharx, house: House
) -> None:
    """Test that choosing a sensor does not change anything yet."""
    house.load = 9000
    await house.run(5)
    assert charx.writes == []
    assert state(hass, ENABLE) == "off"
    assert state(hass, LIMIT) == "2.5"
    assert state(hass, LIMITED) == "off"


async def test_slower_and_faster(hass: HomeAssistant, house: House) -> None:
    """Test following the power that the rest of the house uses."""
    await enable(hass, house, 4)
    await house.run(3)
    assert house.current() == 15  # (4000 - 500) / 230
    assert state(hass, LIMITED) == "on"
    assert state(hass, CURRENT) == "16"

    house.load = 2000
    for _ in range(3):
        await house.step()
    assert house.current() <= 8  # (4000 - 2000) / 230
    await house.run(3)
    assert house.current() == 8
    assert house.released()

    house.load = 300
    for _ in range(4):
        await house.step()
    assert house.current() == 8  # Not yet
    await house.run(2)
    assert house.current() == 16
    assert state(hass, LIMITED) == "off"


async def test_stable(hass: HomeAssistant, charx: FakeCharx, house: House) -> None:
    """Test that a constant load does not keep changing the current."""
    await enable(hass, house, 4)
    await house.run(3)
    charx.writes.clear()
    house.highest = 0
    await house.run(30)
    assert charx.writes == []
    assert house.highest <= 4000


async def test_pause_and_resume(
    hass: HomeAssistant, charx: FakeCharx, house: House
) -> None:
    """Test that charging only pauses when there is no room for a while."""
    await enable(hass, house, 4)
    house.load = 3500
    await house.run(0.5)
    assert house.current() == 6
    assert house.released()
    await house.run(1.5)
    assert not house.released()
    assert state(hass, RELEASE) == "on"
    assert state(hass, LIMITED) == "on"

    house.load = 500
    await house.run(4)
    assert not house.released()
    await house.run(2)
    assert house.released()
    await house.run(2)
    assert house.current() == 15
    releases = [value for address, value in charx.writes if address == 1300]
    assert releases == [0, 1]


async def test_short_peak_does_not_pause(hass: HomeAssistant, house: House) -> None:
    """Test a kettle."""
    await enable(hass, house, 4)
    house.load = 3500
    await house.run(0.5)
    house.load = 500
    await house.run(2)
    assert house.released()
    assert house.current() == 15


async def test_user_changes(hass: HomeAssistant, house: House) -> None:
    """Test that the limiter never allows more than the user."""
    await enable(hass, house, 4)
    await house.run(2)
    await call(hass, CURRENT, "set_value", value=10)
    assert house.current() == 10
    assert state(hass, CURRENT) == "10"
    await house.run(3)
    assert house.current() == 10
    assert state(hass, LIMITED) == "off"

    await call(hass, CURRENT, "set_value", value=20)
    assert state(hass, CURRENT) == "20"
    assert house.current() <= 15

    await call(hass, RELEASE, "turn_off")
    assert not house.released()
    await house.run(10)
    assert not house.released()
    assert state(hass, RELEASE) == "off"


async def test_turning_it_off(
    hass: HomeAssistant, house: House, hass_storage: dict[str, Any]
) -> None:
    """Test that the settings of the user return."""
    await enable(hass, house, 4)
    house.load = 5000
    await house.run(2)
    assert (house.current(), house.released()) == (6, False)
    await call(hass, ENABLE, "turn_off")
    assert (house.current(), house.released()) == (16, True)
    assert state(hass, CURRENT) == "16"
    assert not [key for key in hass_storage if key.endswith("wishes")]


async def test_unload(
    hass: HomeAssistant, house: House, loaded: MockConfigEntry
) -> None:
    """Test that the charger is not left behind with a low current."""
    await enable(hass, house, 4)
    house.load = 5000
    await house.run(2)
    assert await hass.config_entries.async_unload(loaded.entry_id)
    assert (house.current(), house.released()) == (16, True)


async def test_unload_without_connection(
    hass: HomeAssistant,
    charx: FakeCharx,
    house: House,
    loaded: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the integration can be unloaded while the charger is off."""
    await enable(hass, house, 4)
    house.load = 5000
    await house.run(2)
    await charx.stop()
    assert await hass.config_entries.async_unload(loaded.entry_id)
    assert "Could not restore the charging settings" in caplog.text


async def test_home_assistant_stopped(
    hass: HomeAssistant,
    charx: FakeCharx,
    entry: MockConfigEntry,
    clock: Clock,
    hass_storage: dict[str, Any],
) -> None:
    """Test that a limited current is not mistaken for the wish of the user."""
    hass_storage[f"{DOMAIN}.{entry.entry_id}.wishes"] = {
        "version": 1,
        "minor_version": 1,
        "key": f"{DOMAIN}.{entry.entry_id}.wishes",
        "data": {"AB12CD": {"max_current": 18, "charging_release": True}},
    }
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_GRID_LIMIT_ENABLED: True}
    )
    charx.registers |= {1300: 0, 1301: 6}
    hass.states.async_set(GRID, "0", {"unit_of_measurement": "W"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, CURRENT) == "18"
    assert state(hass, RELEASE) == "on"


@pytest.mark.parametrize("value", ["unavailable", "nan", "text"])
async def test_sensor_lost(
    hass: HomeAssistant,
    house: House,
    caplog: pytest.LogCaptureFixture,
    value: str,
) -> None:
    """Test that charging goes on with the lowest current."""
    await enable(hass, house, 4)
    await house.run(2)
    hass.states.async_set(GRID, value, {"unit_of_measurement": "kW"})
    for _ in range(6):
        await house.clock.poll()
    assert house.current() == 15
    for _ in range(30):
        await house.clock.poll()
    assert house.current() == 6
    assert house.released()
    assert caplog.text.count("The grid power is unknown") == 1
    await house.run(2)
    assert house.current() == 15


async def test_wrong_unit(hass: HomeAssistant, house: House) -> None:
    """Test a sensor that does not measure power."""
    await enable(hass, house, 4)
    hass.states.async_set(GRID, "100", {"unit_of_measurement": "kWh"})
    for _ in range(20):
        await house.clock.poll()
    assert house.current() == 6


async def test_three_phases(hass: HomeAssistant, house: House) -> None:
    """Test that all phases count."""
    house.vehicles = {1: 3}
    await enable(hass, house, 8)
    await house.run(3)
    assert house.current() == 10  # (8000 - 500) / 690


async def test_two_vehicles(
    hass: HomeAssistant, charx: FakeCharx, house: House
) -> None:
    """Test that two vehicles share the power."""
    charx.add_point(2, "EF34GH")
    house.vehicles = {1: 1, 2: 1}
    await enable(hass, house, 5)
    await house.run(3)
    assert (house.current(1), house.current(2)) == (9, 9)  # 4500 / 2 / 230

    # The second one is full, so the first one gets everything.
    house.vehicles = {1: 1}
    charx.set_text(2299, "B2", 1)
    charx.set_number(2238, 0, 2)
    charx.set_number(2244, 0, 2)
    await house.run(3)
    assert house.current(1) == 16


async def test_without_energy_meter(
    hass: HomeAssistant, charx: FakeCharx, house: House, clock: Clock
) -> None:
    """Test a charger that does not know its own power."""
    charx.registers[1112] = 0
    await clock.poll(60)
    await enable(hass, house, 4)
    for _ in range(40):
        charx.registers[1297] = house.current()
        await house.step()
        charx.set_number(1244, 0, 2)
    assert house.current() == 15


async def test_other_release_mode(
    hass: HomeAssistant, charx: FakeCharx, house: House, clock: Clock
) -> None:
    """Test that a charger with a backend slows down, but is never paused."""
    charx.registers[1120] = 4
    await clock.poll(60)
    await enable(hass, house, 4)
    house.load = 6000
    await house.run(5)
    assert house.current() == 6
    assert [write for write in charx.writes if write[0] == 1300] == []


async def test_refused_write(
    hass: HomeAssistant, charx: FakeCharx, house: House, loaded: MockConfigEntry
) -> None:
    """Test that the other values stay available."""
    await enable(hass, house, 4)
    charx.refuse.add(1301)
    house.load = 3000
    await house.run(1)
    assert loaded.runtime_data.last_update_success


async def test_restarted_charger(
    hass: HomeAssistant, charx: FakeCharx, house: House
) -> None:
    """Test a charger that lost its settings."""
    await enable(hass, house, 4)
    await house.run(2)
    charx.registers |= {1300: 0, 1301: 80}
    await house.step()
    assert house.current() <= 15
    assert house.released()
    await house.run(1)
    assert (house.current(), house.released()) == (15, True)


async def test_suggested_sensor(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Test that the sensor of the Energy dashboard is suggested."""
    hass.config_entries.async_update_entry(entry, options={})
    hass.states.async_set("sensor.from_dashboard", "1")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    async def suggested() -> str | None:
        result = await hass.config_entries.options.async_init(entry.entry_id)
        key = next(k for k in result["data_schema"].schema if k == CONF_GRID_SENSOR)
        hass.config_entries.options.async_abort(result["flow_id"])
        return (key.description or {}).get("suggested_value")

    assert await suggested() is None
    sources = [
        {"type": "solar", "stat_rate": "sensor.solar"},
        {"type": "grid"},
        {"type": "grid", "stat_rate": "sensor.from_dashboard"},
    ]
    hass.config.components.add("energy")
    with patch(
        "custom_components.phoenix_charx.config_flow.async_get_manager",
        AsyncMock(return_value=Mock(data={"energy_sources": sources})),
    ):
        assert await suggested() == "sensor.from_dashboard"
        hass.config_entries.async_update_entry(entry, options={CONF_GRID_SENSOR: GRID})
        assert await suggested() == GRID


async def choose(hass: HomeAssistant, mode: str) -> None:
    """Choose a charging mode."""
    await call(hass, MODE, "select_option", option=mode)


@pytest.mark.parametrize(
    "entry_options",
    [
        {CONF_GRID_SENSOR: GRID},
        {CONF_GRID_SENSOR: GRID, CONF_GRID_EXPORT_SENSOR: EXPORT},
    ],
)
async def test_solar_day(
    hass: HomeAssistant, charx: FakeCharx, house: House, entry_options: dict[str, str]
) -> None:
    """Test a day with sun, with one and with two sensors."""
    house.has_export_sensor = CONF_GRID_EXPORT_SENSOR in entry_options
    await house.run(0.5)
    assert state(hass, MODE) == "fast"
    await choose(hass, "solar")
    assert not house.released()  # Right away, because it is dark
    await house.run(10)
    assert not house.released()
    assert state(hass, RELEASE) == "on"
    assert state(hass, LIMITED) == "on"

    house.solar = 1500  # Not enough for 6 A
    await house.run(10)
    assert not house.released()

    house.solar = 3000
    await house.run(4)
    assert not house.released()
    await house.run(4)
    assert house.released()
    assert house.current() == 10  # (3000 - 500) / 230

    house.solar = 8000
    await house.run(2)
    assert house.current() == 16  # The wish of the user

    house.solar = 0
    await house.run(5)
    assert not house.released()
    releases = [value for address, value in charx.writes if address == 1300]
    assert releases == [0, 1, 0]


async def test_cloud(hass: HomeAssistant, charx: FakeCharx, house: House) -> None:
    """Test that a cloud makes charging slower, but does not stop it."""
    house.solar = 4000
    await house.run(1)
    await choose(hass, "solar")
    await house.run(2)
    assert house.current() == 15
    house.solar = 800
    await house.run(2)
    assert house.current() == 6
    house.solar = 4000
    await house.run(2)
    assert house.current() == 15
    assert 1300 not in [address for address, _ in charx.writes]


async def test_only_surplus_is_used(hass: HomeAssistant, house: House) -> None:
    """Test that a constant sun does not cost power from the grid."""
    house.solar = 3000
    await house.run(1)
    await choose(hass, "solar")
    await house.run(2)
    house.highest = 0
    await house.run(30)
    assert 2500 < house.highest <= 3000


async def test_minimum_and_solar(hass: HomeAssistant, house: House) -> None:
    """Test the mode that never stops."""
    await house.run(0.5)
    await choose(hass, "minimum_solar")
    await house.run(10)
    assert (house.current(), house.released()) == (6, True)
    house.solar = 3000
    await house.run(2)
    assert house.current() == 10
    house.solar = 0
    await house.run(10)
    assert (house.current(), house.released()) == (6, True)


async def test_changing_the_mode(
    hass: HomeAssistant, house: House, loaded: MockConfigEntry
) -> None:
    """Test that a choice of the user has no delay."""
    await house.run(0.5)
    await choose(hass, "solar")
    assert not house.released()
    await choose(hass, "minimum_solar")
    assert (house.current(), house.released()) == (6, True)
    await choose(hass, "solar")
    assert not house.released()
    await choose(hass, "fast")
    assert (house.current(), house.released()) == (16, True)
    assert state(hass, LIMITED) == "off"

    await choose(hass, "solar")
    assert loaded.data[CONF_CHARGING_MODE] == "solar"


async def test_solar_with_grid_limit(hass: HomeAssistant, house: House) -> None:
    """Test that the minimum current also has to fit."""
    await enable(hass, house, 4)
    await choose(hass, "minimum_solar")
    house.load = 3500
    await house.run(3)
    assert not house.released()

    # Turning off one of them does not give the charger back yet.
    await call(hass, ENABLE, "turn_off")
    await house.run(6)
    assert (house.current(), house.released()) == (6, True)
    await call(hass, ENABLE, "turn_on")
    await choose(hass, "fast")
    await house.run(3)
    assert not house.released()


async def test_solar_sensor_lost(hass: HomeAssistant, house: House) -> None:
    """Test that nothing is taken from the grid when nobody knows the surplus."""
    house.solar = 4000
    await house.run(1)
    await choose(hass, "solar")
    await house.run(1)
    assert house.released()
    hass.states.async_set(GRID, "unavailable")
    for _ in range(12 * 6):
        await house.clock.poll()
    assert not house.released()


async def test_still_paused_after_restart(
    hass: HomeAssistant,
    charx: FakeCharx,
    entry: MockConfigEntry,
    clock: Clock,
    hass_storage: dict[str, Any],
) -> None:
    """Test that charging does not start while the sensors are not there yet."""
    key = f"{DOMAIN}.{entry.entry_id}.wishes"
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {"AB12CD": {"max_current": 16, "charging_release": True}},
    }
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_CHARGING_MODE: "solar"}
    )
    charx.registers |= {1300: 0, 1301: 6}
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    for _ in range(12 * 10):
        await clock.poll()
    assert charx.writes == []
    assert state(hass, RELEASE) == "on"


async def test_vehicle_that_uses_one_of_three_phases(
    hass: HomeAssistant, charx: FakeCharx, house: House
) -> None:
    """Test that the number of phases of the last vehicle is remembered."""
    house.solar = 3000
    await house.run(1)
    for register in (1234, 1236):
        charx.set_number(register, VOLTAGE * 1000, 2)
    await choose(hass, "solar")
    await house.run(1)
    assert house.released()
    house.solar = 0
    await house.run(5)
    assert not house.released()
    house.solar = 3000  # Enough for one phase, not for three
    for _ in range(12 * 7):
        await house.step()
        if not house.released():
            for register in (1234, 1236):
                charx.set_number(register, VOLTAGE * 1000, 2)
    assert house.released()


async def test_quick_changes(hass: HomeAssistant, house: House) -> None:
    """Test changing something twice before the next update."""
    await enable(hass, house, 9)
    await house.run(1)
    await call(hass, RELEASE, "turn_off")
    await call(hass, RELEASE, "turn_on")
    assert house.released()
    await call(hass, CURRENT, "set_value", value=8)
    await call(hass, CURRENT, "set_value", value=16)
    assert house.current() == 16
