"""Divide the power of a building between the charging points of all controllers."""

from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from math import ceil, inf, isfinite
from statistics import median
from typing import Any, Final

from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, UnitOfPower
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey
from homeassistant.util.unit_conversion import PowerConverter

from .allocation import ChargingMode, Request, divide
from .charx import (
    MAX_CURRENT,
    MIN_CURRENT,
    ChargingPoint,
    CharxClient,
    CharxRequestError,
    ReleaseMode,
)
from .const import DOMAIN, LOAD_MANAGEMENT, LOGGER
from .restore import Settings

STORAGE_VERSION: Final = 1
NOMINAL_VOLTAGE: Final = 230.0

# The meter of the building and those of the chargers are never read at the same
# moment, so only react quickly when the current has to go down.
RAISE_DELAY: Final = 30.0
PAUSE_DELAY: Final = 60.0
# For a cloud, or a vehicle with priority that may not need everything it can get.
# Until then the total does not exceed the limit.
SLOW_PAUSE_DELAY: Final = 180.0
SOLAR_WINDOW: Final = 30.0
# Starting and stopping often wears out the contactor, and some vehicles give up.
RESUME_DELAY: Final = 300.0
SENSOR_TIMEOUT: Final = 60.0
# A current below the minimum withdraws the charging release in every release mode.
PAUSED: Final = 0

# A vehicle that uses less than it may for this long does not need the rest.
UNUSED_DELAY: Final = 30.0
UNUSED_CURRENT: Final = 1.5
SPARE_CURRENT: Final = 2


@dataclass(kw_only=True)
class PointLimit:
    """What the load management allows a charging point to do."""

    current: int = MIN_CURRENT
    is_paused: bool = False
    is_new: bool = True
    """Whether it still has to be compared with the available power."""
    raise_to: int = 0
    raise_since: float | None = None
    low_since: float | None = None
    room_since: float | None = None
    unused_since: float | None = None
    power_per_ampere: float | None = None
    """Measured while a vehicle was charging, which shows how many phases it uses."""

    def reset(self) -> None:
        """Apply a choice of the user without the usual delays."""
        self.is_paused = False
        self.is_new = True
        self.low_since = self.room_since = None

    def lift(self) -> None:
        """Allow everything."""
        self.reset()
        self.current = MAX_CURRENT
        self.raise_since = None

    def update_pause(self, has_room: bool, now: float, delay: float) -> None:
        """Pause when there is not enough for the minimum current, or continue."""
        if has_room:
            self.low_since = None
            if self.room_since is None:
                self.room_since = now
            if now - self.room_since >= RESUME_DELAY:
                self.is_paused = False
        else:
            self.room_since = None
            if self.low_since is None:
                self.low_since = now
            if now - self.low_since >= delay:
                self.is_paused = True

    def update_current(self, target: int, now: float) -> None:
        """Lower the current right away, or raise it when there is room for a while."""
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


class LoadManager:
    """Divide the power that the rest of the building leaves over.

    Every charging point gets the lowest of what fits and what the user wants. The
    wishes of the user are kept here, because the registers of the controller can
    only hold one value.

    Each coordinator reports its own charging points, and only those are written
    then. The plan is always made for all of them.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the load management."""
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{LOAD_MANAGEMENT}"
        )
        self._import_sensor: str = ""
        self._export_sensor: str | None = None
        self.is_grid_limited = False
        self.grid_limit = 0.0
        """Highest power from the grid in W."""
        self.reserve = 0.0
        """Part of the limit in W that the chargers do not use."""
        self.can_pause_ocpp = False
        """Whether vehicles may be paused when something else releases them."""

        self._wishes: dict[str, Settings] = {}
        self._modes: dict[str, ChargingMode] = {}
        self._priority: dict[str, bool] = {}
        """Charging points that go first, and if their vehicle has been there."""

        self._controllers: dict[str, Mapping[str, ChargingPoint]] = {}
        """Charging points of every controller that can be reached."""
        self._limits: dict[str, PointLimit] = {}
        self._active: dict[str, Settings] = {}
        """What the controller has now, including what was written after an update."""
        self._surplus: deque[tuple[float, float]] = deque()
        """Power that is left for solar charging, with the time."""
        self._other_power: float | None = None
        """What the building uses without the chargers."""
        self._grid_power_at: float | None = None
        self._is_sensor_lost = False
        self._listeners: set[CALLBACK_TYPE] = set()

    # --- Settings -------------------------------------------------------------

    @callback
    def set_sensors(self, import_sensor: str, export_sensor: str | None) -> None:
        """Choose where the power from the grid is measured."""
        self._import_sensor = import_sensor
        self._export_sensor = export_sensor
        self._surplus.clear()

    async def async_load(self) -> None:
        """Load what the user chose before Home Assistant stopped."""
        if not (stored := await self._store.async_load()):
            return
        self._wishes = {
            uid: Settings(**values) for uid, values in stored["wishes"].items()
        }
        self._modes = {uid: ChargingMode(m) for uid, m in stored["modes"].items()}
        self._priority = stored["priority"]

    async def async_remove(self) -> None:
        """Forget everything."""
        await self._store.async_remove()

    async def _async_save(self) -> None:
        await self._store.async_save(
            {
                "wishes": {uid: asdict(wish) for uid, wish in self._wishes.items()},
                "modes": dict(self._modes),
                "priority": dict(self._priority),
            }
        )

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call the listener after every change."""
        self._listeners.add(listener)

        @callback
        def _async_remove() -> None:
            self._listeners.discard(listener)

        return _async_remove

    @callback
    def async_update_listeners(self) -> None:
        """Tell the entities that something changed."""
        for listener in list(self._listeners):
            listener()

    # --- Charging points ------------------------------------------------------

    def mode(self, uid: str) -> ChargingMode:
        """Return where the power for a charging point may come from."""
        return self._modes.get(uid, ChargingMode.FAST)

    async def async_set_mode(self, uid: str, mode: ChargingMode) -> None:
        """Choose where the power for a charging point may come from."""
        self._modes[uid] = mode
        # Other vehicles may use the sun from now on.
        self._surplus.clear()
        if (limit := self._limits.get(uid)) is not None:
            limit.reset()
        await self._async_save()

    def has_priority(self, uid: str) -> bool:
        """Return whether a charging point gets power before the others."""
        return uid in self._priority

    async def async_set_priority(self, uid: str, has_priority: bool) -> None:
        """Let a charging point go first, until its vehicle leaves."""
        if has_priority:
            self._priority.setdefault(uid, False)
            if (limit := self._limits.get(uid)) is not None:
                limit.reset()
        else:
            self._priority.pop(uid, None)
        await self._async_save()

    def wish(self, point: ChargingPoint) -> Settings:
        """Return what the user wants."""
        wish = self._wishes.get(point.config.uid)
        if wish is None:
            return Settings.from_status(point.status)
        if not _is_released_here(point):
            # Something else decides about charging.
            return replace(wish, charging_release=point.status.charging_release)
        return wish

    async def async_set_wish(
        self, client: CharxClient, point: ChargingPoint, **changes: Any
    ) -> None:
        """Change what the user wants, and do as much of it as possible."""
        self._wishes[point.config.uid] = replace(self.wish(point), **changes)
        await self._async_save()
        await self._async_write(client, point, self._allowed(point))

    def is_limited(self, point: ChargingPoint) -> bool:
        """Return whether the vehicle gets less than the user wants."""
        limit = self._limits.get(point.config.uid)
        if limit is None:
            return False
        wanted = min(self.wish(point).max_current, _highest_current(point))
        return limit.is_paused or limit.current < wanted

    # --- Totals ---------------------------------------------------------------

    @property
    def available_power(self) -> float | None:
        """Return the power in W that all chargers together may use."""
        if not self.is_grid_limited or self._other_power is None:
            return None
        return max(0.0, self.grid_limit - self.reserve - self._other_power)

    @property
    def charging_power(self) -> float:
        """Return the power in W that all chargers use."""
        return sum(map(_charging_power, self._points().values()))

    def _points(self) -> dict[str, ChargingPoint]:
        """Return all charging points.

        One that is visible through two controllers is only counted once.
        """
        points: dict[str, ChargingPoint] = {}
        for controller in self._controllers.values():
            points = {**controller, **points}
        return points

    def diagnostics(self) -> dict[str, Any]:
        """Return the plan, without anything that identifies a charging point."""
        return {
            "is_sensor_lost": self._is_sensor_lost,
            "other_power": self._other_power,
            "available_power": self.available_power,
            "charging_power": self.charging_power,
            "controllers": [
                [
                    {
                        "number": point.number,
                        "mode": self.mode(uid),
                        "has_priority": self.has_priority(uid),
                        "wish": asdict(self.wish(point)),
                        "limit": asdict(limit)
                        if (limit := self._limits.get(uid))
                        else None,
                    }
                    for uid, point in points.items()
                ]
                for points in self._controllers.values()
            ],
        }

    # --- Control --------------------------------------------------------------

    @callback
    def async_mark_unreachable(self, controller: str) -> None:
        """Count the vehicles of a controller as other use of the building."""
        self._controllers.pop(controller, None)

    async def async_process(
        self,
        controller: str,
        client: CharxClient,
        points: Mapping[str, ChargingPoint],
        now: float,
    ) -> None:
        """Adjust the charging points of a controller to the power that is used."""
        self._controllers[controller] = points
        is_changed = False
        for uid, point in points.items():
            self._active[uid] = Settings.from_status(point.status)
            if uid not in self._wishes:
                self._wishes[uid] = _first_wish(point)
                is_changed = True
            is_changed |= self._update_priority(uid, point)
        if is_changed:
            await self._async_save()

        self._plan(now)
        for uid, point in points.items():
            try:
                await self._async_write(client, point, self._allowed(point))
            except CharxRequestError as err:
                LOGGER.debug("Limiting charging point %s failed: %s", uid, err)
        self.async_update_listeners()

    async def async_release(
        self, controller: str, client: CharxClient, points: Mapping[str, ChargingPoint]
    ) -> None:
        """Give a controller the wishes of the user, and forget them."""
        self.async_mark_unreachable(controller)
        for uid, point in points.items():
            if uid not in self._wishes:
                continue
            await self._async_write(client, point, self.wish(point))
            del self._wishes[uid]
            self._limits.pop(uid, None)
        await self._async_save()

    def _update_priority(self, uid: str, point: ChargingPoint) -> bool:
        """End the priority when the vehicle leaves, and return if this changed."""
        if uid not in self._priority:
            return False
        is_connected = point.status.vehicle_status[0] in "BCD"
        if is_connected and not self._priority[uid]:
            self._priority[uid] = True
            return True
        if point.status.vehicle_status[0] == "A" and self._priority[uid]:
            del self._priority[uid]
            return True
        return False

    def _plan(self, now: float) -> None:
        """Decide what every charging point may use."""
        points = self._points()
        self._measure(points, now)
        for uid, point in points.items():
            if uid not in self._limits:
                # Continue with the active current, and lower it right away if needed.
                active = point.status
                self._limits[uid] = PointLimit(
                    current=min(max(active.max_current, MIN_CURRENT), MAX_CURRENT),
                    # It was paused before Home Assistant restarted.
                    is_paused=self.wish(point).charging_release
                    and not active.charging_release
                    if _is_released_here(point)
                    else self.can_pause_ocpp and active.max_current < MIN_CURRENT,
                )
            if _is_charging(point):
                self._limits[uid].power_per_ampere = _power_per_ampere(point)

        limited = {uid: p for uid, p in points.items() if self._is_restricted(uid)}
        for uid in points.keys() - limited.keys():
            self._limits[uid].lift()
        if self._is_sensor_lost:
            for uid in limited:
                # Nobody knows whether the sun shines.
                has_room = self.mode(uid) is not ChargingMode.SOLAR
                self._limits[uid].update_pause(has_room, now, SLOW_PAUSE_DELAY)
                self._limits[uid].update_current(MIN_CURRENT, now)
        elif self._other_power is not None:
            self._divide(points, limited, now)

    def _is_restricted(self, uid: str) -> bool:
        return self.is_grid_limited or self.mode(uid) is not ChargingMode.FAST

    def _divide(
        self,
        points: Mapping[str, ChargingPoint],
        limited: Mapping[str, ChargingPoint],
        now: float,
    ) -> None:
        """Divide the power between the vehicles that need it."""
        grid = inf
        if self.is_grid_limited:
            assert self._other_power is not None
            grid = self.grid_limit - self.reserve - self._other_power
        # Ignores readings from just before the current changed.
        surplus = median(power for _, power in self._surplus)

        # The vehicle that arrived first is served first.
        waiting = sorted(
            (point for point in limited.values() if self._needs_power(point)),
            key=lambda point: -point.status.connected_time,
        )
        requests = [self._request(point, now) for point in waiting]
        fitting = divide(requests, grid, surplus)
        # What would fit without the sun, or without vehicles that go first.
        minimum = [
            replace(r, needed=MIN_CURRENT, wanted=MIN_CURRENT, highest=MIN_CURRENT)
            for r in requests
        ]
        fitting_grid = divide(minimum, grid, inf)

        for uid, point in limited.items():
            limit = self._limits[uid]
            if uid in fitting:
                has_room = fitting[uid] > 0
                delay = SLOW_PAUSE_DELAY if fitting_grid[uid] else PAUSE_DELAY
            else:
                # Would there be room for one more vehicle?
                extra = self._request(point, now)
                has_room = divide([*requests, extra], grid, surplus)[uid] > 0
                delay = PAUSE_DELAY
            if limit.is_new:
                limit.is_new = False
                if self.mode(uid) is ChargingMode.SOLAR and not has_room:
                    # Do not start with power from the grid.
                    delay = 0
            limit.update_pause(has_room, now, delay)
            if uid not in fitting and not _is_released_here(point):
                # Never be in the way when somebody presents a card.
                limit.is_paused = False
                limit.low_since = None

        running = [r for r in requests if not self._is_blocked(points[r.uid])]
        currents = divide(running, grid, surplus, are_running=True)
        for uid in limited:
            # A vehicle that arrives starts slowly, because it was not counted yet.
            self._limits[uid].update_current(currents.get(uid, MIN_CURRENT), now)

    def _request(self, point: ChargingPoint, now: float) -> Request:
        """Return what a vehicle would use if there is enough power."""
        uid = point.config.uid
        limit = self._limits[uid]
        highest = _highest_current(point)
        wanted = min(highest, max(MIN_CURRENT, self.wish(point).max_current))
        needed = wanted

        used = max(current or 0.0 for current in point.status.current)
        allowed = self._active.get(uid, self.wish(point)).max_current
        if (
            _is_charging(point)
            and point.config.has_energy_meter
            and used <= allowed - UNUSED_CURRENT
        ):
            if limit.unused_since is None:
                limit.unused_since = now
            if now - limit.unused_since >= UNUSED_DELAY:
                needed = min(wanted, max(MIN_CURRENT, ceil(used) + SPARE_CURRENT))
        else:
            limit.unused_since = None
        return Request(
            uid=uid,
            power_per_ampere=limit.power_per_ampere or _power_per_ampere(point),
            needed=needed,
            wanted=wanted,
            highest=highest,
            mode=self.mode(uid),
            has_priority=self.has_priority(uid),
        )

    def _measure(self, points: Mapping[str, ChargingPoint], now: float) -> None:
        """Calculate the power that the building uses without the chargers."""
        grid = self._read_sensor(self._import_sensor)
        if grid is not None and self._export_sensor is not None:
            export = self._read_sensor(self._export_sensor)
            grid = None if export is None else grid - export
        if grid is None:
            self._other_power = None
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
        power = {uid: _charging_power(point) for uid, point in points.items()}
        self._other_power = grid - sum(power.values())
        # Vehicles that charge in fast mode use the sun before the others do.
        from_sun = sum(
            value
            for uid, value in power.items()
            if self.mode(uid) is not ChargingMode.FAST
        )
        self._surplus.append((now, from_sun - grid))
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

    def _is_blocked(self, point: ChargingPoint) -> bool:
        """Return whether the vehicle has to wait for power."""
        return self._limits[point.config.uid].is_paused and (
            _is_released_here(point) or self.can_pause_ocpp
        )

    def _needs_power(self, point: ChargingPoint) -> bool:
        """Return whether a vehicle is charging, or waiting for power."""
        status = point.status.vehicle_status
        if not _is_released_here(point):
            # Without a card, a vehicle waits for the backend and not for power.
            return _is_charging(point) or (
                status[0] in "BCD" and self._is_blocked(point)
            )
        return self.wish(point).charging_release and (
            status[0] in "CD" or (status[0] == "B" and self._is_blocked(point))
        )

    def _allowed(self, point: ChargingPoint) -> Settings:
        wish = self.wish(point)
        if (limit := self._limits.get(point.config.uid)) is None:
            return wish
        if not _is_released_here(point) and self._is_blocked(point):
            return replace(wish, max_current=PAUSED)
        return Settings(
            max_current=min(wish.max_current, limit.current),
            charging_release=wish.charging_release and not limit.is_paused,
        )

    async def _async_write(
        self, client: CharxClient, point: ChargingPoint, settings: Settings
    ) -> None:
        """Write what is different. The current goes first."""
        uid = point.config.uid
        active = self._active.get(uid) or Settings.from_status(point.status)
        if active.max_current != settings.max_current:
            if settings.max_current == PAUSED:
                await client.pause(point.number)
            else:
                await client.set_max_current(point.number, settings.max_current)
            active = replace(active, max_current=settings.max_current)
            self._active[uid] = active
        if active.charging_release != settings.charging_release and _is_released_here(
            point
        ):
            await client.set_charging_release(point.number, settings.charging_release)
            self._active[uid] = replace(
                active, charging_release=settings.charging_release
            )


DATA_LOAD_MANAGER: HassKey[LoadManager] = HassKey(f"{DOMAIN}.{LOAD_MANAGEMENT}")


def _first_wish(point: ChargingPoint) -> Settings:
    """Return the settings that are active now, with a current that is allowed."""
    settings = Settings.from_status(point.status)
    if MIN_CURRENT <= settings.max_current <= MAX_CURRENT:
        return settings
    return replace(settings, max_current=_highest_current(point))


def _is_released_here(point: ChargingPoint) -> bool:
    """Return whether Home Assistant decides about charging, and not a backend."""
    return point.config.release_mode is ReleaseMode.MODBUS


def _highest_current(point: ChargingPoint) -> int:
    """Return the highest current that is configured in the charger."""
    configured = point.config.configured_max_current
    return configured if MIN_CURRENT <= configured <= MAX_CURRENT else MAX_CURRENT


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
