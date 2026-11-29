"""Airport graph endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from api.database import FALLBACK_HUBS, get_db_session, try_get_db_session
from api.schemas import AirportBase, AirportDetail, ErrorResponse

router = APIRouter()


@router.get("/", response_model=list[AirportBase])
def get_all_airports(
    limit: int = Query(default=50, ge=1, le=500),
    skip: int = Query(default=0, ge=0),
):
    """Return paginated airports from Neo4j."""
    query = """
    MATCH (a:Airport)
    RETURN a.IATA AS IATA, a.Name AS Name, a.City AS City, a.Country AS Country
    SKIP $skip
    LIMIT $limit
    """
    with get_db_session() as session:
        result = session.run(query, limit=limit, skip=skip)
        return [record.data() for record in result]


@router.get("/search", response_model=list[AirportDetail])
def search_airports(
    q: str = Query(..., min_length=1, description="IATA, ICAO, city, or airport name"),
    limit: int = Query(default=15, ge=1, le=100),
):
    """Search airports by IATA, ICAO, city, or name (falls back to major hubs if Neo4j is offline)."""
    term = q.strip()
    upper_term = term.upper()
    with try_get_db_session() as session:
        if session is not None:
            query = """
            MATCH (a:Airport)
            WHERE a.IATA = $upper
               OR a.ICAO = $upper
               OR toUpper(coalesce(a.City, '')) CONTAINS $upper
               OR toUpper(coalesce(a.Name, '')) CONTAINS $upper
            RETURN a.IATA AS IATA, a.Name AS Name, a.City AS City, a.Country AS Country,
                   a.ICAO AS ICAO, a.Latitude AS Latitude, a.Longitude AS Longitude,
                   a.Altitude AS Altitude, a.Timezone AS Timezone, a.DST AS DST,
                   coalesce(a.Tz, properties(a)['Tz database time zone']) AS `Tz database time zone`,
                   a.Type AS Type, a.Source AS Source
            ORDER BY CASE
                WHEN a.IATA = $upper THEN 0
                WHEN a.ICAO = $upper THEN 1
                WHEN toUpper(coalesce(a.City, '')) STARTS WITH $upper THEN 2
                ELSE 3
            END, a.Name
            LIMIT $limit
            """
            result = session.run(query, upper=upper_term, limit=limit)
            return [record.data() for record in result]

    # Graceful fallback over built-in hubs if Neo4j is offline
    matches = [
        hub
        for hub in FALLBACK_HUBS.values()
        if upper_term in hub["IATA"]
        or upper_term in (hub.get("ICAO") or "")
        or upper_term in hub["City"].upper()
        or upper_term in hub["Name"].upper()
    ]
    return matches[:limit]


@router.get("/country/{country}", response_model=list[AirportBase])
def get_airports_by_country(country: str, limit: int = Query(default=50, ge=1, le=500)):
    """Return all airports in a country."""
    query = """
    MATCH (a:Airport)
    WHERE toLower(a.Country) = toLower($country)
    RETURN a.IATA AS IATA, a.Name AS Name, a.City AS City, a.Country AS Country
    LIMIT $limit
    """
    with get_db_session() as session:
        result = session.run(query, country=country.strip(), limit=limit)
        return [record.data() for record in result]


@router.get(
    "/{iata}", response_model=AirportDetail, responses={404: {"model": ErrorResponse}}
)
def get_airport_by_iata(iata: str):
    """Return an airport by IATA (or ICAO) code."""
    code = iata.strip().upper()
    query = """
    MATCH (a:Airport)
    WHERE a.IATA = $code OR a.ICAO = $code
    RETURN a.IATA AS IATA, a.Name AS Name, a.City AS City, a.Country AS Country,
           a.ICAO AS ICAO, a.Latitude AS Latitude, a.Longitude AS Longitude,
           a.Altitude AS Altitude, a.Timezone AS Timezone, a.DST AS DST,
           coalesce(a.Tz, properties(a)['Tz database time zone']) AS `Tz database time zone`,
           a.Type AS Type, a.Source AS Source
    LIMIT 1
    """
    with get_db_session() as session:
        result = session.run(query, code=code).single()
        if not result:
            raise HTTPException(status_code=404, detail="Airport not found")
        return result.data()
