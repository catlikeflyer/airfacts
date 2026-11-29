"""Live aviation data pipeline replacing static OpenFlights datasets.

Continuously builds and refreshes the Neo4j (:Airport), (:Airline), and [:ROUTE] graph from:
1. Nightly OurAirports global airfield & country feeds (davidmegginson/ourairports-data)
2. Daily Virtual Radar / ADSB.lol standing airline & route feeds (630k+ active callsigns)
3. Live Wikidata SPARQL airline enrichment (country, radio callsign, active/dissolved status)
4. Real-time ADS-B airspace harvesting & write-through route learning (adsb.lol + ADSBdb)
"""

from __future__ import annotations

import asyncio
import csv
import io
import math
import os
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

import certifi
import httpx

from api.database import FALLBACK_HUBS, get_driver, lookup_airport_code
from api.schemas import LiveAircraft, PipelineHarvestResult, PipelineStatus, PipelineSyncResult, ResolvedFlightRoute
from api.services.live_adsb import USER_AGENT, fetch_aircraft_near, resolve_callsign_route

OURAIRPORTS_AIRPORTS_URL = os.getenv(
    "OURAIRPORTS_AIRPORTS_URL",
    "https://davidmegginson.github.io/ourairports-data/airports.csv",
)
OURAIRPORTS_COUNTRIES_URL = os.getenv(
    "OURAIRPORTS_COUNTRIES_URL",
    "https://davidmegginson.github.io/ourairports-data/countries.csv",
)
VRS_AIRPORTS_URL = os.getenv(
    "VRS_AIRPORTS_URL",
    "https://vrs-standing-data.adsb.lol/airports.csv",
)
VRS_ROUTES_URL = os.getenv(
    "VRS_ROUTES_URL",
    "https://vrs-standing-data.adsb.lol/routes.csv",
)
VRS_AIRLINES_URL = os.getenv(
    "VRS_AIRLINES_URL",
    "https://raw.githubusercontent.com/vradarserver/standing-data/main/airlines/schema-01/airlines.csv",
)
WIKIDATA_SPARQL_URL = os.getenv(
    "WIKIDATA_SPARQL_URL",
    "https://query.wikidata.org/sparql",
)

DEFAULT_HARVEST_HUBS: tuple[str, ...] = (
    "JFK",
    "LAX",
    "ORD",
    "LHR",
    "FRA",
    "DXB",
    "HND",
    "SIN",
)

PIPELINE_META_ID = "airfacts-live-pipeline"

WIKIDATA_AIRLINES_SPARQL = """
SELECT ?airlineLabel ?iata ?icao ?callsign ?countryLabel ?end WHERE {
  ?airline wdt:P31/wdt:P279* wd:Q46970 .
  OPTIONAL { ?airline wdt:P229 ?iata . }
  OPTIONAL { ?airline wdt:P230 ?icao . }
  FILTER(BOUND(?iata) || BOUND(?icao))
  OPTIONAL { ?airline wdt:P432 ?callsign . }
  OPTIONAL { ?airline wdt:P17 ?country . }
  OPTIONAL { ?airline wdt:P576 ?end . }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}
"""

INDEX_STATEMENTS: tuple[str, ...] = (
    "CREATE INDEX airport_iata_idx IF NOT EXISTS FOR (a:Airport) ON (a.IATA)",
    "CREATE INDEX airport_icao_idx IF NOT EXISTS FOR (a:Airport) ON (a.ICAO)",
    "CREATE INDEX airline_iata_idx IF NOT EXISTS FOR (al:Airline) ON (al.IATA)",
    "CREATE INDEX airline_icao_idx IF NOT EXISTS FOR (al:Airline) ON (al.ICAO)",
    "CREATE INDEX pipeline_meta_id_idx IF NOT EXISTS FOR (m:PipelineMetadata) ON (m.id)",
)

UPSERT_AIRPORTS_CYPHER = """
UNWIND $rows AS row
MERGE (a:Airport {IATA: row.IATA})
SET a.AirportID = coalesce(row.AirportID, a.AirportID),
    a.Name = coalesce(row.Name, a.Name),
    a.City = coalesce(row.City, a.City),
    a.Country = coalesce(row.Country, a.Country),
    a.ICAO = coalesce(row.ICAO, a.ICAO),
    a.Latitude = coalesce(row.Latitude, a.Latitude),
    a.Longitude = coalesce(row.Longitude, a.Longitude),
    a.Altitude = coalesce(row.Altitude, a.Altitude),
    a.Type = coalesce(row.Type, a.Type),
    a.Source = row.Source,
    a.UpdatedAt = row.UpdatedAt
"""

UPSERT_AIRLINES_CYPHER = """
UNWIND $rows AS row
MERGE (al:Airline {IATA: row.IATA})
SET al.Name = coalesce(row.Name, al.Name),
    al.Alias = coalesce(row.Alias, al.Alias),
    al.ICAO = coalesce(row.ICAO, al.ICAO),
    al.Callsign = coalesce(row.Callsign, al.Callsign),
    al.Country = coalesce(row.Country, al.Country),
    al.Active = coalesce(row.Active, al.Active, 'Y'),
    al.Source = row.Source,
    al.UpdatedAt = row.UpdatedAt
"""

UPSERT_ROUTES_CYPHER = """
UNWIND $rows AS row
MATCH (source:Airport {IATA: row.Source}), (destination:Airport {IATA: row.Destination})
MERGE (source)-[r:ROUTE {Airline: row.Airline, Destination: row.Destination}]->(destination)
SET r.AirlineICAO = coalesce(row.AirlineICAO, r.AirlineICAO),
    r.Stops = coalesce(row.Stops, 0),
    r.Distance = coalesce(row.Distance, r.Distance),
    r.FlightCount = coalesce(row.FlightCount, r.FlightCount, 1),
    r.Equipment = coalesce(row.Equipment, r.Equipment),
    r.Source = row.Source,
    r.UpdatedAt = row.UpdatedAt,
    r.LastSeenAt = coalesce(row.LastSeenAt, r.LastSeenAt)
"""


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance in kilometers between two WGS84 coordinates."""
    r_lat1, r_lon1 = math.radians(lat1), math.radians(lon1)
    r_lat2, r_lon2 = math.radians(lat2), math.radians(lon2)
    dlat = r_lat2 - r_lat1
    dlon = r_lon2 - r_lon1
    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(r_lat1) * math.cos(r_lat2) * math.sin(dlon / 2.0) ** 2
    )
    return 2.0 * 6371.0 * math.asin(min(1.0, math.sqrt(a)))


def _clean(val: str | None, *, upper: bool = False) -> str | None:
    if not val:
        return None
    txt = val.strip()
    if not txt or txt == "\\N":
        return None
    return txt.upper() if upper else txt


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        num = float(val)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def _safe_int(val: Any) -> int | None:
    num = _safe_float(val)
    return int(round(num)) if num is not None else None


def _airport_priority(airport_type: str | None, scheduled: str | None, has_iata: bool) -> int:
    rank = {
        "large_airport": 50,
        "medium_airport": 40,
        "small_airport": 20,
        "seaplane_base": 15,
        "heliport": 10,
    }.get(airport_type or "", 5)
    if scheduled == "yes":
        rank += 15
    if has_iata:
        rank += 25
    return rank


async def _fetch_text(client: httpx.AsyncClient, url: str) -> str:
    resp = await client.get(url)
    resp.raise_for_status()
    return resp.content.decode("utf-8-sig", errors="replace")


async def _fetch_wikidata_airlines(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Fetch live airline Country, Callsign, and Active metadata from Wikidata SPARQL (best-effort)."""
    try:
        resp = await client.get(
            WIKIDATA_SPARQL_URL,
            params={"query": WIKIDATA_AIRLINES_SPARQL},
            headers={"Accept": "application/sparql-results+json"},
            timeout=25.0,
        )
        resp.raise_for_status()
        bindings = (resp.json().get("results") or {}).get("bindings") or []
    except (httpx.HTTPError, ValueError):
        return []

    rows: list[dict[str, Any]] = []
    for item in bindings:
        name = _clean((item.get("airlineLabel") or {}).get("value"))
        iata = _clean((item.get("iata") or {}).get("value"), upper=True)
        icao = _clean((item.get("icao") or {}).get("value"), upper=True)
        callsign = _clean((item.get("callsign") or {}).get("value"), upper=True)
        country = _clean((item.get("countryLabel") or {}).get("value"))
        dissolved = bool((item.get("end") or {}).get("value"))
        if not name or name.startswith("Q"):
            continue
        rows.append(
            {
                "Name": name,
                "IATA": iata if iata and len(iata) == 2 else None,
                "ICAO": icao if icao and len(icao) == 3 else None,
                "Callsign": callsign,
                "Country": country if country and not country.startswith("Q") else None,
                "Active": "N" if dissolved else "Y",
            }
        )
    return rows


def transform_live_feeds(
    *,
    countries_csv: str,
    ourairports_csv: str,
    vrs_airports_csv: str,
    vrs_airlines_csv: str,
    vrs_routes_csv: str,
    wikidata_airlines: list[dict[str, Any]],
    sync_timestamp: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Harmonize raw live CSV + SPARQL feeds into deduplicated Airport, Airline, and Route dicts."""
    # 1. ISO-2 country lookup
    country_map: dict[str, str] = {}
    for row in csv.DictReader(io.StringIO(countries_csv)):
        code = _clean(row.get("code"), upper=True)
        name = _clean(row.get("name"))
        if code and name:
            country_map[code] = name

    # 2. First pass over VRS routes to discover every airport & airline code actively flown
    raw_route_rows = list(csv.DictReader(io.StringIO(vrs_routes_csv)))
    referenced_airport_codes: set[str] = set()
    for row in raw_route_rows:
        for code in (row.get("AirportCodes") or "").split("-"):
            clean_code = _clean(code, upper=True)
            if clean_code:
                referenced_airport_codes.add(clean_code)

    # 3. Build unified Airport catalog (OurAirports primary + VRS fallback)
    airports_by_iata: dict[str, dict[str, Any]] = {}
    airport_rank: dict[str, int] = {}
    code_to_airport_iata: dict[str, str] = {}

    for row in csv.DictReader(io.StringIO(ourairports_csv)):
        ap_type = _clean(row.get("type"))
        if ap_type == "closed":
            continue
        iata = _clean(row.get("iata_code"), upper=True)
        icao = _clean(row.get("icao_code"), upper=True) or _clean(row.get("gps_code"), upper=True)
        ident = _clean(row.get("ident"), upper=True)
        scheduled = _clean(row.get("scheduled_service"))

        has_valid_iata = bool(iata and len(iata) == 3)
        primary_code = iata if has_valid_iata else (icao or ident)
        if not primary_code:
            continue

        is_referenced = bool(
            (iata and iata in referenced_airport_codes)
            or (icao and icao in referenced_airport_codes)
            or (ident and ident in referenced_airport_codes)
        )
        is_commercial = (
            has_valid_iata
            or scheduled == "yes"
            or ap_type in ("large_airport", "medium_airport")
            or is_referenced
        )
        if not is_commercial:
            continue

        lat = _safe_float(row.get("latitude_deg"))
        lon = _safe_float(row.get("longitude_deg"))
        if lat is None or lon is None:
            continue

        iso_country = _clean(row.get("iso_country"), upper=True)
        country_name = country_map.get(iso_country or "", iso_country)
        prio = _airport_priority(ap_type, scheduled, has_valid_iata)

        if primary_code not in airports_by_iata or prio > airport_rank[primary_code]:
            airports_by_iata[primary_code] = {
                "IATA": primary_code,
                "AirportID": _safe_int(row.get("id")),
                "Name": _clean(row.get("name")) or primary_code,
                "City": _clean(row.get("municipality")),
                "Country": country_name,
                "ICAO": icao if icao and len(icao) == 4 else ident,
                "Latitude": lat,
                "Longitude": lon,
                "Altitude": _safe_int(row.get("elevation_ft")),
                "Type": ap_type or "airport",
                "Source": "OurAirports",
                "UpdatedAt": sync_timestamp,
            }
            airport_rank[primary_code] = prio

        for alias in (primary_code, iata, icao, ident):
            if alias and (alias not in code_to_airport_iata or prio >= airport_rank.get(code_to_airport_iata[alias], 0)):
                code_to_airport_iata[alias] = primary_code

    # Supplement missing route-referenced airfields from VRS standing airports
    for row in csv.DictReader(io.StringIO(vrs_airports_csv)):
        icao = _clean(row.get("ICAO"), upper=True) or _clean(row.get("Code"), upper=True)
        iata = _clean(row.get("IATA"), upper=True)
        has_valid_iata = bool(iata and len(iata) == 3)
        primary_code = iata if has_valid_iata else icao
        if not primary_code:
            continue

        if (
            primary_code not in airports_by_iata
            and (
                has_valid_iata
                or (icao and icao in referenced_airport_codes)
                or primary_code in referenced_airport_codes
            )
        ):
            lat = _safe_float(row.get("Latitude"))
            lon = _safe_float(row.get("Longitude"))
            if lat is not None and lon is not None:
                iso2 = _clean(row.get("CountryISO2"), upper=True)
                airports_by_iata[primary_code] = {
                    "IATA": primary_code,
                    "AirportID": None,
                    "Name": _clean(row.get("Name")) or primary_code,
                    "City": _clean(row.get("Location")),
                    "Country": country_map.get(iso2 or "", iso2),
                    "ICAO": icao if icao and len(icao) == 4 else None,
                    "Latitude": lat,
                    "Longitude": lon,
                    "Altitude": _safe_int(row.get("AltitudeFeet")),
                    "Type": "airport",
                    "Source": "adsb.lol-standing",
                    "UpdatedAt": sync_timestamp,
                }
                airport_rank[primary_code] = 1

        for alias in (primary_code, iata, icao):
            if alias and alias not in code_to_airport_iata:
                code_to_airport_iata[alias] = primary_code

    # 4. Build unified Airline catalog (VRS Standing Airlines + Wikidata enrichment)
    wd_by_icao: dict[str, dict[str, Any]] = {}
    wd_by_iata: dict[str, dict[str, Any]] = {}
    for w in wikidata_airlines:
        w_icao = w.get("ICAO")
        w_iata = w.get("IATA")
        if w_icao and (w_icao not in wd_by_icao or w.get("Active") == "Y"):
            wd_by_icao[w_icao] = w
        if w_iata and (w_iata not in wd_by_iata or w.get("Active") == "Y"):
            wd_by_iata[w_iata] = w

    airlines_by_iata: dict[str, dict[str, Any]] = {}
    code_to_airline_iata: dict[str, str] = {}
    airline_iata_to_icao: dict[str, str] = {}

    for row in csv.DictReader(io.StringIO(vrs_airlines_csv)):
        code = _clean(row.get("Code"), upper=True)
        icao = _clean(row.get("ICAO"), upper=True)
        iata = _clean(row.get("IATA"), upper=True)
        name = _clean(row.get("Name"))
        primary = iata or icao or code
        if not primary or not name:
            continue

        wd = (wd_by_icao.get(icao) if icao else None) or (wd_by_iata.get(iata) if iata else None) or {}
        existing = airlines_by_iata.get(primary)
        # Prefer entries that have both IATA and a 3-letter ICAO code
        if existing is None or (not existing.get("ICAO") and icao):
            airlines_by_iata[primary] = {
                "IATA": primary,
                "Name": name,
                "Alias": None,
                "ICAO": icao or wd.get("ICAO"),
                "Callsign": wd.get("Callsign"),
                "Country": wd.get("Country"),
                "Active": "Y",
                "Source": "vrs+wikidata" if wd else "vrs-standing",
                "UpdatedAt": sync_timestamp,
            }
        resolved_icao = airlines_by_iata[primary].get("ICAO")
        if resolved_icao:
            airline_iata_to_icao[primary] = resolved_icao

        for alias in (code, icao, iata, primary):
            if alias and (alias not in code_to_airline_iata or alias == primary):
                code_to_airline_iata[alias] = primary

    # Add Wikidata airlines not already present in VRS
    for w in wikidata_airlines:
        primary = w.get("IATA") or w.get("ICAO")
        if not primary or primary in airlines_by_iata:
            continue
        airlines_by_iata[primary] = {
            "IATA": primary,
            "Name": w["Name"],
            "Alias": None,
            "ICAO": w.get("ICAO"),
            "Callsign": w.get("Callsign"),
            "Country": w.get("Country"),
            "Active": w.get("Active", "Y"),
            "Source": "wikidata",
            "UpdatedAt": sync_timestamp,
        }
        for alias in (w.get("IATA"), w.get("ICAO"), primary):
            if alias and alias not in code_to_airline_iata:
                code_to_airline_iata[alias] = primary

    # 5. Aggregate 630k+ live VRS callsign schedules into unique (Airline, Source, Destination) routes
    routes_agg: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in raw_route_rows:
        raw_al = _clean(row.get("AirlineCode"), upper=True) or _clean(row.get("Code"), upper=True)
        if not raw_al:
            continue
        al_iata = code_to_airline_iata.get(raw_al, raw_al)
        al_icao = raw_al if len(raw_al) == 3 else airline_iata_to_icao.get(al_iata)
        callsign = _clean(row.get("Callsign"), upper=True)
        if not callsign:
            num = _clean(row.get("Number"), upper=True)
            callsign = f"{raw_al}{num}" if num else None

        if al_iata not in airlines_by_iata:
            airlines_by_iata[al_iata] = {
                "IATA": al_iata,
                "Name": al_iata,
                "Alias": None,
                "ICAO": al_icao,
                "Callsign": None,
                "Country": None,
                "Active": "Y",
                "Source": "adsb.lol-standing",
                "UpdatedAt": sync_timestamp,
            }

        stops_list = [
            c
            for seg in (row.get("AirportCodes") or "").split("-")
            if (c := _clean(seg, upper=True)) is not None
        ]
        for idx in range(len(stops_list) - 1):
            src = code_to_airport_iata.get(stops_list[idx])
            dst = code_to_airport_iata.get(stops_list[idx + 1])
            if not src or not dst or src == dst:
                continue
            if src not in airports_by_iata or dst not in airports_by_iata:
                continue

            key = (al_iata, src, dst)
            entry = routes_agg.get(key)
            if entry is None:
                s_ap = airports_by_iata[src]
                d_ap = airports_by_iata[dst]
                dist_km = round(
                    haversine_km(
                        s_ap["Latitude"],
                        s_ap["Longitude"],
                        d_ap["Latitude"],
                        d_ap["Longitude"],
                    ),
                    2,
                )
                routes_agg[key] = {
                    "Airline": al_iata,
                    "AirlineICAO": al_icao,
                    "Source": "adsb.lol-standing",
                    "Origin": src,
                    "Destination": dst,
                    "Stops": 0,
                    "Distance": dist_km,
                    "FlightCount": 1,
                    "FlightNumbers": [callsign] if callsign else [],
                    "Equipment": None,
                    "UpdatedAt": sync_timestamp,
                    "LastSeenAt": None,
                }
            else:
                entry["FlightCount"] += 1
                if callsign and callsign not in entry["FlightNumbers"] and len(entry["FlightNumbers"]) < 8:
                    entry["FlightNumbers"].append(callsign)

    # Normalize route keys expected by UPSERT_ROUTES_BATCH_CYPHER
    route_rows = [
        {
            "Airline": r["Airline"],
            "AirlineICAO": r["AirlineICAO"],
            "OriginAirport": r["Origin"],
            "Destination": r["Destination"],
            "Stops": r["Stops"],
            "Distance": r["Distance"],
            "FlightCount": r["FlightCount"],
            "FlightNumbers": r["FlightNumbers"],
            "Equipment": r["Equipment"],
            "Source": r["Source"],
            "UpdatedAt": r["UpdatedAt"],
            "LastSeenAt": r["LastSeenAt"],
        }
        for r in routes_agg.values()
    ]

    return (
        list(airports_by_iata.values()),
        list(airlines_by_iata.values()),
        route_rows,
    )


UPSERT_ROUTES_BATCH_CYPHER = """
UNWIND $rows AS row
MATCH (source:Airport {IATA: row.OriginAirport}), (destination:Airport {IATA: row.Destination})
MERGE (source)-[r:ROUTE {Airline: row.Airline, Destination: row.Destination}]->(destination)
SET r.AirlineICAO = coalesce(row.AirlineICAO, r.AirlineICAO),
    r.Stops = coalesce(row.Stops, 0),
    r.Distance = coalesce(row.Distance, r.Distance),
    r.FlightCount = coalesce(row.FlightCount, r.FlightCount, 1),
    r.FlightNumbers = CASE
        WHEN row.FlightNumbers IS NOT NULL AND size(row.FlightNumbers) > 0 THEN row.FlightNumbers
        ELSE coalesce(r.FlightNumbers, [])
    END,
    r.Equipment = coalesce(row.Equipment, r.Equipment),
    r.Source = row.Source,
    r.UpdatedAt = row.UpdatedAt,
    r.LastSeenAt = coalesce(row.LastSeenAt, r.LastSeenAt)
"""


def ensure_graph_indexes(driver: Any = None) -> int:
    """Ensure Neo4j indexes exist for Airport, Airline, and PipelineMetadata lookups."""
    drv = driver or get_driver()
    with drv.session() as session:
        for stmt in INDEX_STATEMENTS:
            session.run(stmt).consume()
    return len(INDEX_STATEMENTS)


def _write_batches(
    driver: Any,
    cypher: str,
    rows: list[dict[str, Any]],
    *,
    batch_size: int = 2000,
    max_retries: int = 3,
    label: str = "records",
    log: Callable[[str], None] | None = None,
) -> int:
    total = len(rows)
    if total == 0:
        return 0
    total_batches = (total + batch_size - 1) // batch_size
    written = 0

    for idx in range(0, total, batch_size):
        batch = rows[idx : idx + batch_size]
        batch_num = (idx // batch_size) + 1
        for attempt in range(1, max_retries + 1):
            try:
                with driver.session() as session:
                    session.run(cypher, rows=batch).consume()
                written += len(batch)
                if log and (batch_num == 1 or batch_num % 10 == 0 or batch_num == total_batches):
                    log(f"  ✓ {label}: batch {batch_num}/{total_batches} ({written:,}/{total:,})")
                break
            except Exception as exc:
                if attempt == max_retries:
                    raise
                if log:
                    log(f"  ⚠ {label} batch {batch_num} retry {attempt}/{max_retries}: {exc}")
                time.sleep(1.5 * attempt)
    return written


def _prune_stale_records(
    driver: Any,
    sync_timestamp: str,
    *,
    batch_size: int = 5000,
    log: Callable[[str], None] | None = None,
) -> tuple[int, int]:
    """Remove legacy OpenFlights or retired routes/nodes not present in the latest live sync."""
    pruned_routes = 0
    pruned_nodes = 0
    with driver.session() as session:
        while True:
            rec = session.run(
                """
                MATCH ()-[r:ROUTE]->()
                WHERE (r.UpdatedAt IS NULL OR r.UpdatedAt <> $ts)
                  AND coalesce(r.Source, '') <> 'adsb-live'
                WITH r LIMIT $limit
                DELETE r
                RETURN count(*) AS deleted
                """,
                ts=sync_timestamp,
                limit=batch_size,
            ).single()
            deleted = int(rec["deleted"]) if rec else 0
            pruned_routes += deleted
            if deleted < batch_size:
                break

        while True:
            rec = session.run(
                """
                MATCH (n)
                WHERE (n:Airport OR n:Airline)
                  AND (n.UpdatedAt IS NULL OR n.UpdatedAt <> $ts)
                  AND coalesce(n.Source, '') <> 'adsb-live'
                  AND NOT (n)--()
                WITH n LIMIT $limit
                DELETE n
                RETURN count(*) AS deleted
                """,
                ts=sync_timestamp,
                limit=batch_size,
            ).single()
            deleted = int(rec["deleted"]) if rec else 0
            pruned_nodes += deleted
            if deleted < batch_size:
                break

    if log and (pruned_routes or pruned_nodes):
        log(f"  ✓ Pruned {pruned_routes:,} stale routes and {pruned_nodes:,} orphaned nodes")
    return pruned_routes, pruned_nodes


def upsert_live_route_in_neo4j(
    resolved: ResolvedFlightRoute,
    session: Any,
    *,
    aircraft_type: str | None = None,
) -> ResolvedFlightRoute:
    """Write-through upsert of a live ADSBdb-resolved flight route directly into Neo4j."""
    if session is None or not resolved.origin or not resolved.destination:
        return resolved

    orig = resolved.origin
    dest = resolved.destination
    src_code = _clean(orig.iata, upper=True) or _clean(orig.icao, upper=True)
    dst_code = _clean(dest.iata, upper=True) or _clean(dest.icao, upper=True)
    if not src_code or not dst_code or src_code == dst_code:
        return resolved

    al_code = (
        _clean(resolved.airline_iata, upper=True)
        or _clean(resolved.airline_icao, upper=True)
        or resolved.callsign[:3].upper()
    )
    flight_num = _clean(resolved.callsign_iata, upper=True) or _clean(resolved.callsign, upper=True)
    now_iso = datetime.now(timezone.utc).isoformat()

    dist_km: float | None = None
    if (
        orig.latitude is not None
        and orig.longitude is not None
        and dest.latitude is not None
        and dest.longitude is not None
    ):
        dist_km = round(
            haversine_km(orig.latitude, orig.longitude, dest.latitude, dest.longitude),
            2,
        )

    rec = session.run(
        """
        MERGE (s:Airport {IATA: $src_iata})
        ON CREATE SET
            s.Name = coalesce($src_name, $src_iata),
            s.City = $src_city,
            s.Country = $src_country,
            s.ICAO = $src_icao,
            s.Latitude = $src_lat,
            s.Longitude = $src_lon,
            s.Type = 'airport',
            s.Source = 'adsb-live',
            s.UpdatedAt = $now
        ON MATCH SET
            s.Latitude = coalesce(s.Latitude, $src_lat),
            s.Longitude = coalesce(s.Longitude, $src_lon),
            s.ICAO = coalesce(s.ICAO, $src_icao)

        MERGE (d:Airport {IATA: $dst_iata})
        ON CREATE SET
            d.Name = coalesce($dst_name, $dst_iata),
            d.City = $dst_city,
            d.Country = $dst_country,
            d.ICAO = $dst_icao,
            d.Latitude = $dst_lat,
            d.Longitude = $dst_lon,
            d.Type = 'airport',
            d.Source = 'adsb-live',
            d.UpdatedAt = $now
        ON MATCH SET
            d.Latitude = coalesce(d.Latitude, $dst_lat),
            d.Longitude = coalesce(d.Longitude, $dst_lon),
            d.ICAO = coalesce(d.ICAO, $dst_icao)

        MERGE (al:Airline {IATA: $al_iata})
        ON CREATE SET
            al.Name = coalesce($al_name, $al_iata),
            al.ICAO = $al_icao,
            al.Active = 'Y',
            al.Source = 'adsb-live',
            al.UpdatedAt = $now
        ON MATCH SET
            al.ICAO = coalesce(al.ICAO, $al_icao),
            al.Active = 'Y'

        MERGE (s)-[r:ROUTE {Airline: al.IATA, Destination: d.IATA}]->(d)
        ON CREATE SET
            r.AirlineICAO = $al_icao,
            r.Stops = 0,
            r.Distance = $dist_km,
            r.FlightCount = 1,
            r.FlightNumbers = CASE WHEN $flight_num IS NULL THEN [] ELSE [$flight_num] END,
            r.Equipment = $equipment,
            r.Source = 'adsb-live',
            r.UpdatedAt = $now,
            r.LastSeenAt = $now
        ON MATCH SET
            r.Distance = coalesce(r.Distance, $dist_km),
            r.FlightNumbers = CASE
                WHEN $flight_num IS NULL THEN coalesce(r.FlightNumbers, [])
                WHEN $flight_num IN coalesce(r.FlightNumbers, []) THEN r.FlightNumbers
                ELSE ([$flight_num] + coalesce(r.FlightNumbers, []))[0..10]
            END,
            r.Equipment = coalesce($equipment, r.Equipment),
            r.LastSeenAt = $now

        RETURN s.Latitude AS s_lat, s.Longitude AS s_lon,
               d.Latitude AS d_lat, d.Longitude AS d_lon,
               r.Distance AS dist
        """,
        src_iata=src_code,
        src_icao=_clean(orig.icao, upper=True),
        src_name=_clean(orig.name),
        src_city=_clean(orig.city),
        src_country=_clean(orig.country),
        src_lat=orig.latitude,
        src_lon=orig.longitude,
        dst_iata=dst_code,
        dst_icao=_clean(dest.icao, upper=True),
        dst_name=_clean(dest.name),
        dst_city=_clean(dest.city),
        dst_country=_clean(dest.country),
        dst_lat=dest.latitude,
        dst_lon=dest.longitude,
        al_iata=al_code,
        al_icao=_clean(resolved.airline_icao, upper=True),
        al_name=_clean(resolved.airline_name),
        dist_km=dist_km,
        flight_num=flight_num,
        equipment=_clean(aircraft_type, upper=True),
        now=now_iso,
    ).single()

    if rec:
        data = rec.data()
        graph_dist = data.get("dist")
        if graph_dist is None and all(
            data.get(k) is not None for k in ("s_lat", "s_lon", "d_lat", "d_lon")
        ):
            graph_dist = round(
                haversine_km(data["s_lat"], data["s_lon"], data["d_lat"], data["d_lon"]),
                2,
            )
            session.run(
                """
                MATCH (s:Airport {IATA: $src})-[r:ROUTE {Airline: $al, Destination: $dst}]->(d:Airport {IATA: $dst})
                SET r.Distance = $dist
                """,
                src=src_code,
                dst=dst_code,
                al=al_code,
                dist=graph_dist,
            ).consume()
        resolved.in_neo4j_graph = True
        resolved.graph_distance_km = graph_dist
        if orig.latitude is None and data.get("s_lat") is not None:
            orig.latitude = data["s_lat"]
            orig.longitude = data["s_lon"]
        if dest.latitude is None and data.get("d_lat") is not None:
            dest.latitude = data["d_lat"]
            dest.longitude = data["d_lon"]
    return resolved


async def harvest_live_airspace(
    *,
    hubs: list[str] | None = None,
    radius_nm: float = 120.0,
    max_callsigns: int = 40,
    http_client: httpx.AsyncClient | None = None,
    driver: Any = None,
    log: Callable[[str], None] | None = None,
) -> PipelineHarvestResult:
    """Scan live ADS-B traffic around hubs, resolve callsign routes, and upsert them into Neo4j."""
    t0 = time.perf_counter()
    target_hubs = [h.strip().upper() for h in (hubs or list(DEFAULT_HARVEST_HUBS)) if h.strip()]
    drv = driver or get_driver()

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=10.0,
        headers={"User-Agent": USER_AGENT},
    )

    try:
        hub_coords: list[tuple[str, float, float]] = []
        with drv.session() as session:
            for code in target_hubs:
                ap = lookup_airport_code(code, session) or FALLBACK_HUBS.get(code)
                if ap and ap.get("Latitude") is not None and ap.get("Longitude") is not None:
                    hub_coords.append((code, float(ap["Latitude"]), float(ap["Longitude"])))

        scan_tasks = [
            fetch_aircraft_near(lat=lat, lon=lon, radius_nm=radius_nm, limit=120, http_client=client)
            for _, lat, lon in hub_coords
        ]
        scan_results = await asyncio.gather(*scan_tasks, return_exceptions=True)

        callsign_aircraft: dict[str, LiveAircraft] = {}
        scanned_aircraft = 0
        for res in scan_results:
            if isinstance(res, Exception):
                continue
            ac_list, _ = res
            scanned_aircraft += len(ac_list)
            for ac in ac_list:
                if ac.callsign and ac.airline_icao and ac.callsign not in callsign_aircraft:
                    callsign_aircraft[ac.callsign] = ac
                    if len(callsign_aircraft) >= max_callsigns:
                        break
            if len(callsign_aircraft) >= max_callsigns:
                break

        sem = asyncio.Semaphore(8)

        async def _resolve_one(cs: str) -> tuple[str, ResolvedFlightRoute | None]:
            async with sem:
                return cs, await resolve_callsign_route(cs, http_client=client)

        resolved_pairs = await asyncio.gather(
            *[_resolve_one(cs) for cs in callsign_aircraft],
            return_exceptions=True,
        )

        upserted_routes = 0
        now_iso = datetime.now(timezone.utc).isoformat()
        with drv.session() as session:
            for item in resolved_pairs:
                if isinstance(item, Exception):
                    continue
                cs, route = item
                if route and route.origin and route.destination:
                    ac_obj = callsign_aircraft.get(cs)
                    updated = upsert_live_route_in_neo4j(
                        route,
                        session,
                        aircraft_type=ac_obj.aircraft_type if ac_obj else None,
                    )
                    if updated.in_neo4j_graph:
                        upserted_routes += 1

            session.run(
                """
                MERGE (m:PipelineMetadata {id: $id})
                SET m.last_harvest_at = $now,
                    m.last_harvest_hubs = $hubs,
                    m.last_harvest_routes_upserted = $upserted
                """,
                id=PIPELINE_META_ID,
                now=now_iso,
                hubs=[h[0] for h in hub_coords],
                upserted=upserted_routes,
            ).consume()

        elapsed = round(time.perf_counter() - t0, 2)
        if log:
            log(
                f"  ✓ Harvested {upserted_routes} live ADS-B routes across {len(hub_coords)} hubs in {elapsed}s"
            )
        return PipelineHarvestResult(
            hubs_scanned=[h[0] for h in hub_coords],
            aircraft_seen=scanned_aircraft,
            callsigns_checked=len(callsign_aircraft),
            routes_upserted=upserted_routes,
            harvested_at=now_iso,
            duration_seconds=elapsed,
        )
    finally:
        if owns_client:
            await client.aclose()


async def run_full_live_sync(
    *,
    prune_stale: bool = True,
    harvest_live: bool = True,
    batch_size: int = 2500,
    driver: Any = None,
    http_client: httpx.AsyncClient | None = None,
    log: Callable[[str], None] | None = None,
) -> PipelineSyncResult:
    """Run full live standing-data sync + optional real-time ADS-B harvest into Neo4j."""
    t0 = time.perf_counter()
    sync_ts = datetime.now(timezone.utc).isoformat()
    drv = driver or get_driver()

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=45.0,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    )

    try:
        if log:
            log("Ensuring Neo4j indexes...")
        ensure_graph_indexes(drv)

        if log:
            log("Fetching live aviation feeds (OurAirports + ADSB.lol/VRS + Wikidata SPARQL)...")
        (
            countries_csv,
            ourairports_csv,
            vrs_airports_csv,
            vrs_airlines_csv,
            vrs_routes_csv,
            wikidata_airlines,
        ) = await asyncio.gather(
            _fetch_text(client, OURAIRPORTS_COUNTRIES_URL),
            _fetch_text(client, OURAIRPORTS_AIRPORTS_URL),
            _fetch_text(client, VRS_AIRPORTS_URL),
            _fetch_text(client, VRS_AIRLINES_URL),
            _fetch_text(client, VRS_ROUTES_URL),
            _fetch_wikidata_airlines(client),
        )

        if log:
            log("Harmonizing codes and computing great-circle distances...")
        airports, airlines, routes = transform_live_feeds(
            countries_csv=countries_csv,
            ourairports_csv=ourairports_csv,
            vrs_airports_csv=vrs_airports_csv,
            vrs_airlines_csv=vrs_airlines_csv,
            vrs_routes_csv=vrs_routes_csv,
            wikidata_airlines=wikidata_airlines,
            sync_timestamp=sync_ts,
        )
        if log:
            log(
                f"  Prepared {len(airports):,} airports, {len(airlines):,} airlines, and {len(routes):,} unique routes"
            )

        airports_written = _write_batches(
            drv,
            UPSERT_AIRPORTS_CYPHER,
            airports,
            batch_size=batch_size,
            label="Airports",
            log=log,
        )
        airlines_written = _write_batches(
            drv,
            UPSERT_AIRLINES_CYPHER,
            airlines,
            batch_size=batch_size,
            label="Airlines",
            log=log,
        )
        routes_written = _write_batches(
            drv,
            UPSERT_ROUTES_BATCH_CYPHER,
            routes,
            batch_size=batch_size,
            label="Routes",
            log=log,
        )

        pruned_routes = 0
        pruned_nodes = 0
        if prune_stale:
            if log:
                log("Pruning retired / legacy OpenFlights records...")
            pruned_routes, pruned_nodes = _prune_stale_records(drv, sync_ts, log=log)

        harvest_res: PipelineHarvestResult | None = None
        if harvest_live:
            if log:
                log("Harvesting real-time airborne ADS-B routes across global hubs...")
            harvest_res = await harvest_live_airspace(
                http_client=client,
                driver=drv,
                log=log,
            )

        elapsed = round(time.perf_counter() - t0, 2)
        with drv.session() as session:
            session.run(
                """
                MERGE (m:PipelineMetadata {id: $id})
                SET m.pipeline = 'ourairports+vrs+wikidata+adsb-live',
                    m.last_full_sync_at = $sync_ts,
                    m.airports_synced = $airports,
                    m.airlines_synced = $airlines,
                    m.routes_synced = $routes,
                    m.pruned_routes = $pruned_routes,
                    m.pruned_nodes = $pruned_nodes,
                    m.last_sync_duration_seconds = $elapsed
                """,
                id=PIPELINE_META_ID,
                sync_ts=sync_ts,
                airports=airports_written,
                airlines=airlines_written,
                routes=routes_written,
                pruned_routes=pruned_routes,
                pruned_nodes=pruned_nodes,
                elapsed=elapsed,
            ).consume()

        return PipelineSyncResult(
            synced_at=sync_ts,
            airports_upserted=airports_written,
            airlines_upserted=airlines_written,
            routes_upserted=routes_written,
            live_routes_harvested=harvest_res.routes_upserted if harvest_res else 0,
            pruned_routes=pruned_routes,
            pruned_nodes=pruned_nodes,
            duration_seconds=elapsed,
            sources=[
                "OurAirports (nightly)",
                "ADSB.lol / VRS Standing Data (daily)",
                "Wikidata SPARQL (live)",
                "adsb.lol + ADSBdb (real-time)",
            ],
        )
    finally:
        if owns_client:
            await client.aclose()


def get_pipeline_status(session: Any) -> PipelineStatus:
    """Query Neo4j for live pipeline metadata and current graph counts."""
    counts = session.run(
        """
        CALL () { MATCH (a:Airport) RETURN count(a) AS airports }
        CALL () { MATCH (al:Airline) RETURN count(al) AS airlines }
        CALL () { MATCH ()-[r:ROUTE]->() RETURN count(r) AS routes }
        CALL () { MATCH ()-[r:ROUTE {Source: 'adsb-live'}]->() RETURN count(r) AS live_routes }
        OPTIONAL MATCH (m:PipelineMetadata {id: $id})
        RETURN airports, airlines, routes, live_routes, properties(m) AS meta
        """,
        id=PIPELINE_META_ID,
    ).single()
    data = counts.data() if counts else {}
    meta = data.get("meta") or {}
    return PipelineStatus(
        pipeline=meta.get("pipeline", "ourairports+vrs+wikidata+adsb-live"),
        airports_count=int(data.get("airports") or 0),
        airlines_count=int(data.get("airlines") or 0),
        routes_count=int(data.get("routes") or 0),
        live_harvested_routes_count=int(data.get("live_routes") or 0),
        last_full_sync_at=meta.get("last_full_sync_at"),
        last_harvest_at=meta.get("last_harvest_at"),
        last_harvest_hubs=meta.get("last_harvest_hubs") or [],
    )
