"""Tests for setup, updates and the watchdog."""

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
import pytest

from custom_components.phoenix_charx import async_remove_config_entry_device
from custom_components.phoenix_charx.const import (
    CONF_WATCHDOG_CURRENT,
    CONF_WATCHDOG_ENABLED,
    CONF_WATCHDOG_TIMEOUT,
    DOMAIN,
    MIN_WATCHDOG_TIMEOUT,
    SCAN_INTERVAL,
    WATCHDOG_RESTARTS_PER_INTERVAL,
)

from .common import Clock, MockConfigEntry, async_fire_time_changed
from .fake_charx import MAC_ETH0, MAC_ETH1, FakeCharx

ENERGY = "sensor.charx_sec_3000_energy"
POWER = "sensor.charx_sec_3000_power"
STATUS = "sensor.charx_sec_3000_status"
WATCHDOG = {
    CONF_WATCHDOG_ENABLED: True,
    CONF_WATCHDOG_CURRENT: 8,
    CONF_WATCHDOG_TIMEOUT: 60,
}


async def test_setup_and_unload(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry
) -> None:
    """Test that setup only reads, and that unloading works."""
    assert loaded.state is ConfigEntryState.LOADED
    assert charx.writes == []
    assert await hass.config_entries.async_unload(loaded.entry_id)
    assert loaded.state is ConfigEntryState.NOT_LOADED
    assert charx.writes == []


async def test_devices(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    clock: Clock,
) -> None:
    """Test the devices, and that a firmware update is noticed."""
    devices = dr.async_entries_for_config_entry(device_registry, loaded.entry_id)
    assert len(devices) == 1
    controller = devices[0]
    assert controller.identifiers == {(DOMAIN, MAC_ETH0)}
    assert controller.model == "CHARX SEC-3000"
    assert controller.sw_version == "1.9.1"
    assert controller.connections == {
        (dr.CONNECTION_NETWORK_MAC, MAC_ETH0),
        (dr.CONNECTION_NETWORK_MAC, MAC_ETH1),
    }

    charx.add_point(2, "EF34GH")
    await clock.poll()
    devices = dr.async_entries_for_config_entry(device_registry, loaded.entry_id)
    assert len(devices) == 2
    point = next(d for d in devices if d.id != controller.id)
    assert point.name == "Charging point 2"
    assert point.serial_number == "EF34GH"
    assert point.via_device_id == controller.id

    charx.set_text(110, "1.10.0", 4)
    await clock.poll()
    assert device_registry.async_get(controller.id).sw_version == "1.10.0"


async def test_not_ready(
    hass: HomeAssistant, charx: FakeCharx, entry: MockConfigEntry
) -> None:
    """Test that setup is tried again when the controller is off."""
    await charx.stop()
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_outage(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test losing the connection, and finding it again."""
    caplog.set_level(logging.INFO)
    await charx.stop()
    caplog.clear()
    for _ in range(3):
        await clock.poll()
        assert hass.states.get(STATUS).state == STATE_UNAVAILABLE
    messages = [r for r in caplog.records if "phoenix_charx" in r.name]
    assert len([r for r in messages if r.levelno >= logging.INFO]) == 1

    await charx.start(charx.port)
    await clock.poll()
    assert hass.states.get(STATUS).state == "not_connected"


async def test_refused_read(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
) -> None:
    """Test that an unexpected answer makes the entities unavailable."""
    charx.refuse.add(1232)
    await clock.poll()
    assert hass.states.get(STATUS).state == STATE_UNAVAILABLE


async def test_registers_read_as_zero(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
) -> None:
    """Test that zeros of a starting Modbus server are not used as values."""
    charx.remove_point(1)
    await clock.poll()
    assert hass.states.get(ENERGY).state == STATE_UNAVAILABLE
    charx.add_point(1, "AB12CD", count=False)
    await clock.poll()
    assert hass.states.get(ENERGY).state == "43.21"


async def test_energy_never_drops_to_zero(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
) -> None:
    """Test that a meter that is lost does not ruin the energy dashboard."""
    assert hass.states.get(ENERGY).state == "43.21"

    charx.set_number(1250, 0, 4)
    await clock.poll()
    assert hass.states.get(ENERGY).state == STATE_UNKNOWN

    charx.set_number(1250, 61_460, 4)
    charx.registers[1293] = 0x0200  # No communication with the energy meter
    await clock.poll()
    assert hass.states.get(ENERGY).state == STATE_UNKNOWN

    charx.registers[1293] = 0
    await clock.poll()
    assert hass.states.get(ENERGY).state == "61.46"


async def test_controller_is_starting(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
) -> None:
    """Test the order in which a real controller fills its registers."""
    release = "switch.charx_sec_3000_allow_charging"
    current = "number.charx_sec_3000_charging_current"
    release_mode = "sensor.charx_sec_3000_release_mode"
    complete = dict(charx.registers)
    control = dict.fromkeys((1300, 1301, 1304, 1306, 1307), 0)

    charx.remove_point(1)
    charx.registers[114] = 0
    await clock.poll()
    assert hass.states.get(STATUS).state == STATE_UNAVAILABLE

    for change in ({1120: 0}, {}, {1300: 1, 1304: 1}):
        charx.registers = complete | control | change
        await clock.poll()
        for entity_id in (STATUS, release, current, release_mode):
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

    charx.registers = complete
    await clock.poll()
    assert hass.states.get(release).state == "on"
    assert hass.states.get(current).state == "16"
    assert hass.states.get(release_mode).state == "modbus"


async def test_second_point_is_starting(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
) -> None:
    """Test that incomplete settings of a module are not kept for a minute."""
    charx.add_point(2, "EF34GH")
    complete = dict(charx.registers)
    charx.registers |= {2120: 0, 2301: 0, 2306: 0, 2307: 0}
    await clock.poll()
    assert hass.states.get(STATUS).state == "not_connected"
    assert hass.states.get("sensor.charging_point_2_status") is None
    charx.registers = complete
    await clock.poll()
    assert hass.states.get("sensor.charging_point_2_release_mode").state == "modbus"


async def test_new_charging_point(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
) -> None:
    """Test that a module that is added shows up without a reload."""
    assert hass.states.get("sensor.charx_sec_3000_total_power") is None
    charx.add_point(2, "EF34GH")
    charx.start_charging(2)
    await clock.poll()
    assert hass.states.get("sensor.charging_point_2_status").state == "charging"
    assert hass.states.get("sensor.charx_sec_3000_total_power") is not None
    await clock.poll()
    assert hass.states.get("sensor.charging_point_2_status").state == "charging"


async def test_start_register_changed(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
) -> None:
    """Test that entities follow a charging point to its new registers."""
    charx.add_point(1, "EF34GH", count=False)
    charx.add_point(3, "AB12CD")
    charx.registers[114] = 1
    charx.remove_point(1)
    charx.start_charging(3)
    await clock.poll()
    await clock.poll()
    assert hass.states.get(STATUS).state == "charging"


async def test_settings_are_refreshed(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
) -> None:
    """Test that settings are read once a minute."""
    release_mode = "sensor.charx_sec_3000_release_mode"
    charx.registers[1120] = 4
    await clock.poll()
    assert hass.states.get(release_mode).state == "modbus"
    await clock.poll(60)
    assert hass.states.get(release_mode).state == "ocpp"

    # Another charging point took over the registers.
    charx.add_point(1, "EF34GH", count=False)
    await clock.poll(60)
    await clock.poll()
    assert hass.states.get("sensor.charging_point_1_status") is not None
    assert hass.states.get(STATUS).state == STATE_UNAVAILABLE


async def test_missing_charging_points(
    hass: HomeAssistant,
    charx: FakeCharx,
    entry: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
    clock: Clock,
) -> None:
    """Test the repair issue for charging points without registers."""
    issue_id = f"missing_charging_points_{entry.entry_id}"
    charx.registers[114] = 2
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    issue = issue_registry.async_get_issue(DOMAIN, issue_id)
    assert issue.translation_placeholders == {
        "name": "CHARX SEC-3000",
        "expected": "2",
        "found": "1",
    }

    charx.add_point(2, "EF34GH", count=False)
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None

    charx.registers[114] = 3
    await clock.poll()
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None
    await hass.config_entries.async_remove(entry.entry_id)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


async def test_remove_device(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    """Test that only devices that are gone can be removed."""
    devices = dr.async_entries_for_config_entry(device_registry, loaded.entry_id)
    for device in devices:
        assert not await async_remove_config_entry_device(hass, loaded, device)
    gone = device_registry.async_get_or_create(
        config_entry_id=loaded.entry_id, identifiers={(DOMAIN, f"{MAC_ETH0}_GONE00")}
    )
    assert await async_remove_config_entry_device(hass, loaded, gone)
    await hass.config_entries.async_unload(loaded.entry_id)
    assert not await async_remove_config_entry_device(hass, loaded, gone)


async def test_separate_device_of_main_point(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that entities move when the charging point still had its own device."""
    old = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, f"{MAC_ETH0}_AB12CD")}
    )
    entity = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{MAC_ETH0}_AB12CD_power",
        config_entry=entry,
        device_id=old.id,
        suggested_object_id="my_own_name",
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
    device = next(d for d in devices if d.id != old.id)
    assert entity_registry.async_get(entity.entity_id).device_id == device.id
    assert await async_remove_config_entry_device(hass, entry, old)
    assert not await async_remove_config_entry_device(hass, entry, device)


@pytest.mark.parametrize("entry_options", [WATCHDOG])
async def test_watchdog(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    clock: Clock,
) -> None:
    """Test that the watchdog is restarted in time, and switched off on unload."""
    assert charx.registers[1306] == 8
    assert charx.read(1307) == 60
    for _ in range(60):  # Five minutes
        await clock.poll()
        assert charx.read(1307) >= 35
    assert charx.writes.count((1306, 8)) == 1

    charx.writes.clear()
    await hass.config_entries.async_unload(loaded.entry_id)
    assert charx.writes == [(1307, 65535)]


@pytest.mark.parametrize("entry_options", [WATCHDOG])
async def test_watchdog_recovers(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry, clock: Clock
) -> None:
    """Test that the watchdog starts again after it expired or was reset."""
    clock.now += 100  # Home Assistant was busy
    assert charx.read(1307) == 0
    await clock.poll()
    assert charx.read(1307) == 60

    charx.registers[1307] = 65535  # The controller restarted
    await clock.poll()
    await clock.poll()
    assert charx.read(1307) >= 55


@pytest.mark.parametrize("entry_options", [WATCHDOG])
async def test_watchdog_survives_shutdown(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry
) -> None:
    """Test that the watchdog keeps running when Home Assistant stops."""
    await hass.async_stop()
    assert charx.registers[1307] == 60


@pytest.mark.parametrize("entry_options", [WATCHDOG])
async def test_watchdog_unload_while_offline(
    hass: HomeAssistant,
    charx: FakeCharx,
    loaded: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test unloading when the watchdog cannot be switched off."""
    await charx.stop()
    assert await hass.config_entries.async_unload(loaded.entry_id)
    assert "Could not switch off the watchdog of charging point 1" in caplog.text


async def test_diagnostics(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry, hass_client
) -> None:
    """Test that diagnostics are useful, but do not identify anyone."""
    await loaded.runtime_data.async_set_meter_reversed("AB12CD", True)
    charx.set_text(1275, "04A1B2C3", 10)
    charx.set_text(1265, "EVCC1234", 10)
    await loaded.runtime_data.async_refresh()
    assert await async_setup_component(hass, "diagnostics", {})
    client = await hass_client()
    response = await client.get(
        f"/api/diagnostics/config_entry/{loaded.entry_id}",
        headers={"Host": "localhost"},
    )
    raw = await response.text()
    data = (await response.json())["data"]
    assert data["controller"]["software_version"] == "1.9.1"
    assert data["charging_points"][0]["status"]["energy"] == 43210
    assert data["charging_points"][0]["meter_reversed"] is True
    assert data["entry"]["data"][CONF_HOST] == "**REDACTED**"
    for secret in ("AB12CD", "04A1B2C3", "EVCC1234", "a8:74:1d"):
        assert secret not in raw


async def test_entities_have_unique_ids_by_uid(
    hass: HomeAssistant, loaded: MockConfigEntry, entity_registry: er.EntityRegistry
) -> None:
    """Test that unique IDs do not depend on the address or the number."""
    entries = er.async_entries_for_config_entry(entity_registry, loaded.entry_id)
    assert entries
    for item in entries:
        assert item.unique_id.startswith(MAC_ETH0)
        if "charging_point" in item.entity_id:
            assert "AB12CD" in item.unique_id


async def test_updates_are_scheduled(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry
) -> None:
    """Test that the controller is polled without being asked to."""
    charx.start_charging()
    async_fire_time_changed(hass, dt_util.utcnow() + SCAN_INTERVAL * 2)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(STATUS).state == "charging"


def test_watchdog_interval() -> None:
    """Test that the watchdog cannot expire between two updates."""
    longest = timedelta(seconds=MIN_WATCHDOG_TIMEOUT / WATCHDOG_RESTARTS_PER_INTERVAL)
    assert longest > SCAN_INTERVAL
