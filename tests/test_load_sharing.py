"""Tests for load management with more than one controller."""

from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass
import random
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.config_entries import (
    SOURCE_USER,
    ConfigEntryDisabler,
    ConfigEntryState,
)
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
import pytest

from custom_components.phoenix_charx.const import (
    CONF_GRID_EXPORT_SENSOR,
    CONF_GRID_LIMIT,
    CONF_GRID_LIMIT_ENABLED,
    CONF_GRID_SENSOR,
    CONF_RESERVED_POWER,
    CONF_UNIT_ID,
    DOMAIN,
    LOAD_MANAGEMENT,
)
from custom_components.phoenix_charx.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .common import Clock, MockConfigEntry
from .fake_charx import FakeCharx

GRID = "sensor.grid_power"
VOLTAGE = 230
OTHER_MAC = "a8:74:1d:00:00:11"
A, B, C = "AB12CD", "EF34GH", "JK56LM"
OCPP = 4


@dataclass
class Vehicle:
    """A vehicle that charges as fast as it may, up to its own limit."""

    charx: FakeCharx
    number: int
    highest: int = 16
    phases: int = 3
    connected_time: int = 0
    is_there: bool = True
    has_card: bool = True
    """Whether the backend released it. Only used in release mode OCPP."""

    @property
    def base(self) -> int:
        """Return the first register."""
        return self.number * 1000

    @property
    def is_released(self) -> bool:
        """Return whether it may charge."""
        registers = self.charx.registers
        return registers[self.base + 300] == 1 and 6 <= registers[self.base + 301] <= 80

    @property
    def allowed(self) -> int:
        """Return the current that it may use, or 0 when it has to wait."""
        return self.charx.registers[self.base + 301] if self.is_released else 0

    def charge(self) -> float:
        """Update the registers, and return the power in W."""
        if self.charx.registers[self.base + 120] == OCPP:
            # Seen from outside, the release depends on the current as well.
            current = self.charx.registers[self.base + 301]
            is_released = self.is_there and self.has_card and current >= 6
            self.charx.registers[self.base + 300] = int(is_released)
        current = min(self.allowed, self.highest) if self.is_there else 0
        status = ("C2" if current else "B1") if self.is_there else "A1"
        self.connected_time = self.connected_time + 5 if self.is_there else 0
        self.charx.set_text(self.base + 299, status, 1)
        self.charx.set_number(self.base + 285, self.connected_time, 2)
        for phase in range(3):
            used = current * 1000 if phase < self.phases else 0
            self.charx.set_number(self.base + 232 + 2 * phase, VOLTAGE * 1000, 2)
            self.charx.set_number(self.base + 238 + 2 * phase, used, 2)
        power = current * self.phases * VOLTAGE
        self.charx.set_number(self.base + 244, power * 1000, 2)
        return power


class Building:
    """A building with two controllers, and three vehicles.

    A and B are charging points of the same controller, C has its own.
    """

    def __init__(
        self, hass: HomeAssistant, clock: Clock, first: FakeCharx, second: FakeCharx
    ) -> None:
        """Initialize the building."""
        self.hass = hass
        self.clock = clock
        self.load = 2000.0
        self.solar = 0.0
        self.a = Vehicle(first, 1, connected_time=300)
        self.b = Vehicle(first, 2, connected_time=200)
        self.c = Vehicle(second, 1, connected_time=100)
        self.vehicles = [self.a, self.b, self.c]
        self.power = 0.0
        self.highest = 0.0
        self.readings: deque[float] = deque(maxlen=1)
        """The meter of the building is some steps behind."""

    async def step(self) -> None:
        """Let five seconds pass."""
        self.readings.append(self.load - self.solar + self.power)
        self.hass.states.async_set(
            GRID, str(self.readings[0]), {"unit_of_measurement": "W"}
        )
        self.power = sum(vehicle.charge() for vehicle in self.vehicles)
        self.highest = max(self.highest, self.load - self.solar + self.power)
        await self.clock.poll()

    async def run(self, minutes: float) -> None:
        """Let time pass."""
        for _ in range(int(minutes * 12)):
            await self.step()

    @property
    def allowed(self) -> tuple[int, ...]:
        """Return what every vehicle may use."""
        return tuple(vehicle.allowed for vehicle in self.vehicles)


@pytest.fixture
async def second(socket_enabled: None) -> AsyncIterator[FakeCharx]:
    """Return a second controller."""
    async with FakeCharx() as fake:
        fake.set_words(115, bytes.fromhex(OTHER_MAC.replace(":", "")))
        fake.set_text(1113, C, 3)
        yield fake


@pytest.fixture
def second_entry(hass: HomeAssistant, second: FakeCharx) -> MockConfigEntry:
    """Return the config entry of the second controller."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Second",
        unique_id=OTHER_MAC,
        data={CONF_HOST: "127.0.0.1", CONF_PORT: second.port, CONF_UNIT_ID: 1},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def management(hass: HomeAssistant) -> MockConfigEntry:
    """Return the config entry of the load management, with a limit of 22 kW."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Load management",
        unique_id=LOAD_MANAGEMENT,
        data={
            CONF_GRID_SENSOR: GRID,
            CONF_GRID_LIMIT: 22,
            CONF_GRID_LIMIT_ENABLED: True,
        },
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def building(
    hass: HomeAssistant,
    charx: FakeCharx,
    second: FakeCharx,
    entry: MockConfigEntry,
    second_entry: MockConfigEntry,
    management: MockConfigEntry,
    clock: Clock,
) -> Building:
    """Return a building where everything is set up."""
    charx.add_point(2, B)
    second.clock = clock
    for base in (1000, 2000):
        charx.registers[base + 101] = 32
    second.registers[1101] = 32
    building = Building(hass, clock, charx, second)
    for vehicle in building.vehicles:
        vehicle.charge()
    hass.states.async_set(GRID, "2000", {"unit_of_measurement": "W"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return building


def entity_id(hass: HomeAssistant, uid: str, platform: str, key: str) -> str:
    """Return the entity ID of an entity of a charging point."""
    mac = OTHER_MAC if uid == C else "a8:74:1d:00:00:01"
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{mac}_{uid}_{key}"
    )
    assert entity_id
    return entity_id


async def set_priority(hass: HomeAssistant, uid: str, is_on: bool = True) -> None:
    """Change the priority of a charging point."""
    await hass.services.async_call(
        "switch",
        "turn_on" if is_on else "turn_off",
        {"entity_id": entity_id(hass, uid, "switch", "priority")},
        blocking=True,
    )


async def set_mode(hass: HomeAssistant, uid: str, mode: str) -> None:
    """Change the charging mode of a charging point."""
    await hass.services.async_call(
        "select",
        "select_option",
        {
            "entity_id": entity_id(hass, uid, "select", "charging_mode"),
            "option": mode,
        },
        blocking=True,
    )


async def set_number(hass: HomeAssistant, name: str, value: float) -> None:
    """Change a number of the load management."""
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": f"number.load_management_{name}", "value": value},
        blocking=True,
    )


async def test_share_equally(hass: HomeAssistant, building: Building) -> None:
    """Test that controllers that do not know each other share the power."""
    await building.run(3)
    # 20 kW is 28 A on three phases.
    assert sorted(building.allowed) == [9, 9, 10]
    building.highest = 0
    await building.run(10)
    assert building.highest <= 22_000
    assert hass.states.get("sensor.load_management_available_for_charging").state == (
        "20000.0"
    )
    assert hass.states.get("sensor.load_management_charging_power").state == (
        str(float(28 * 690))
    )


async def test_priority(hass: HomeAssistant, building: Building) -> None:
    """Test that the vehicle with priority gets everything that it can use."""
    await building.run(3)
    building.highest = 0
    await set_priority(hass, C)
    await building.run(1)
    assert building.allowed == (6, 6, 16)
    await building.run(10)
    # There are 12 A left, which is enough for both.
    assert building.allowed == (6, 6, 16)

    building.load = 6000  # 23 A left
    await building.run(5)
    assert building.allowed == (7, 0, 16)
    limited = entity_id(hass, B, "binary_sensor", "charging_limited")
    assert hass.states.get(limited).state == "on"

    # Without priority, there is enough for all of them again.
    await set_priority(hass, C, False)
    await building.run(8)
    assert sorted(building.allowed) == [7, 8, 8]
    building.highest = 0
    await building.run(5)
    assert building.highest <= 22_000


async def test_priority_ends_when_the_vehicle_leaves(
    hass: HomeAssistant, building: Building
) -> None:
    """Test that the next vehicle has no priority."""
    priority = entity_id(hass, C, "switch", "priority")
    building.c.is_there = False
    await building.run(1)
    await set_priority(hass, C)
    await building.run(1)
    assert hass.states.get(priority).state == "on"  # For the next one that arrives
    building.c.is_there = True
    await building.run(2)
    assert hass.states.get(priority).state == "on"
    assert building.c.allowed == 16
    building.c.is_there = False
    await building.run(0.5)
    assert hass.states.get(priority).state == "off"


async def test_unused_power_goes_to_the_others(
    hass: HomeAssistant, building: Building
) -> None:
    """Test a vehicle with priority that is almost full."""
    for register in (1301, 2301):
        building.a.charx.registers[register] = 16
    building.c.charx.registers[1301] = 32
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": entity_id(hass, C, "number", "charging_current"), "value": 32},
        blocking=True,
    )
    building.c.highest = 11
    await set_priority(hass, C)
    await building.run(6)
    # It may use 32 A, but with 11 A there is no reason to stop the others.
    assert building.c.allowed == 13
    assert sorted(building.allowed) == [7, 8, 13]

    building.c.highest = 16
    await building.run(2)
    assert building.c.allowed >= 16


async def test_waiting_for_a_turn(hass: HomeAssistant, building: Building) -> None:
    """Test that the first vehicles charge when there is not enough for all."""
    building.load = 12_000  # 14 A left
    await building.run(5)
    assert building.allowed == (7, 7, 0)
    building.a.is_there = False
    await building.run(7)
    assert building.allowed[1:] == (7, 7)


async def use_ocpp(hass: HomeAssistant, building: Building, pause: bool) -> None:
    """Let a backend release the vehicles of the first controller."""
    for address in (1120, 2120):
        building.a.charx.registers[address] = OCPP
    await building.run(1.5)  # The release mode is read once a minute
    assert hass.states.get("switch.load_management_pause_ocpp_chargers").state == "on"
    if not pause:
        await hass.services.async_call(
            "switch",
            "turn_off",
            {"entity_id": "switch.load_management_pause_ocpp_chargers"},
            blocking=True,
        )
    building.a.charx.writes.clear()


async def test_ocpp_without_pausing(hass: HomeAssistant, building: Building) -> None:
    """Test that a vehicle only gets slower if the user does not want pauses."""
    await use_ocpp(hass, building, pause=False)
    building.load = 30_000
    await building.run(5)
    assert building.allowed == (6, 6, 0)
    assert {value for _, value in building.a.charx.writes} <= set(range(6, 33))


async def test_pausing_with_ocpp(hass: HomeAssistant, building: Building) -> None:
    """Test that only the current is used, and that charging continues."""
    await use_ocpp(hass, building, pause=True)
    building.load = 30_000
    await building.run(5)
    assert building.allowed == (0, 0, 0)
    assert building.a.charx.registers[1301] == 0
    current = entity_id(hass, A, "number", "charging_current")
    limited = entity_id(hass, A, "binary_sensor", "charging_limited")
    assert hass.states.get(current).state == "16"
    assert hass.states.get(limited).state == "on"

    building.load = 2000
    await building.run(8)
    assert sorted(building.allowed) == [9, 9, 10]
    addresses = {address for address, _ in building.a.charx.writes}
    assert addresses <= {1301, 2301}


async def test_priority_with_ocpp(hass: HomeAssistant, building: Building) -> None:
    """Test that a vehicle goes first in a mix of release modes."""
    await use_ocpp(hass, building, pause=True)
    building.load = 12_000  # 14 A left
    await set_priority(hass, B)
    await building.run(6)
    assert building.allowed == (0, 14, 0)
    assert building.b.charx.registers[1301] == 0


async def test_card_is_always_accepted(hass: HomeAssistant, building: Building) -> None:
    """Test that a charger without a vehicle is never blocked."""
    await use_ocpp(hass, building, pause=True)
    building.a.is_there = False
    building.b.has_card = False
    building.load = 30_000
    await building.run(10)
    for address in (1301, 2301):
        assert building.a.charx.registers[address] == 6

    # It starts after the card is presented, and is paused like the others.
    building.b.has_card = True
    await building.step()
    await building.step()
    assert building.b.allowed == 6
    await building.run(2)
    assert building.b.allowed == 0
    # The next vehicle is not blocked by the one that was paused.
    building.b.is_there = False
    await building.run(0.5)
    assert building.a.charx.registers[2301] == 6


async def test_ocpp_still_paused_after_restart(
    hass: HomeAssistant, building: Building, entry: MockConfigEntry
) -> None:
    """Test that a pause is recognized, and not taken for the wish of the user."""
    await use_ocpp(hass, building, pause=True)
    building.load = 30_000
    await building.run(5)
    manager = entry.runtime_data.load_manager
    manager._limits.clear()
    await building.run(2)
    assert building.allowed == (0, 0, 0)
    assert hass.states.get(entity_id(hass, A, "number", "charging_current")).state == (
        "16"
    )

    # A current of zero from before the load management is not a wish.
    manager._wishes.clear()
    manager._limits.clear()
    await building.step()
    assert manager._wishes[A].max_current == 32

    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": "switch.load_management_pause_ocpp_chargers"},
        blocking=True,
    )
    await building.run(0.5)
    assert building.allowed == (6, 6, 0)


async def test_vehicle_that_arrives(hass: HomeAssistant, building: Building) -> None:
    """Test that a new vehicle does not start with a high current."""
    building.c.is_there = False
    await building.run(5)
    assert building.allowed == (14, 14, 6)
    building.highest = 0
    building.c.is_there = True
    await building.run(3)
    assert sorted(building.allowed) == [9, 9, 10]
    assert building.highest <= 22_000 + 6 * 690


async def test_machine(hass: HomeAssistant, building: Building) -> None:
    """Test keeping power for a machine that starts suddenly."""
    await set_number(hass, "reserved_power", 5)
    await building.run(5)
    building.highest = 0
    building.load += 5000
    await building.run(5)
    assert building.highest <= 22_000
    assert sorted(building.allowed) == [0, 7, 7]  # The reserve is still free

    # An automation can release the reserve while the machine runs.
    await set_number(hass, "reserved_power", 0)
    await building.run(8)
    assert sorted(building.allowed) == [7, 7, 7]
    assert building.highest <= 22_000


async def test_different_modes(hass: HomeAssistant, building: Building) -> None:
    """Test that one vehicle can use the sun while another one is in a hurry."""
    await set_number(hass, "grid_power_limit", 100)
    await set_mode(hass, A, "solar")
    await set_mode(hass, B, "solar")
    await building.run(5)
    assert building.allowed == (0, 0, 16)
    building.solar = 2000 + 16 * 690 + 8 * 690
    await building.run(8)
    assert building.allowed == (8, 0, 16)
    building.solar += 8 * 690
    await building.run(8)
    assert building.allowed == (8, 8, 16)


async def test_controller_that_is_lost(
    hass: HomeAssistant, building: Building, second_entry: MockConfigEntry
) -> None:
    """Test that the power of an unreachable charger is not given away."""
    await building.run(3)
    used = building.c.allowed
    await building.c.charx.stop()
    building.highest = 0
    await building.run(3)
    assert building.c.allowed == used
    assert building.highest <= 22_000
    assert sum(building.allowed) == 28

    await building.c.charx.start(second_entry.data[CONF_PORT])
    await building.run(3)
    assert sorted(building.allowed) == [9, 9, 10]


async def test_charging_point_that_is_lost(
    hass: HomeAssistant, building: Building, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that the other charging point of the controller goes on."""
    await building.run(3)
    current = entity_id(hass, B, "number", "charging_current")
    status = building.b.charx.registers[2299]
    building.vehicles = [building.a, building.c]
    building.b.charx.registers[2299] = 0
    await building.run(0.5)
    assert hass.states.get(current).state == "unavailable"
    own = entity_id(hass, A, "number", "charging_current")
    assert hass.states.get(own).state == "16"
    building.b.charx.registers[2299] = status
    await building.run(0.5)
    assert hass.states.get(current).state == "16"
    assert "Error" not in caplog.text


async def test_same_charging_point_twice(
    hass: HomeAssistant, building: Building
) -> None:
    """Test a controller that is also visible through the first one."""
    building.vehicles = [building.a, building.b]
    for _ in range(5 * 12):
        building.c.charx.registers |= {
            address - 1000: value
            for address, value in building.b.charx.registers.items()
            if address > 2000
        }
        await building.step()
    assert building.allowed == (14, 14)


async def test_settings_survive_a_restart(
    hass: HomeAssistant, building: Building, hass_storage: dict[str, Any]
) -> None:
    """Test what is stored."""
    await set_priority(hass, B)
    await set_mode(hass, C, "minimum_solar")
    data = hass_storage[f"{DOMAIN}.{LOAD_MANAGEMENT}"]["data"]
    assert data["priority"] == {B: True}
    assert data["modes"] == {C: "minimum_solar"}
    assert data["wishes"][A] == {"max_current": 16, "charging_release": True}


async def test_changing_the_sensors(
    hass: HomeAssistant, building: Building, management: MockConfigEntry
) -> None:
    """Test that charging goes on while the load management is reloaded."""
    await building.run(3)
    before = building.allowed
    result = await management.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure_load_management"
    for vehicle in building.vehicles:
        vehicle.charx.writes.clear()
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_GRID_SENSOR: GRID, CONF_GRID_EXPORT_SENSOR: "sensor.export"},
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert management.data[CONF_GRID_EXPORT_SENSOR] == "sensor.export"
    assert management.data[CONF_GRID_LIMIT] == 22
    assert building.allowed == before
    assert not any(vehicle.charx.writes for vehicle in building.vehicles)


@pytest.mark.parametrize("how", ["disable", "remove"])
async def test_stopping(
    hass: HomeAssistant,
    building: Building,
    management: MockConfigEntry,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    how: str,
) -> None:
    """Test that all chargers return to what the user wants."""
    building.load = 30_000
    await building.run(3)
    assert building.allowed == (0, 0, 0)
    if how == "remove":
        await hass.config_entries.async_remove(management.entry_id)
        assert f"{DOMAIN}.{LOAD_MANAGEMENT}" not in hass_storage
    else:
        await hass.config_entries.async_set_disabled_by(
            management.entry_id, ConfigEntryDisabler.USER
        )
    await hass.async_block_till_done()
    assert building.allowed == (16, 16, 16)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.load_manager is None

    if how == "disable":
        await hass.config_entries.async_set_disabled_by(management.entry_id, None)
        await hass.async_block_till_done()
        assert entry.runtime_data.load_manager is management.runtime_data
        await hass.config_entries.async_set_disabled_by(
            management.entry_id, ConfigEntryDisabler.USER
        )
        await hass.config_entries.async_remove(management.entry_id)
        assert f"{DOMAIN}.{LOAD_MANAGEMENT}" not in hass_storage


async def test_adding_it(
    hass: HomeAssistant, loaded: MockConfigEntry, charx: FakeCharx
) -> None:
    """Test adding load management to a charger that is in use."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["controller", LOAD_MANAGEMENT]

    sources = [
        {"type": "solar", "stat_rate": "sensor.solar"},
        {"type": "grid"},
        {"type": "grid", "stat_rate": GRID},
    ]
    hass.states.async_set(GRID, "1000", {"unit_of_measurement": "W"})
    hass.config.components.add("energy")
    with patch(
        "custom_components.phoenix_charx.config_flow.async_get_manager",
        AsyncMock(return_value=Mock(data={"energy_sources": sources})),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": LOAD_MANAGEMENT}
        )
    (key, _) = result["data_schema"].schema
    assert key.description == {"suggested_value": GRID}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_GRID_SENSOR: GRID}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    management = result["result"]
    assert not management.supports_options
    assert loaded.supports_options
    assert hass.states.get("select.charx_sec_3000_charging_mode").state == "fast"
    assert hass.states.get("switch.load_management_limit_grid_power").state == "off"
    assert charx.writes == []

    # There is nothing to choose anymore.
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "controller"


async def test_without_energy_dashboard(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """Test that no sensor is suggested."""
    for data in (None, {"energy_sources": []}):
        with patch(
            "custom_components.phoenix_charx.config_flow.async_get_manager",
            AsyncMock(return_value=Mock(data=data)),
        ):
            result = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": SOURCE_USER}
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"next_step_id": LOAD_MANAGEMENT}
            )
        (key, _) = result["data_schema"].schema
        assert key.description is None
        hass.config_entries.flow.async_abort(result["flow_id"])
        hass.config.components.add("energy")


async def test_diagnostics(
    hass: HomeAssistant, building: Building, management: MockConfigEntry
) -> None:
    """Test that diagnostics do not identify a charging point."""
    await building.run(3)
    data = await async_get_config_entry_diagnostics(hass, management)
    plan = data["load_management"]
    assert plan["available_power"] == 20_000
    assert sorted(len(points) for points in plan["controllers"]) == [1, 2]
    assert not any(uid in str(data) for uid in (A, B, C))
    assert CONF_RESERVED_POWER not in data["entry"]["data"]


@pytest.mark.parametrize("delay", [1, 3])
async def test_busy_day(hass: HomeAssistant, building: Building, delay: int) -> None:
    """Test that nothing stays above the limit, whatever happens."""
    rng = random.Random(delay)
    building.readings = deque(maxlen=delay)
    await building.run(3)
    steps_above = longest = 0
    switches = 0
    released = [vehicle.is_released for vehicle in building.vehicles]
    for step in range(12 * 60 * 2):
        if step % 24 == 0:
            match rng.randrange(6):
                case 0:
                    building.load = rng.choice([2000, 7000, 12_000])
                case 1:
                    building.solar = rng.uniform(0, 12_000)
                case 2:
                    vehicle = rng.choice(building.vehicles)
                    vehicle.is_there = not vehicle.is_there
                    vehicle.highest = rng.choice([10, 16])
                    vehicle.phases = rng.choice([1, 3])
                case 3:
                    uid = rng.choice([A, B, C])
                    await set_priority(hass, uid, rng.random() < 0.5)
                case 4:
                    mode = rng.choice(["fast", "fast", "minimum_solar", "solar"])
                    await set_mode(hass, rng.choice([A, B, C]), mode)
        await building.step()
        grid = building.load - building.solar + building.power
        steps_above = steps_above + 1 if grid > 22_000 else 0
        longest = max(longest, steps_above)
        now = [vehicle.is_released for vehicle in building.vehicles]
        switches += sum(a != b for a, b in zip(now, released, strict=True))
        released = now
    # Long enough for the meter to show it, or for vehicles to be paused.
    assert longest <= 12 + delay
    # Contactors wear out.
    assert switches <= 12
