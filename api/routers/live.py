"""Real-time ADS-B airspace, airport radar, and flight tracking endpoints."""

from __future__ import annotations

import asyncio

import httpx
from fastapi import APIRouter, HTTPException, Query, Request

from api.database import lookup_airport_code, try_get_db_session
from api.schemas import (
    AirportDetail,
    ErrorResponse,
    LiveAircraft,
    LiveAirspaceResponse,
    ResolvedFlightRoute,
)
from api.services.live_adsb import (
    enrich_aircraft_from_neo4j,
    fetch_aircraft_by_callsign,
    fetch_aircraft_near,
    resolve_callsign_route,
)
from api.services.pipeline import upsert_live_route_in_neo4j
from api.services.weather import fetch_metar

router = APIRouter()


def _get_http_client(request: Request) -> httpx.AsyncClient | None:
    client = getattr(request.app.state, "http_client", None)
    if client is not None and not client.is_closed:
        return client
    return None


@router.get("/nearby", response_model=LiveAirspaceResponse)
async def get_live_nearby(
    request: Request,
    lat: float = Query(..., ge=-90.0, le=90.0, description="Center latitude"),
    lon: float = Query(..., ge=-180.0, le=180.0, description="Center longitude"),
    radius_nm: float = Query(default=80.0, ge=5.0, le=250.0, description="Search radius in NM"),
    limit: int = Query(default=150, ge=1, le=400),
):
    """Return live ADS-B aircraft around any coordinate, enriched with Neo4j airline metadata."""
    client = _get_http_client(request)
    aircraft, source = await fetch_aircraft_near(
        lat=lat, lon=lon, radius_nm=radius_nm, limit=limit, http_client=client
    )
    with try_get_db_session() as session:
        enrich_aircraft_from_neo4j(aircraft, session)

    return LiveAirspaceResponse(
        center_lat=lat,
        center_lon=lon,
        radius_nm=radius_nm,
        total_aircraft=len(aircraft),
        feed_source=source,
        aircraft=aircraft,
    )


@router.get(
    "/airport/{code}",
    response_model=LiveAirspaceResponse,
    responses={404: {"model": ErrorResponse}},
)
async def get_live_around_airport(
    code: str,
    request: Request,
    radius_nm: float = Query(default=75.0, ge=5.0, le=250.0, description="Radar radius in NM"),
    limit: int = Query(default=150, ge=1, le=400),
):
    """Return live ADS-B traffic + live NOAA METAR weather around a Neo4j airport (by IATA or ICAO)."""
    with try_get_db_session() as session:
        airport_data = lookup_airport_code(code, session)
        if not airport_data or airport_data.get("Latitude") is None or airport_data.get("Longitude") is None:
            raise HTTPException(
                status_code=404,
                detail=f"Airport '{code.upper()}' not found or missing coordinates",
            )
        airport_detail = AirportDetail(**airport_data)

        client = _get_http_client(request)
        icao = airport_detail.ICAO
        metar_task = (
            fetch_metar(icao, http_client=client)
            if icao and len(icao) == 4
            else asyncio.sleep(0, result=None)
        )
        adsb_task = fetch_aircraft_near(
            lat=float(airport_detail.Latitude),
            lon=float(airport_detail.Longitude),
            radius_nm=radius_nm,
            limit=limit,
            http_client=client,
        )
        (aircraft, source), metar = await asyncio.gather(adsb_task, metar_task)
        enrich_aircraft_from_neo4j(aircraft, session)

    return LiveAirspaceResponse(
        center_lat=float(airport_detail.Latitude),
        center_lon=float(airport_detail.Longitude),
        radius_nm=radius_nm,
        total_aircraft=len(aircraft),
        feed_source=source,
        airport=airport_detail,
        weather=metar,
        aircraft=aircraft,
    )


@router.get(
    "/flight/{callsign}",
    response_model=LiveAircraft,
    responses={404: {"model": ErrorResponse}},
)
async def get_live_flight(callsign: str, request: Request):
    """Track a live aircraft by callsign and resolve its origin/destination + Neo4j route context."""
    client = _get_http_client(request)
    aircraft, resolved_route = await asyncio.gather(
        fetch_aircraft_by_callsign(callsign, http_client=client),
        resolve_callsign_route(callsign, http_client=client),
    )
    if aircraft is None:
        raise HTTPException(
            status_code=404,
            detail=f"No active airborne ADS-B target found for callsign '{callsign.upper()}'",
        )
    aircraft.route = resolved_route
    with try_get_db_session() as session:
        if resolved_route is not None:
            aircraft.route = upsert_live_route_in_neo4j(
                resolved_route,
                session,
                aircraft_type=aircraft.aircraft_type,
            )
        enrich_aircraft_from_neo4j([aircraft], session)
    return aircraft


@router.get(
    "/route/{callsign}",
    response_model=ResolvedFlightRoute,
    responses={404: {"model": ErrorResponse}},
)
async def get_resolved_flight_route(callsign: str, request: Request):
    """Resolve a callsign's origin/destination airports and write-through upsert into Neo4j."""
    client = _get_http_client(request)
    resolved = await resolve_callsign_route(callsign, http_client=client)
    if resolved is None:
        raise HTTPException(
            status_code=404,
            detail=f"Could not resolve schedule route for callsign '{callsign.upper()}'",
        )
    with try_get_db_session() as session:
        if session is not None and resolved.origin and resolved.destination:
            resolved = upsert_live_route_in_neo4j(resolved, session)
    return resolved
