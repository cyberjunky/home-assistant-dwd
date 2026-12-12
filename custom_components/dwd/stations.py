"""The bundled list of DWD stations.

scripts/update_stations generates stations.json.
"""

import json
from pathlib import Path
from typing import NamedTuple

from homeassistant.util.location import distance

# A station without measurements has to be this much closer to be suggested
NO_MEASUREMENTS_PENALTY_KM = 25
# Weather differs about as much over 100 m of elevation as over 10 km
KM_PER_METER_ELEVATION = 0.1


class Station(NamedTuple):
    """A station that has a forecast, and possibly measurements."""

    id: str
    name: str
    latitude: float
    longitude: float
    elevation: float
    measures: bool


class NearbyStation(NamedTuple):
    """A station as seen from a location."""

    station: Station
    distance_km: float
    elevation_difference: float | None

    @property
    def mismatch(self) -> float:
        """Return how badly the station represents the location."""
        return (
            self.distance_km
            + abs(self.elevation_difference or 0) * KM_PER_METER_ELEVATION
            + (0 if self.station.measures else NO_MEASUREMENTS_PENALTY_KM)
        )


def nearby_stations(
    latitude: float, longitude: float, elevation: float | None, limit: int
) -> list[NearbyStation]:
    """Return the closest stations, closest first. Reads from disk."""
    path = Path(__file__).with_name("stations.json")
    stations = [Station(*row) for row in json.loads(path.read_text(encoding="utf-8"))]
    nearby = [
        NearbyStation(
            station,
            (distance(latitude, longitude, station.latitude, station.longitude) or 0) / 1000,
            None if elevation is None else station.elevation - elevation,
        )
        for station in stations
    ]
    return sorted(nearby, key=lambda item: item.distance_km)[:limit]
