"""Buttons for the Phoenix Contact CHARX integration."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final, override

from homeassistant.components.button import (
    DOMAIN as BUTTON_DOMAIN,
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .charx import ChargingInterface, CharxClient
from .coordinator import CharxConfigEntry
from .entity import (
    CharxPointEntity,
    CharxPointEntityDescription,
    async_setup_point_entities,
)

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class CharxPointButtonDescription(CharxPointEntityDescription, ButtonEntityDescription):
    """Describe a button of a charging point."""

    press_fn: Callable[[CharxClient, int], Awaitable[None]]


POINT_BUTTONS: Final = (
    CharxPointButtonDescription(
        key="unlock_connector",
        translation_key="unlock_connector",
        # An attached cable has no lock to release.
        exists_fn=lambda point: (
            point.config.charging_interface is ChargingInterface.SOCKET
        ),
        press_fn=lambda client, number: client.unlock_connector(number),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CharxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the buttons."""
    async_setup_point_entities(
        entry, async_add_entities, BUTTON_DOMAIN, POINT_BUTTONS, CharxPointButton
    )


class CharxPointButton(CharxPointEntity, ButtonEntity):
    """A button of a charging point."""

    entity_description: CharxPointButtonDescription

    @override
    async def async_press(self) -> None:
        """Press the button."""
        await self.async_write(
            self.entity_description.press_fn(self.coordinator.client, self.point.number)
        )
