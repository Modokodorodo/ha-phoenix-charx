"""Keep the power from the grid below a limit, by charging slower."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from math import isfinite
from typing import Any, Final

from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util.unit_conversion import PowerConverter

from .charx import (
    MAX_CURRENT,
    MIN_CURRENT,
    ChargingPoint,
    CharxClient,
    CharxRequestError,
    ReleaseMode,
)
from .const import DOMAIN, LOGGER
from .restore import Settings

STORAGE_VERSION: Final = 1
NOMINAL_VOLTAGE: Final = 230.0

# The meter of the house and the one of the charger are never read at the same
# moment, so only react quickly when the current has to go down.
RAISE_DELAY: Final = 30.0
PAUSE_DELAY: Final = 60.0
# Starting and stopping often wears out the contactor, and some vehicles give up.
RESUME_DELAY: Final = 300.0
SENSOR_TIMEOUT: Final = 60.0


@dataclass(kw_only=True)
class PointLimit:
    """What the limiter allows a charging point to do."""

    current: int = MIN_CURRENT
    is_paused: bool = False
    raise_to: int = 0
    raise_since: float | None = None
    low_since: float | None = None
    room_since: float | None = None

    def update(self, target: int, now: float) -> None:
        """Move towards the current that fits, which can be below the minimum."""
        if target < MIN_CURRENT:
            self.room_since = None
            if self.low_since is None:
                self.low_since = now
            if now - self.low_since >= PAUSE_DELAY:
                self.is_paused = True
        else:
            self.low_since = None
            if self.room_since is None:
                self.room_since = now
            if now - self.room_since >= RESUME_DELAY:
                self.is_paused = False

        if self.is_paused or target <= self.current:
            self.raise_since = None
            self.current = MIN_CURRENT if self.is_paused else max(MIN_CURRENT, target)
            return
        if self.raise_since is None:
            self.raise_since = now
            self.raise_to = target
        # Only use the room that was there all the time.
        self.raise_to = min(self.raise_to, target)
        if now - self.raise_since >= RAISE_DELAY:
            self.current = self.raise_to
            self.raise_since = None


def wishes_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Return the storage for what the user wants."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.wishes")


class GridLimiter:
    """Divide the power that the rest of the house leaves over.

    While this is enabled, the controller gets the lowest of what fits and what
    the user wants. The wishes are kept here, because the registers of the
    controller can only hold one value.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        client: CharxClient,
        store: Store[dict[str, Any]],
        sensor: str,
    ) -> None:
        """Initialize the limiter."""
        self._hass = hass
        self._client = client
        self._store = store
        self.sensor = sensor
        self.is_enabled = False
        self.limit = 0.0
        """Highest power from the grid in W."""
        self._wishes: dict[str, Settings] = {}
        self._limits: dict[str, PointLimit] = {}
        self._grid_power: float | None = None
        self._grid_power_at: float | None = None
        self._is_sensor_lost = False

    async def async_load(self) -> None:
        """Load the wishes from before Home Assistant stopped."""
        if stored := await self._store.async_load():
            self._wishes = {uid: Settings(**values) for uid, values in stored.items()}

    async def async_release(self, points: Mapping[str, ChargingPoint]) -> None:
        """Give the controller the wishes of the user, and forget them."""
        self._limits.clear()
        for uid, point in points.items():
            if uid in self._wishes:
                await self._async_write(point, self._wishes[uid])
        self._wishes.clear()
        await self._store.async_remove()

    def wish(self, point: ChargingPoint) -> Settings:
        """Return what the user wants."""
        wish = self._wishes.get(point.config.uid)
        if not self.is_enabled or wish is None:
            return Settings.from_status(point.status)
        if point.config.release_mode is not ReleaseMode.MODBUS:
            # Something else decides about charging.
            return replace(wish, charging_release=point.status.charging_release)
        return wish

    def is_limited(self, point: ChargingPoint) -> bool:
        """Return whether the vehicle gets less than the user wants."""
        limit = self._limits.get(point.config.uid)
        if not self.is_enabled or limit is None:
            return False
        wanted = min(self.wish(point).max_current, point.config.configured_max_current)
        return limit.is_paused or limit.current < wanted

    async def async_set_wish(self, point: ChargingPoint, **changes: Any) -> None:
        """Change what the user wants, and do as much of it as possible."""
        uid = point.config.uid
        self._wishes[uid] = replace(self.wish(point), **changes)
        await self._async_save()
        await self._async_write(point, self._allowed(point))

    async def async_process(
        self, points: Mapping[str, ChargingPoint], now: float
    ) -> None:
        """Adjust all charging points to the power that is used right now."""
        if new := {
            uid: Settings.from_status(point.status)
            for uid, point in points.items()
            if uid not in self._wishes
        }:
            self._wishes |= new
            await self._async_save()

        available = self._available_power(points, now)
        sharing = sum(self._needs_power(point) for point in points.values())
        for uid, point in points.items():
            limit = self._limits.get(uid)
            if limit is None:
                # Continue with the active current, and lower it right away if needed.
                active = point.status.max_current
                limit = self._limits[uid] = PointLimit(
                    current=min(max(active, MIN_CURRENT), MAX_CURRENT)
                )
            if available is None:
                target = MIN_CURRENT if self._is_sensor_lost else limit.current
            else:
                target = int(available / max(1, sharing) / _power_per_ampere(point))
            limit.update(min(target, MAX_CURRENT), now)
            try:
                await self._async_write(point, self._allowed(point))
            except CharxRequestError as err:
                LOGGER.debug("Limiting charging point %s failed: %s", point.number, err)

    def _available_power(
        self, points: Mapping[str, ChargingPoint], now: float
    ) -> float | None:
        """Return the power that is left for charging, or None if it is unknown."""
        if (grid := self._read_sensor()) is None:
            if self._grid_power_at is None:
                self._grid_power_at = now
            if now - self._grid_power_at >= SENSOR_TIMEOUT and not self._is_sensor_lost:
                self._is_sensor_lost = True
                LOGGER.warning(
                    "%s has no value, charging with at most %s A",
                    self.sensor,
                    MIN_CURRENT,
                )
            return None
        if self._is_sensor_lost:
            LOGGER.info("%s has a value again", self.sensor)
        self._is_sensor_lost = False
        self._grid_power_at = now
        house = grid - sum(_charging_power(point) for point in points.values())
        return self.limit - house

    def _read_sensor(self) -> float | None:
        if (state := self._hass.states.get(self.sensor)) is None:
            return None
        try:
            power = PowerConverter.convert(
                float(state.state),
                state.attributes.get(ATTR_UNIT_OF_MEASUREMENT),
                UnitOfPower.WATT,
            )
        except ValueError, HomeAssistantError:
            # Unavailable, or a sensor that does not measure power.
            return None
        return power if isfinite(power) else None

    def _needs_power(self, point: ChargingPoint) -> bool:
        """Return whether a vehicle is charging, or waiting for the limiter."""
        status = point.status.vehicle_status
        limit = self._limits.get(point.config.uid)
        return status[0] in "CD" or (
            status[0] == "B" and limit is not None and limit.is_paused
        )

    def _allowed(self, point: ChargingPoint) -> Settings:
        wish = self.wish(point)
        if (limit := self._limits.get(point.config.uid)) is None:
            return wish
        return Settings(
            max_current=min(wish.max_current, limit.current),
            charging_release=wish.charging_release and not limit.is_paused,
        )

    async def _async_write(self, point: ChargingPoint, settings: Settings) -> None:
        """Write what is different. The current goes first."""
        status = point.status
        if (
            status.max_current != settings.max_current
            and MIN_CURRENT <= settings.max_current <= MAX_CURRENT
        ):
            await self._client.set_max_current(point.number, settings.max_current)
        if (
            status.charging_release != settings.charging_release
            and point.config.release_mode is ReleaseMode.MODBUS
        ):
            await self._client.set_charging_release(
                point.number, settings.charging_release
            )

    async def _async_save(self) -> None:
        await self._store.async_save(
            {uid: asdict(wish) for uid, wish in self._wishes.items()}
        )


def _charging_power(point: ChargingPoint) -> float:
    """Return the power that a charging point uses in W."""
    status = point.status
    if point.config.has_energy_meter:
        return max(0.0, status.active_power)
    if status.vehicle_status not in ("C2", "D2"):
        return 0.0
    return status.offered_current * _power_per_ampere(point)


def _power_per_ampere(point: ChargingPoint) -> float:
    """Return how much power one ampere is, for the phases that are in use."""
    voltages = [voltage or 0.0 for voltage in point.status.voltage]
    connected = [voltage > 100 for voltage in voltages]
    charging = [(current or 0.0) > 1 for current in point.status.current]
    phases = charging if any(charging) else connected
    used = [v for v, on in zip(voltages, phases, strict=True) if on and v > 100]
    return sum(used) or NOMINAL_VOLTAGE * max(1, sum(phases))
