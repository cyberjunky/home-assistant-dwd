"""Shared entity code of the Deutscher Wetterdienst integration."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo

from .const import DOMAIN
from .coordinator import DwdCoordinator

ATTRIBUTION = "Source: Deutscher Wetterdienst"


def station_device_info(coordinator: DwdCoordinator) -> DeviceInfo:
    """Return the device that represents the station."""
    entry = coordinator.config_entry
    return DeviceInfo(
        configuration_url="https://www.dwd.de",
        entry_type=DeviceEntryType.SERVICE,
        identifiers={(DOMAIN, entry.entry_id)},
        manufacturer="Deutscher Wetterdienst",
        model="Weather station",
        model_id=coordinator.station_id,
        name=entry.title,
    )
