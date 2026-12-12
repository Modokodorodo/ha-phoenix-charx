"""Tests for correcting an energy meter that was installed in reverse."""

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
import pytest

from .common import Clock, MockConfigEntry
from .fake_charx import FakeCharx

SWITCH = "switch.charx_sec_3000_reverse_energy_meter"


async def reverse(
    hass: HomeAssistant, entity_id: str = SWITCH, on: bool = True
) -> None:
    """Use the switch like a user does."""
    await hass.services.async_call(
        "switch",
        "turn_on" if on else "turn_off",
        {ATTR_ENTITY_ID: entity_id},
        blocking=True,
    )


def value(hass: HomeAssistant, key: str, device: str = "charx_sec_3000") -> float:
    """Return the value of a sensor."""
    return float(hass.states.get(f"sensor.{device}_{key}").state)


def charge_in_reverse(charx: FakeCharx, number: int = 1, sign: int = -1) -> None:
    """Charge a vehicle while the meter measures in the wrong direction."""
    charx.start_charging(number)
    base = number * 1000
    charx.set_number(base + 238, sign * 15_900, 2)
    charx.set_number(base + 244, -3_747_000, 2)


@pytest.mark.parametrize("sign", [-1, 1])
async def test_reversed_meter(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
    sign: int,
) -> None:
    """Test meters that do and do not give a sign to the current."""
    charge_in_reverse(charx, sign=sign)
    await clock.poll()
    assert hass.states.get(SWITCH).state == "off"
    assert value(hass, "power") == -3747

    await reverse(hass)
    assert hass.states.get(SWITCH).state == "on"
    assert value(hass, "power") == 3747
    assert value(hass, "current_l1") == 15.9
    assert value(hass, "energy") == 43.21
    assert charx.writes == []

    # The choice survives a reload.
    assert await hass.config_entries.async_reload(loaded.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "on"
    assert value(hass, "power") == 3747

    await reverse(hass, on=False)
    assert value(hass, "power") == -3747


async def test_counter_that_runs_backwards(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry, clock: Clock
) -> None:
    """Test a meter that subtracts the energy from its counter."""
    charx.set_number(1250, -5_000, 4)
    charx.set_number(1289, -2_000, 4)
    await reverse(hass)
    assert value(hass, "energy") == 5
    assert value(hass, "session_energy") == 2


async def test_no_negative_zero(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry
) -> None:
    """Test that a charger without a vehicle does not show -0.0 W."""
    await reverse(hass)
    assert hass.states.get("sensor.charx_sec_3000_power").state == "0.0"


async def test_one_of_two_meters(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry, clock: Clock
) -> None:
    """Test that every charging point has its own setting."""
    charx.add_point(2, "EF34GH")
    charx.start_charging(1)
    charge_in_reverse(charx, 2)
    charx.set_number(152, 0, 2)  # The controller thinks they cancel each other
    await clock.poll()
    assert value(hass, "total_power") == 0

    await reverse(hass, "switch.charging_point_2_reverse_energy_meter")
    assert value(hass, "power") == 3747
    assert value(hass, "power", "charging_point_2") == 3747
    assert value(hass, "total_power") == 7494


async def test_without_meter(
    hass: HomeAssistant,
    charx: FakeCharx,
    entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that the switch is only there when it is useful."""
    charx.registers[1112] = 0
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entity_registry.async_get(SWITCH) is None
