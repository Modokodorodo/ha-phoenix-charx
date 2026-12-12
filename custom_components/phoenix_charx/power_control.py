"""Adjust charging to a limit for the grid, and to the power from solar panels."""

from collections import deque
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from enum import StrEnum
from math import isfinite
from statistics import median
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
# A cloud is not a reason to stop, and using some power from the grid is harmless.
SOLAR_PAUSE_DELAY: Final = 180.0
SOLAR_WINDOW: Final = 30.0
# Starting and stopping often wears out the contactor, and some vehicles give up.
RESUME_DELAY: Final = 300.0
SENSOR_TIMEOUT: Final = 60.0


class ChargingMode(StrEnum):
    """Where the power for charging may come from."""

    FAST = "fast"
    MINIMUM_SOLAR = "minimum_solar"
    SOLAR = "solar"


@dataclass(kw_only=True)
class PointLimit:
    """What the control allows a charging point to do."""

    current: int = MIN_CURRENT
    is_paused: bool = False
    is_new: bool = True
    """Whether it still has to be compared with the available power."""
    raise_to: int = 0
    raise_since: float | None = None
    low_since: float | None = None
    room_since: float | None = None
    power_per_ampere: float | None = None
    """Measured while a vehicle was charging, which shows how many phases it uses."""

    def update(self, target: int, now: float, pause_delay: float) -> None:
        """Move towards the current that fits, which can be below the minimum."""
        if target < MIN_CURRENT:
            self.room_since = None
            if self.low_since is None:
                self.low_since = now
            if now - self.low_since >= pause_delay:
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


class PowerControl:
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
        import_sensor: str,
        export_sensor: str | None,
    ) -> None:
        """Initialize the control."""
        self._hass = hass
        self._client = client
        self._store = store
        self._import_sensor = import_sensor
        self._export_sensor = export_sensor
        self.mode = ChargingMode.FAST
        self.is_grid_limited = False
        self.grid_limit = 0.0
        """Highest power from the grid in W."""
        self._wishes: dict[str, Settings] = {}
        self._limits: dict[str, PointLimit] = {}
        self._active: dict[str, Settings] = {}
        """What the controller has now, including what was written after an update."""
        self._surplus: deque[tuple[float, float]] = deque()
        """Power that the house did not need, with the time."""
        self._house_power: float | None = None
        self._grid_power_at: float | None = None
        self._is_sensor_lost = False

    @property
    def is_enabled(self) -> bool:
        """Return whether the settings of the charger are decided here."""
        return self.is_grid_limited or self.mode is not ChargingMode.FAST

    async def async_load(self) -> None:
        """Load the wishes from before Home Assistant stopped."""
        if stored := await self._store.async_load():
            self._wishes = {uid: Settings(**values) for uid, values in stored.items()}

    async def async_release(self, points: Mapping[str, ChargingPoint]) -> None:
        """Give the controller the wishes of the user, and forget them."""
        self._limits.clear()
        self._surplus.clear()
        for uid, point in points.items():
            if uid in self._wishes:
                await self._async_write(point, self._wishes[uid])
        self._wishes.clear()
        await self._store.async_remove()

    def set_mode(self, mode: ChargingMode) -> None:
        """Change the mode, and apply it without the usual delays."""
        self.mode = mode
        for limit in self._limits.values():
            limit.is_paused = False
            limit.is_new = True
            limit.low_since = limit.room_since = None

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

        for uid, point in points.items():
            self._active[uid] = Settings.from_status(point.status)
        self._measure(points, now)
        sharing = max(1, sum(self._needs_power(point) for point in points.values()))
        for uid, point in points.items():
            limit = self._limits.get(uid)
            if limit is None:
                # Continue with the active current, and lower it right away if needed.
                active = point.status
                limit = self._limits[uid] = PointLimit(
                    current=min(max(active.max_current, MIN_CURRENT), MAX_CURRENT),
                    # It was paused before Home Assistant restarted.
                    is_paused=self.wish(point).charging_release
                    and not active.charging_release,
                )
            target, pause_delay = self._target(point, limit, sharing)
            if limit.is_new and self._house_power is not None:
                limit.is_new = False
                if self.mode is ChargingMode.SOLAR and target < MIN_CURRENT:
                    # Do not start with power from the grid.
                    pause_delay = 0
            limit.update(min(target, MAX_CURRENT), now, pause_delay)
            try:
                await self._async_write(point, self._allowed(point))
            except CharxRequestError as err:
                LOGGER.debug("Limiting charging point %s failed: %s", point.number, err)

    def _target(
        self, point: ChargingPoint, limit: PointLimit, sharing: int
    ) -> tuple[int, float]:
        """Return the current that fits, and how long to wait before a pause."""
        if self._is_sensor_lost:
            # Nobody knows whether the sun shines.
            is_solar = self.mode is ChargingMode.SOLAR
            return 0 if is_solar else MIN_CURRENT, SOLAR_PAUSE_DELAY
        if self._house_power is None:
            return limit.current, SOLAR_PAUSE_DELAY

        if _is_charging(point):
            limit.power_per_ampere = _power_per_ampere(point)
        share = sharing * (limit.power_per_ampere or _power_per_ampere(point))
        target = MAX_CURRENT
        if self.mode is not ChargingMode.FAST:
            # Ignores readings from just before the current changed.
            surplus = median(power for _, power in self._surplus)
            target = int(surplus / share)
            if self.mode is ChargingMode.MINIMUM_SOLAR:
                target = max(target, MIN_CURRENT)
        if self.is_grid_limited:
            fits = int((self.grid_limit - self._house_power) / share)
            if fits < MIN_CURRENT:
                return fits, PAUSE_DELAY
            target = min(target, fits)
        return target, SOLAR_PAUSE_DELAY

    def _measure(self, points: Mapping[str, ChargingPoint], now: float) -> None:
        """Calculate the power that the house uses without the chargers."""
        grid = self._read_sensor(self._import_sensor)
        if grid is not None and self._export_sensor is not None:
            export = self._read_sensor(self._export_sensor)
            grid = None if export is None else grid - export
        if grid is None:
            self._house_power = None
            if self._grid_power_at is None:
                self._grid_power_at = now
            if now - self._grid_power_at >= SENSOR_TIMEOUT and not self._is_sensor_lost:
                self._is_sensor_lost = True
                LOGGER.warning("The grid power is unknown, so charging is limited")
            return
        if self._is_sensor_lost:
            LOGGER.info("The grid power is known again")
            self._surplus.clear()
        self._is_sensor_lost = False
        self._grid_power_at = now
        self._house_power = grid - sum(map(_charging_power, points.values()))
        self._surplus.append((now, -self._house_power))
        while now - self._surplus[0][0] > SOLAR_WINDOW:
            self._surplus.popleft()

    def _read_sensor(self, entity_id: str) -> float | None:
        """Return the value of a power sensor in W."""
        if (state := self._hass.states.get(entity_id)) is None:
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
        """Return whether a vehicle is charging, or waiting for the control."""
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
        uid = point.config.uid
        active = self._active.get(uid) or Settings.from_status(point.status)
        if (
            active.max_current != settings.max_current
            and MIN_CURRENT <= settings.max_current <= MAX_CURRENT
        ):
            await self._client.set_max_current(point.number, settings.max_current)
            active = replace(active, max_current=settings.max_current)
            self._active[uid] = active
        if (
            active.charging_release != settings.charging_release
            and point.config.release_mode is ReleaseMode.MODBUS
        ):
            await self._client.set_charging_release(
                point.number, settings.charging_release
            )
            self._active[uid] = replace(
                active, charging_release=settings.charging_release
            )

    async def _async_save(self) -> None:
        await self._store.async_save(
            {uid: asdict(wish) for uid, wish in self._wishes.items()}
        )


def _is_charging(point: ChargingPoint) -> bool:
    return point.status.vehicle_status in ("C2", "D2")


def _charging_power(point: ChargingPoint) -> float:
    """Return the power that a charging point uses in W."""
    status = point.status
    if point.config.has_energy_meter:
        return max(0.0, status.active_power)
    if not _is_charging(point):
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
