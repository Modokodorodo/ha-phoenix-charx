"""Selects for the Phoenix Contact CHARX integration."""

from dataclasses import dataclass
from functools import partial
from typing import Final, override

from homeassistant.components.select import (
    DOMAIN as SELECT_DOMAIN,
    SelectEntity,
    SelectEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .allocation import ChargingMode
from .coordinator import CharxConfigEntry
from .entity import (
    CharxPointEntityDescription,
    LoadManagedPointEntity,
    async_setup_point_entities,
)

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class CharxSelectDescription(CharxPointEntityDescription, SelectEntityDescription):
    """Describe a select of a charging point."""


CHARGING_MODE: Final = CharxSelectDescription(
    key="charging_mode",
    translation_key="charging_mode",
    options=[mode.value for mode in ChargingMode],
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CharxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the selects."""
    if (manager := entry.runtime_data.load_manager) is not None:
        async_setup_point_entities(
            entry,
            async_add_entities,
            SELECT_DOMAIN,
            (CHARGING_MODE,),
            partial(CharxChargingMode, manager),
        )


class CharxChargingMode(LoadManagedPointEntity, SelectEntity):
    """Where the power for charging may come from."""

    @property
    @override
    def current_option(self) -> str:
        """Return the mode."""
        return self.manager.mode(self.uid).value

    @override
    async def async_select_option(self, option: str) -> None:
        """Change the mode."""
        await self.manager.async_set_mode(self.uid, ChargingMode(option))
        await self.coordinator.async_refresh()
