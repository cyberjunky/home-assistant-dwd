"""Diagnostics of the Deutscher Wetterdienst integration."""

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import DwdConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: DwdConfigEntry
) -> dict[str, Any]:
    """Return what is known about a station, all of which is public data."""
    data = entry.runtime_data.data
    return {
        "station_id": entry.runtime_data.station_id,
        "options": dict(entry.options),
        "observation": data.observation
        and {
            "time": data.observation.time,
            "values": data.observation.values,
            "reported": sorted(data.observation.reported),
        },
        "forecast": data.forecast
        and {
            "name": data.forecast.name,
            "issued": data.forecast.issued,
            "hours": len(data.forecast.hours),
            "current_hour": data.current_hour and asdict(data.current_hour),
        },
    }
