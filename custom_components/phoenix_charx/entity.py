"""Base entities for the Phoenix Contact CHARX integration."""

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any, override

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity, EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .charx import ChargingPoint, CharxError
from .const import DOMAIN, LOAD_MANAGEMENT, MANUFACTURER
from .coordinator import CharxConfigEntry, CharxCoordinator, LoadManagementConfigEntry
from .load_management import LoadManager


@dataclass(frozen=True, kw_only=True)
class CharxPointEntityDescription(EntityDescription):
    """Describe an entity of a charging point."""

    exists_fn: Callable[[ChargingPoint], bool] = lambda _: True
    """Return whether the charging point supports this entity."""

    keep_registered: bool = False
    """Create the entity when it existed before, even if exists_fn says no."""


class CharxControllerEntity(CoordinatorEntity[CharxCoordinator]):
    """Base class for entities of the controller."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: CharxCoordinator, description: EntityDescription
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.config_entry.unique_id}_{description.key}"
        self._attr_device_info = _controller_device_info(coordinator)


class CharxPointEntity(CoordinatorEntity[CharxCoordinator]):
    """Base class for entities of a charging point."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: CharxCoordinator,
        uid: str,
        description: CharxPointEntityDescription,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        self.uid = uid
        self._point = coordinator.data.points[uid]
        self._attr_unique_id = point_unique_id(coordinator, uid, description.key)
        if uid == coordinator.main_uid:
            # To the user, the controller and its own charging point are one charger.
            self._attr_device_info = _controller_device_info(coordinator)
            return
        identifiers = {(DOMAIN, f"{coordinator.config_entry.unique_id}_{uid}")}
        if name := coordinator.point_names.get(uid):
            # The name from the dashboard. A translation key would replace it.
            self._attr_device_info = DeviceInfo(
                identifiers=identifiers,
                manufacturer=MANUFACTURER,
                model="CHARX charging point",
                name=name,
                serial_number=uid,
                via_device_id=coordinator.controller_device_id,
            )
            return
        self._attr_device_info = DeviceInfo(
            identifiers=identifiers,
            manufacturer=MANUFACTURER,
            model="CHARX charging point",
            serial_number=uid,
            translation_key="charging_point",
            translation_placeholders={"number": str(self.point.number)},
            via_device_id=coordinator.controller_device_id,
        )

    @property
    def point(self) -> ChargingPoint:
        """Return the charging point, also when it was lost after the last update.

        Home Assistant asks for limits and options of unavailable entities too.
        """
        self._point = self.coordinator.data.points.get(self.uid, self._point)
        return self._point

    @property
    @override
    def available(self) -> bool:
        """Return whether the charging point was part of the last update."""
        return super().available and self.uid in self.coordinator.data.points

    async def async_write(self, request: Awaitable[None], **changes: Any) -> None:
        """Send a write request, and show the new status values right away."""
        await async_translate_errors(request)
        self.coordinator.async_set_status(self.uid, **changes)


class LoadManagedPointEntity(CharxPointEntity):
    """Base class for entities of a charging point that need the load management."""

    def __init__(
        self,
        manager: LoadManager,
        coordinator: CharxCoordinator,
        uid: str,
        description: CharxPointEntityDescription,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator, uid, description)
        self.manager = manager


class LoadManagementEntity(Entity):
    """Base class for entities of the load management."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        entry: LoadManagementConfigEntry,
        manager: LoadManager,
        description: EntityDescription,
    ) -> None:
        """Initialize the entity."""
        self.entity_description = description
        self.manager = manager
        self._entry = entry
        self._attr_unique_id = f"{LOAD_MANAGEMENT}_{description.key}"
        self._attr_device_info = DeviceInfo(
            entry_type=DeviceEntryType.SERVICE,
            identifiers={(DOMAIN, LOAD_MANAGEMENT)},
            translation_key=LOAD_MANAGEMENT,
        )

    @override
    async def async_added_to_hass(self) -> None:
        """Follow the load management."""
        self.async_on_remove(self.manager.async_add_listener(self.async_write_ha_state))

    @callback
    def async_store(self, value: Any) -> None:
        """Keep a setting in the config entry, under the key of this entity."""
        self.hass.config_entries.async_update_entry(
            self._entry, data={**self._entry.data, self.entity_description.key: value}
        )
        self.manager.async_update_listeners()


async def async_translate_errors(request: Awaitable[None]) -> None:
    """Wait for a write request, and explain errors to the user."""
    try:
        await request
    except CharxError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="write_failed",
            translation_placeholders={"error": str(err)},
        ) from err


def _controller_device_info(coordinator: CharxCoordinator) -> DeviceInfo:
    """Return a link to the device that the coordinator registers."""
    return DeviceInfo(identifiers={(DOMAIN, f"{coordinator.config_entry.unique_id}")})


def point_unique_id(coordinator: CharxCoordinator, uid: str, key: str) -> str:
    """Return the unique ID of an entity of a charging point."""
    return f"{coordinator.config_entry.unique_id}_{uid}_{key}"


@callback
def async_setup_point_entities[DescriptionT: CharxPointEntityDescription](
    entry: CharxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    platform: str,
    descriptions: Iterable[DescriptionT],
    create: Callable[[CharxCoordinator, str, DescriptionT], Entity],
) -> None:
    """Add entities now, and later when a charging point starts to support them."""
    coordinator = entry.runtime_data
    registry = er.async_get(coordinator.hass)
    added: set[tuple[str, str]] = set()

    @callback
    def _async_add_new() -> None:
        new: list[Entity] = []
        for uid, point in coordinator.data.points.items():
            for description in descriptions:
                if (uid, description.key) in added:
                    continue
                if not description.exists_fn(point) and not (
                    description.keep_registered
                    and registry.async_get_entity_id(
                        platform,
                        DOMAIN,
                        point_unique_id(coordinator, uid, description.key),
                    )
                ):
                    continue
                added.add((uid, description.key))
                new.append(create(coordinator, uid, description))
        if new:
            async_add_entities(new)

    _async_add_new()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new))
