"""Airfacts Model Context Protocol (MCP) Server.

Exposes Neo4j airport/airline/route graph queries alongside real-time ADS-B traffic
and NOAA METAR/TAF weather tools for AI assistants.
"""

from __future__ import annotations

import asyncio
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # pragma: no cover - fallback for mcp 1.x
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]

from api.database import lookup_airport_code, try_get_db_session
from api.routers.airports import search_airports as api_search_airports
from api.routers.routes import get_shortest_route_path
from api.services.live_adsb import (
    enrich_aircraft_from_neo4j,
    fetch_aircraft_by_callsign,
    fetch_aircraft_near,
    resolve_callsign_route,
)
from api.services.pipeline import harvest_live_airspace, upsert_live_route_in_neo4j
from api.services.weather import fetch_metar, fetch_taf

mcp = MCPServer("airfacts")


@mcp.tool()
def search_airports(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Search airports in Neo4j by IATA code, ICAO code, city, or airport name."""
    results = api_search_airports(q=query, limit=min(max(limit, 1), 50))
    return [r if isinstance(r, dict) else r.model_dump() for r in results]


@mcp.tool()
def find_shortest_route(
    source_iata: str, destination_iata: str, max_hops: int = 3, limit: int = 3
) -> dict[str, Any]:
    """Find the top ranked flight routes (with flight numbers) between two airports in the Neo4j graph."""
    result = get_shortest_route_path(
        source=source_iata,
        destination=destination_iata,
        max_hops=min(max(max_hops, 1), 5),
        limit=min(max(limit, 1), 5),
    )
    return result.model_dump()


@mcp.tool()
async def get_airport_live_status(
    airport_code: str, radius_nm: float = 60.0, max_aircraft: int = 30
) -> dict[str, Any]:
    """Get an airport's Neo4j profile, live NOAA METAR/TAF weather, and live ADS-B traffic nearby."""
    with try_get_db_session() as session:
        airport = lookup_airport_code(airport_code, session)
        if not airport or airport.get("Latitude") is None or airport.get("Longitude") is None:
            return {"error": f"Airport '{airport_code}' not found"}

        icao = airport.get("ICAO")
        lat = float(airport["Latitude"])
        lon = float(airport["Longitude"])

        metar_coro = fetch_metar(icao) if icao and len(icao) == 4 else asyncio.sleep(0, result=None)
        taf_coro = fetch_taf(icao) if icao and len(icao) == 4 else asyncio.sleep(0, result=None)
        adsb_coro = fetch_aircraft_near(lat=lat, lon=lon, radius_nm=radius_nm, limit=max_aircraft)

        (aircraft, source), metar, taf = await asyncio.gather(adsb_coro, metar_coro, taf_coro)
        enrich_aircraft_from_neo4j(aircraft, session)

    return {
        "airport": airport,
        "feed_source": source,
        "weather": {
            "metar": metar.model_dump() if metar else None,
            "taf": taf.model_dump() if taf else None,
        },
        "nearby_aircraft_count": len(aircraft),
        "aircraft": [ac.model_dump() for ac in aircraft],
    }


@mcp.tool()
async def track_live_flight(callsign: str) -> dict[str, Any]:
    """Track a live aircraft by callsign, resolve its origin/destination route, and check Neo4j route distance."""
    aircraft, route = await asyncio.gather(
        fetch_aircraft_by_callsign(callsign),
        resolve_callsign_route(callsign),
    )
    if aircraft is None:
        return {
            "callsign": callsign.strip().upper(),
            "active": False,
            "resolved_route": route.model_dump() if route else None,
        }
    aircraft.route = route
    with try_get_db_session() as session:
        if route is not None:
            aircraft.route = upsert_live_route_in_neo4j(
                route,
                session,
                aircraft_type=aircraft.aircraft_type,
            )
        enrich_aircraft_from_neo4j([aircraft], session)
    data = aircraft.model_dump()
    data["active"] = True
    return data


@mcp.tool()
async def harvest_live_routes(
    hubs: list[str] | None = None, radius_nm: float = 120.0, max_callsigns: int = 25
) -> dict[str, Any]:
    """Scan live ADS-B traffic around airport hubs and upsert newly observed routes into Neo4j."""
    res = await harvest_live_airspace(
        hubs=hubs,
        radius_nm=min(max(radius_nm, 10.0), 250.0),
        max_callsigns=min(max(max_callsigns, 1), 60),
    )
    return res.model_dump()


@mcp.tool()
async def get_live_airspace(
    latitude: float, longitude: float, radius_nm: float = 80.0, limit: int = 50
) -> dict[str, Any]:
    """Scan live ADS-B aircraft within radius_nm (max 250 NM) of any latitude/longitude."""
    aircraft, source = await fetch_aircraft_near(
        lat=latitude, lon=longitude, radius_nm=radius_nm, limit=min(max(limit, 1), 200)
    )
    with try_get_db_session() as session:
        enrich_aircraft_from_neo4j(aircraft, session)
    return {
        "center": {"latitude": latitude, "longitude": longitude, "radius_nm": radius_nm},
        "feed_source": source,
        "count": len(aircraft),
        "aircraft": [ac.model_dump() for ac in aircraft],
    }


if __name__ == "__main__":
    mcp.run()
