"""Convert DWD forecasts to Home Assistant forecasts."""

import math
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from itertools import groupby
from typing import Any

from astral import Observer
from astral.sun import elevation
from homeassistant.components.weather import (
    ATTR_CONDITION_CLEAR_NIGHT,
    ATTR_CONDITION_CLOUDY,
    ATTR_CONDITION_FOG,
    ATTR_CONDITION_LIGHTNING_RAINY,
    ATTR_CONDITION_PARTLYCLOUDY,
    ATTR_CONDITION_POURING,
    ATTR_CONDITION_RAINY,
    ATTR_CONDITION_SNOWY,
    ATTR_CONDITION_SNOWY_RAINY,
    ATTR_CONDITION_SUNNY,
    Forecast,
)
from homeassistant.util import dt as dt_util

from .api import ForecastHour, StationForecast

# The significant weather (ww) codes that MOSMIX uses
CONDITIONS: dict[int, str] = {
    0: ATTR_CONDITION_SUNNY,
    **dict.fromkeys((1, 2), ATTR_CONDITION_PARTLYCLOUDY),
    3: ATTR_CONDITION_CLOUDY,
    **dict.fromkeys((45, 49), ATTR_CONDITION_FOG),
    **dict.fromkeys((51, 53, 55, 56, 57, 61, 63, 66, 67, 80, 81), ATTR_CONDITION_RAINY),
    **dict.fromkeys((65, 82), ATTR_CONDITION_POURING),
    **dict.fromkeys((68, 69, 83, 84), ATTR_CONDITION_SNOWY_RAINY),
    **dict.fromkeys((71, 73, 75, 85, 86), ATTR_CONDITION_SNOWY),
    95: ATTR_CONDITION_LIGHTNING_RAINY,
}
FIRST_PRECIPITATION_CODE = 50

CLOUDY_THRESHOLD = 75
PARTLY_CLOUDY_THRESHOLD = 25

# The sun's centre when its upper edge touches the horizon
SUNRISE_ELEVATION = -0.833


def at_night(
    condition: str | None, latitude: float, longitude: float, time: datetime
) -> str | None:
    """Replace sunny with its night variant when the sun is down."""
    if (
        condition == ATTR_CONDITION_SUNNY
        and elevation(Observer(latitude, longitude), time) < SUNRISE_ELEVATION
    ):
        return ATTR_CONDITION_CLEAR_NIGHT
    return condition


def hour_condition(hour: ForecastHour, forecast: StationForecast) -> str | None:
    """Return the condition of an hour."""
    if hour.weather is None:
        return None
    return at_night(
        CONDITIONS.get(int(hour.weather)),
        forecast.latitude,
        forecast.longitude,
        hour.start + timedelta(minutes=30),
    )


def _values(hours: Iterable[ForecastHour], field: str) -> list[float]:
    """Return the known values of a field."""
    return [value for hour in hours if (value := getattr(hour, field)) is not None]


def _combine(
    hours: list[ForecastHour], field: str, function: Callable[[list[float]], float]
) -> float | None:
    """Reduce a field to one value, or None when it is never known."""
    values = _values(hours, field)
    return round(function(values), 1) if values else None


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _rounded(value: float | None) -> int | None:
    return None if value is None else round(value)


def _mean_bearing(hours: list[ForecastHour]) -> float | None:
    """Return the prevailing wind direction, weighted by wind speed."""
    winds = [
        (hour.wind_speed, math.radians(hour.wind_bearing))
        for hour in hours
        if hour.wind_speed is not None and hour.wind_bearing is not None
    ]
    if not winds:
        return None
    east = sum(speed * math.sin(bearing) for speed, bearing in winds)
    north = sum(speed * math.cos(bearing) for speed, bearing in winds)
    return round(math.degrees(math.atan2(east, north))) % 360


def period_condition(hours: list[ForecastHour]) -> str | None:
    """Return the condition that matters most in a period."""
    counts = Counter(
        condition
        for hour in hours
        if hour.weather is not None and (condition := CONDITIONS.get(int(hour.weather)))
    )
    if not counts:
        return None
    rain = counts[ATTR_CONDITION_RAINY] + counts[ATTR_CONDITION_POURING]
    if counts[ATTR_CONDITION_LIGHTNING_RAINY]:
        return ATTR_CONDITION_LIGHTNING_RAINY
    if counts[ATTR_CONDITION_SNOWY_RAINY] or (counts[ATTR_CONDITION_SNOWY] and rain):
        return ATTR_CONDITION_SNOWY_RAINY
    if counts[ATTR_CONDITION_SNOWY]:
        return ATTR_CONDITION_SNOWY
    if counts[ATTR_CONDITION_POURING] > 1:
        return ATTR_CONDITION_POURING
    if rain:
        return ATTR_CONDITION_RAINY
    if counts[ATTR_CONDITION_FOG] > len(hours) / 2:
        return ATTR_CONDITION_FOG
    if (clouds := _combine(hours, "cloud_coverage", _mean)) is None:
        return counts.most_common(1)[0][0]
    if clouds >= CLOUDY_THRESHOLD:
        return ATTR_CONDITION_CLOUDY
    if clouds >= PARTLY_CLOUDY_THRESHOLD:
        return ATTR_CONDITION_PARTLYCLOUDY
    return ATTR_CONDITION_SUNNY


def _periods(
    hours: list[ForecastHour], start_of: Callable[[datetime], datetime], length: int
) -> list[tuple[datetime, list[ForecastHour]]]:
    """Group hours by the local start of their period, without an incomplete last one."""
    periods = [
        (start, list(group))
        for start, group in groupby(hours, lambda hour: start_of(dt_util.as_local(hour.start)))
    ]
    # Leave room for days of 23 hours
    if len(periods) > 1 and len(periods[-1][1]) < length - 1:
        periods.pop()
    return periods


def _start_of_day(time: datetime) -> datetime:
    return time.replace(hour=0, minute=0)


def _start_of_half_day(time: datetime) -> datetime:
    """Return 06:00 for the day and 18:00 for the night, which ends the next day."""
    if time.hour < 6:
        return (time - timedelta(days=1)).replace(hour=18, minute=0)
    return time.replace(hour=6 if time.hour < 18 else 18, minute=0)


def _summary(start: datetime, hours: list[ForecastHour]) -> Forecast:
    """Summarize the hours of a period."""
    return Forecast(
        datetime=start.isoformat(),
        condition=period_condition(hours),
        native_temperature=_combine(hours, "temperature", max),
        native_templow=_combine(hours, "temperature", min),
        native_dew_point=_combine(hours, "dew_point", _mean),
        humidity=_rounded(_combine(hours, "humidity", _mean)),
        native_pressure=_combine(hours, "pressure", _mean),
        cloud_coverage=_rounded(_combine(hours, "cloud_coverage", _mean)),
        native_wind_speed=_combine(hours, "wind_speed", _mean),
        native_wind_gust_speed=_combine(hours, "wind_gust", max),
        wind_bearing=_mean_bearing(hours),
        native_precipitation=_combine(hours, "precipitation", sum),
        precipitation_probability=_rounded(_combine(hours, "precipitation_probability", max)),
    )


def hourly_forecast(forecast: StationForecast, hours: list[ForecastHour]) -> list[Forecast]:
    """Return the hourly forecast."""
    return [
        Forecast(
            datetime=hour.start.isoformat(),
            condition=hour_condition(hour, forecast),
            native_temperature=hour.temperature,
            native_dew_point=hour.dew_point,
            humidity=hour.humidity,
            native_pressure=hour.pressure,
            cloud_coverage=_rounded(hour.cloud_coverage),
            native_wind_speed=hour.wind_speed,
            native_wind_gust_speed=hour.wind_gust,
            wind_bearing=hour.wind_bearing,
            native_precipitation=hour.precipitation,
            precipitation_probability=_rounded(hour.precipitation_probability),
        )
        for hour in hours
        if hour.temperature is not None
    ]


def daily_forecast(hours: list[ForecastHour]) -> list[Forecast]:
    """Return the daily forecast, of which today covers the remaining hours."""
    return [_summary(start, group) for start, group in _periods(hours, _start_of_day, 24)]


def twice_daily_forecast(hours: list[ForecastHour]) -> list[Forecast]:
    """Return the forecast per day (06-18) and night (18-06)."""
    result = []
    for start, group in _periods(hours, _start_of_half_day, 12):
        summary = _summary(start, group)
        summary["is_daytime"] = start.hour == 6
        if not summary["is_daytime"] and summary["condition"] == ATTR_CONDITION_SUNNY:
            summary["condition"] = ATTR_CONDITION_CLEAR_NIGHT
        result.append(summary)
    return result


_PROBABILITIES = (
    "precipitation_probability",
    "thunderstorm_probability",
    "fog_probability",
    "freezing_rain_probability",
    "snow_probability",
)


def extra_hourly_forecast(hours: list[ForecastHour]) -> list[dict[str, Any]]:
    """Return the hourly values that Home Assistant forecasts have no room for."""
    return [
        {
            "datetime": hour.start.isoformat(),
            "sunshine_duration": hour.sunshine,
            "global_radiation": hour.global_radiation,
            "visibility": hour.visibility,
            **{field: getattr(hour, field) for field in _PROBABILITIES},
        }
        for hour in hours
    ]


def extra_daily_forecast(hours: list[ForecastHour]) -> list[dict[str, Any]]:
    """Return the daily values that Home Assistant forecasts have no room for."""
    return [
        {
            "datetime": start.isoformat(),
            "sunshine_duration": _combine(group, "sunshine", sum),
            "global_radiation": _combine(group, "global_radiation", sum),
            "visibility": _combine(group, "visibility", min),
            **{field: _combine(group, field, max) for field in _PROBABILITIES},
        }
        for start, group in _periods(hours, _start_of_day, 24)
    ]
