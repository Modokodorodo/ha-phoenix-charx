"""Selects for the Phoenix Contact CHARX integration."""

from typing import Final, override

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import CharxConfigEntry, CharxCoordinator
from .entity import CharxControllerEntity, async_translate_errors
from .power_control import ChargingMode, PowerControl

PARALLEL_UPDATES = 1

CHARGING_MODE: Final = SelectEntityDescription(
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
    if (control := entry.runtime_data.power_control) is not None:
        async_add_entities([CharxChargingMode(entry.runtime_data, control)])


class CharxChargingMode(CharxControllerEntity, SelectEntity):
    """Where the power for charging may come from."""

    def __init__(self, coordinator: CharxCoordinator, control: PowerControl) -> None:
        """Initialize the select."""
        super().__init__(coordinator, CHARGING_MODE)
        self._control = control

    @property
    @override
    def current_option(self) -> str:
        """Return the mode."""
        return self._control.mode.value

    @override
    async def async_select_option(self, option: str) -> None:
        """Change the mode."""
        await async_translate_errors(
            self.coordinator.async_set_charging_mode(
                self._control, ChargingMode(option)
            )
        )
