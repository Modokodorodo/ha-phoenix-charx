"""The Phoenix Contact CHARX integration."""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, issue_registry as ir

from .charx import CharxClient, CharxError
from .const import CONF_UNIT_ID, DOMAIN, ISSUE_MISSING_CHARGING_POINTS, LOGGER
from .coordinator import CharxConfigEntry, CharxCoordinator
from .power_control import wishes_store
from .restore import settings_store

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: CharxConfigEntry) -> bool:
    """Set up a CHARX controller from a config entry."""
    client = CharxClient(
        entry.data[CONF_HOST], entry.data[CONF_PORT], entry.data[CONF_UNIT_ID]
    )
    entry.async_on_unload(client.close)

    coordinator = CharxCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: CharxConfigEntry) -> bool:
    """Unload a config entry.

    This does not run when Home Assistant stops, so the watchdog keeps guarding
    the charging current while Home Assistant is down.
    """
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    coordinator = entry.runtime_data
    await coordinator.async_shutdown()
    if (control := coordinator.active_control) is not None:
        try:
            await control.async_release(coordinator.data.points)
        except CharxError as err:
            LOGGER.warning("Could not restore the charging settings: %s", err)
    if coordinator.settings_keeper is not None:
        await coordinator.settings_keeper.async_save()
    if coordinator.watchdog_enabled:
        await coordinator.async_disable_watchdog()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: CharxConfigEntry) -> None:
    """Clean up after a config entry is removed."""
    await settings_store(hass, entry.entry_id).async_remove()
    await wishes_store(hass, entry.entry_id).async_remove()
    ir.async_delete_issue(
        hass, DOMAIN, f"{ISSUE_MISSING_CHARGING_POINTS}_{entry.entry_id}"
    )


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: CharxConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow removing charging points that no longer exist."""
    if entry.state is not ConfigEntryState.LOADED:
        return False
    coordinator = entry.runtime_data
    present = {(DOMAIN, entry.unique_id)} | {
        (DOMAIN, f"{entry.unique_id}_{uid}")
        for uid in coordinator.data.points
        if uid != coordinator.main_uid
    }
    return not present & device_entry.identifiers
