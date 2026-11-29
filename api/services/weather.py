"""Free live aviation weather (METAR & TAF) powered by NOAA AviationWeather.gov."""

from __future__ import annotations

import os
from typing import Any

import httpx

from api.schemas import MetarReport, TafReport
from api.services.cache import weather_cache

NOAA_WEATHER_BASE_URL = os.getenv(
    "NOAA_WEATHER_BASE_URL", "https://aviationweather.gov/api/data"
).rstrip("/")
USER_AGENT = "Airfacts/3.0 (+https://github.com/catlikeflyer/airfacts)"


def _parse_metar(raw: dict[str, Any]) -> MetarReport | None:
    icao = raw.get("icaoId")
    raw_ob = raw.get("rawOb")
    if not icao or not raw_ob:
        return None
    visib = raw.get("visib")
    return MetarReport(
        icao=str(icao).upper(),
        station_name=raw.get("name"),
        raw_text=str(raw_ob),
        flight_category=raw.get("fltCat"),
        temp_c=float(raw["temp"]) if isinstance(raw.get("temp"), (int, float)) else None,
        dewpoint_c=float(raw["dewp"]) if isinstance(raw.get("dewp"), (int, float)) else None,
        wind_dir_deg=raw.get("wdir"),
        wind_speed_kt=int(raw["wspd"]) if isinstance(raw.get("wspd"), (int, float)) else None,
        wind_gust_kt=int(raw["wgst"]) if isinstance(raw.get("wgst"), (int, float)) else None,
        visibility_sm=str(visib) if visib is not None else None,
        altimeter_hpa=round(float(raw["altim"]), 1)
        if isinstance(raw.get("altim"), (int, float))
        else None,
        observed_at=raw.get("reportTime"),
    )


def _parse_taf(raw: dict[str, Any]) -> TafReport | None:
    icao = raw.get("icaoId")
    raw_taf = raw.get("rawTAF") or raw.get("rawOb")
    if not icao or not raw_taf:
        return None
    return TafReport(
        icao=str(icao).upper(),
        raw_text=str(raw_taf),
        issued_at=raw.get("issueTime"),
        valid_from=raw.get("validTimeFrom"),
        valid_to=raw.get("validTimeTo"),
    )


async def fetch_metar(
    icao: str,
    http_client: httpx.AsyncClient | None = None,
) -> MetarReport | None:
    """Fetch current METAR observation for a 4-letter ICAO station code."""
    clean_icao = icao.strip().upper()
    if len(clean_icao) != 4:
        return None
    cache_key = f"metar:{clean_icao}"
    if cache_key in weather_cache:
        cached = weather_cache[cache_key]
        return cached.model_copy(deep=True) if cached else None

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=8.0, headers={"User-Agent": USER_AGENT})
    try:
        resp = await client.get(
            f"{NOAA_WEATHER_BASE_URL}/metar",
            params={"ids": clean_icao, "format": "json"},
        )
        if resp.status_code == 204:
            weather_cache[cache_key] = None
            return None
        resp.raise_for_status()
        items = resp.json()
        if isinstance(items, list) and items:
            parsed = _parse_metar(items[0])
            weather_cache[cache_key] = parsed
            return parsed.model_copy(deep=True) if parsed else None
        weather_cache[cache_key] = None
        return None
    except (httpx.HTTPError, ValueError):
        return None
    finally:
        if owns_client:
            await client.aclose()


async def fetch_taf(
    icao: str,
    http_client: httpx.AsyncClient | None = None,
) -> TafReport | None:
    """Fetch current TAF forecast for a 4-letter ICAO station code."""
    clean_icao = icao.strip().upper()
    if len(clean_icao) != 4:
        return None
    cache_key = f"taf:{clean_icao}"
    if cache_key in weather_cache:
        cached = weather_cache[cache_key]
        return cached.model_copy(deep=True) if cached else None

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=8.0, headers={"User-Agent": USER_AGENT})
    try:
        resp = await client.get(
            f"{NOAA_WEATHER_BASE_URL}/taf",
            params={"ids": clean_icao, "format": "json"},
        )
        if resp.status_code == 204:
            weather_cache[cache_key] = None
            return None
        resp.raise_for_status()
        items = resp.json()
        if isinstance(items, list) and items:
            parsed = _parse_taf(items[0])
            weather_cache[cache_key] = parsed
            return parsed.model_copy(deep=True) if parsed else None
        weather_cache[cache_key] = None
        return None
    except (httpx.HTTPError, ValueError):
        return None
    finally:
        if owns_client:
            await client.aclose()
