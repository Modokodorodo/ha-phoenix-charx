"""Data update coordinator for the Phoenix Contact CHARX integration."""

from dataclasses import dataclass, replace
from math import inf
from time import monotonic
from typing import Any, TypeIs, override

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .charx import (
    MAX_CURRENT,
    WATCHDOG_DISABLED,
    ChargerError,
    ChargingPoint,
    ChargingPointConfig,
    ChargingPointStatus,
    CharxClient,
    CharxConnectionError,
    CharxError,
    CharxRequestError,
    Controller,
    get_point_names,
)
from .const import (
    CONF_CURRENT_LIMIT,
    CONF_RESTORE_SETTINGS,
    CONF_REVERSED_METERS,
    CONF_WATCHDOG_CURRENT,
    CONF_WATCHDOG_ENABLED,
    CONF_WATCHDOG_TIMEOUT,
    CONFIG_REFRESH_INTERVAL,
    DEFAULT_WATCHDOG_CURRENT,
    DEFAULT_WATCHDOG_TIMEOUT,
    DOMAIN,
    ISSUE_MISSING_CHARGING_POINTS,
    LOAD_MANAGEMENT,
    LOGGER,
    MANUFACTURER,
    SCAN_INTERVAL,
    WATCHDOG_RESTARTS_PER_INTERVAL,
)
from .load_management import DATA_LOAD_MANAGER, LoadManager
from .restore import SettingsKeeper, settings_store

try:
    # Added in Home Assistant 2026.12: logs an unreachable device at info level.
    from homeassistant.helpers.update_coordinator import UpdateFailedUnreachable
except ImportError:  # pragma: no cover
    UpdateFailedUnreachable = UpdateFailed  # type: ignore[misc, assignment]

type CharxConfigEntry = ConfigEntry[CharxCoordinator]
type LoadManagementConfigEntry = ConfigEntry[LoadManager]
type AnyConfigEntry = CharxConfigEntry | LoadManagementConfigEntry


def is_load_management(entry: ConfigEntry[Any]) -> TypeIs[LoadManagementConfigEntry]:
    """Return whether this is the load management, instead of a controller."""
    return entry.unique_id == LOAD_MANAGEMENT


@dataclass(frozen=True, kw_only=True)
class CharxData:
    """Everything that was read from the controller in one update."""

    controller: Controller
    points: dict[str, ChargingPoint]
    """Charging points that answered, by UID."""


class CharxCoordinator(DataUpdateCoordinator[CharxData]):
    """Poll the controller, and keep its watchdog from expiring."""

    config_entry: CharxConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: CharxConfigEntry, client: CharxClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=SCAN_INTERVAL,
        )
        self.client = client
        self.controller_device_id: str
        self.main_uid: str | None = None
        """UID of the charging point that is built into the controller."""
        self._configs: dict[int, ChargingPointConfig] = {}
        self._configs_read_at = 0.0
        self._expected_points: int | None = None
        self._last_energy: dict[str, int] = {}
        self.reversed_meters: set[str] = set(entry.data.get(CONF_REVERSED_METERS, ()))
        """UIDs of charging points with a meter that measures in reverse."""
        self._software_version: str | None = None
        self.point_names: dict[str, str] = {}
        """Names of the charging points in the dashboard of the controller, by UID."""
        self._can_read_names = True
        self._device_name: str | None = None
        self._watchdog_restarted_at: float | None = None

        options = entry.options
        self.current_limit: int = options.get(CONF_CURRENT_LIMIT, MAX_CURRENT)
        self.watchdog_enabled: bool = options.get(CONF_WATCHDOG_ENABLED, False)
        self._watchdog_timeout: int = options.get(
            CONF_WATCHDOG_TIMEOUT, DEFAULT_WATCHDOG_TIMEOUT
        )
        self._watchdog_current: int = options.get(
            CONF_WATCHDOG_CURRENT, DEFAULT_WATCHDOG_CURRENT
        )
        self._settings_store = settings_store(hass, entry.entry_id)
        self.settings_keeper: SettingsKeeper | None = None
        if options.get(CONF_RESTORE_SETTINGS, False):
            self.settings_keeper = SettingsKeeper(
                self._settings_store, client, self.current_limit
            )
        self.load_manager: LoadManager | None = hass.data.get(DATA_LOAD_MANAGER)
        """Decides about the settings of all chargers, if the user added it."""

    @override
    async def _async_setup(self) -> None:
        """Load the settings to restore."""
        if self.settings_keeper is None:
            # Never restore old values when the option is turned on again.
            await self._settings_store.async_remove()
        else:
            await self.settings_keeper.async_load()

    @override
    async def _async_update_data(self) -> CharxData:
        """Read the controller and all charging points."""
        try:
            return await self._async_read_all()
        except UpdateFailed:
            if self.settings_keeper is not None:
                self.settings_keeper.mark_unreachable()
            if self.load_manager is not None:
                self.load_manager.async_mark_unreachable(self.config_entry.entry_id)
            raise

    async def _async_read_all(self) -> CharxData:
        try:
            controller = await self.client.get_controller()
            if await self._async_update_configs(controller.charging_point_count):
                await self._async_update_names()
            points = await self._async_read_points()
            if self.load_manager is not None:
                # Also puts back settings that were lost.
                await self.load_manager.async_process(
                    self.config_entry.entry_id, self.client, points, monotonic()
                )
            elif self.settings_keeper is not None:
                await self.settings_keeper.async_process(points)
            if self.watchdog_enabled:
                await self._async_restart_watchdog(points)
        except CharxConnectionError as err:
            raise UpdateFailedUnreachable(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"host": self.client.host},
            ) from err
        except CharxError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="invalid_response",
                translation_placeholders={"error": str(err)},
            ) from err

        if not points:
            # Happens while the Modbus server of the controller is starting.
            self._expected_points = None
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="no_charging_points"
            )

        if (
            controller.software_version != self._software_version
            or self._controller_name(controller) != self._device_name
        ):
            self._async_register_controller(controller)
        if not self.reversed_meters.isdisjoint(points):
            # The controller adds up the uncorrected values.
            total = sum(point.status.active_power for point in points.values())
            controller = replace(controller, total_power=total)
        return CharxData(controller=controller, points=points)

    async def _async_update_configs(self, expected: int) -> bool:
        """Look for charging points, or refresh the settings of the known ones.

        Return whether the settings were read.
        """
        if expected != self._expected_points:
            self._configs = await self.client.discover_points(expected)
            self._expected_points = expected
            self._async_update_issue(expected)
            if self.main_uid is None:
                # Other SEC-3xxx controllers in the network also have position 1,
                # but the one that answers comes first.
                self.main_uid = next(
                    (
                        c.uid
                        for c in self._configs.values()
                        if c.backplane_position == 1
                    ),
                    None,
                )
        elif monotonic() - self._configs_read_at >= CONFIG_REFRESH_INTERVAL:
            for number, known in list(self._configs.items()):
                config = await self.client.get_point_config(number)
                if config.uid != known.uid:
                    # The start registers were changed: look again next time.
                    self._expected_points = None
                    return False
                self._configs[number] = config
        else:
            return False
        self._configs_read_at = monotonic()
        return True

    async def _async_update_names(self) -> None:
        """Read the names that the charging points have in the dashboard.

        They make the chargers easier to recognize, but are not needed: anything
        that goes wrong only means that the devices keep the names they have.
        """
        if not self._can_read_names:
            return
        try:
            names = await get_point_names(
                async_get_clientsession(self.hass), self.client.host
            )
        except CharxRequestError as err:
            # Newer firmware wants a login. Do not ask again until a reload.
            LOGGER.debug("The controller does not tell the names: %s", err)
            self._can_read_names = False
            return
        except CharxError as err:
            LOGGER.debug("Could not read the names: %s", err)
            return
        if names == self.point_names:
            return
        self.point_names = names
        self._async_rename_points()

    @callback
    def _async_rename_points(self) -> None:
        """Give the devices of charging points their name from the dashboard.

        A name that the user gave in Home Assistant still comes first.
        """
        registry = dr.async_get(self.hass)
        for device in dr.async_entries_for_config_entry(
            registry, self.config_entry.entry_id
        ):
            for domain, identifier in device.identifiers:
                prefix = f"{self.config_entry.unique_id}_"
                if domain != DOMAIN or not identifier.startswith(prefix):
                    continue
                name = self.point_names.get(identifier.removeprefix(prefix))
                if name and device.name != name:
                    registry.async_update_device(device.id, name=name)

    def _controller_name(self, controller: Controller) -> str:
        """Return the name of the charger that the controller is part of."""
        if self.main_uid is not None and (name := self.point_names.get(self.main_uid)):
            return name
        return controller.model

    async def _async_read_points(self) -> dict[str, ChargingPoint]:
        """Read the live values of all charging points."""
        points: dict[str, ChargingPoint] = {}
        for number, config in self._configs.items():
            status = await self.client.get_point_status(number)
            if not status.is_valid:
                # The settings may not be complete either: read them again.
                self._configs_read_at = -inf
                continue
            if config.uid in self.reversed_meters:
                status = status.with_reversed_meter()
            points[config.uid] = ChargingPoint(
                number=number,
                config=config,
                status=self._check_energy(config.uid, status),
            )
        return points

    def _check_energy(
        self, uid: str, status: ChargingPointStatus
    ) -> ChargingPointStatus:
        """Drop meter readings that would corrupt the energy statistics.

        A reading of zero from a meter that was counting before would be recorded
        as a meter that was replaced, and its full reading would be added again
        as soon as it returns.
        """
        if ChargerError.ENERGY_METER_COMMUNICATION in status.errors or (
            not status.energy and self._last_energy.get(uid)
        ):
            return replace(status, energy=None)
        if status.energy is not None:
            self._last_energy[uid] = status.energy
        return status

    async def _async_restart_watchdog(self, points: dict[str, ChargingPoint]) -> None:
        """Tell the controller that Home Assistant is still there."""
        now = monotonic()
        is_running = all(
            0 < point.status.watchdog_timeout < WATCHDOG_DISABLED
            for point in points.values()
        )
        if (
            is_running
            and self._watchdog_restarted_at is not None
            and now - self._watchdog_restarted_at
            < self._watchdog_timeout / WATCHDOG_RESTARTS_PER_INTERVAL
        ):
            return
        for point in points.values():
            if point.status.watchdog_current != self._watchdog_current:
                await self.client.set_watchdog_current(
                    point.number, self._watchdog_current
                )
            await self.client.restart_watchdog(point.number, self._watchdog_timeout)
        self._watchdog_restarted_at = now

    async def async_disable_watchdog(self) -> None:
        """Switch the watchdog off, because nobody will restart it anymore."""
        for number in self._configs:
            try:
                await self.client.disable_watchdog(number)
            except CharxError as err:
                LOGGER.warning(
                    "Could not switch off the watchdog of charging point %s: %s",
                    number,
                    err,
                )

    async def async_set_meter_reversed(self, uid: str, is_reversed: bool) -> None:
        """Correct the values of a meter from now on, or stop doing that."""
        if is_reversed:
            self.reversed_meters.add(uid)
        else:
            self.reversed_meters.discard(uid)
        self._async_store(CONF_REVERSED_METERS, sorted(self.reversed_meters))
        await self.async_refresh()

    @callback
    def _async_store(self, key: str, value: Any) -> None:
        """Keep a setting that is changed with an entity."""
        self.hass.config_entries.async_update_entry(
            self.config_entry, data={**self.config_entry.data, key: value}
        )

    @callback
    def async_set_status(self, uid: str, **changes: Any) -> None:
        """Show a value that was just written, without waiting for an update."""
        if (point := self.data.points.get(uid)) is None:
            return
        point = replace(point, status=replace(point.status, **changes))
        self.data.points[uid] = point
        if self.settings_keeper is not None and self.load_manager is None:
            self.settings_keeper.remember(uid, point.status)
        self.async_update_listeners()

    @callback
    def _async_register_controller(self, controller: Controller) -> None:
        """Create or update the device of the controller."""
        assert self.config_entry.unique_id is not None
        device = dr.async_get(self.hass).async_get_or_create(
            config_entry_id=self.config_entry.entry_id,
            configuration_url=f"http://{self.client.host}",
            connections={
                (dr.CONNECTION_NETWORK_MAC, mac)
                for mac in (controller.mac_eth0, controller.mac_eth1)
                if mac
            },
            identifiers={(DOMAIN, self.config_entry.unique_id)},
            manufacturer=MANUFACTURER,
            model=controller.model,
            name=self._controller_name(controller),
            sw_version=controller.software_version,
        )
        self.controller_device_id = device.id
        self._software_version = controller.software_version
        self._device_name = device.name

    @callback
    def _async_update_issue(self, expected: int) -> None:
        """Tell the user when charging points cannot be reached over Modbus."""
        issue_id = f"{ISSUE_MISSING_CHARGING_POINTS}_{self.config_entry.entry_id}"
        if not 0 < len(self._configs) < expected:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_MISSING_CHARGING_POINTS,
            translation_placeholders={
                "name": self.config_entry.title,
                "expected": str(expected),
                "found": str(len(self._configs)),
            },
        )
