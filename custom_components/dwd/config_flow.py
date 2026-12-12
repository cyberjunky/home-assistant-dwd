"""Config flow of the Deutscher Wetterdienst integration."""

import asyncio
import re
from typing import Any, override

import probatio
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_LATITUDE, CONF_LOCATION, CONF_LONGITUDE, UnitOfLength
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    LocationSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util.unit_conversion import DistanceConverter

from .api import DwdClient, DwdError, DwdNotFoundError, StationForecast
from .const import CONF_CURRENT_WEATHER, CONF_STATION_ID, DOMAIN, CurrentWeather
from .coordinator import DwdConfigEntry
from .stations import NearbyStation, nearby_stations

STATION_ID = re.compile(r"[A-Z0-9]{3,5}")
SUGGESTED_STATIONS = 50
TERMS_URL = "https://www.dwd.de/EN/service/legal_notice/legal_notice_node.html"

LOCATION_SCHEMA = probatio.Schema({probatio.Required(CONF_LOCATION): LocationSelector()})
OPTIONS_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_CURRENT_WEATHER, default=CurrentWeather.AUTOMATIC): SelectSelector(
            SelectSelectorConfig(
                options=list(CurrentWeather),
                mode=SelectSelectorMode.LIST,
                translation_key=CONF_CURRENT_WEATHER,
            )
        )
    }
)


class DwdConfigFlow(ConfigFlow, domain=DOMAIN):
    """Pick a station near a location."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._nearby: list[NearbyStation] = []

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: DwdConfigEntry) -> DwdOptionsFlow:
        """Return the options flow."""
        return DwdOptionsFlow()

    @override
    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the location to search around."""
        return await self._async_step_location("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the location to search another station around."""
        return await self._async_step_location("reconfigure", user_input)

    async def _async_step_location(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        config = self.hass.config
        home = {CONF_LATITUDE: config.latitude, CONF_LONGITUDE: config.longitude}
        if user_input is None:
            return self.async_show_form(
                step_id=step_id,
                data_schema=self.add_suggested_values_to_schema(
                    LOCATION_SCHEMA, {CONF_LOCATION: home}
                ),
                description_placeholders={"terms_url": TERMS_URL},
                last_step=False,
            )

        latitude = user_input[CONF_LOCATION][CONF_LATITUDE]
        longitude = user_input[CONF_LOCATION][CONF_LONGITUDE]
        is_home = (latitude, longitude) == (config.latitude, config.longitude)
        self._nearby = await self.hass.async_add_executor_job(
            nearby_stations,
            latitude,
            longitude,
            config.elevation if is_home else None,
            SUGGESTED_STATIONS,
        )
        return await self.async_step_station()

    async def async_step_station(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the station."""
        errors: dict[str, str] = {}
        if user_input is not None:
            station_id = user_input[CONF_STATION_ID].strip().upper()
            if not STATION_ID.fullmatch(station_id):
                errors[CONF_STATION_ID] = "invalid_station_id"
            else:
                await self.async_set_unique_id(station_id)
                self._abort_if_unique_id_configured()
                try:
                    title = await self._async_station_name(station_id)
                except DwdNotFoundError:
                    errors[CONF_STATION_ID] = "station_not_found"
                except DwdError:
                    errors["base"] = "cannot_connect"
                else:
                    return self._async_finish(station_id, title)

        configured = self._async_current_ids()
        available = [nearby for nearby in self._nearby if nearby.station.id not in configured]
        suggested = min(available, key=lambda nearby: nearby.mismatch, default=None)
        return self.async_show_form(
            step_id="station",
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema(
                    {
                        probatio.Required(CONF_STATION_ID): SelectSelector(
                            SelectSelectorConfig(
                                options=await self._async_station_options(available),
                                custom_value=True,
                                mode=SelectSelectorMode.DROPDOWN,
                            )
                        )
                    }
                ),
                user_input or {CONF_STATION_ID: suggested and suggested.station.id},
            ),
            errors=errors,
        )

    @callback
    def _async_finish(self, station_id: str, title: str) -> ConfigFlowResult:
        """Create the entry, or switch the existing one to the station."""
        data = {CONF_STATION_ID: station_id}
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_reload_and_abort(
                self._get_reconfigure_entry(), unique_id=station_id, title=title, data=data
            )
        return self.async_create_entry(title=title, data=data)

    async def _async_station_name(self, station_id: str) -> str:
        """Check that the station provides data and return its name."""
        client = DwdClient(async_get_clientsession(self.hass))
        forecast, observation = await asyncio.gather(
            client.forecast(station_id), client.observation(station_id), return_exceptions=True
        )
        if isinstance(forecast, BaseException) and isinstance(observation, BaseException):
            # Only report a missing station when neither request failed otherwise
            raise observation if isinstance(forecast, DwdNotFoundError) else forecast

        for nearby in self._nearby:
            if nearby.station.id == station_id:
                return nearby.station.name
        if isinstance(forecast, StationForecast) and forecast.name:
            return forecast.name.title()
        return station_id

    async def _async_station_options(
        self, available: list[NearbyStation]
    ) -> list[SelectOptionDict]:
        """Return the options to pick a station from."""
        translations = await async_get_translations(
            self.hass, self.hass.config.language, "selector", [DOMAIN]
        )
        forecast_only = translations.get(
            f"component.{DOMAIN}.selector.station.options.forecast_only", "forecast only"
        )
        unit = self.hass.config.units.length_unit

        options = []
        for station, distance_km, elevation_difference in available:
            distance = DistanceConverter.convert(distance_km, UnitOfLength.KILOMETERS, unit)
            details = [f"{distance:.0f} {unit}"]
            if elevation_difference is not None:
                details.append(f"{elevation_difference:+.0f} m")
            if not station.measures:
                details.append(forecast_only)
            options.append(
                SelectOptionDict(
                    value=station.id, label=f"{station.name} ({station.id}): {', '.join(details)}"
                )
            )
        return options


class DwdOptionsFlow(OptionsFlowWithReload):
    """Choose where the current weather comes from."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the source of the current weather."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, self.config_entry.options
            ),
        )
