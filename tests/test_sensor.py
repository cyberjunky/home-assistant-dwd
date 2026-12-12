"""Tests for the sensors."""

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.sensor import SensorStateClass
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.dwd.sensor import SENSORS

from .conftest import FORECAST_URL, OBSERVATION_URL
from .test_init import update

PREFIX = "sensor.stuttgart_echterdingen"


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "setup_entry")
@pytest.mark.parametrize(
    ("entity", "state"),
    [
        ("temperature", "3.2"),
        ("dew_point", "0.0"),
        ("ground_temperature", "2.7"),
        ("humidity", "80.0"),
        ("atmospheric_pressure", "1019.1"),
        ("wind_speed", "11.0"),
        ("wind_gust", "25.0"),
        ("cloud_base", "680.0"),
        ("precipitation_last_hour", "0.0"),
        ("snow_depth", "0.0"),
        ("precipitation_probability", "42.0"),
        ("thunderstorm_probability", STATE_UNKNOWN),
        ("next_precipitation", "2026-12-11T23:00:00+00:00"),
        ("precipitation_next_24_hours", "0.2"),
        ("last_measurement", "2026-12-11T23:00:00+00:00"),
        ("forecast_issued", "2026-12-11T21:00:00+00:00"),
    ],
)
async def test_sensors(hass: HomeAssistant, entity: str, state: str) -> None:
    """Test the values of the sensors."""
    assert hass.states.get(f"{PREFIX}_{entity}").state == state


async def test_only_reported_measurements(
    entity_registry: er.EntityRegistry, setup_entry: MockConfigEntry
) -> None:
    """Test a station without a water thermometer has no sensor for it."""
    unique_ids = {
        entry.unique_id.removeprefix(f"{setup_entry.entry_id}_")
        for entry in er.async_entries_for_config_entry(entity_registry, setup_entry.entry_id)
    }

    assert "water_temperature" not in unique_ids
    assert {"temperature", "snow_depth"} <= unique_ids


async def test_sensor_added_when_first_reported(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    setup_entry: MockConfigEntry,
    mock_dwd: AiohttpClientMocker,
    observation: bytes,
) -> None:
    """Test a measurement that a station starts to report gets a sensor."""
    assert hass.states.get(f"{PREFIX}_water_temperature") is None

    lines = observation.decode().splitlines()
    column = lines[0].split(";").index("sea/water_temperature")
    newest = lines[3].split(";")
    newest[column] = "7,5"
    lines[3] = ";".join(newest)
    mock_dwd.clear_requests()
    mock_dwd.get(OBSERVATION_URL, content="\n".join(lines).encode())
    mock_dwd.get(FORECAST_URL, status=304)
    await update(hass, freezer)

    assert hass.states.get(f"{PREFIX}_water_temperature").state == "7.5"


def test_sensors_are_unique_and_have_statistics() -> None:
    """Test every sensor with a unit keeps statistics."""
    keys = [description.key for description in SENSORS]
    assert len(keys) == len(set(keys))
    without_statistics = {
        description.key
        for description in SENSORS
        if description.native_unit_of_measurement
        and description.state_class
        not in (SensorStateClass.MEASUREMENT, SensorStateClass.MEASUREMENT_ANGLE)
    }
    # A forecast that shrinks as time passes has no meaningful statistics
    assert without_statistics == {"precipitation_next_24h"}
