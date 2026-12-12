"""Tests for setup and updates."""

from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.dwd.const import UPDATE_INTERVAL

from .conftest import FORECAST_URL, OBSERVATION_URL

WEATHER = "weather.stuttgart_echterdingen"


async def update(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Let the coordinator update."""
    freezer.tick(UPDATE_INTERVAL + timedelta(seconds=30))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_setup_and_unload(
    hass: HomeAssistant, device_registry: dr.DeviceRegistry, setup_entry: MockConfigEntry
) -> None:
    """Test an entry loads, creates one device and unloads."""
    assert setup_entry.state is ConfigEntryState.LOADED
    devices = dr.async_entries_for_config_entry(device_registry, setup_entry.entry_id)
    assert [(device.name, device.model_id) for device in devices] == [
        ("Stuttgart-Echterdingen", "10738")
    ]

    assert await hass.config_entries.async_unload(setup_entry.entry_id)
    assert setup_entry.state is ConfigEntryState.NOT_LOADED


@pytest.mark.parametrize(("status", "reason"), [(500, "update_failed"), (404, "station_not_found")])
async def test_setup_retries(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    reason: str,
) -> None:
    """Test setup is retried when there is no data at all."""
    aioclient_mock.get(OBSERVATION_URL, status=status)
    aioclient_mock.get(FORECAST_URL, status=status)

    assert not await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert config_entry.error_reason_translation_key == reason


async def test_one_product_fails(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    setup_entry: MockConfigEntry,
    mock_dwd: AiohttpClientMocker,
    observation: bytes,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test earlier data is kept, and the problem is logged once."""
    mock_dwd.clear_requests()
    mock_dwd.get(OBSERVATION_URL, status=500)
    mock_dwd.get(FORECAST_URL, status=304)
    await update(hass, freezer)
    await update(hass, freezer)

    assert hass.states.get(WEATHER).attributes["temperature"] == 3.2
    assert caplog.text.count("No measurements for station 10738") == 1

    mock_dwd.clear_requests()
    mock_dwd.get(OBSERVATION_URL, content=observation)
    mock_dwd.get(FORECAST_URL, status=304)
    await update(hass, freezer)
    assert "The measurements of station 10738 are back" in caplog.text


async def test_both_products_fail(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    setup_entry: MockConfigEntry,
    mock_dwd: AiohttpClientMocker,
) -> None:
    """Test entities become unavailable and recover."""
    mock_dwd.clear_requests()
    mock_dwd.get(OBSERVATION_URL, exc=TimeoutError)
    mock_dwd.get(FORECAST_URL, exc=TimeoutError)
    await update(hass, freezer)
    assert hass.states.get(WEATHER).state == STATE_UNAVAILABLE

    mock_dwd.clear_requests()
    mock_dwd.get(OBSERVATION_URL, status=304)
    mock_dwd.get(FORECAST_URL, status=304)
    await update(hass, freezer)
    assert hass.states.get(WEATHER).state == "cloudy"
