"""Tests for the entities."""

import json
from pathlib import Path

from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import pytest

from custom_components.phoenix_charx.charx import ChargerError
from custom_components.phoenix_charx.const import CONF_CURRENT_LIMIT
from custom_components.phoenix_charx.sensor import (
    CHARGING_STATUS,
    POINT_SENSORS,
    error_names,
)

from .common import Clock, MockConfigEntry
from .fake_charx import FakeCharx

COMPONENT = Path(__file__).parents[1] / "custom_components" / "phoenix_charx"
PREFIX = "charging_point_1"
CURRENT = f"number.{PREFIX}_charging_current"
RELEASE = f"switch.{PREFIX}_allow_charging"


def state(hass: HomeAssistant, entity_id: str) -> str:
    """Return the state of an entity."""
    value = hass.states.get(entity_id)
    assert value, f"{entity_id} does not exist"
    return value.state


async def call(hass: HomeAssistant, service: str, entity_id: str, **data) -> None:
    """Call an action on an entity."""
    await hass.services.async_call(
        entity_id.split(".", maxsplit=1)[0],
        service,
        {ATTR_ENTITY_ID: entity_id, **data},
        blocking=True,
    )


async def test_idle(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """Test a charging point without a vehicle."""
    assert state(hass, f"sensor.{PREFIX}_status") == "not_connected"
    assert state(hass, f"sensor.{PREFIX}_power") == "0.0"
    assert state(hass, f"sensor.{PREFIX}_voltage_l1") == "235.7"
    assert state(hass, f"sensor.{PREFIX}_energy") == "43.21"
    assert state(hass, f"sensor.{PREFIX}_session_energy") == "12.34"
    assert state(hass, f"sensor.{PREFIX}_release_mode") == "modbus"
    assert state(hass, f"sensor.{PREFIX}_error") == "none"
    assert state(hass, f"binary_sensor.{PREFIX}_vehicle") == STATE_OFF
    assert state(hass, f"binary_sensor.{PREFIX}_charging") == STATE_OFF
    assert state(hass, f"binary_sensor.{PREFIX}_problem") == STATE_OFF
    assert state(hass, RELEASE) == STATE_ON
    assert state(hass, CURRENT) == "16"


async def test_charging(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
) -> None:
    """Test a charging point that charges a vehicle."""
    charx.start_charging()
    await clock.poll()
    assert state(hass, f"sensor.{PREFIX}_status") == "charging"
    assert state(hass, f"sensor.{PREFIX}_power") == "3747.0"
    assert state(hass, f"sensor.{PREFIX}_current_l1") == "15.9"
    assert state(hass, f"sensor.{PREFIX}_offered_current") == "16"
    assert state(hass, f"sensor.{PREFIX}_charging_time") == "10.0"
    assert state(hass, f"binary_sensor.{PREFIX}_vehicle") == STATE_ON
    assert state(hass, f"binary_sensor.{PREFIX}_charging") == STATE_ON


@pytest.mark.parametrize(("code", "expected"), [*CHARGING_STATUS.items(), ("Z9", None)])
async def test_status(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
    code: str,
    expected: str | None,
) -> None:
    """Test every vehicle status, and one that does not exist."""
    charx.set_text(1299, code, 1)
    await clock.poll()
    assert state(hass, f"sensor.{PREFIX}_status") == (expected or STATE_UNKNOWN)


async def test_three_phases(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
) -> None:
    """Test that L2 and L3 appear once they are used, and then stay."""
    assert hass.states.get(f"sensor.{PREFIX}_current_l2") is None
    for address in (1234, 1236):
        charx.set_number(address, 231_000, 2)
    await clock.poll()
    assert state(hass, f"sensor.{PREFIX}_voltage_l2") == "231.0"
    assert state(hass, f"sensor.{PREFIX}_current_l3") == "0.0"

    for address in (1234, 1236):
        charx.set_number(address, 0, 2)
    await hass.config_entries.async_reload(loaded.entry_id)
    assert state(hass, f"sensor.{PREFIX}_voltage_l2") == "0.0"


async def test_no_energy_meter(
    hass: HomeAssistant, charx: FakeCharx, entry: MockConfigEntry
) -> None:
    """Test that there are no measurements without a meter."""
    charx.registers[1112] = 0
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(f"sensor.{PREFIX}_power") is None
    assert hass.states.get(f"sensor.{PREFIX}_current_l1") is None
    assert state(hass, f"sensor.{PREFIX}_status") == "not_connected"


async def test_errors(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
) -> None:
    """Test that a notice is not a problem, and errors come first."""
    charx.registers[1294] = 0x0010  # Paused by load management
    await clock.poll()
    assert state(hass, f"sensor.{PREFIX}_error") == "paused_by_load_management"
    assert state(hass, f"binary_sensor.{PREFIX}_problem") == STATE_OFF

    charx.registers[1294] = 0x0050
    await clock.poll()
    error = hass.states.get(f"sensor.{PREFIX}_error")
    assert error.state == "rfid_reader"
    assert error.attributes["active_errors"] == [
        "rfid_reader",
        "paused_by_load_management",
    ]
    assert state(hass, f"binary_sensor.{PREFIX}_problem") == STATE_ON

    # A bit that the manual does not describe.
    assert error_names(ChargerError(1 << 2)) == ["other"]


async def test_set_current(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry
) -> None:
    """Test changing the charging current within the limits of the charger."""
    attributes = hass.states.get(CURRENT).attributes
    assert (attributes["min"], attributes["max"]) == (6, 20)

    await call(hass, "set_value", CURRENT, value=10)
    assert charx.writes == [(1301, 10)]
    assert state(hass, CURRENT) == "10"

    for value in (5, 21):
        with pytest.raises(ServiceValidationError):
            await call(hass, "set_value", CURRENT, value=value)
    assert charx.writes == [(1301, 10)]


@pytest.mark.parametrize(
    ("configured", "entry_options", "expected"),
    [
        ((6, 32), {CONF_CURRENT_LIMIT: 13}, (6, 13)),
        ((8, 16), {CONF_CURRENT_LIMIT: 32}, (8, 16)),
        ((0, 0), {}, (6, 80)),
        ((16, 32), {CONF_CURRENT_LIMIT: 10}, (10, 10)),
    ],
)
async def test_current_limits(
    hass: HomeAssistant,
    charx: FakeCharx,
    entry: MockConfigEntry,
    configured: tuple[int, int],
    expected: tuple[int, int],
) -> None:
    """Test that the strictest limit wins."""
    charx.registers[1102], charx.registers[1101] = configured
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    attributes = hass.states.get(CURRENT).attributes
    assert (attributes["min"], attributes["max"]) == expected


async def test_switch(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry
) -> None:
    """Test stopping and starting."""
    await call(hass, "turn_off", RELEASE)
    assert state(hass, RELEASE) == STATE_OFF
    await call(hass, "turn_on", RELEASE)
    assert state(hass, RELEASE) == STATE_ON
    assert charx.writes == [(1300, 0), (1300, 1)]


async def test_switch_needs_release_mode(
    hass: HomeAssistant, charx: FakeCharx, entry: MockConfigEntry
) -> None:
    """Test the explanation when somebody else decides about charging."""
    charx.registers[1120] = 4
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "turn_off", RELEASE)
    assert error.value.translation_key == "release_mode_not_modbus"
    assert charx.writes == []

    # The current can be changed in every release mode.
    await call(hass, "set_value", CURRENT, value=8)
    assert charx.writes == [(1301, 8)]


async def test_write_refused(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry
) -> None:
    """Test that a failed write is reported, and the old value is kept."""
    charx.refuse |= {1301, 1300}
    with pytest.raises(HomeAssistantError) as error:
        await call(hass, "set_value", CURRENT, value=10)
    assert error.value.translation_key == "write_failed"
    assert state(hass, CURRENT) == "16"
    with pytest.raises(HomeAssistantError):
        await call(hass, "turn_off", RELEASE)
    assert state(hass, RELEASE) == STATE_ON


async def test_unlock(
    hass: HomeAssistant, charx: FakeCharx, entry: MockConfigEntry
) -> None:
    """Test that a socket can be unlocked."""
    charx.registers[1100] = 0
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await call(hass, "press", f"button.{PREFIX}_unlock_connector")
    assert charx.writes == [(1305, 1)]


async def test_attached_cable_has_no_unlock(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """Test that there is no button without a lock."""
    assert hass.states.get(f"button.{PREFIX}_unlock_connector") is None


@pytest.mark.usefixtures("all_entities_enabled")
async def test_disabled_by_default(
    hass: HomeAssistant, charx: FakeCharx, entry: MockConfigEntry
) -> None:
    """Test the entities that users have to enable."""
    charx.start_charging()
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, f"sensor.{PREFIX}_iec_61851_state") == "C2"
    assert state(hass, f"sensor.{PREFIX}_reactive_power") == "-120.0"
    assert state(hass, f"sensor.{PREFIX}_cable_capacity") == "32"
    assert state(hass, f"sensor.{PREFIX}_last_rfid_card") == STATE_UNKNOWN
    await call(hass, "turn_off", f"switch.{PREFIX}_in_service")
    assert charx.writes == [(1304, 0)]


@pytest.mark.parametrize("language", ["en", "nl"])
def test_translations_are_complete(language: str) -> None:
    """Test that all texts exist in every language."""

    def keys(value: object, path: str = "") -> set[str]:
        if not isinstance(value, dict):
            return {path}
        return set().union(*(keys(v, f"{path}.{k}") for k, v in value.items()))

    def load(name: str) -> dict:
        return json.loads((COMPONENT / "translations" / f"{name}.json").read_text())

    texts = load(language)
    assert keys(texts) == keys(load("en"))
    for description in POINT_SENSORS:
        if description.options:
            translated = texts["entity"]["sensor"][description.key]["state"]
            assert set(translated) == set(description.options)
