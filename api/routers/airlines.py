"""Airline graph endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from api.database import get_db_session
from api.schemas import AirlineBase, AirlineDetail, ErrorResponse

router = APIRouter()


@router.get("/", response_model=list[AirlineBase])
def get_all_airlines(
    limit: int = Query(default=50, ge=1, le=500),
    skip: int = Query(default=0, ge=0),
):
    """Return paginated airlines from Neo4j."""
    query = """
    MATCH (a:Airline)
    RETURN a.IATA AS IATA, a.Name AS Name, a.Country AS Country
    SKIP $skip
    LIMIT $limit
    """
    with get_db_session() as session:
        result = session.run(query, skip=skip, limit=limit)
        return [record.data() for record in result]


@router.get("/country/{country}", response_model=list[AirlineBase])
def get_airlines_by_country(country: str, limit: int = Query(default=50, ge=1, le=500)):
    """Return airlines based in a country (case-insensitive)."""
    query = """
    MATCH (a:Airline)
    WHERE toLower(a.Country) = toLower($country)
    RETURN a.IATA AS IATA, a.Name AS Name, a.Country AS Country
    LIMIT $limit
    """
    with get_db_session() as session:
        result = session.run(query, country=country.strip(), limit=limit)
        return [record.data() for record in result]


@router.get(
    "/{iata}", response_model=AirlineDetail, responses={404: {"model": ErrorResponse}}
)
def get_airline_by_iata(iata: str):
    """Return an airline by IATA or ICAO code."""
    code = iata.strip().upper()
    query = """
    MATCH (a:Airline)
    WHERE a.IATA = $code OR a.ICAO = $code
    RETURN a.IATA AS IATA, a.Name AS Name, a.Country AS Country,
           a.ICAO AS ICAO, a.Callsign AS Callsign, a.Alias AS Alias,
           a.Active AS Active
    ORDER BY CASE WHEN a.Active = 'Y' THEN 0 ELSE 1 END
    LIMIT 1
    """
    with get_db_session() as session:
        result = session.run(query, code=code).single()
        if not result:
            raise HTTPException(status_code=404, detail="Airline not found")
        return result.data()
