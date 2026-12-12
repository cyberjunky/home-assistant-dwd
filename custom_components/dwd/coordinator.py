"""Data update coordinator for the Deutscher Wetterdienst integration."""

import asyncio
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import timedelta
from typing import override

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    HOUR,
    DwdClient,
    DwdError,
    DwdNotFoundError,
    ForecastHour,
    Observation,
    StationForecast,
)
from .const import CONF_STATION_ID, DOMAIN, LOGGER, UPDATE_INTERVAL

# Some stations only report every 6 hours
OBSERVATION_MAX_AGE = timedelta(hours=12)

type DwdConfigEntry = ConfigEntry[DwdCoordinator]


@dataclass(frozen=True, slots=True)
class DwdData:
    """Everything known about a station."""

    observation: Observation | None = None
    forecast: StationForecast | None = None

    def observed(self, field: str, max_age: timedelta = OBSERVATION_MAX_AGE) -> float | None:
        """Return a measured value, unless the station stopped reporting."""
        if self.observation is None or dt_util.utcnow() - self.observation.time > max_age:
            return None
        return self.observation.values.get(field)

    @property
    def upcoming_hours(self) -> list[ForecastHour]:
        """Return the forecast from the current hour on."""
        if self.forecast is None:
            return []
        now = dt_util.utcnow()
        return [hour for hour in self.forecast.hours if hour.start + HOUR > now]

    @property
    def current_hour(self) -> ForecastHour | None:
        """Return the forecast for the current hour."""
        return next((hour for hour in self.upcoming_hours if hour.start <= dt_util.utcnow()), None)


async def _attempt[T](fetch: Awaitable[T]) -> T | DwdError:
    """Return the error instead of raising it."""
    try:
        return await fetch
    except DwdError as err:
        return err


class DwdCoordinator(DataUpdateCoordinator[DwdData]):
    """Fetch the measurements and the forecast of a station."""

    config_entry: DwdConfigEntry

    def __init__(self, hass: HomeAssistant, config_entry: DwdConfigEntry) -> None:
        """Initialize the coordinator."""
        self.station_id: str = config_entry.data[CONF_STATION_ID]
        self._client = DwdClient(async_get_clientsession(hass))
        self._failing: set[str] = set()
        super().__init__(
            hass,
            LOGGER,
            config_entry=config_entry,
            name=f"{DOMAIN} {self.station_id}",
            update_interval=UPDATE_INTERVAL,
        )

    @override
    async def _async_update_data(self) -> DwdData:
        """Fetch both products, which only fails when neither is available."""
        observation, forecast = await asyncio.gather(
            _attempt(self._client.observation(self.station_id)),
            _attempt(self._client.forecast(self.station_id)),
        )
        if isinstance(observation, DwdError) and isinstance(forecast, DwdError):
            not_found = isinstance(observation, DwdNotFoundError) and isinstance(
                forecast, DwdNotFoundError
            )
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="station_not_found" if not_found else "update_failed",
                translation_placeholders={"station_id": self.station_id},
            ) from forecast

        previous = self.data or DwdData()
        return DwdData(
            self._resolve("measurements", observation, previous.observation),
            self._resolve("forecast", forecast, previous.forecast),
        )

    def _resolve[T](self, product: str, result: T | DwdError, previous: T | None) -> T | None:
        """Return the result, or the previous one when the product is unavailable."""
        if not isinstance(result, DwdError):
            if product in self._failing:
                self._failing.remove(product)
                LOGGER.info("The %s of station %s are back", product, self.station_id)
            return result
        if product not in self._failing and not (
            previous is None and isinstance(result, DwdNotFoundError)
        ):
            self._failing.add(product)
            LOGGER.warning("No %s for station %s: %s", product, self.station_id, result)
        return previous
