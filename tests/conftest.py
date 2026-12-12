"""Fixtures for the Deutscher Wetterdienst tests.

The fixture files are real reports of Stuttgart-Echterdingen. The newest
measurements are from 2026-12-11 23:00 UTC, the forecast starts an hour earlier.
"""

from pathlib import Path

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.dwd.const import CONF_STATION_ID, DOMAIN

FIXTURES = Path(__file__).parent / "fixtures"
STATION_ID = "10738"
OBSERVATION_URL = f"https://opendata.dwd.de/weather/weather_reports/poi/{STATION_ID}-BEOB.csv"
FORECAST_URL = (
    "https://opendata.dwd.de/weather/local_forecasts/mos/MOSMIX_L/single_stations/"
    f"{STATION_ID}/kml/MOSMIX_L_LATEST_{STATION_ID}.kmz"
)
NOW = "2026-12-11T23:45:00+00:00"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable loading of the custom integration."""


@pytest.fixture(autouse=True)
async def setup_home(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Put Home Assistant in Stuttgart, shortly after the reports were published."""
    freezer.move_to(NOW)
    await hass.config.async_update(
        latitude=48.78, longitude=9.18, elevation=245, time_zone="Europe/Berlin"
    )


@pytest.fixture
def observation() -> bytes:
    """Return a weather report."""
    return (FIXTURES / "observation.csv").read_bytes()


@pytest.fixture
def forecast() -> bytes:
    """Return a MOSMIX forecast."""
    return (FIXTURES / "forecast.kmz").read_bytes()


@pytest.fixture
def mock_dwd(
    aioclient_mock: AiohttpClientMocker, observation: bytes, forecast: bytes
) -> AiohttpClientMocker:
    """Serve both reports."""
    aioclient_mock.get(OBSERVATION_URL, content=observation, headers={"ETag": '"obs"'})
    aioclient_mock.get(FORECAST_URL, content=forecast, headers={"ETag": '"fc"'})
    return aioclient_mock


@pytest.fixture
def config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Return an entry that has been added, but not set up."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Stuttgart-Echterdingen",
        unique_id=STATION_ID,
        data={CONF_STATION_ID: STATION_ID},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def setup_entry(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_dwd: AiohttpClientMocker
) -> MockConfigEntry:
    """Return an entry that has been set up."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry
