"""Sensors for the Phoenix Contact CHARX integration."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, override

from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfApparentPower,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfReactivePower,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from .charx import ChargerError, ChargingPoint, Controller, ReleaseMode
from .coordinator import AnyConfigEntry, CharxCoordinator, is_load_management
from .entity import (
    CharxControllerEntity,
    CharxPointEntity,
    CharxPointEntityDescription,
    LoadManagementEntity,
    async_setup_point_entities,
)
from .load_management import LoadManager

PARALLEL_UPDATES = 0

# IEC 61851-1: the letter is the state of the vehicle, and 2 means that the
# charging point offers current.
CHARGING_STATUS: Final = {
    "A1": "not_connected",
    "A2": "not_connected",
    "B1": "waiting_for_release",
    "B2": "waiting_for_vehicle",
    "C1": "paused_by_charger",
    "C2": "charging",
    "D1": "paused_by_charger",
    "D2": "charging",
    "E0": "error",
    "F0": "out_of_service",
    "IN": "initializing",
}

# Not errors, but the charger doing its job.
NOTICES: Final = (
    ChargerError.TEMPERATURE_DERATING | ChargerError.PAUSED_BY_LOAD_MANAGEMENT
)


def error_names(errors: ChargerError) -> list[str]:
    """Return the names of the active errors, the ones that matter most first."""
    names = [error.name.lower() for error in errors & ~NOTICES if error.name]
    names += [error.name.lower() for error in errors & NOTICES if error.name]
    return names or (["other"] if errors else [])


def _has_meter(point: ChargingPoint) -> bool:
    return point.config.has_energy_meter


def _has_phase(phase: int) -> Callable[[ChargingPoint], bool]:
    """Only show L2 and L3 once they carry a voltage."""
    return lambda point: (
        _has_meter(point)
        and (
            phase == 0
            or bool(point.status.voltage[phase])
            or bool(point.status.current[phase])
        )
    )


@dataclass(frozen=True, kw_only=True)
class CharxPointSensorDescription(CharxPointEntityDescription, SensorEntityDescription):
    """Describe a sensor of a charging point."""

    value_fn: Callable[[ChargingPoint], StateType]
    attributes_fn: Callable[[ChargingPoint], Mapping[str, Any]] | None = None


@dataclass(frozen=True, kw_only=True)
class LoadManagementSensorDescription(SensorEntityDescription):
    """Describe a sensor of the load management."""

    value_fn: Callable[[LoadManager], StateType]


@dataclass(frozen=True, kw_only=True)
class CharxControllerSensorDescription(SensorEntityDescription):
    """Describe a sensor of the controller."""

    value_fn: Callable[[Controller], StateType]


def _phase_sensors(phase: int) -> tuple[CharxPointSensorDescription, ...]:
    name = f"l{phase + 1}"
    return (
        CharxPointSensorDescription(
            key=f"current_{name}",
            translation_key=f"current_{name}",
            device_class=SensorDeviceClass.CURRENT,
            native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=1,
            exists_fn=_has_phase(phase),
            keep_registered=True,
            value_fn=lambda point: point.status.current[phase],
        ),
        CharxPointSensorDescription(
            key=f"voltage_{name}",
            translation_key=f"voltage_{name}",
            device_class=SensorDeviceClass.VOLTAGE,
            entity_category=EntityCategory.DIAGNOSTIC,
            native_unit_of_measurement=UnitOfElectricPotential.VOLT,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=0,
            exists_fn=_has_phase(phase),
            keep_registered=True,
            value_fn=lambda point: point.status.voltage[phase],
        ),
    )


POINT_SENSORS: Final = (
    CharxPointSensorDescription(
        key="status",
        translation_key="status",
        device_class=SensorDeviceClass.ENUM,
        options=list(dict.fromkeys(CHARGING_STATUS.values())),
        value_fn=lambda point: CHARGING_STATUS.get(point.status.vehicle_status),
    ),
    CharxPointSensorDescription(
        key="power",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        exists_fn=_has_meter,
        value_fn=lambda point: point.status.active_power,
    ),
    CharxPointSensorDescription(
        key="energy",
        translation_key="energy",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=1,
        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        exists_fn=_has_meter,
        value_fn=lambda point: point.status.energy,
    ),
    CharxPointSensorDescription(
        key="session_energy",
        translation_key="session_energy",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=2,
        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        exists_fn=_has_meter,
        value_fn=lambda point: point.status.session_energy,
    ),
    *_phase_sensors(0),
    *_phase_sensors(1),
    *_phase_sensors(2),
    CharxPointSensorDescription(
        key="offered_current",
        translation_key="offered_current",
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda point: point.status.offered_current,
    ),
    CharxPointSensorDescription(
        key="charging_time",
        translation_key="charging_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_display_precision=0,
        suggested_unit_of_measurement=UnitOfTime.MINUTES,
        value_fn=lambda point: point.status.charging_time,
    ),
    CharxPointSensorDescription(
        key="connected_time",
        translation_key="connected_time",
        device_class=SensorDeviceClass.DURATION,
        entity_registry_enabled_default=False,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_display_precision=0,
        suggested_unit_of_measurement=UnitOfTime.MINUTES,
        value_fn=lambda point: point.status.connected_time,
    ),
    CharxPointSensorDescription(
        key="error",
        translation_key="error",
        device_class=SensorDeviceClass.ENUM,
        entity_category=EntityCategory.DIAGNOSTIC,
        options=[
            "none",
            *(error.name.lower() for error in ChargerError if error.name),
            "other",
        ],
        value_fn=lambda point: next(iter(error_names(point.status.errors)), "none"),
        attributes_fn=lambda point: {"active_errors": error_names(point.status.errors)},
    ),
    CharxPointSensorDescription(
        key="release_mode",
        translation_key="release_mode",
        device_class=SensorDeviceClass.ENUM,
        entity_category=EntityCategory.DIAGNOSTIC,
        options=[mode.name.lower() for mode in ReleaseMode],
        value_fn=lambda point: (
            mode.name.lower()
            if (mode := point.config.release_mode) is not None
            else None
        ),
    ),
    CharxPointSensorDescription(
        key="iec_61851_state",
        translation_key="iec_61851_state",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda point: point.status.vehicle_status,
    ),
    CharxPointSensorDescription(
        key="reactive_power",
        device_class=SensorDeviceClass.REACTIVE_POWER,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement=UnitOfReactivePower.VOLT_AMPERE_REACTIVE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        exists_fn=_has_meter,
        value_fn=lambda point: point.status.reactive_power,
    ),
    CharxPointSensorDescription(
        key="apparent_power",
        device_class=SensorDeviceClass.APPARENT_POWER,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement=UnitOfApparentPower.VOLT_AMPERE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        exists_fn=_has_meter,
        value_fn=lambda point: point.status.apparent_power,
    ),
    CharxPointSensorDescription(
        key="duty_cycle",
        translation_key="duty_cycle",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda point: point.status.duty_cycle,
    ),
    CharxPointSensorDescription(
        key="cable_capacity",
        translation_key="cable_capacity",
        device_class=SensorDeviceClass.CURRENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        value_fn=lambda point: point.status.cable_capacity or None,
    ),
    # These identify a person or a vehicle, so the user has to ask for them.
    CharxPointSensorDescription(
        key="rfid",
        translation_key="rfid",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda point: point.status.rfid or None,
    ),
    CharxPointSensorDescription(
        key="evcc_id",
        translation_key="evcc_id",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda point: point.status.evcc_id or None,
    ),
)

LOAD_MANAGEMENT_SENSORS: Final = (
    LoadManagementSensorDescription(
        key="available_power",
        translation_key="available_power",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda manager: manager.available_power,
    ),
    LoadManagementSensorDescription(
        key="charging_power",
        translation_key="charging_power",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda manager: manager.charging_power,
    ),
)

# Totals only add something when there is more than one charging point.
CONTROLLER_SENSORS: Final = (
    CharxControllerSensorDescription(
        key="total_power",
        translation_key="total_power",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda controller: controller.total_power,
    ),
    CharxControllerSensorDescription(
        key="occupied_points",
        translation_key="occupied_points",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda controller: controller.occupied_count,
    ),
    CharxControllerSensorDescription(
        key="charging_points",
        translation_key="charging_points",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda controller: controller.charging_count,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AnyConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    if is_load_management(entry):
        async_add_entities(
            LoadManagementSensor(entry, entry.runtime_data, description)
            for description in LOAD_MANAGEMENT_SENSORS
        )
        return

    coordinator = entry.runtime_data
    totals_added = False

    @callback
    def _async_add_totals() -> None:
        nonlocal totals_added
        if totals_added or coordinator.data.controller.charging_point_count < 2:
            return
        totals_added = True
        async_add_entities(
            CharxControllerSensor(coordinator, description)
            for description in CONTROLLER_SENSORS
        )

    _async_add_totals()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_totals))
    async_setup_point_entities(
        entry, async_add_entities, SENSOR_DOMAIN, POINT_SENSORS, CharxPointSensor
    )


class CharxPointSensor(CharxPointEntity, SensorEntity):
    """A sensor of a charging point."""

    entity_description: CharxPointSensorDescription

    def __init__(
        self,
        coordinator: CharxCoordinator,
        uid: str,
        description: CharxPointSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, uid, description)

    @property
    @override
    def native_value(self) -> StateType:
        """Return the value of the sensor."""
        return self.entity_description.value_fn(self.point)

    @property
    @override
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return the attributes of the sensor."""
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.point)


class CharxControllerSensor(CharxControllerEntity, SensorEntity):
    """A sensor of the controller."""

    entity_description: CharxControllerSensorDescription

    @property
    @override
    def native_value(self) -> StateType:
        """Return the value of the sensor."""
        return self.entity_description.value_fn(self.coordinator.data.controller)


class LoadManagementSensor(LoadManagementEntity, SensorEntity):
    """A total of the chargers that share their power."""

    entity_description: LoadManagementSensorDescription

    @property
    @override
    def native_value(self) -> StateType:
        """Return the value of the sensor."""
        return self.entity_description.value_fn(self.manager)
