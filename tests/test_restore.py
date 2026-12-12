"""Tests for restoring settings after the charger restarted."""

from typing import Any

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
import pytest

from custom_components.phoenix_charx.const import (
    CONF_CURRENT_LIMIT,
    CONF_RESTORE_SETTINGS,
    DOMAIN,
)
from custom_components.phoenix_charx.restore import MAX_ATTEMPTS

from .common import Clock, MockConfigEntry
from .fake_charx import FakeCharx

RELEASE = 1300
CURRENT = 1301
RESTORE = {CONF_RESTORE_SETTINGS: True}


@pytest.fixture
def entry_options() -> dict[str, object]:
    """Turn the option on, unless a test changes it."""
    return RESTORE


async def restart(charx: FakeCharx, clock: Clock, current: int = 80) -> None:
    """Restart the charger, which makes it lose its settings."""
    await charx.stop()
    await clock.poll()
    charx.registers |= {RELEASE: 0, CURRENT: current}
    await charx.start(charx.port)


async def set_current(hass: HomeAssistant, value: int) -> None:
    """Set the charging current like a user does."""
    await hass.services.async_call(
        "number",
        "set_value",
        {ATTR_ENTITY_ID: "number.charx_sec_3000_charging_current", "value": value},
        blocking=True,
    )


@pytest.mark.parametrize("current", [0, 80])
async def test_restore(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
    current: int,
) -> None:
    """Test that the current is restored before charging is allowed."""
    await set_current(hass, 13)
    charx.writes.clear()
    await restart(charx, clock, current)
    await clock.poll()
    assert charx.writes == [(CURRENT, 13), (RELEASE, 1)]
    await clock.poll()
    await clock.poll()
    assert len(charx.writes) == 2
    assert hass.states.get("switch.charx_sec_3000_allow_charging").state == "on"


async def test_restore_after_power_failure(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """Test that the settings survive when Home Assistant restarts as well."""
    await set_current(hass, 13)
    assert await hass.config_entries.async_unload(loaded.entry_id)
    key = f"{DOMAIN}.{loaded.entry_id}"
    assert hass_storage[key]["data"] == {
        "AB12CD": {"max_current": 13, "charging_release": True}
    }
    charx.registers |= {RELEASE: 0, CURRENT: 80}
    assert await hass.config_entries.async_setup(loaded.entry_id)
    await hass.async_block_till_done()
    assert (charx.registers[CURRENT], charx.registers[RELEASE]) == (13, 1)

    assert await hass.config_entries.async_remove(loaded.entry_id)
    assert key not in hass_storage


@pytest.mark.parametrize("entry_options", [{}])
async def test_off_by_default(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
    hass_storage: dict[str, Any],
) -> None:
    """Test that nothing is written or stored without the option."""
    await restart(charx, clock)
    await clock.poll()
    assert charx.writes == []
    await hass.config_entries.async_unload(loaded.entry_id)
    assert f"{DOMAIN}.{loaded.entry_id}" not in hass_storage


async def test_other_changes_are_respected(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry, clock: Clock
) -> None:
    """Test that only a reset is undone, not a change by somebody else."""
    # While the charger is reachable, every value is a choice.
    charx.registers |= {RELEASE: 0, CURRENT: 80}
    await clock.poll()
    charx.registers |= {RELEASE: 1, CURRENT: 16}
    await clock.poll()
    # The connection was lost, but the charger did not restart.
    await restart(charx, clock, current=10)
    await clock.poll()
    assert charx.writes == []


async def test_stopped_charger_stays_stopped(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry, clock: Clock
) -> None:
    """Test that a restart does not allow charging when the user stopped it."""
    charx.registers[RELEASE] = 0
    await clock.poll()
    await restart(charx, clock)
    await clock.poll()
    assert charx.writes == [(CURRENT, 16)]


async def test_current_was_never_set(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry, clock: Clock
) -> None:
    """Test a charger that always had the value from after a restart."""
    charx.registers[CURRENT] = 80
    await clock.poll()
    await restart(charx, clock)
    await clock.poll()
    assert charx.writes == [(RELEASE, 1)]


@pytest.mark.parametrize("entry_options", [{**RESTORE, CONF_CURRENT_LIMIT: 10}])
async def test_current_limit(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry, clock: Clock
) -> None:
    """Test that the limit of the user also applies to a restored current."""
    await restart(charx, clock)
    await clock.poll()
    assert charx.registers[CURRENT] == 10


async def test_other_release_mode(
    hass: HomeAssistant, charx: FakeCharx, entry: MockConfigEntry, clock: Clock
) -> None:
    """Test that the release is left alone when a backend decides about it."""
    charx.registers[1120] = 4
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await restart(charx, clock)
    await clock.poll()
    assert charx.writes == [(CURRENT, 16)]


async def test_user_wins(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry, clock: Clock
) -> None:
    """Test changing a setting while the charger does not accept the old ones."""
    await restart(charx, clock)
    charx.refuse.add(CURRENT)
    await clock.poll()
    charx.refuse.clear()
    await set_current(hass, 8)
    charx.writes.clear()
    await clock.poll()
    assert charx.writes == []
    assert charx.registers[CURRENT] == 8


async def test_gives_up(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test a charger that keeps refusing, which must not stop the updates."""
    await restart(charx, clock)
    charx.refuse.add(CURRENT)
    for _ in range(MAX_ATTEMPTS + 2):
        await clock.poll()
        assert loaded.runtime_data.last_update_success
    assert caplog.text.count("does not accept its old settings") == 1
    charx.refuse.clear()
    await clock.poll()
    assert charx.writes == []
