"""Config flow for the Phoenix Contact CHARX integration."""

from typing import Any, override

from homeassistant.components.energy.data import async_get_manager
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN, SensorDeviceClass
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PORT, UnitOfElectricCurrent, UnitOfTime
from homeassistant.core import callback
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
import probatio

from .charx import (
    MAX_CURRENT,
    MIN_CURRENT,
    CharxClient,
    CharxConnectionError,
    CharxError,
)
from .charx.const import DEFAULT_PORT, DEFAULT_UNIT_ID
from .const import (
    CONF_CURRENT_LIMIT,
    CONF_GRID_EXPORT_SENSOR,
    CONF_GRID_SENSOR,
    CONF_RESTORE_SETTINGS,
    CONF_UNIT_ID,
    CONF_WATCHDOG_CURRENT,
    CONF_WATCHDOG_ENABLED,
    CONF_WATCHDOG_TIMEOUT,
    DEFAULT_WATCHDOG_CURRENT,
    DEFAULT_WATCHDOG_TIMEOUT,
    DOMAIN,
    LOAD_MANAGEMENT,
    LOGGER,
    MAX_WATCHDOG_TIMEOUT,
    MIN_WATCHDOG_TIMEOUT,
)
from .coordinator import is_load_management


def _integer(minimum: int, maximum: int, unit: str | None = None) -> probatio.All[Any]:
    """Return a validator for a whole number with an input box."""
    config = NumberSelectorConfig(
        min=minimum, max=maximum, step=1, mode=NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return probatio.All(NumberSelector(config), probatio.Coerce(int))


CONNECTION_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST): TextSelector(),
        probatio.Required(CONF_PORT, default=DEFAULT_PORT): _integer(1, 65535),
        probatio.Required(CONF_UNIT_ID, default=DEFAULT_UNIT_ID): _integer(0, 255),
    }
)

POWER_SENSOR = EntitySelector(
    EntitySelectorConfig(domain=SENSOR_DOMAIN, device_class=SensorDeviceClass.POWER)
)

LOAD_MANAGEMENT_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_GRID_SENSOR): POWER_SENSOR,
        probatio.Optional(CONF_GRID_EXPORT_SENSOR): POWER_SENSOR,
    }
)

OPTIONS_SCHEMA = probatio.Schema(
    {
        probatio.Optional(CONF_CURRENT_LIMIT): _integer(
            MIN_CURRENT, MAX_CURRENT, UnitOfElectricCurrent.AMPERE
        ),
        probatio.Required(CONF_RESTORE_SETTINGS, default=False): BooleanSelector(),
        probatio.Required(CONF_WATCHDOG_ENABLED, default=False): BooleanSelector(),
        probatio.Required(
            CONF_WATCHDOG_CURRENT, default=DEFAULT_WATCHDOG_CURRENT
        ): _integer(MIN_CURRENT, MAX_CURRENT, UnitOfElectricCurrent.AMPERE),
        probatio.Required(
            CONF_WATCHDOG_TIMEOUT, default=DEFAULT_WATCHDOG_TIMEOUT
        ): _integer(MIN_WATCHDOG_TIMEOUT, MAX_WATCHDOG_TIMEOUT, UnitOfTime.SECONDS),
    }
)


class CharxConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for a CHARX controller, or for the load management."""

    VERSION = 1

    _discovered: dict[str, Any]
    _title: str

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: ConfigEntry) -> CharxOptionsFlow:
        """Return the options flow."""
        return CharxOptionsFlow()

    @classmethod
    @callback
    @override
    def async_supports_options_flow(cls, config_entry: ConfigEntry) -> bool:
        """Return whether there are options. The load management has entities."""
        return not is_load_management(config_entry)

    async def _async_identify(self, data: dict[str, Any]) -> str | None:
        """Connect to the controller and set the unique ID, or return an error."""
        async with CharxClient(
            data[CONF_HOST], data[CONF_PORT], data[CONF_UNIT_ID]
        ) as client:
            try:
                controller = await client.get_controller()
                points = await client.discover_points(controller.charging_point_count)
            except CharxConnectionError as err:
                LOGGER.debug("Cannot connect to %s: %s", data[CONF_HOST], err)
                return "cannot_connect"
            except CharxError as err:
                LOGGER.debug("Unexpected answer from %s: %s", data[CONF_HOST], err)
                return "not_supported"
            except Exception:
                LOGGER.exception("Unexpected error")
                return "unknown"
        if (mac := controller.mac_eth0 or controller.mac_eth1) is None:
            return "not_supported"
        if not points:
            return "no_charging_points"
        self._title = controller.model
        await self.async_set_unique_id(format_mac(mac), raise_on_progress=False)
        return None

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user choose what to add, if there is a choice."""
        entries = self._async_current_entries(include_ignore=False)
        if user_input is None and entries and not any(map(is_load_management, entries)):
            return self.async_show_menu(
                step_id="user", menu_options=["controller", LOAD_MANAGEMENT]
            )
        return await self.async_step_controller(user_input)

    async def async_step_controller(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user enter the address of the controller."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input[CONF_HOST] = user_input[CONF_HOST].strip()
            if error := await self._async_identify(user_input):
                errors["base"] = error
            else:
                self._abort_if_unique_id_configured(
                    updates={CONF_HOST: user_input[CONF_HOST]}
                )
                return self.async_create_entry(title=self._title, data=user_input)

        return self.async_show_form(
            step_id="controller",
            data_schema=self.add_suggested_values_to_schema(
                CONNECTION_SCHEMA, user_input
            ),
            errors=errors,
        )

    async def async_step_load_management(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user choose the sensors for the load management."""
        await self.async_set_unique_id(LOAD_MANAGEMENT)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            return self.async_create_entry(title="Load management", data=user_input)
        return self.async_show_form(
            step_id=LOAD_MANAGEMENT,
            data_schema=self.add_suggested_values_to_schema(
                LOAD_MANAGEMENT_SCHEMA, await self._async_suggested_sensor()
            ),
        )

    async def _async_suggested_sensor(self) -> dict[str, Any]:
        """Return the grid sensor of the Energy dashboard."""
        if "energy" not in self.hass.config.components:
            return {}
        energy = (await async_get_manager(self.hass)).data
        for source in energy["energy_sources"] if energy else ():
            sensor = source.get("stat_rate")
            if source["type"] == "grid" and sensor and self.hass.states.get(sensor):
                return {CONF_GRID_SENSOR: sensor}
        return {}

    async def async_step_reconfigure_load_management(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user change the sensors of the load management."""
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            settings = {
                key: value
                for key, value in entry.data.items()
                if key not in (CONF_GRID_SENSOR, CONF_GRID_EXPORT_SENSOR)
            }
            return self.async_update_reload_and_abort(
                entry, data={**settings, **user_input}
            )
        return self.async_show_form(
            step_id="reconfigure_load_management",
            data_schema=self.add_suggested_values_to_schema(
                LOAD_MANAGEMENT_SCHEMA, entry.data
            ),
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user change the address of the controller."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        if is_load_management(entry):
            return await self.async_step_reconfigure_load_management()
        if user_input is not None:
            user_input[CONF_HOST] = user_input[CONF_HOST].strip()
            if error := await self._async_identify(user_input):
                errors["base"] = error
            else:
                self._abort_if_unique_id_mismatch(reason="another_device")
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                CONNECTION_SCHEMA, user_input or entry.data
            ),
            errors=errors,
        )

    @override
    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Handle a Phoenix Contact device that joined the network.

        Phoenix Contact makes many other network devices, so only continue when
        this one answers like a CHARX controller.
        """
        self._async_abort_entries_match({CONF_HOST: discovery_info.ip})
        self._discovered = {
            CONF_HOST: discovery_info.ip,
            CONF_PORT: DEFAULT_PORT,
            CONF_UNIT_ID: DEFAULT_UNIT_ID,
        }
        if error := await self._async_identify(self._discovered):
            return self.async_abort(reason=error)
        self._abort_if_unique_id_configured(updates={CONF_HOST: discovery_info.ip})
        self.context["title_placeholders"] = {"name": self._title}
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask the user to add the discovered controller."""
        if user_input is not None:
            return self.async_create_entry(title=self._title, data=self._discovered)
        self._set_confirm_only()
        return self.async_show_form(
            step_id="discovery_confirm",
            description_placeholders={
                "name": self._title,
                "host": self._discovered[CONF_HOST],
            },
        )


class CharxOptionsFlow(OptionsFlowWithReload):
    """Handle the options of a CHARX controller."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user change the options."""
        errors: dict[str, str] = {}
        if user_input is not None:
            limit = user_input.get(CONF_CURRENT_LIMIT, MAX_CURRENT)
            if user_input[CONF_WATCHDOG_CURRENT] <= limit:
                return self.async_create_entry(data=user_input)
            errors[CONF_WATCHDOG_CURRENT] = "above_current_limit"

        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, user_input or self.config_entry.options
            ),
            errors=errors,
        )
