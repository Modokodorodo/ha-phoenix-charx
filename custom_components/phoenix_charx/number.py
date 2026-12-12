"""Numbers for the Phoenix Contact CHARX integration."""

from dataclasses import dataclass
from typing import Final, override

from homeassistant.components.number import (
    DOMAIN as NUMBER_DOMAIN,
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import EntityCategory, UnitOfElectricCurrent, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .charx import MAX_CURRENT, MIN_CURRENT
from .coordinator import CharxConfigEntry, CharxCoordinator
from .entity import (
    CharxControllerEntity,
    CharxPointEntity,
    CharxPointEntityDescription,
    async_setup_point_entities,
)
from .power_control import PowerControl

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class CharxNumberDescription(CharxPointEntityDescription, NumberEntityDescription):
    """Describe a number of a charging point."""


NUMBERS: Final = (
    CharxNumberDescription(
        key="charging_current",
        translation_key="charging_current",
        device_class=NumberDeviceClass.CURRENT,
        native_step=1,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
    ),
)

GRID_LIMIT: Final = NumberEntityDescription(
    key="grid_limit",
    translation_key="grid_limit",
    device_class=NumberDeviceClass.POWER,
    entity_category=EntityCategory.CONFIG,
    mode=NumberMode.BOX,
    native_min_value=1,
    native_max_value=100,
    native_step=0.1,
    native_unit_of_measurement=UnitOfPower.KILO_WATT,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CharxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the numbers."""
    async_setup_point_entities(
        entry, async_add_entities, NUMBER_DOMAIN, NUMBERS, CharxChargingCurrent
    )
    if (control := entry.runtime_data.power_control) is not None:
        async_add_entities([CharxGridLimit(entry.runtime_data, control)])


class CharxChargingCurrent(CharxPointEntity, NumberEntity):
    """The maximum current a vehicle may use."""

    entity_description: CharxNumberDescription

    @property
    @override
    def native_min_value(self) -> float:
        """Return the minimum configured in the charger, but never below 6 A."""
        configured = max(MIN_CURRENT, self.point.config.configured_min_current)
        return min(configured, self.native_max_value)

    @property
    @override
    def native_max_value(self) -> float:
        """Return the lowest of the charger limit and the limit set by the user."""
        configured = self.point.config.configured_max_current
        if not MIN_CURRENT <= configured <= MAX_CURRENT:
            configured = MAX_CURRENT
        return min(configured, self.coordinator.current_limit)

    @property
    @override
    def native_value(self) -> int:
        """Return the maximum charging current."""
        if (control := self.coordinator.active_control) is not None:
            return control.wish(self.point).max_current
        return self.point.status.max_current

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Set the maximum charging current."""
        current = int(value)
        if (control := self.coordinator.active_control) is not None:
            await self.async_write(
                control.async_set_wish(self.point, max_current=current)
            )
            return
        await self.async_write(
            self.coordinator.client.set_max_current(self.point.number, current),
            max_current=current,
        )


class CharxGridLimit(CharxControllerEntity, NumberEntity):
    """The highest power that the house may use from the grid."""

    def __init__(self, coordinator: CharxCoordinator, control: PowerControl) -> None:
        """Initialize the number."""
        super().__init__(coordinator, GRID_LIMIT)
        self._control = control

    @property
    @override
    def native_value(self) -> float:
        """Return the limit."""
        return self._control.grid_limit / 1000

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Change the limit."""
        await self.coordinator.async_set_grid_limit(self._control, value)
