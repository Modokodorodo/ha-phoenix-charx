"""Helpers that work with both Home Assistant test packages."""

from homeassistant.core import HomeAssistant

from custom_components.phoenix_charx.const import DOMAIN, LOAD_MANAGEMENT

try:
    from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
    from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
except ImportError:  # Home Assistant before 2026.11
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        async_fire_time_changed,
    )
    from pytest_homeassistant_custom_component.test_util.aiohttp import (
        AiohttpClientMocker,
    )

__all__ = ["AiohttpClientMocker", "Clock", "MockConfigEntry", "async_fire_time_changed"]


class Clock:
    """Control the time that the coordinator sees.

    Freezing all clocks would also stop the event loop from handling time-outs of
    the real connection to the fake controller.
    """

    def __init__(self, hass: HomeAssistant, entry: MockConfigEntry) -> None:
        """Initialize the clock."""
        self._hass = hass
        self._entry = entry
        self.now = 1000.0

    def __call__(self) -> float:
        """Return the current time."""
        return self.now

    async def poll(self, seconds: float = 5) -> None:
        """Move time forward, and do the updates that are due by then."""
        self.now += seconds
        await self._entry.runtime_data.async_refresh()
        for entry in self._hass.config_entries.async_loaded_entries(DOMAIN):
            if entry is not self._entry and entry.unique_id != LOAD_MANAGEMENT:
                await entry.runtime_data.async_refresh()
        await self._hass.async_block_till_done()
