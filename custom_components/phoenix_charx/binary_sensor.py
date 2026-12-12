"""Binary sensors for the Phoenix Contact CHARX integration."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Final, override

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .charx import ChargingPoint
from .coordinator import CharxConfigEntry
from .entity import (
    CharxPointEntity,
    CharxPointEntityDescription,
    LoadManagedPointEntity,
    async_setup_point_entities,
)
from .sensor import NOTICES

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class CharxPointBinarySensorDescription(
    CharxPointEntityDescription, BinarySensorEntityDescription
):
    """Describe a binary sensor that is not necessarily read from the charger."""


@dataclass(frozen=True, kw_only=True)
class CharxBinarySensorDescription(CharxPointBinarySensorDescription):
    """Describe a binary sensor of a charging point."""

    is_on_fn: Callable[[ChargingPoint], bool]


BINARY_SENSORS: Final = (
    CharxBinarySensorDescription(
        key="vehicle_connected",
        translation_key="vehicle_connected",
        device_class=BinarySensorDeviceClass.PLUG,
        is_on_fn=lambda point: point.status.vehicle_status[0] in "BCD",
    ),
    CharxBinarySensorDescription(
        key="charging",
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
        is_on_fn=lambda point: point.status.vehicle_status in ("C2", "D2"),
    ),
    CharxBinarySensorDescription(
        key="problem",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        is_on_fn=lambda point: (
            bool(point.status.errors & ~NOTICES)
            or point.status.vehicle_status.startswith("E")
        ),
    ),
)

CHARGING_LIMITED: Final = CharxPointBinarySensorDescription(
    key="charging_limited", translation_key="charging_limited"
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CharxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors."""
    async_setup_point_entities(
        entry,
        async_add_entities,
        BINARY_SENSOR_DOMAIN,
        BINARY_SENSORS,
        CharxBinarySensor,
    )
    if (manager := entry.runtime_data.load_manager) is not None:
        async_setup_point_entities(
            entry,
            async_add_entities,
            BINARY_SENSOR_DOMAIN,
            (CHARGING_LIMITED,),
            partial(CharxChargingLimited, manager),
        )


class CharxBinarySensor(CharxPointEntity, BinarySensorEntity):
    """A binary sensor of a charging point."""

    entity_description: CharxBinarySensorDescription

    @property
    @override
    def is_on(self) -> bool:
        """Return the state of the binary sensor."""
        return self.entity_description.is_on_fn(self.point)


class CharxChargingLimited(LoadManagedPointEntity, BinarySensorEntity):
    """Whether the vehicle charges slower, or waits, because of the available power."""

    @property
    @override
    def is_on(self) -> bool:
        """Return whether the vehicle gets less than the user wants."""
        return self.manager.is_limited(self.point)
