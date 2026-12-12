"""Constants for the Deutscher Wetterdienst integration."""

import logging
from datetime import timedelta
from enum import StrEnum

DOMAIN = "dwd"
LOGGER = logging.getLogger(__package__)

CONF_STATION_ID = "station_id"
CONF_CURRENT_WEATHER = "current_weather"

UPDATE_INTERVAL = timedelta(minutes=10)

SERVICE_GET_FORECASTS_EXTRA = "get_forecasts_extra"


class CurrentWeather(StrEnum):
    """Where the current weather of the weather entity comes from."""

    AUTOMATIC = "automatic"
    MEASUREMENT = "measurement"
    FORECAST = "forecast"
