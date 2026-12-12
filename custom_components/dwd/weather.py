"""Weather platform of the Deutscher Wetterdienst integration."""

from datetime import timedelta
from typing import cast, override

from homeassistant.components.weather import (
    ATTR_CONDITION_CLOUDY,
    ATTR_CONDITION_FOG,
    ATTR_CONDITION_HAIL,
    ATTR_CONDITION_LIGHTNING,
    ATTR_CONDITION_LIGHTNING_RAINY,
    ATTR_CONDITION_PARTLYCLOUDY,
    ATTR_CONDITION_POURING,
    ATTR_CONDITION_RAINY,
    ATTR_CONDITION_SNOWY,
    ATTR_CONDITION_SNOWY_RAINY,
    ATTR_CONDITION_SUNNY,
    ATTR_CONDITION_WINDY,
    Forecast,
    SingleCoordinatorWeatherEntity,
    WeatherEntityFeature,
)
from homeassistant.const import (
    UnitOfLength,
    UnitOfPrecipitationDepth,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, ServiceResponse, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonValueType

from .const import CONF_CURRENT_WEATHER, CurrentWeather
from .coordinator import OBSERVATION_MAX_AGE, DwdConfigEntry, DwdCoordinator
from .entity import ATTRIBUTION, station_device_info
from .forecast import (
    at_night,
    daily_forecast,
    extra_daily_forecast,
    extra_hourly_forecast,
    hour_condition,
    hourly_forecast,
    twice_daily_forecast,
)

PARALLEL_UPDATES = 0

# Beyond this age the forecast describes the current weather better
AUTOMATIC_MAX_AGE = timedelta(hours=3)

# https://www.dwd.de/DE/leistungen/opendata/help/schluessel_datenformate/csv/poi_present_weather_zuordnung_pdf.pdf
PRESENT_WEATHER: dict[int, str] = {
    1: ATTR_CONDITION_SUNNY,
    **dict.fromkeys((2, 3), ATTR_CONDITION_PARTLYCLOUDY),
    4: ATTR_CONDITION_CLOUDY,
    **dict.fromkeys((5, 6), ATTR_CONDITION_FOG),
    **dict.fromkeys((7, 8, 18), ATTR_CONDITION_RAINY),
    **dict.fromkeys((9, 19), ATTR_CONDITION_POURING),
    **dict.fromkeys((10, 11, 12, 13, 20, 21), ATTR_CONDITION_SNOWY_RAINY),
    **dict.fromkeys((14, 15, 16, 22, 23, 24, 25), ATTR_CONDITION_SNOWY),
    17: ATTR_CONDITION_HAIL,
    26: ATTR_CONDITION_LIGHTNING,
    **dict.fromkeys((27, 28, 29, 30), ATTR_CONDITION_LIGHTNING_RAINY),
    31: ATTR_CONDITION_WINDY,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DwdConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the weather entity of a station."""
    async_add_entities([DwdWeather(entry.runtime_data)])


class DwdWeather(SingleCoordinatorWeatherEntity[DwdCoordinator]):
    """The weather at a station."""

    _attr_attribution = ATTRIBUTION
    _attr_has_entity_name = True
    _attr_name = None
    _attr_native_precipitation_unit = UnitOfPrecipitationDepth.MILLIMETERS
    _attr_native_pressure_unit = UnitOfPressure.HPA
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_native_visibility_unit = UnitOfLength.KILOMETERS
    _attr_native_wind_speed_unit = UnitOfSpeed.KILOMETERS_PER_HOUR
    _attr_supported_features = (
        WeatherEntityFeature.FORECAST_DAILY
        | WeatherEntityFeature.FORECAST_HOURLY
        | WeatherEntityFeature.FORECAST_TWICE_DAILY
    )

    def __init__(self, coordinator: DwdCoordinator) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._attr_unique_id = coordinator.config_entry.entry_id
        self._attr_device_info = station_device_info(coordinator)
        self._source = CurrentWeather(
            coordinator.config_entry.options.get(CONF_CURRENT_WEATHER, CurrentWeather.AUTOMATIC)
        )

    @override
    async def async_added_to_hass(self) -> None:
        """Show the data that was fetched during setup."""
        await super().async_added_to_hass()
        self._update_current_weather()

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Show the new data."""
        self._update_current_weather()
        super()._handle_coordinator_update()

    def _observed(self, field: str) -> float | None:
        """Return a measured value if the current weather may use it."""
        if self._source is CurrentWeather.FORECAST:
            return None
        return self.coordinator.data.observed(
            field,
            AUTOMATIC_MAX_AGE if self._source is CurrentWeather.AUTOMATIC else OBSERVATION_MAX_AGE,
        )

    def _current(self, field: str) -> float | None:
        """Return the measured value, or else the forecast for this hour."""
        value = self._observed(field)
        if value is None and self._source is not CurrentWeather.MEASUREMENT:
            return getattr(self.coordinator.data.current_hour, field, None)
        return value

    def _current_condition(self) -> str | None:
        """Return the measured condition, or else the forecast for this hour."""
        data = self.coordinator.data
        config = self.hass.config
        if (code := self._observed("weather")) is not None and (
            condition := PRESENT_WEATHER.get(int(code))
        ):
            return at_night(
                condition,
                data.forecast.latitude if data.forecast else config.latitude,
                data.forecast.longitude if data.forecast else config.longitude,
                dt_util.utcnow(),
            )
        if (
            self._source is CurrentWeather.MEASUREMENT
            or data.forecast is None
            or (hour := data.current_hour) is None
        ):
            return None
        return hour_condition(hour, data.forecast)

    def _update_current_weather(self) -> None:
        """Update the state attributes."""
        cloud_coverage = self._current("cloud_coverage")
        self._attr_condition = self._current_condition()
        self._attr_cloud_coverage = None if cloud_coverage is None else round(cloud_coverage)
        self._attr_humidity = self._current("humidity")
        self._attr_native_dew_point = self._current("dew_point")
        self._attr_native_pressure = self._current("pressure")
        self._attr_native_temperature = self._current("temperature")
        self._attr_native_visibility = self._current("visibility")
        self._attr_native_wind_gust_speed = self._current("wind_gust")
        self._attr_native_wind_speed = self._current("wind_speed")
        self._attr_wind_bearing = self._current("wind_bearing")

    @callback
    @override
    def _async_forecast_daily(self) -> list[Forecast] | None:
        """Return the daily forecast."""
        return daily_forecast(self.coordinator.data.upcoming_hours)

    @callback
    @override
    def _async_forecast_twice_daily(self) -> list[Forecast] | None:
        """Return the forecast per day and night."""
        return twice_daily_forecast(self.coordinator.data.upcoming_hours)

    @callback
    @override
    def _async_forecast_hourly(self) -> list[Forecast] | None:
        """Return the hourly forecast."""
        data = self.coordinator.data
        return hourly_forecast(data.forecast, data.upcoming_hours) if data.forecast else None

    async def async_get_forecasts_extra(self, type: str) -> ServiceResponse:
        """Return the values that Home Assistant forecasts have no room for."""
        convert = extra_daily_forecast if type == "daily" else extra_hourly_forecast
        return {"forecast": cast(JsonValueType, convert(self.coordinator.data.upcoming_hours))}
