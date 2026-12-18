from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.integrations.weather import WeatherCity, WeatherReading, WeatherUnavailable
from app.web.dependencies import page_context, templates
from app.web.security import require_csrf


router = APIRouter()
_WEATHER_UNAVAILABLE = "Weather is temporarily unavailable."
_LOCATION_INVALID = "Enter a valid location."
_QUERY_INVALID = "Enter a city name between 2 and 100 characters."
_CITY_INVALID = "Choose a city from the search results."
_LOCATION_BODY_LIMIT = 256


def _render_weather(
    request: Request,
    *,
    city_query: str = "",
    city_results: tuple[WeatherCity, ...] = (),
    searched: bool = False,
    error: str = "",
    status_code: int = 200,
):
    return templates(request).TemplateResponse(
        request=request,
        name="weather.html",
        context=page_context(
            request,
            page_title="Weather",
            saved_city=request.app.state.profile_store.read_weather_city(),
            city_query=city_query,
            city_results=city_results,
            searched=searched,
            weather_available=request.app.state.weather_provider is not None,
            error=error,
        ),
        status_code=status_code,
    )


@router.get("/weather")
def weather_page(request: Request):
    return _render_weather(request)


@router.post("/weather/search")
async def search_weather_cities(request: Request):
    async with request.form(max_files=0, max_fields=2) as form:
        require_csrf(request, form.get("csrf_token"))
        query = " ".join(str(form.get("q", "")).split())
    if not 2 <= len(query) <= 100:
        return await run_in_threadpool(
            _render_weather, request, city_query=query[:100], error=_QUERY_INVALID, status_code=400
        )
    provider = request.app.state.weather_provider
    try:
        if provider is None:
            raise WeatherUnavailable()
        results = await run_in_threadpool(provider.search, query)
    except WeatherUnavailable:
        return await run_in_threadpool(
            _render_weather, request, city_query=query, error=_WEATHER_UNAVAILABLE, status_code=503
        )
    except ValueError:
        return await run_in_threadpool(
            _render_weather, request, city_query=query, error=_QUERY_INVALID, status_code=400
        )
    return await run_in_threadpool(
        _render_weather, request, city_query=query, city_results=tuple(results), searched=True
    )


@router.post("/weather/city")
async def save_weather_city(request: Request):
    async with request.form(max_files=0, max_fields=2) as form:
        require_csrf(request, form.get("csrf_token"))
        raw_id = str(form.get("city_id", "")).strip()
    if not raw_id.isascii() or not raw_id.isdecimal() or len(raw_id) > 19:
        raise ValueError(_CITY_INVALID)
    city_id = int(raw_id)
    if not 0 < city_id <= 2**63 - 1:
        raise ValueError(_CITY_INVALID)

    provider = request.app.state.weather_provider
    try:
        if provider is None:
            raise WeatherUnavailable()
        city = await run_in_threadpool(provider.city, city_id)
    except WeatherUnavailable:
        return await run_in_threadpool(_render_weather, request, error=_WEATHER_UNAVAILABLE, status_code=503)
    except ValueError:
        raise ValueError(_CITY_INVALID) from None

    await run_in_threadpool(request.app.state.profile_store.set_weather_city, city)
    return RedirectResponse("/weather?message=City+saved", status_code=303)


@router.post("/weather/city/clear")
async def clear_weather_city(request: Request):
    async with request.form(max_files=0, max_fields=1) as form:
        require_csrf(request, form.get("csrf_token"))
    await run_in_threadpool(request.app.state.profile_store.clear_weather_city)
    return RedirectResponse("/weather?message=Saved+city+cleared", status_code=303)


@router.get("/weather/conditions")
def weather_conditions(request: Request):
    city = request.app.state.profile_store.read_weather_city()
    if city is None:
        return Response(status_code=204)

    provider = request.app.state.weather_provider
    if provider is None:
        raise HTTPException(503, _WEATHER_UNAVAILABLE)
    try:
        return _weather_reading(city.label, provider.current(city.latitude, city.longitude))
    except (WeatherUnavailable, ValueError):
        raise HTTPException(503, _WEATHER_UNAVAILABLE) from None


@router.post("/weather/current-location")
async def weather_current_location(request: Request):
    require_csrf(request, request.headers.get("X-CSRF-Token"))
    latitude, longitude = await _approximate_location(request)
    provider = request.app.state.weather_provider
    if provider is None:
        raise HTTPException(503, _WEATHER_UNAVAILABLE)
    try:
        reading = await run_in_threadpool(provider.current, latitude, longitude)
    except (WeatherUnavailable, ValueError):
        raise HTTPException(503, _WEATHER_UNAVAILABLE) from None
    return _weather_reading("Near you", reading)


async def _approximate_location(request: Request) -> tuple[float, float]:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(415, "Send a JSON location.")

    length = request.headers.get("content-length", "")
    if length.isascii() and length.isdecimal() and (len(length) > 20 or int(length) > _LOCATION_BODY_LIMIT):
        raise HTTPException(413, "Location request is too large.")
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > _LOCATION_BODY_LIMIT:
            raise HTTPException(413, "Location request is too large.")
        content.extend(chunk)
    try:
        location = json.loads(content)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(400, _LOCATION_INVALID) from None
    if not isinstance(location, dict) or location.keys() != {"latitude", "longitude"}:
        raise HTTPException(400, _LOCATION_INVALID)
    return _coordinate(location["latitude"], 90), _coordinate(location["longitude"], 180)


def _coordinate(value: object, limit: int) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not -limit <= value <= limit:
        raise HTTPException(400, _LOCATION_INVALID)
    return round(float(value), 1)


def _weather_reading(city: str, reading: WeatherReading) -> dict[str, object]:
    return {
        "city": city,
        "temperature_f": reading.temperature_f,
        "conditions": reading.conditions,
        "observed_at": reading.observed_at,
        "stale": reading.stale,
    }
