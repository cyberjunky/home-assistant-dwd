"""Tests for the parsers and the client."""

import io
import zipfile
from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.dwd.api import (
    DwdClient,
    DwdConnectionError,
    DwdNotFoundError,
    DwdParseError,
    parse_forecast,
    parse_observation,
)

from .conftest import FORECAST_URL, OBSERVATION_URL, STATION_ID


def kmz(kml: str | bytes, name: str = "forecast.kml") -> bytes:
    """Return a KMZ archive."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(name, kml)
    return buffer.getvalue()


def test_parse_observation(observation: bytes) -> None:
    """Test the newest values are used, and older ones only while meaningful."""
    result = parse_observation(observation)

    assert result.time == datetime(2026, 12, 11, 23, tzinfo=UTC)
    assert result.values["temperature"] == 3.2
    assert result.values["dew_point"] == 0
    assert result.values["pressure"] == 1019.1
    assert result.values["weather"] == 4
    assert "water_temperature" not in result.reported


def report(*rows: str) -> bytes:
    """Return a weather report with a gust, a temperature and a snow depth."""
    header = (
        "surface observations;Parameter description;maximum_wind_speed_last_hour;"
        "dry_bulb_temperature_at_2_meter_above_ground;total_snow_depth"
    )
    return "\n".join([header, "10738;Unit;km/h;Grad C;cm", "Datum;Uhrzeit;a;b;c", *rows]).encode()


def test_parse_observation_carries_over_values() -> None:
    """Test how long older values are kept depends on the field."""
    result = parse_observation(
        report(
            "11.12.26;23:00;---;---;---",
            "11.12.26;22:00;50;---;---",
            "11.12.26;20:00;---;-1,5;---",
            "11.12.26;06:00;---;9;12",
        )
    )

    assert result.values == {"temperature": -1.5, "snow_depth": 12}
    assert result.reported == {"wind_gust", "temperature", "snow_depth"}


def test_parse_observation_expired_value() -> None:
    """Test a value that is too old is dropped."""
    result = parse_observation(report("11.12.26;23:00;1;---;---", "11.12.26;19:00;1;5;---"))

    assert "temperature" not in result.values


@pytest.mark.parametrize(
    "body", [b"", b"<html></html>", report(), report("yesterday;23:00;1;2;3"), report("11.12.26")]
)
def test_parse_observation_invalid(body: bytes) -> None:
    """Test an unexpected document."""
    with pytest.raises(DwdParseError):
        parse_observation(body)


def test_parse_forecast(forecast: bytes) -> None:
    """Test values are converted, and assigned to the hour they describe."""
    result = parse_forecast(forecast)

    assert result.name == "STUTTGART-ECHT."
    assert (result.latitude, result.longitude) == (48.68, 9.22)
    assert result.issued == datetime(2026, 12, 11, 21, tzinfo=UTC)
    assert len(result.hours) == 246

    first = result.hours[0]
    assert first.start == datetime(2026, 12, 11, 22, tzinfo=UTC)
    assert first.temperature == 3.1
    assert first.pressure == 1018.7
    assert first.wind_speed == 14.8
    assert first.visibility == 60.1
    assert first.humidity == 78
    # DWD stamps these 23:00, the end of the hour
    assert first.weather == 61
    assert first.precipitation_probability == 44
    assert first.thunderstorm_probability is None
    sunny = next(hour for hour in result.hours if hour.sunshine)
    assert sunny.start == datetime(2026, 12, 12, 7, tzinfo=UTC)
    assert sunny.sunshine == 4
    assert sunny.global_radiation == 8.3


@pytest.mark.parametrize(
    "body",
    [
        b"not a zip file",
        kmz("<kml/>", "forecast.txt"),
        kmz("not xml"),
        kmz("<kml/>"),
        kmz("<kml><Forecast/></kml>"),
    ],
)
def test_parse_forecast_invalid(body: bytes) -> None:
    """Test an unexpected document."""
    with pytest.raises(DwdParseError):
        parse_forecast(body)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_parse_forecast_refuses_entities(encoding: str) -> None:
    """Test a document cannot declare entities, which could exhaust the memory."""
    with pytest.raises(DwdParseError, match="DOCTYPE"):
        parse_forecast(kmz('<!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>'.encode(encoding)))


async def test_client_reuses_unchanged_data(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, observation: bytes
) -> None:
    """Test the ETag is sent, and a 304 returns the earlier data."""
    client = DwdClient(async_get_clientsession(hass))
    aioclient_mock.get(OBSERVATION_URL, content=observation, headers={"ETag": '"1"'})
    first = await client.observation(STATION_ID)

    aioclient_mock.clear_requests()
    aioclient_mock.get(OBSERVATION_URL, status=304)
    assert await client.observation(STATION_ID) is first
    assert aioclient_mock.mock_calls[0][3] == {"If-None-Match": '"1"'}


async def test_client_pads_station_id(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, observation: bytes
) -> None:
    """Test short station IDs are padded in the name of the weather report."""
    aioclient_mock.get(OBSERVATION_URL.replace(STATION_ID, "A051_"), content=observation)

    result = await DwdClient(async_get_clientsession(hass)).observation("A051")
    assert result.time - timedelta(hours=23) == datetime(2026, 12, 11, tzinfo=UTC)


@pytest.mark.parametrize(
    ("response", "error"),
    [
        ({"status": 404}, DwdNotFoundError),
        ({"status": 500}, DwdConnectionError),
        ({"exc": TimeoutError}, DwdConnectionError),
        ({"content": b"nonsense"}, DwdParseError),
    ],
)
async def test_client_errors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    response: dict[str, object],
    error: type[Exception],
) -> None:
    """Test every failure raises a specific error."""
    aioclient_mock.get(FORECAST_URL, **response)

    with pytest.raises(error):
        await DwdClient(async_get_clientsession(hass)).forecast(STATION_ID)
