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
from .const import CONF_GRID_LIMIT, CONF_RESERVED_POWER
from .coordinator import AnyConfigEntry, is_load_management
from .entity import (
    CharxPointEntity,
    CharxPointEntityDescription,
    LoadManagementEntity,
    async_setup_point_entities,
)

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


@dataclass(frozen=True, kw_only=True)
class LoadManagementNumberDescription(NumberEntityDescription):
    """Describe a number of the load management."""

    power_attribute: str
    """Where the load manager keeps the value in W."""
    device_class: NumberDeviceClass = NumberDeviceClass.POWER
    entity_category: EntityCategory = EntityCategory.CONFIG
    mode: NumberMode = NumberMode.BOX
    native_max_value: float = 1000
    native_step: float = 0.1
    native_unit_of_measurement: str = UnitOfPower.KILO_WATT


LOAD_MANAGEMENT_NUMBERS: Final = (
    LoadManagementNumberDescription(
        key=CONF_GRID_LIMIT,
        translation_key="grid_limit",
        native_min_value=1,
        power_attribute="grid_limit",
    ),
    LoadManagementNumberDescription(
        key=CONF_RESERVED_POWER,
        translation_key="reserved_power",
        native_min_value=0,
        power_attribute="reserve",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AnyConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the numbers."""
    if is_load_management(entry):
        async_add_entities(
            LoadManagementNumber(entry, entry.runtime_data, description)
            for description in LOAD_MANAGEMENT_NUMBERS
        )
        return
    async_setup_point_entities(
        entry, async_add_entities, NUMBER_DOMAIN, NUMBERS, CharxChargingCurrent
    )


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
        if (manager := self.coordinator.load_manager) is not None:
            return manager.wish(self.point).max_current
        return self.point.status.max_current

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Set the maximum charging current."""
        current = int(value)
        if (manager := self.coordinator.load_manager) is not None:
            await self.async_write(
                manager.async_set_wish(
                    self.coordinator.client, self.point, max_current=current
                )
            )
            return
        await self.async_write(
            self.coordinator.client.set_max_current(self.point.number, current),
            max_current=current,
        )


class LoadManagementNumber(LoadManagementEntity, NumberEntity):
    """A setting of the load management."""

    entity_description: LoadManagementNumberDescription

    @property
    @override
    def native_value(self) -> float:
        """Return the value."""
        value: float = getattr(self.manager, self.entity_description.power_attribute)
        return value / 1000

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Change the value. Every charger follows with its next update."""
        setattr(self.manager, self.entity_description.power_attribute, value * 1000)
        self.async_store(value)
