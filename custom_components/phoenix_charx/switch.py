"""Switches for the Phoenix Contact CHARX integration."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from typing import Any, Final, override

from homeassistant.components.switch import (
    DOMAIN as SWITCH_DOMAIN,
    SwitchEntity,
    SwitchEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .charx import ChargingPoint, CharxClient, ReleaseMode
from .const import CONF_GRID_LIMIT_ENABLED, CONF_PAUSE_OCPP, DOMAIN
from .coordinator import AnyConfigEntry, is_load_management
from .entity import (
    CharxPointEntity,
    CharxPointEntityDescription,
    LoadManagedPointEntity,
    LoadManagementEntity,
    async_setup_point_entities,
)
from .load_management import LoadManager

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class CharxPointSwitchDescription(CharxPointEntityDescription, SwitchEntityDescription):
    """Describe a switch that is not necessarily a setting of the charger."""


@dataclass(frozen=True, kw_only=True)
class CharxSwitchDescription(CharxPointSwitchDescription):
    """Describe a switch of a charging point."""

    is_on_fn: Callable[[ChargingPoint], bool]
    set_fn: Callable[[CharxClient, int, bool], Awaitable[None]]
    status_field: str


SWITCHES: Final = (
    CharxSwitchDescription(
        key="charging_release",
        translation_key="charging_release",
        is_on_fn=lambda point: point.status.charging_release,
        set_fn=lambda client, number, on: client.set_charging_release(number, on),
        status_field="charging_release",
    ),
    CharxSwitchDescription(
        key="available",
        translation_key="available",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        is_on_fn=lambda point: point.status.available,
        set_fn=lambda client, number, on: client.set_available(number, on),
        status_field="available",
    ),
)

REVERSE_METER: Final = CharxPointSwitchDescription(
    key="reverse_meter",
    translation_key="reverse_meter",
    entity_category=EntityCategory.CONFIG,
    exists_fn=lambda point: point.config.has_energy_meter,
)

PRIORITY: Final = CharxPointSwitchDescription(
    key="priority", translation_key="priority"
)


@dataclass(frozen=True, kw_only=True)
class LoadManagementSwitchDescription(SwitchEntityDescription):
    """Describe a switch of the load management."""

    attribute: str
    """Where the load manager keeps the setting."""


LOAD_MANAGEMENT_SWITCHES: Final = (
    LoadManagementSwitchDescription(
        key=CONF_GRID_LIMIT_ENABLED,
        translation_key="grid_limit_enabled",
        entity_category=EntityCategory.CONFIG,
        attribute="is_grid_limited",
    ),
    LoadManagementSwitchDescription(
        key=CONF_PAUSE_OCPP,
        translation_key="pause_ocpp",
        entity_category=EntityCategory.CONFIG,
        attribute="can_pause_ocpp",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AnyConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switches."""
    if is_load_management(entry):
        async_add_entities(
            LoadManagementSwitch(entry, entry.runtime_data, description)
            for description in LOAD_MANAGEMENT_SWITCHES
        )
        return
    async_setup_point_entities(
        entry, async_add_entities, SWITCH_DOMAIN, SWITCHES, CharxSwitch
    )
    async_setup_point_entities(
        entry,
        async_add_entities,
        SWITCH_DOMAIN,
        (REVERSE_METER,),
        CharxReverseMeterSwitch,
    )
    if (manager := entry.runtime_data.load_manager) is not None:
        async_setup_point_entities(
            entry,
            async_add_entities,
            SWITCH_DOMAIN,
            (PRIORITY,),
            partial(CharxPrioritySwitch, manager),
        )


class CharxSwitch(CharxPointEntity, SwitchEntity):
    """A switch that only works when the release mode is Modbus."""

    entity_description: CharxSwitchDescription

    @property
    def _manager(self) -> LoadManager | None:
        """Return the load management, if it decides about this setting."""
        if self.entity_description.status_field != "charging_release":
            return None
        return self.coordinator.load_manager

    @property
    @override
    def is_on(self) -> bool:
        """Return the state of the switch."""
        if self._manager is not None:
            return self._manager.wish(self.point).charging_release
        return self.entity_description.is_on_fn(self.point)

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the switch on."""
        await self._async_set(True)

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the switch off."""
        await self._async_set(False)

    async def _async_set(self, on: bool) -> None:
        if self.point.config.release_mode is not ReleaseMode.MODBUS:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="release_mode_not_modbus"
            )
        description = self.entity_description
        if self._manager is not None:
            await self.async_write(
                self._manager.async_set_wish(
                    self.coordinator.client, self.point, charging_release=on
                )
            )
            return
        await self.async_write(
            description.set_fn(self.coordinator.client, self.point.number, on),
            **{description.status_field: on},
        )


class CharxReverseMeterSwitch(CharxPointEntity, SwitchEntity):
    """Correct an energy meter that was installed in reverse.

    Only Home Assistant uses this. Nothing is changed in the charger.
    """

    @property
    @override
    def is_on(self) -> bool:
        """Return whether the values are corrected."""
        return self.uid in self.coordinator.reversed_meters

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Correct the values."""
        await self.coordinator.async_set_meter_reversed(self.uid, True)

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Use the values of the meter as they are."""
        await self.coordinator.async_set_meter_reversed(self.uid, False)


class CharxPrioritySwitch(LoadManagedPointEntity, SwitchEntity):
    """Give a vehicle power before the others, until it leaves."""

    @property
    @override
    def is_on(self) -> bool:
        """Return whether the charging point goes first."""
        return self.manager.has_priority(self.uid)

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Let this vehicle go first."""
        await self.manager.async_set_priority(self.uid, True)
        await self.coordinator.async_refresh()

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Share the power equally again."""
        await self.manager.async_set_priority(self.uid, False)
        await self.coordinator.async_refresh()


class LoadManagementSwitch(LoadManagementEntity, SwitchEntity):
    """A setting of the load management. Chargers follow with their next update."""

    entity_description: LoadManagementSwitchDescription

    @property
    @override
    def is_on(self) -> bool:
        """Return the setting."""
        value: bool = getattr(self.manager, self.entity_description.attribute)
        return value

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the setting on."""
        self._set(True)

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the setting off."""
        self._set(False)

    def _set(self, is_on: bool) -> None:
        setattr(self.manager, self.entity_description.attribute, is_on)
        self.async_store(is_on)
