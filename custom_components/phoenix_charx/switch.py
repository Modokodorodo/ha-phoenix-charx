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
from .coordinator import CharxConfigEntry, CharxCoordinator
from .entity import (
    CharxControllerEntity,
    CharxPointEntity,
    CharxPointEntityDescription,
    async_setup_point_entities,
    async_translate_errors,
)
from .power_control import PowerControl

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

LIMIT_GRID: Final = SwitchEntityDescription(
    key="grid_limit_enabled",
    translation_key="grid_limit_enabled",
    entity_category=EntityCategory.CONFIG,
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
    if (control := entry.runtime_data.power_control) is not None:
        async_add_entities([CharxGridLimitSwitch(entry.runtime_data, control)])


class CharxSwitch(CharxPointEntity, SwitchEntity):
    """A switch that only works when the release mode is Modbus."""

    entity_description: CharxSwitchDescription

    @property
    def _control(self) -> PowerControl | None:
        """Return the power control, if it decides about this setting."""
        if self.entity_description.status_field != "charging_release":
            return None
        return self.coordinator.active_control

    @property
    @override
    def is_on(self) -> bool:
        """Return the state of the switch."""
        if self._control is not None:
            return self._control.wish(self.point).charging_release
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
        if self._control is not None:
            await self.async_write(
                self._control.async_set_wish(self.point, charging_release=on)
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


class CharxGridLimitSwitch(CharxControllerEntity, SwitchEntity):
    """Keep the power from the grid below the limit."""

    def __init__(self, coordinator: CharxCoordinator, control: PowerControl) -> None:
        """Initialize the switch."""
        super().__init__(coordinator, LIMIT_GRID)
        self._power_control = control

    @property
    @override
    def is_on(self) -> bool:
        """Return whether the power is limited."""
        return self._power_control.is_grid_limited

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start limiting."""
        await self._async_enable(True)

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop limiting, and use the settings of the user again."""
        await self._async_enable(False)

    async def _async_enable(self, is_enabled: bool) -> None:
        await async_translate_errors(
            self.coordinator.async_enable_grid_limit(self._power_control, is_enabled)
        )
