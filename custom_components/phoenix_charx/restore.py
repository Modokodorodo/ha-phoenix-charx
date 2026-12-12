"""Restore the settings that a charging point loses when it restarts."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any, Final

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .charx import (
    MAX_CURRENT,
    MIN_CURRENT,
    ChargingPoint,
    ChargingPointStatus,
    CharxClient,
    CharxRequestError,
    ReleaseMode,
)
from .const import DOMAIN, LOGGER

STORAGE_VERSION: Final = 1
# Automations can change the current every few seconds.
SAVE_DELAY: Final = 30
MAX_ATTEMPTS: Final = 12


@dataclass(frozen=True, kw_only=True)
class Settings:
    """The settings of a charging point that do not survive a restart."""

    max_current: int
    charging_release: bool

    @classmethod
    def from_status(cls, status: ChargingPointStatus) -> Settings:
        """Return the settings that are active now."""
        return cls(
            max_current=status.max_current, charging_release=status.charging_release
        )

    @property
    def is_reset(self) -> bool:
        """Return whether the current has a value that a restart leaves behind."""
        return not MIN_CURRENT <= self.max_current < MAX_CURRENT


def settings_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Return the storage for the settings of a config entry."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")


class SettingsKeeper:
    """Remember the settings of all charging points, and put them back.

    The controller does not tell that it restarted. A charging point is only
    restored when it was unreachable, and then returns with a reset current. Other
    changes were made by somebody, so they are respected.
    """

    def __init__(
        self, store: Store[dict[str, Any]], client: CharxClient, current_limit: int
    ) -> None:
        """Initialize the keeper."""
        self._store = store
        self._client = client
        self._current_limit = current_limit
        self._known: dict[str, Settings] = {}
        self._reachable: set[str] = set()
        self._attempts: dict[str, int] = {}
        """Charging points that are being restored."""

    async def async_load(self) -> None:
        """Load the settings from before Home Assistant started."""
        if stored := await self._store.async_load():
            self._known = {uid: Settings(**values) for uid, values in stored.items()}

    async def async_save(self) -> None:
        """Save the settings now."""
        await self._store.async_save(self._as_dict())

    def mark_unreachable(self) -> None:
        """Expect that every charging point may have restarted."""
        self._reachable.clear()

    def remember(self, uid: str, status: ChargingPointStatus) -> None:
        """Remember the settings, and stop restoring older ones."""
        self._attempts.pop(uid, None)
        settings = Settings.from_status(status)
        if self._known.get(uid) != settings:
            self._known[uid] = settings
            self._store.async_delay_save(self._as_dict, SAVE_DELAY)

    async def async_process(self, points: Mapping[str, ChargingPoint]) -> None:
        """Remember the settings of all charging points, or restore them."""
        for uid, point in points.items():
            current = Settings.from_status(point.status)
            known = self._known.get(uid)
            if (
                known is not None
                and uid not in self._reachable
                and current.is_reset
                and current != known
            ):
                LOGGER.info(
                    "Charging point %s lost its settings, restoring them", point.number
                )
                self._attempts[uid] = 0
            if known is None or uid not in self._attempts:
                self.remember(uid, point.status)
            else:
                await self._async_restore(uid, point, known)
        self._reachable = set(points)

    async def _async_restore(
        self, uid: str, point: ChargingPoint, known: Settings
    ) -> None:
        """Write the settings that are different, until the controller has them."""
        current = point.status
        max_current = current.max_current
        if MIN_CURRENT <= known.max_current <= MAX_CURRENT:
            max_current = min(known.max_current, self._current_limit)
        # Without release mode Modbus, something else decides about charging.
        release = (
            known.charging_release
            if point.config.release_mode is ReleaseMode.MODBUS
            else current.charging_release
        )
        if current.max_current == max_current and current.charging_release == release:
            self.remember(uid, current)
            return
        if self._attempts[uid] >= MAX_ATTEMPTS:
            LOGGER.warning(
                "Charging point %s does not accept its old settings", point.number
            )
            self.remember(uid, current)
            return
        self._attempts[uid] += 1
        try:
            # The current goes first, so charging never starts with the wrong one.
            if current.max_current != max_current:
                await self._client.set_max_current(point.number, max_current)
            if current.charging_release != release:
                await self._client.set_charging_release(point.number, release)
        except CharxRequestError as err:
            LOGGER.debug("Restoring charging point %s failed: %s", point.number, err)

    def _as_dict(self) -> dict[str, Any]:
        return {uid: asdict(settings) for uid, settings in self._known.items()}
