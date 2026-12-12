"""Tests for the weather entity."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.weather import DOMAIN as WEATHER_DOMAIN
from homeassistant.components.weather import SERVICE_GET_FORECASTS
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.dwd.api import ForecastHour, StationForecast
from custom_components.dwd.const import CONF_CURRENT_WEATHER, DOMAIN, SERVICE_GET_FORECASTS_EXTRA
from custom_components.dwd.forecast import (
    CONDITIONS,
    daily_forecast,
    hour_condition,
    period_condition,
    twice_daily_forecast,
)

from .conftest import FORECAST_URL, OBSERVATION_URL

WEATHER = "weather.stuttgart_echterdingen"


async def get_forecast(
    hass: HomeAssistant,
    kind: str,
    domain: str = WEATHER_DOMAIN,
    service: str = SERVICE_GET_FORECASTS,
) -> list[dict[str, Any]]:
    """Request a forecast."""
    response = await hass.services.async_call(
        domain,
        service,
        {"entity_id": WEATHER, "type": kind},
        blocking=True,
        return_response=True,
    )
    return response[WEATHER]["forecast"]


async def test_measured_weather(hass: HomeAssistant, setup_entry: MockConfigEntry) -> None:
    """Test the current weather is what the station measured."""
    state = hass.states.get(WEATHER)

    assert state.state == "cloudy"
    assert state.attributes["temperature"] == 3.2
    assert state.attributes["humidity"] == 80
    assert state.attributes["wind_gust_speed"] == 25
    assert state.attributes["visibility"] == 60.3


@pytest.mark.parametrize(
    ("source", "age", "temperature"),
    [
        ("automatic", timedelta(hours=1), 3.2),
        ("automatic", timedelta(hours=5), 2.2),
        ("measurement", timedelta(hours=5), 3.2),
        ("measurement", timedelta(hours=13), None),
        ("forecast", timedelta(hours=1), 2.6),
    ],
)
async def test_current_weather_source(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    config_entry: MockConfigEntry,
    mock_dwd: AiohttpClientMocker,
    source: str,
    age: timedelta,
    temperature: float | None,
) -> None:
    """Test which data is used, depending on the option and the age of the measurements."""
    freezer.move_to(datetime(2026, 12, 11, 23, tzinfo=UTC) + age)
    hass.config_entries.async_update_entry(config_entry, options={CONF_CURRENT_WEATHER: source})
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(WEATHER).attributes.get("temperature") == temperature


@pytest.mark.parametrize(
    ("missing", "condition"), [(OBSERVATION_URL, "rainy"), (FORECAST_URL, "cloudy")]
)
async def test_station_with_one_product(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    observation: bytes,
    forecast: bytes,
    missing: str,
    condition: str,
) -> None:
    """Test a station without measurements or without a forecast works."""
    aioclient_mock.get(missing, status=404)
    aioclient_mock.get(OBSERVATION_URL, content=observation)
    aioclient_mock.get(FORECAST_URL, content=forecast)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(WEATHER).state == condition


async def test_hourly_forecast(hass: HomeAssistant, setup_entry: MockConfigEntry) -> None:
    """Test the hourly forecast starts with the current hour."""
    forecast = await get_forecast(hass, "hourly")

    assert len(forecast) == 245
    assert forecast[0] == {
        "datetime": "2026-12-11T23:00:00+00:00",
        "condition": "rainy",
        "temperature": 2.8,
        "dew_point": -0.5,
        "humidity": 79,
        "pressure": 1019.4,
        "cloud_coverage": 83,
        "wind_speed": 14.8,
        "wind_gust_speed": 24.1,
        "wind_bearing": 249,
        "precipitation": 0.0,
        "precipitation_probability": 42,
    }


async def test_daily_forecast(hass: HomeAssistant, setup_entry: MockConfigEntry) -> None:
    """Test days follow the local time zone and the incomplete last day is left out."""
    forecast = await get_forecast(hass, "daily")

    assert [day["datetime"] for day in forecast[:2]] == [
        "2026-12-12T00:00:00+01:00",
        "2026-12-13T00:00:00+01:00",
    ]
    assert len(forecast) == 10
    assert forecast[0]["temperature"] == 4.6
    assert forecast[0]["templow"] == 1.4
    assert forecast[0]["condition"] == "snowy-rainy"


async def test_twice_daily_forecast(hass: HomeAssistant, setup_entry: MockConfigEntry) -> None:
    """Test nights and days alternate."""
    forecast = await get_forecast(hass, "twice_daily")

    assert [(part["datetime"], part["is_daytime"]) for part in forecast[:3]] == [
        ("2026-12-11T18:00:00+01:00", False),
        ("2026-12-12T06:00:00+01:00", True),
        ("2026-12-12T18:00:00+01:00", False),
    ]


async def test_extra_forecast(hass: HomeAssistant, setup_entry: MockConfigEntry) -> None:
    """Test the action returns sunshine and radiation."""
    hourly = await get_forecast(hass, "hourly", DOMAIN, SERVICE_GET_FORECASTS_EXTRA)
    daily = await get_forecast(hass, "daily", DOMAIN, SERVICE_GET_FORECASTS_EXTRA)

    assert hourly[8]["datetime"] == "2026-12-12T07:00:00+00:00"
    assert hourly[8]["sunshine_duration"] == 4
    assert hourly[8]["global_radiation"] == 8.3
    assert daily[0]["sunshine_duration"] == 108
    assert daily[0]["global_radiation"] == 761
    assert daily[0]["precipitation_probability"] == 50


def make_hours(*codes: int | None, clouds: float | None = 50) -> list[ForecastHour]:
    """Return consecutive hours with the weather codes, from midnight in Berlin."""
    start = datetime(2026, 12, 11, 23, tzinfo=UTC)
    return [
        ForecastHour(start=start + timedelta(hours=index), weather=code, cloud_coverage=clouds)
        for index, code in enumerate(codes)
    ]


@pytest.mark.parametrize(
    ("codes", "clouds", "condition"),
    [
        ((), 50, None),
        ((None, 999), 50, None),
        ((0, 95, 65, 65), 50, "lightning-rainy"),
        ((0, 71, 61), 50, "snowy-rainy"),
        ((0, 71), 50, "snowy"),
        ((0, 65, 65), 50, "pouring"),
        ((0, 65, 0), 50, "rainy"),
        ((45, 45, 3), 90, "fog"),
        ((0, 45, 3), 90, "cloudy"),
        ((0, 45, 3), 50, "partlycloudy"),
        ((0, 0, 3), 10, "sunny"),
        ((3, 3, 0), None, "cloudy"),
    ],
)
def test_period_condition(
    codes: tuple[int | None, ...], clouds: float | None, condition: str | None
) -> None:
    """Test the condition that matters most wins."""
    assert period_condition(make_hours(*codes, clouds=clouds)) == condition


@pytest.mark.parametrize(("hour", "condition"), [(2, "clear-night"), (11, "sunny")])
def test_clear_sky_follows_the_sun_at_the_station(hour: int, condition: str) -> None:
    """Test the sun is checked at the station instead of at home."""
    start = datetime(2026, 12, 12, hour, tzinfo=UTC)
    station = StationForecast("", 48.68, 9.22, start, [])
    clear = ForecastHour(start=start, weather=0)

    assert hour_condition(clear, station) == condition
    far_east = replace(station, longitude=-170.8)
    assert hour_condition(clear, far_east) != condition


async def test_periods_on_dst_change(hass: HomeAssistant) -> None:
    """Test the short day in spring is complete."""
    start = datetime(2027, 3, 27, 23, tzinfo=UTC)
    hours = [
        ForecastHour(start=start + timedelta(hours=index), temperature=index, weather=0)
        for index in range(23 + 24)
    ]

    assert [day["native_temperature"] for day in daily_forecast(hours)] == [22, 46]


async def test_night_is_clear_instead_of_sunny(hass: HomeAssistant) -> None:
    """Test a night without clouds."""
    night, day = twice_daily_forecast(make_hours(*[0] * 17, clouds=0))

    assert night["condition"] == "clear-night"
    assert day["condition"] == "sunny"


def test_conditions_cover_the_documented_codes() -> None:
    """Test all codes DWD documents for MOSMIX have a condition."""
    documented = {0, 1, 2, 3, 45, 49, 51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 68, 69}
    documented |= {71, 73, 75, 80, 81, 82, 83, 84, 85, 86, 95}
    assert documented == set(CONDITIONS)
