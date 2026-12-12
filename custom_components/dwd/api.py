"""Client for the DWD open data server.

This module has no Home Assistant imports, so it can move to a library.
"""

import asyncio
import csv
import io
import math
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, NoReturn, cast
from xml.etree import ElementTree as ET

from aiohttp import ClientError, ClientSession, ClientTimeout

BASE_URL = "https://opendata.dwd.de/weather"
TIMEOUT = ClientTimeout(total=60)
MAX_KML_SIZE = 20 * 1024 * 1024

HOUR = timedelta(hours=1)
KELVIN = 273.15


class DwdError(Exception):
    """The DWD server could not provide the requested data."""


class DwdConnectionError(DwdError):
    """The DWD server could not be reached."""


class DwdNotFoundError(DwdError):
    """The station does not provide the requested product."""


class DwdParseError(DwdError):
    """The DWD server returned something unexpected."""


@dataclass(frozen=True, slots=True)
class Observation:
    """The latest measurements of a station."""

    time: datetime
    values: dict[str, float]
    # Fields with a value anywhere in the report, which covers about a day
    reported: frozenset[str]


@dataclass(frozen=True, slots=True, kw_only=True)
class ForecastHour:
    """The forecast for the hour that begins at start."""

    start: datetime
    temperature: float | None = None
    dew_point: float | None = None
    humidity: float | None = None
    pressure: float | None = None
    cloud_coverage: float | None = None
    visibility: float | None = None
    wind_speed: float | None = None
    wind_bearing: float | None = None
    wind_gust: float | None = None
    weather: float | None = None
    precipitation: float | None = None
    precipitation_probability: float | None = None
    thunderstorm_probability: float | None = None
    fog_probability: float | None = None
    freezing_rain_probability: float | None = None
    snow_probability: float | None = None
    sunshine: float | None = None
    global_radiation: float | None = None


@dataclass(frozen=True, slots=True)
class StationForecast:
    """The MOSMIX forecast of a station."""

    name: str
    latitude: float
    longitude: float
    issued: datetime
    hours: list[ForecastHour]


# Field: (column, how long a value stays meaningful when newer reports lack it).
# Many stations only report some values every 3, 6 or 24 hours. Values that
# describe the last hour are never carried over.
_OBSERVATION_FIELDS: dict[str, tuple[str, timedelta]] = {
    "weather": ("present_weather", HOUR),
    "temperature": ("dry_bulb_temperature_at_2_meter_above_ground", 3 * HOUR),
    "dew_point": ("dew_point_temperature_at_2_meter_above_ground", 3 * HOUR),
    "ground_temperature": ("temperature_at_5_cm_above_ground", 3 * HOUR),
    "water_temperature": ("sea/water_temperature", 24 * HOUR),
    "humidity": ("relative_humidity", 3 * HOUR),
    "pressure": ("pressure_reduced_to_mean_sea_level", 3 * HOUR),
    "cloud_coverage": ("cloud_cover_total", 3 * HOUR),
    "cloud_base": ("height_of_base_of_lowest_cloud_above_station", HOUR),
    "visibility": ("horizontal_visibility", 3 * HOUR),
    "wind_speed": ("mean_wind_speed_during last_10_min_at_10_meters_above_ground", 3 * HOUR),
    "wind_bearing": (
        "mean_wind_direction_during_last_10 min_at_10_meters_above_ground",
        3 * HOUR,
    ),
    "wind_gust": ("maximum_wind_speed_last_hour", timedelta()),
    "precipitation": ("precipitation_amount_last_hour", timedelta()),
    "precipitation_24h": ("precipitation_amount_last_24_hours", 24 * HOUR),
    "snow_depth": ("total_snow_depth", 24 * HOUR),
    "sunshine": ("total_time_of_sunshine_during_last_hour", timedelta()),
    "global_radiation": ("global_radiation_last_hour", timedelta()),
}


def _celsius(value: float) -> float:
    return round(value - KELVIN, 1)


def _kmh(value: float) -> float:
    return round(value * 3.6, 1)


# Field: (MOSMIX element, conversion to the unit of the matching observation)
# https://opendata.dwd.de/weather/lib/MetElementDefinition.xml
_INSTANT_ELEMENTS: dict[str, tuple[str, Callable[[float], float]]] = {
    "temperature": ("TTT", _celsius),
    "dew_point": ("Td", _celsius),
    "pressure": ("PPPP", lambda value: round(value / 100, 1)),
    "cloud_coverage": ("Neff", float),
    "visibility": ("VV", lambda value: round(value / 1000, 1)),
    "wind_speed": ("FF", _kmh),
    "wind_bearing": ("DD", float),
}
# DWD stamps these with the end of the hour they describe
_LAST_HOUR_ELEMENTS: dict[str, tuple[str, Callable[[float], float]]] = {
    "weather": ("ww", float),
    "wind_gust": ("FX1", _kmh),
    "precipitation": ("RR1c", float),
    "precipitation_probability": ("wwP", float),
    "thunderstorm_probability": ("wwT", float),
    "fog_probability": ("wwM", float),
    "freezing_rain_probability": ("wwF", float),
    "snow_probability": ("wwS", float),
    "sunshine": ("SunD1", lambda value: round(value / 60, 1)),
    "global_radiation": ("Rad1h", lambda value: round(value / 3.6, 1)),
}
_ELEMENTS = {element for element, _ in (*_INSTANT_ELEMENTS.values(), *_LAST_HOUR_ELEMENTS.values())}


def _observed_value(row: list[str], column: int) -> float | None:
    """Return a measurement, or None when the station did not report it."""
    text = row[column] if column < len(row) else ""
    return None if text in ("", "---") else float(text.replace(",", "."))


def parse_observation(body: bytes) -> Observation:
    """Parse a POI weather report, whose newest row comes first."""
    try:
        rows = list(csv.reader(body.decode(errors="replace").splitlines(), delimiter=";"))
        # The column names are followed by a row of units and a row in German
        header = rows[0]
        reports = [
            (datetime.strptime(f"{row[0]} {row[1]}", "%d.%m.%y %H:%M").replace(tzinfo=UTC), row)
            for row in rows[3:]
            if row
        ]
        newest = reports[0][0]
        values: dict[str, float] = {}
        reported: set[str] = set()
        for field, (name, keep) in _OBSERVATION_FIELDS.items():
            if name not in header:
                continue
            column = header.index(name)
            for time, row in reports:
                if (value := _observed_value(row, column)) is None:
                    continue
                reported.add(field)
                if newest - time <= keep:
                    values[field] = value
                break
    except (IndexError, ValueError) as err:
        raise DwdParseError("Unexpected weather report format") from err
    return Observation(newest, values, frozenset(reported))


def _relative_humidity(temperature: float, dew_point: float) -> int:
    """Return the relative humidity, using the Magnus formula."""

    def pressure(celsius: float) -> float:
        return math.exp(17.625 * celsius / (243.04 + celsius))

    return min(100, round(100 * pressure(dew_point) / pressure(temperature)))


def _unzip(body: bytes) -> bytes:
    """Return the KML document of a KMZ archive."""
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        kml = next((info for info in archive.infolist() if info.filename.endswith(".kml")), None)
        if kml is None or kml.file_size > MAX_KML_SIZE:
            raise DwdParseError("Unexpected forecast archive")
        return archive.read(kml)


class _NoDoctype(ET.TreeBuilder):
    """Refuse a DOCTYPE, without which XML cannot declare harmful entities."""

    def doctype(self, name: str, pubid: str | None, system: str | None) -> NoReturn:
        """Reject the document before it can use any entity."""
        raise DwdParseError("Unexpected DOCTYPE in forecast")


def _text(root: ET.Element, path: str) -> str:
    """Return the text of an element that has to exist."""
    if not (text := root.findtext(path)):
        raise DwdParseError(f"Forecast has no {path}")
    return text


def parse_forecast(body: bytes) -> StationForecast:
    """Parse a MOSMIX forecast."""
    try:
        parser = ET.XMLParser(target=_NoDoctype())  # noqa: S314
        root = ET.fromstring(_unzip(body), parser)  # noqa: S314
        times = [
            datetime.fromisoformat(step.text or "") for step in root.iterfind(".//{*}TimeStep")
        ]
        elements: dict[str, list[str]] = {}
        for forecast in root.iterfind(".//{*}Forecast"):
            name = next(iter(forecast.attrib.values()))
            if name in _ELEMENTS:
                elements[name] = _text(forecast, "{*}value").split()

        def value(element: str, convert: Callable[[float], float], step: int) -> float | None:
            series = elements.get(element, ())
            if step >= len(series) or series[step] == "-":
                return None
            return convert(float(series[step]))

        hours = []
        for step, start in enumerate(times[:-1]):
            fields: dict[str, Any] = {
                field: value(element, convert, step)
                for field, (element, convert) in _INSTANT_ELEMENTS.items()
            } | {
                field: value(element, convert, step + 1)
                for field, (element, convert) in _LAST_HOUR_ELEMENTS.items()
            }
            if fields["temperature"] is not None and fields["dew_point"] is not None:
                fields["humidity"] = _relative_humidity(fields["temperature"], fields["dew_point"])
            hours.append(ForecastHour(start=start, **fields))

        longitude, latitude, *_ = _text(root, ".//{*}Point/{*}coordinates").split(",")
        return StationForecast(
            name=root.findtext(".//{*}Placemark/{*}description", ""),
            latitude=float(latitude),
            longitude=float(longitude),
            issued=datetime.fromisoformat(_text(root, ".//{*}IssueTime")),
            hours=hours,
        )
    except (ET.ParseError, StopIteration, ValueError, zipfile.BadZipFile) as err:
        raise DwdParseError("Unexpected forecast format") from err


class DwdClient:
    """Download station data, transferring and parsing it only when it changed."""

    def __init__(self, session: ClientSession) -> None:
        """Initialize the client."""
        self._session = session
        self._cache: dict[str, tuple[str, Any]] = {}

    async def observation(self, station_id: str) -> Observation:
        """Return the latest measurements of a station."""
        return await self._fetch(
            f"{BASE_URL}/weather_reports/poi/{station_id:_<5}-BEOB.csv", parse_observation
        )

    async def forecast(self, station_id: str) -> StationForecast:
        """Return the forecast of a station."""
        return await self._fetch(
            f"{BASE_URL}/local_forecasts/mos/MOSMIX_L/single_stations/"
            f"{station_id}/kml/MOSMIX_L_LATEST_{station_id}.kmz",
            parse_forecast,
        )

    async def _fetch[T](self, url: str, parse: Callable[[bytes], T]) -> T:
        """Return the parsed document at url, from the cache when it is unchanged."""
        etag, cached = self._cache.get(url, (None, None))
        try:
            async with self._session.get(
                url, headers={"If-None-Match": etag} if etag else None, timeout=TIMEOUT
            ) as response:
                if response.status == 304 and cached is not None:
                    return cast(T, cached)
                if response.status == 404:
                    raise DwdNotFoundError(f"{url} does not exist")
                response.raise_for_status()
                body = await response.read()
                etag = response.headers.get("ETag")
        except (ClientError, TimeoutError) as err:
            raise DwdConnectionError(f"Error fetching {url}: {err!r}") from err

        result = await asyncio.get_running_loop().run_in_executor(None, parse, body)
        if etag:
            self._cache[url] = (etag, result)
        return result
