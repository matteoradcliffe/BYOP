from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from http.client import HTTPException, HTTPSConnection
import json
from math import isfinite
from threading import Lock
from time import monotonic
from urllib.parse import urlencode, urlsplit


_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_SEARCH_URL = "https://geocoding-api.open-meteo.com/v1/search"
_CITY_URL = "https://geocoding-api.open-meteo.com/v1/get"
_REQUEST_TIMEOUT_SECONDS = 3.5
_RESPONSE_LIMIT_BYTES = 64 * 1024
_SEARCH_LIMIT = 6
_FRESH_SECONDS = 10 * 60
_STALE_SECONDS = 6 * 60 * 60
_CACHE_SIZE = 24

_CONDITIONS = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Freezing fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Heavy drizzle",
    56: "Light freezing drizzle",
    57: "Heavy freezing drizzle",
    61: "Light rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Light snow",
    73: "Moderate snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Light rain showers",
    81: "Moderate rain showers",
    82: "Heavy rain showers",
    85: "Light snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with light hail",
    97: "Heavy thunderstorm",
    99: "Thunderstorm with heavy hail",
}

_Query = dict[str, str | int | float]


class WeatherUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class WeatherCity:
    id: int
    label: str
    latitude: float
    longitude: float


@dataclass(frozen=True)
class WeatherReading:
    temperature_f: float
    conditions: str
    observed_at: str
    stale: bool = False


class OpenMeteoWeather:
    """Fetch forecast and city data, with a small in-memory forecast cache."""

    def __init__(
        self,
        *,
        get_json: Callable[[str, _Query], object] | None = None,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._get_json = _request_json if get_json is None else get_json
        self._clock = clock
        self._cache: OrderedDict[tuple[float, float], tuple[float, WeatherReading]] = OrderedDict()
        self._cache_lock = Lock()

    def search(self, query: str) -> tuple[WeatherCity, ...]:
        query = query.strip()
        if len(query) < 2:
            return ()
        if len(query) > 100:
            raise ValueError("Enter a city or postal code of up to 100 characters.")
        data = self._payload(_SEARCH_URL, {"name": query, "count": _SEARCH_LIMIT, "language": "en"})
        results = data.get("results", [])
        if not isinstance(results, list):
            raise WeatherUnavailable("Location search is temporarily unavailable.")

        cities: dict[int, WeatherCity] = {}
        for row in results[:_SEARCH_LIMIT]:
            try:
                city = _parse_city(row)
            except ValueError:
                continue
            cities.setdefault(city.id, city)
        if results and not cities:
            raise WeatherUnavailable("Location search is temporarily unavailable.")
        return tuple(cities.values())

    def city(self, city_id: int) -> WeatherCity:
        if not _valid_city_id(city_id):
            raise ValueError("Choose a valid city from the search results.")
        data = self._payload(_CITY_URL, {"id": city_id, "language": "en"})
        try:
            city = _parse_city(data)
        except ValueError:
            raise WeatherUnavailable("The selected location is unavailable.") from None
        if city.id != city_id:
            raise WeatherUnavailable("The selected location is unavailable.")
        return city

    def current(self, latitude: float, longitude: float) -> WeatherReading:
        latitude, longitude = _coordinates(latitude, longitude)
        # Round before sending requests so the provider and cache receive only approximate coordinates.
        key = (round(latitude, 1), round(longitude, 1))
        started_at = self._clock()
        with self._cache_lock:
            cached = self._cache.get(key)
            if cached is not None and started_at - cached[0] < _FRESH_SECONDS:
                self._cache.move_to_end(key)
                return cached[1]

        try:
            reading = self._forecast(*key)
        except WeatherUnavailable:
            with self._cache_lock:
                cached = self._cache.get(key)
                if cached is not None:
                    age = self._clock() - cached[0]
                    if age < _STALE_SECONDS:
                        self._cache.move_to_end(key)
                        return replace(cached[1], stale=age >= _FRESH_SECONDS)
                    del self._cache[key]
            raise

        with self._cache_lock:
            cached = self._cache.get(key)
            if cached is not None and cached[0] > started_at:
                self._cache.move_to_end(key)
                return cached[1]
            self._cache[key] = (self._clock(), reading)
            self._cache.move_to_end(key)
            if len(self._cache) > _CACHE_SIZE:
                self._cache.popitem(last=False)
        return reading

    def _forecast(self, latitude: float, longitude: float) -> WeatherReading:
        payload = self._payload(
            _FORECAST_URL,
            {
                "latitude": latitude,
                "longitude": longitude,
                "current": "temperature_2m,weather_code",
                "temperature_unit": "fahrenheit",
                "timeformat": "unixtime",
            },
        )
        current = payload.get("current")
        if not isinstance(current, dict):
            raise WeatherUnavailable("Current conditions are temporarily unavailable.")
        try:
            temperature = _finite_number(current.get("temperature_2m"))
            code = current.get("weather_code")
            timestamp = current.get("time")
            if type(code) is not int or code < 0 or type(timestamp) is not int or timestamp <= 0:
                raise ValueError("Invalid weather data.")
            observed_at = datetime.fromtimestamp(timestamp, UTC).isoformat()
        except (ValueError, OSError, OverflowError):
            raise WeatherUnavailable("Current conditions are temporarily unavailable.") from None
        return WeatherReading(temperature, _CONDITIONS.get(code, "Unknown conditions"), observed_at)

    def _payload(self, url: str, params: _Query) -> dict[str, object]:
        try:
            data = self._get_json(url, params)
        except (OSError, HTTPException, ValueError):
            raise WeatherUnavailable("The weather provider is temporarily unavailable.") from None
        if not isinstance(data, dict) or data.get("error") is True:
            raise WeatherUnavailable("The weather provider is temporarily unavailable.")
        return data


def _request_json(url: str, params: _Query) -> object:
    # Direct HTTPS avoids forwarding requests on redirects or logging the query URL.
    endpoint = urlsplit(url)
    with closing(HTTPSConnection(endpoint.netloc, timeout=_REQUEST_TIMEOUT_SECONDS)) as connection:
        connection.request("GET", f"{endpoint.path}?{urlencode(params)}", headers={"Accept": "application/json"})
        with connection.getresponse() as response:
            if response.status != 200:
                raise WeatherUnavailable("The weather provider is temporarily unavailable.")
            content = response.read(_RESPONSE_LIMIT_BYTES + 1)
    if len(content) > _RESPONSE_LIMIT_BYTES:
        raise WeatherUnavailable("The weather provider is temporarily unavailable.")
    return json.loads(content)


def _finite_number(value: object) -> float:
    if not isinstance(value, (float, int)) or isinstance(value, bool):
        raise ValueError("Expected a finite number.")
    try:
        number = float(value)
    except OverflowError:
        raise ValueError("Expected a finite number.") from None
    if not isfinite(number):
        raise ValueError("Expected a finite number.")
    return number


def _coordinates(latitude: object, longitude: object) -> tuple[float, float]:
    lat = _finite_number(latitude)
    lon = _finite_number(longitude)
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("Choose a valid latitude and longitude.")
    return lat, lon


def _valid_city_id(value: object) -> bool:
    return type(value) is int and 0 < value <= 2**63 - 1


def _parse_city(row: object) -> WeatherCity:
    if not isinstance(row, dict) or not _valid_city_id(row.get("id")):
        raise ValueError("Invalid city data.")
    latitude, longitude = _coordinates(row.get("latitude"), row.get("longitude"))
    parts: dict[str, str] = {}
    for key in ("name", "admin1", "country"):
        value = row.get(key)
        text = " ".join(value.split()) if isinstance(value, str) else ""
        if key == "name" and not text:
            raise ValueError("Invalid city data.")
        if text:
            parts.setdefault(text.casefold(), text)
    label = ", ".join(parts.values())[:160]
    return WeatherCity(row["id"], label, latitude, longitude)
