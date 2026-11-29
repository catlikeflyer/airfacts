"""Live airport weather (METAR & TAF) endpoints."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request

from api.database import lookup_airport_code, try_get_db_session
from api.schemas import ErrorResponse, WeatherResponse
from api.services.weather import fetch_metar, fetch_taf

router = APIRouter()


@router.get(
    "/{code}",
    response_model=WeatherResponse,
    responses={404: {"model": ErrorResponse}},
)
async def get_airport_weather(code: str, request: Request):
    """Fetch live NOAA METAR & TAF reports for an airport (by 3-letter IATA or 4-letter ICAO)."""
    clean = code.strip().upper()
    icao = clean if len(clean) == 4 else None
    iata = clean if len(clean) == 3 else None
    airport_name = None

    with try_get_db_session() as session:
        airport = lookup_airport_code(clean, session)
        if airport:
            icao = airport.get("ICAO") or icao
            iata = airport.get("IATA") or iata
            airport_name = airport.get("Name")

    if not icao or len(icao) != 4:
        raise HTTPException(
            status_code=404,
            detail=f"Could not resolve a 4-letter ICAO weather station code for '{clean}'",
        )

    client = getattr(request.app.state, "http_client", None)
    metar, taf = await asyncio.gather(
        fetch_metar(icao, http_client=client),
        fetch_taf(icao, http_client=client),
    )

    return WeatherResponse(
        query_code=clean,
        icao=icao,
        iata=iata,
        airport_name=airport_name,
        metar=metar,
        taf=taf,
    )
