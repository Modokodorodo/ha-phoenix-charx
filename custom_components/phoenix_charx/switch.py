"""Switches for the Phoenix Contact CHARX integration."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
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
from .const import DOMAIN
from .coordinator import CharxConfigEntry
from .entity import (
    CharxPointEntity,
    CharxPointEntityDescription,
    async_setup_point_entities,
)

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


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CharxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switches."""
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


class CharxSwitch(CharxPointEntity, SwitchEntity):
    """A switch that only works when the release mode is Modbus."""

    entity_description: CharxSwitchDescription

    @property
    @override
    def is_on(self) -> bool:
        """Return the state of the switch."""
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
