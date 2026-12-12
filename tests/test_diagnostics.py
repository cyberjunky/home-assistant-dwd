"""Tests for the diagnostics."""

from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant.typing import ClientSessionGenerator


async def test_diagnostics(
    hass: HomeAssistant, hass_client: ClientSessionGenerator, setup_entry: MockConfigEntry
) -> None:
    """Test the diagnostics hold the data and not the location of the home."""
    result = await get_diagnostics_for_config_entry(hass, hass_client, setup_entry)

    assert result["station_id"] == "10738"
    assert result["observation"]["values"]["temperature"] == 3.2
    assert result["forecast"]["hours"] == 246
    assert result["forecast"]["current_hour"]["start"] == "2026-12-11T23:00:00+00:00"
    assert "48.78" not in str(result)
