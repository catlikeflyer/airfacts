"""Serverless-friendly Neo4j driver and session management."""

from __future__ import annotations

import os
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

try:
    import certifi

    if os.environ.get("SSL_CERT_FILE") in (None, "", "/etc/ssl/cert.pem"):
        os.environ["SSL_CERT_FILE"] = certifi.where()
except ImportError:
    pass

from dotenv import load_dotenv
from fastapi import HTTPException
from neo4j import Driver, GraphDatabase
from neo4j.exceptions import Neo4jError, ServiceUnavailable

load_dotenv()

_driver: Driver | None = None

# Minimal major-hub fallback used ONLY when Neo4j is temporarily offline/waking up
# so live ADS-B radar and NOAA weather remain usable.
FALLBACK_HUBS: dict[str, dict[str, Any]] = {
    "JFK": {"IATA": "JFK", "ICAO": "KJFK", "Name": "John F Kennedy International Airport", "City": "New York", "Country": "United States", "Latitude": 40.6398, "Longitude": -73.7789, "Altitude": 13},
    "LAX": {"IATA": "LAX", "ICAO": "KLAX", "Name": "Los Angeles International Airport", "City": "Los Angeles", "Country": "United States", "Latitude": 33.9425, "Longitude": -118.4081, "Altitude": 125},
    "ORD": {"IATA": "ORD", "ICAO": "KORD", "Name": "Chicago O'Hare International Airport", "City": "Chicago", "Country": "United States", "Latitude": 41.9786, "Longitude": -87.9048, "Altitude": 672},
    "ATL": {"IATA": "ATL", "ICAO": "KATL", "Name": "Hartsfield Jackson Atlanta International Airport", "City": "Atlanta", "Country": "United States", "Latitude": 33.6367, "Longitude": -84.4281, "Altitude": 1026},
    "MEX": {"IATA": "MEX", "ICAO": "MMMX", "Name": "Licenciado Benito Juarez International Airport", "City": "Mexico City", "Country": "Mexico", "Latitude": 19.4363, "Longitude": -99.0721, "Altitude": 7316},
    "LHR": {"IATA": "LHR", "ICAO": "EGLL", "Name": "London Heathrow Airport", "City": "London", "Country": "United Kingdom", "Latitude": 51.4706, "Longitude": -0.4619, "Altitude": 83},
    "CDG": {"IATA": "CDG", "ICAO": "LFPG", "Name": "Charles de Gaulle International Airport", "City": "Paris", "Country": "France", "Latitude": 49.0128, "Longitude": 2.55, "Altitude": 392},
    "FRA": {"IATA": "FRA", "ICAO": "EDDF", "Name": "Frankfurt am Main Airport", "City": "Frankfurt", "Country": "Germany", "Latitude": 50.0333, "Longitude": 8.5706, "Altitude": 364},
    "NRT": {"IATA": "NRT", "ICAO": "RJAA", "Name": "Narita International Airport", "City": "Tokyo", "Country": "Japan", "Latitude": 35.7647, "Longitude": 140.3864, "Altitude": 141},
    "HND": {"IATA": "HND", "ICAO": "RJTT", "Name": "Tokyo Haneda International Airport", "City": "Tokyo", "Country": "Japan", "Latitude": 35.5523, "Longitude": 139.7797, "Altitude": 35},
    "ICN": {"IATA": "ICN", "ICAO": "RKSI", "Name": "Incheon International Airport", "City": "Seoul", "Country": "South Korea", "Latitude": 37.4691, "Longitude": 126.4505, "Altitude": 23},
    "SIN": {"IATA": "SIN", "ICAO": "WSSS", "Name": "Singapore Changi Airport", "City": "Singapore", "Country": "Singapore", "Latitude": 1.3502, "Longitude": 103.994, "Altitude": 22},
    "DXB": {"IATA": "DXB", "ICAO": "OMDB", "Name": "Dubai International Airport", "City": "Dubai", "Country": "United Arab Emirates", "Latitude": 25.2528, "Longitude": 55.3644, "Altitude": 62},
    "GRU": {"IATA": "GRU", "ICAO": "SBGR", "Name": "Guarulhos International Airport", "City": "Sao Paulo", "Country": "Brazil", "Latitude": -23.4356, "Longitude": -46.4731, "Altitude": 2459},
    "SYD": {"IATA": "SYD", "ICAO": "YSSY", "Name": "Sydney Kingsford Smith International Airport", "City": "Sydney", "Country": "Australia", "Latitude": -33.9461, "Longitude": 151.1772, "Altitude": 21},
}


def get_driver() -> Driver:
    """Lazily initialize and reuse the Neo4j Bolt/Aura driver across warm serverless invocations."""
    global _driver
    if _driver is None:
        uri = os.getenv("NEO4J_URI", "bolt://localhost:7687")
        user = os.getenv("NEO4J_USERNAME", "neo4j")
        password = os.getenv("NEO4J_PASSWORD", "airfacts-pw")
        _driver = GraphDatabase.driver(
            uri,
            auth=(user, password),
            connection_timeout=5.0,
            max_connection_lifetime=300,
            max_connection_pool_size=25,
        )
    return _driver


@contextmanager
def get_db_session() -> Generator[Any, None, None]:
    """Yield a Neo4j session or raise HTTP 503 if the graph database is unreachable."""
    try:
        session = get_driver().session()
    except (ServiceUnavailable, Neo4jError, OSError) as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Neo4j graph database is currently unreachable: {exc}",
        ) from exc

    try:
        yield session
    except ServiceUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Neo4j graph database is currently unreachable: {exc}",
        ) from exc
    finally:
        session.close()


@contextmanager
def try_get_db_session() -> Generator[Any | None, None, None]:
    """Best-effort Neo4j session for hybrid live endpoints; yields None if Neo4j is offline."""
    session = None
    try:
        session = get_driver().session()
        session.run("RETURN 1").consume()
    except Exception:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass
        session = None

    try:
        yield session
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass


def lookup_airport_code(code: str, session: Any | None) -> dict[str, Any] | None:
    """Resolve an airport by IATA or ICAO code using Neo4j first, then fallback hubs if offline."""
    clean = code.strip().upper()
    if session is not None:
        rec = session.run(
            """
            MATCH (a:Airport)
            WHERE a.IATA = $code OR a.ICAO = $code
            RETURN a.IATA AS IATA, a.Name AS Name, a.City AS City, a.Country AS Country,
                   a.ICAO AS ICAO, a.Latitude AS Latitude, a.Longitude AS Longitude,
                   a.Altitude AS Altitude, a.Timezone AS Timezone, a.DST AS DST,
                   coalesce(a.Tz, properties(a)['Tz database time zone']) AS `Tz database time zone`,
                   a.Type AS Type, a.Source AS Source
            LIMIT 1
            """,
            code=clean,
        ).single()
        if rec:
            return rec.data()

    if clean in FALLBACK_HUBS:
        return dict(FALLBACK_HUBS[clean])
    for hub in FALLBACK_HUBS.values():
        if hub.get("ICAO") == clean:
            return dict(hub)
    return None


def check_neo4j_health() -> tuple[bool, str | None]:
    """Verify Neo4j connectivity for /api/health and AuraDB keep-alive."""
    try:
        with get_driver().session() as session:
            session.run("RETURN 1 AS ok").single()
        return True, None
    except Exception as exc:
        return False, str(exc)


def close_db() -> None:
    """Close the global Neo4j driver."""
    global _driver
    if _driver is not None:
        _driver.close()
        _driver = None
