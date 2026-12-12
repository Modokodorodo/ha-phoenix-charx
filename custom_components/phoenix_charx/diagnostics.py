"""Diagnostics for the Phoenix Contact CHARX integration."""

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .coordinator import CharxConfigEntry

TO_REDACT = {CONF_HOST, "evcc_id", "mac_eth0", "mac_eth1", "rfid", "uid"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: CharxConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    data = entry.runtime_data.data
    return async_redact_data(
        {
            "entry": {"data": dict(entry.data), "options": dict(entry.options)},
            "controller": asdict(data.controller),
            "charging_points": [asdict(point) for point in data.points.values()],
        },
        TO_REDACT,
    )
