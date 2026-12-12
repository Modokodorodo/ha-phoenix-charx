"""The Phoenix Contact CHARX integration."""

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    issue_registry as ir,
)
from homeassistant.helpers.typing import ConfigType

from .charx import CharxClient, CharxError
from .const import (
    CONF_GRID_EXPORT_SENSOR,
    CONF_GRID_LIMIT,
    CONF_GRID_LIMIT_ENABLED,
    CONF_GRID_SENSOR,
    CONF_PAUSE_OCPP,
    CONF_RESERVED_POWER,
    CONF_UNIT_ID,
    DEFAULT_GRID_LIMIT,
    DOMAIN,
    ISSUE_MISSING_CHARGING_POINTS,
    LOGGER,
)
from .coordinator import (
    AnyConfigEntry,
    CharxConfigEntry,
    CharxCoordinator,
    LoadManagementConfigEntry,
    is_load_management,
)
from .load_management import DATA_LOAD_MANAGER, LoadManager
from .restore import settings_store

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]
LOAD_MANAGEMENT_PLATFORMS = [Platform.NUMBER, Platform.SENSOR, Platform.SWITCH]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Start the load management before the first controller is read.

    Otherwise a current that was lowered before Home Assistant restarted would be
    mistaken for the wish of the user.
    """
    for entry in hass.config_entries.async_entries(DOMAIN, include_disabled=False):
        if is_load_management(entry):
            await _async_create_manager(hass, entry)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: AnyConfigEntry) -> bool:
    """Set up a CHARX controller, or the load management, from a config entry."""
    if is_load_management(entry):
        return await _async_setup_load_management(hass, entry)

    client = CharxClient(
        entry.data[CONF_HOST], entry.data[CONF_PORT], entry.data[CONF_UNIT_ID]
    )
    entry.async_on_unload(client.close)

    coordinator = CharxCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AnyConfigEntry) -> bool:
    """Unload a config entry.

    This does not run when Home Assistant stops, so the watchdog keeps guarding
    the charging current while Home Assistant is down.
    """
    if is_load_management(entry):
        is_unloaded = await hass.config_entries.async_unload_platforms(
            entry, LOAD_MANAGEMENT_PLATFORMS
        )
        if is_unloaded and entry.disabled_by:
            # It keeps running while the entry is only reloaded.
            await _async_stop_manager(hass)
        return is_unloaded

    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    coordinator = entry.runtime_data
    await coordinator.async_shutdown()
    if (manager := coordinator.load_manager) is not None:
        try:
            await manager.async_release(
                entry.entry_id, coordinator.client, coordinator.data.points
            )
        except CharxError as err:
            LOGGER.warning("Could not restore the charging settings: %s", err)
    if coordinator.settings_keeper is not None:
        await coordinator.settings_keeper.async_save()
    if coordinator.watchdog_enabled:
        await coordinator.async_disable_watchdog()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: AnyConfigEntry) -> None:
    """Clean up after a config entry is removed."""
    if is_load_management(entry):
        manager = await _async_stop_manager(hass) or LoadManager(hass)
        await manager.async_remove()
        return
    await settings_store(hass, entry.entry_id).async_remove()
    ir.async_delete_issue(
        hass, DOMAIN, f"{ISSUE_MISSING_CHARGING_POINTS}_{entry.entry_id}"
    )


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: AnyConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow removing charging points that no longer exist."""
    if is_load_management(entry) or entry.state is not ConfigEntryState.LOADED:
        return False
    coordinator = entry.runtime_data
    present = {(DOMAIN, entry.unique_id)} | {
        (DOMAIN, f"{entry.unique_id}_{uid}")
        for uid in coordinator.data.points
        if uid != coordinator.main_uid
    }
    return not present & device_entry.identifiers


async def _async_setup_load_management(
    hass: HomeAssistant, entry: LoadManagementConfigEntry
) -> bool:
    """Set up the load management, or apply its changed settings."""
    if (manager := hass.data.get(DATA_LOAD_MANAGER)) is None:
        manager = await _async_create_manager(hass, entry)
        for charger in _controllers(hass):
            # These were started without it.
            hass.config_entries.async_schedule_reload(charger.entry_id)
    _configure_manager(manager, entry)
    entry.runtime_data = manager
    await hass.config_entries.async_forward_entry_setups(
        entry, LOAD_MANAGEMENT_PLATFORMS
    )
    return True


async def _async_create_manager(
    hass: HomeAssistant, entry: LoadManagementConfigEntry
) -> LoadManager:
    manager = LoadManager(hass)
    await manager.async_load()
    _configure_manager(manager, entry)
    hass.data[DATA_LOAD_MANAGER] = manager
    return manager


def _configure_manager(manager: LoadManager, entry: LoadManagementConfigEntry) -> None:
    data = entry.data
    manager.set_sensors(data[CONF_GRID_SENSOR], data.get(CONF_GRID_EXPORT_SENSOR))
    manager.grid_limit = data.get(CONF_GRID_LIMIT, DEFAULT_GRID_LIMIT) * 1000
    manager.reserve = data.get(CONF_RESERVED_POWER, 0) * 1000
    manager.is_grid_limited = data.get(CONF_GRID_LIMIT_ENABLED, False)
    manager.can_pause_ocpp = data.get(CONF_PAUSE_OCPP, False)


async def _async_stop_manager(hass: HomeAssistant) -> LoadManager | None:
    """Stop the load management, which gives all chargers the wishes of the user."""
    if (manager := hass.data.pop(DATA_LOAD_MANAGER, None)) is not None:
        for charger in _controllers(hass):
            await hass.config_entries.async_reload(charger.entry_id)
    return manager


def _controllers(hass: HomeAssistant) -> list[CharxConfigEntry]:
    """Return the controllers that are in use."""
    entries: list[ConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    return [entry for entry in entries if not is_load_management(entry)]
