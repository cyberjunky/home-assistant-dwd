"""Sensor platform of the Deutscher Wetterdienst integration."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    DEGREE,
    PERCENTAGE,
    EntityCategory,
    UnitOfIrradiance,
    UnitOfLength,
    UnitOfPrecipitationDepth,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import DwdConfigEntry, DwdCoordinator, DwdData
from .entity import ATTRIBUTION, station_device_info
from .forecast import FIRST_PRECIPITATION_CODE

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class DwdMeasurementDescription(SensorEntityDescription):
    """Describes a sensor for the measurement named by its key."""

    state_class: SensorStateClass | None = SensorStateClass.MEASUREMENT

    def exists(self, data: DwdData) -> bool:
        """Return whether the station reports this measurement."""
        return data.observation is not None and self.key in data.observation.reported

    def value(self, data: DwdData) -> StateType | datetime:
        """Return the latest measurement."""
        return data.observed(self.key)


@dataclass(frozen=True, kw_only=True)
class DwdProbabilityDescription(SensorEntityDescription):
    """Describes a sensor for the probability named by its key, in the current hour."""

    native_unit_of_measurement: str | None = PERCENTAGE
    state_class: SensorStateClass | None = SensorStateClass.MEASUREMENT
    suggested_display_precision: int | None = 0

    def exists(self, data: DwdData) -> bool:
        """Return whether the station has a forecast."""
        return data.forecast is not None

    def value(self, data: DwdData) -> StateType | datetime:
        """Return the probability."""
        return getattr(data.current_hour, self.key, None)


@dataclass(frozen=True, kw_only=True)
class DwdDerivedDescription(SensorEntityDescription):
    """Describes a sensor whose value is derived from a product of the station."""

    product: Literal["observation", "forecast"]
    value_fn: Callable[[DwdData], StateType | datetime]

    def exists(self, data: DwdData) -> bool:
        """Return whether the station has the product."""
        return getattr(data, self.product) is not None

    def value(self, data: DwdData) -> StateType | datetime:
        """Return the derived value."""
        return self.value_fn(data)


type DwdSensorDescription = (
    DwdMeasurementDescription | DwdProbabilityDescription | DwdDerivedDescription
)


def _next_precipitation(data: DwdData) -> datetime | None:
    """Return the start of the first hour with precipitation."""
    return next(
        (
            hour.start
            for hour in data.upcoming_hours
            if hour.weather is not None and hour.weather >= FIRST_PRECIPITATION_CODE
        ),
        None,
    )


def _precipitation_next_24h(data: DwdData) -> float | None:
    """Return the precipitation expected in the next 24 hours."""
    amounts = [
        hour.precipitation for hour in data.upcoming_hours[:24] if hour.precipitation is not None
    ]
    return round(sum(amounts), 1) if amounts else None


SENSORS: tuple[DwdSensorDescription, ...] = (
    DwdMeasurementDescription(
        key="temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    DwdMeasurementDescription(
        key="dew_point",
        translation_key="dew_point",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        entity_registry_enabled_default=False,
    ),
    DwdMeasurementDescription(
        key="ground_temperature",
        translation_key="ground_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    DwdMeasurementDescription(
        key="water_temperature",
        translation_key="water_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    DwdMeasurementDescription(
        key="humidity",
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
    ),
    DwdMeasurementDescription(
        key="pressure",
        device_class=SensorDeviceClass.ATMOSPHERIC_PRESSURE,
        native_unit_of_measurement=UnitOfPressure.HPA,
    ),
    DwdMeasurementDescription(
        key="cloud_coverage",
        translation_key="cloud_coverage",
        native_unit_of_measurement=PERCENTAGE,
        entity_registry_enabled_default=False,
    ),
    DwdMeasurementDescription(
        key="cloud_base",
        translation_key="cloud_base",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.METERS,
        entity_registry_enabled_default=False,
    ),
    DwdMeasurementDescription(
        key="visibility",
        translation_key="visibility",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        entity_registry_enabled_default=False,
    ),
    DwdMeasurementDescription(
        key="wind_speed",
        device_class=SensorDeviceClass.WIND_SPEED,
        native_unit_of_measurement=UnitOfSpeed.KILOMETERS_PER_HOUR,
    ),
    DwdMeasurementDescription(
        key="wind_gust",
        translation_key="wind_gust",
        device_class=SensorDeviceClass.WIND_SPEED,
        native_unit_of_measurement=UnitOfSpeed.KILOMETERS_PER_HOUR,
    ),
    DwdMeasurementDescription(
        key="wind_bearing",
        device_class=SensorDeviceClass.WIND_DIRECTION,
        native_unit_of_measurement=DEGREE,
        state_class=SensorStateClass.MEASUREMENT_ANGLE,
        entity_registry_enabled_default=False,
    ),
    DwdMeasurementDescription(
        key="precipitation",
        translation_key="precipitation",
        device_class=SensorDeviceClass.PRECIPITATION,
        native_unit_of_measurement=UnitOfPrecipitationDepth.MILLIMETERS,
    ),
    DwdMeasurementDescription(
        key="precipitation_24h",
        translation_key="precipitation_24h",
        device_class=SensorDeviceClass.PRECIPITATION,
        native_unit_of_measurement=UnitOfPrecipitationDepth.MILLIMETERS,
        entity_registry_enabled_default=False,
    ),
    DwdMeasurementDescription(
        key="snow_depth",
        translation_key="snow_depth",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.CENTIMETERS,
    ),
    DwdMeasurementDescription(
        key="sunshine",
        translation_key="sunshine",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
    ),
    DwdMeasurementDescription(
        key="global_radiation",
        translation_key="global_radiation",
        device_class=SensorDeviceClass.IRRADIANCE,
        native_unit_of_measurement=UnitOfIrradiance.WATTS_PER_SQUARE_METER,
    ),
    DwdProbabilityDescription(
        key="precipitation_probability", translation_key="precipitation_probability"
    ),
    DwdProbabilityDescription(
        key="thunderstorm_probability", translation_key="thunderstorm_probability"
    ),
    DwdProbabilityDescription(
        key="fog_probability",
        translation_key="fog_probability",
        entity_registry_enabled_default=False,
    ),
    DwdProbabilityDescription(
        key="freezing_rain_probability",
        translation_key="freezing_rain_probability",
        entity_registry_enabled_default=False,
    ),
    DwdProbabilityDescription(
        key="snow_probability",
        translation_key="snow_probability",
        entity_registry_enabled_default=False,
    ),
    DwdDerivedDescription(
        key="next_precipitation",
        translation_key="next_precipitation",
        device_class=SensorDeviceClass.TIMESTAMP,
        product="forecast",
        value_fn=_next_precipitation,
    ),
    DwdDerivedDescription(
        key="precipitation_next_24h",
        translation_key="precipitation_next_24h",
        device_class=SensorDeviceClass.PRECIPITATION,
        native_unit_of_measurement=UnitOfPrecipitationDepth.MILLIMETERS,
        product="forecast",
        value_fn=_precipitation_next_24h,
    ),
    DwdDerivedDescription(
        key="measured",
        translation_key="measured",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        product="observation",
        value_fn=lambda data: data.observation.time if data.observation else None,
    ),
    DwdDerivedDescription(
        key="forecast_issued",
        translation_key="forecast_issued",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        product="forecast",
        value_fn=lambda data: data.forecast.issued if data.forecast else None,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DwdConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors that the station has data for."""
    coordinator = entry.runtime_data
    added: set[str] = set()

    @callback
    def add_sensors() -> None:
        """Add sensors once data appears, which for some values depends on the season."""
        new = [
            description
            for description in SENSORS
            if description.key not in added and description.exists(coordinator.data)
        ]
        added.update(description.key for description in new)
        async_add_entities(DwdSensor(coordinator, description) for description in new)

    add_sensors()
    entry.async_on_unload(coordinator.async_add_listener(add_sensors))


class DwdSensor(CoordinatorEntity[DwdCoordinator], SensorEntity):
    """A value measured at or forecast for a station."""

    _attr_attribution = ATTRIBUTION
    _attr_has_entity_name = True
    entity_description: DwdSensorDescription

    def __init__(self, coordinator: DwdCoordinator, description: DwdSensorDescription) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{description.key}"
        self._attr_device_info = station_device_info(coordinator)

    @property
    @override
    def native_value(self) -> StateType | datetime:
        """Return the value."""
        return self.entity_description.value(self.coordinator.data)
