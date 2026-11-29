"""Free live ADS-B aircraft tracking (adsb.lol + OpenSky fallback) and callsign route resolution (ADSBdb) enriched with Neo4j."""

from __future__ import annotations

import math
import os
from typing import Any

import httpx

from api.schemas import LiveAircraft, ResolvedFlightRoute, RouteEndpoint
from api.services.cache import adsb_cache, routeset_cache

ADSB_BASE_URL = os.getenv("ADSB_BASE_URL", "https://api.adsb.lol").rstrip("/")
ADSB_FI_BASE_URL = os.getenv("ADSB_FI_BASE_URL", "https://opendata.adsb.fi/api").rstrip("/")
OPENSKY_BASE_URL = os.getenv("OPENSKY_BASE_URL", "https://opensky-network.org/api").rstrip("/")
ADSBDB_BASE_URL = os.getenv("ADSBDB_BASE_URL", "https://api.adsbdb.com/v0").rstrip("/")

USER_AGENT = "Airfacts/3.0 (+https://github.com/catlikeflyer/airfacts)"


def _extract_airline_icao(callsign: str | None) -> str | None:
    """Extract 3-letter ICAO airline prefix from a standard flight callsign (e.g. UAL1611 -> UAL)."""
    if not callsign:
        return None
    cs = callsign.strip().upper()
    if len(cs) >= 4 and cs[:3].isalpha() and cs[3].isdigit():
        return cs[:3]
    return None


def _parse_adsb_lol_aircraft(raw: dict[str, Any], source: str = "adsb.lol") -> LiveAircraft | None:
    """Normalize a single readsb v2 aircraft object from adsb.lol or adsb.fi."""
    lat = raw.get("lat")
    lon = raw.get("lon")
    hex_code = raw.get("hex")
    if lat is None or lon is None or not hex_code:
        return None

    alt_raw = raw.get("alt_baro")
    on_ground = False
    altitude_ft: int | None = None
    if alt_raw == "ground":
        on_ground = True
        altitude_ft = 0
    elif isinstance(alt_raw, (int, float)):
        altitude_ft = int(alt_raw)

    callsign = (raw.get("flight") or "").strip().upper() or None
    baro_rate = raw.get("baro_rate")
    vrate = int(baro_rate) if isinstance(baro_rate, (int, float)) else None

    return LiveAircraft(
        hex=str(hex_code).lower(),
        callsign=callsign,
        registration=(raw.get("r") or "").strip() or None,
        aircraft_type=(raw.get("t") or "").strip() or None,
        latitude=float(lat),
        longitude=float(lon),
        altitude_ft=altitude_ft,
        on_ground=on_ground,
        ground_speed_kt=float(raw["gs"]) if isinstance(raw.get("gs"), (int, float)) else None,
        track_deg=float(raw["track"]) if isinstance(raw.get("track"), (int, float)) else None,
        vertical_rate_fpm=vrate,
        squawk=str(raw["squawk"]) if raw.get("squawk") else None,
        category=str(raw["category"]) if raw.get("category") else None,
        source=source,
        airline_icao=_extract_airline_icao(callsign),
    )


def _parse_opensky_state(state: list[Any]) -> LiveAircraft | None:
    """Normalize an OpenSky Network state vector array into LiveAircraft."""
    if not state or len(state) < 11:
        return None
    lon = state[5]
    lat = state[6]
    hex_code = state[0]
    if lat is None or lon is None or not hex_code:
        return None

    callsign = (state[1] or "").strip().upper() or None
    on_ground = bool(state[8])
    baro_alt_m = state[7]
    altitude_ft = 0 if on_ground else (int(baro_alt_m * 3.28084) if isinstance(baro_alt_m, (int, float)) else None)
    vel_ms = state[9]
    gs_kt = round(vel_ms * 1.94384, 1) if isinstance(vel_ms, (int, float)) else None
    track = float(state[10]) if isinstance(state[10], (int, float)) else None
    vrate_ms = state[11] if len(state) > 11 else None
    vrate_fpm = int(vrate_ms * 196.85) if isinstance(vrate_ms, (int, float)) else None
    squawk = str(state[14]) if len(state) > 14 and state[14] else None

    return LiveAircraft(
        hex=str(hex_code).lower(),
        callsign=callsign,
        latitude=float(lat),
        longitude=float(lon),
        altitude_ft=altitude_ft,
        on_ground=on_ground,
        ground_speed_kt=gs_kt,
        track_deg=track,
        vertical_rate_fpm=vrate_fpm,
        squawk=squawk,
        source="opensky",
        airline_icao=_extract_airline_icao(callsign),
    )


async def fetch_aircraft_near(
    lat: float,
    lon: float,
    radius_nm: float = 100.0,
    limit: int = 150,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[list[LiveAircraft], str]:
    """Fetch live ADS-B aircraft within radius_nm (max 250 NM) using adsb.lol with OpenSky fallback."""
    clamped_radius = max(5.0, min(float(radius_nm), 250.0))
    cache_key = f"near:{round(lat, 1)}:{round(lon, 1)}:{int(clamped_radius)}"
    if cache_key in adsb_cache:
        cached_list, source = adsb_cache[cache_key]
        return [ac.model_copy(deep=True) for ac in cached_list[:limit]], source

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=8.0, headers={"User-Agent": USER_AGENT})
    try:
        # Primary: adsb.lol v2
        try:
            url = f"{ADSB_BASE_URL}/v2/point/{lat:.4f}/{lon:.4f}/{int(clamped_radius)}"
            resp = await client.get(url)
            resp.raise_for_status()
            payload = resp.json()
            aircraft = [
                parsed
                for raw in payload.get("ac", [])
                if (parsed := _parse_adsb_lol_aircraft(raw, source="adsb.lol")) is not None
            ]
            adsb_cache[cache_key] = (aircraft, "adsb.lol")
            return [ac.model_copy(deep=True) for ac in aircraft[:limit]], "adsb.lol"
        except (httpx.HTTPError, ValueError):
            pass

        # Fallback 1: adsb.fi opendata v2 (cloud/datacenter-friendly readsb feed)
        try:
            fi_url = (
                f"{ADSB_FI_BASE_URL}/v2/lat/{lat:.4f}/lon/{lon:.4f}/dist/{int(clamped_radius)}"
            )
            fi_resp = await client.get(fi_url)
            fi_resp.raise_for_status()
            fi_payload = fi_resp.json()
            raw_list = fi_payload.get("aircraft") or fi_payload.get("ac") or []
            aircraft = [
                parsed
                for raw in raw_list
                if (parsed := _parse_adsb_lol_aircraft(raw, source="adsb.fi")) is not None
            ]
            adsb_cache[cache_key] = (aircraft, "adsb.fi")
            return [ac.model_copy(deep=True) for ac in aircraft[:limit]], "adsb.fi"
        except (httpx.HTTPError, ValueError):
            pass

        # Fallback 2: OpenSky Network bounding box
        try:
            deg_lat = clamped_radius / 60.0
            cos_lat = max(0.2, math.cos(math.radians(lat)))
            deg_lon = clamped_radius / (60.0 * cos_lat)
            params = {
                "lamin": round(lat - deg_lat, 4),
                "lamax": round(lat + deg_lat, 4),
                "lomin": round(lon - deg_lon, 4),
                "lomax": round(lon + deg_lon, 4),
            }
            os_resp = await client.get(f"{OPENSKY_BASE_URL}/states/all", params=params)
            os_resp.raise_for_status()
            os_payload = os_resp.json()
            aircraft = [
                parsed
                for st in (os_payload.get("states") or [])
                if (parsed := _parse_opensky_state(st)) is not None
            ]
            adsb_cache[cache_key] = (aircraft, "opensky")
            return [ac.model_copy(deep=True) for ac in aircraft[:limit]], "opensky"
        except (httpx.HTTPError, ValueError):
            return [], "unavailable"
    finally:
        if owns_client:
            await client.aclose()


async def fetch_aircraft_by_callsign(
    callsign: str,
    http_client: httpx.AsyncClient | None = None,
) -> LiveAircraft | None:
    """Fetch live telemetry for a specific flight callsign via adsb.lol with adsb.fi fallback."""
    clean_cs = callsign.strip().upper()
    if not clean_cs:
        return None
    cache_key = f"cs:{clean_cs}"
    if cache_key in adsb_cache:
        cached = adsb_cache[cache_key]
        return cached.model_copy(deep=True) if cached else None

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=8.0, headers={"User-Agent": USER_AGENT})
    try:
        providers = (
            ("adsb.lol", f"{ADSB_BASE_URL}/v2/callsign/{clean_cs}"),
            ("adsb.fi", f"{ADSB_FI_BASE_URL}/v2/callsign/{clean_cs}"),
        )
        for source_name, url in providers:
            try:
                resp = await client.get(url)
                resp.raise_for_status()
                payload = resp.json()
                ac_list = payload.get("ac") or payload.get("aircraft") or []
                for raw in ac_list:
                    parsed = _parse_adsb_lol_aircraft(raw, source=source_name)
                    if parsed is not None:
                        adsb_cache[cache_key] = parsed
                        return parsed.model_copy(deep=True)
                adsb_cache[cache_key] = None
                return None
            except (httpx.HTTPError, ValueError):
                continue
        return None
    finally:
        if owns_client:
            await client.aclose()


async def resolve_callsign_route(
    callsign: str,
    http_client: httpx.AsyncClient | None = None,
) -> ResolvedFlightRoute | None:
    """Resolve a live flight callsign to origin/destination airports via free ADSBdb API."""
    clean_cs = callsign.strip().upper()
    if not clean_cs:
        return None
    if clean_cs in routeset_cache:
        cached = routeset_cache[clean_cs]
        return cached.model_copy(deep=True) if cached else None

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=6.0, headers={"User-Agent": USER_AGENT})
    try:
        resp = await client.get(f"{ADSBDB_BASE_URL}/callsign/{clean_cs}")
        if resp.status_code == 404:
            routeset_cache[clean_cs] = None
            return None
        resp.raise_for_status()
        flightroute = (resp.json().get("response") or {}).get("flightroute")
        if not isinstance(flightroute, dict):
            routeset_cache[clean_cs] = None
            return None

        airline = flightroute.get("airline") or {}
        orig = flightroute.get("origin") or {}
        dest = flightroute.get("destination") or {}

        resolved = ResolvedFlightRoute(
            callsign=clean_cs,
            callsign_iata=flightroute.get("callsign_iata"),
            airline_iata=airline.get("iata"),
            airline_icao=airline.get("icao"),
            airline_name=airline.get("name"),
            origin=RouteEndpoint(
                iata=orig.get("iata_code"),
                icao=orig.get("icao_code"),
                name=orig.get("name"),
                city=orig.get("municipality"),
                country=orig.get("country_name"),
                latitude=orig.get("latitude"),
                longitude=orig.get("longitude"),
            )
            if orig
            else None,
            destination=RouteEndpoint(
                iata=dest.get("iata_code"),
                icao=dest.get("icao_code"),
                name=dest.get("name"),
                city=dest.get("municipality"),
                country=dest.get("country_name"),
                latitude=dest.get("latitude"),
                longitude=dest.get("longitude"),
            )
            if dest
            else None,
        )
        routeset_cache[clean_cs] = resolved
        return resolved.model_copy(deep=True)
    except (httpx.HTTPError, ValueError):
        return None
    finally:
        if owns_client:
            await client.aclose()


def enrich_aircraft_from_neo4j(aircraft: list[LiveAircraft], session: Any) -> list[LiveAircraft]:
    """Batch-enrich live aircraft with Airline metadata (and route verification) from Neo4j."""
    if not aircraft or session is None:
        return aircraft

    icao_codes = sorted({ac.airline_icao for ac in aircraft if ac.airline_icao})
    if icao_codes:
        query = """
        MATCH (al:Airline)
        WHERE al.ICAO IN $icaos
        RETURN al.ICAO AS ICAO, al.IATA AS IATA, al.Name AS Name, al.Country AS Country, al.Active AS Active
        """
        airline_map: dict[str, dict[str, Any]] = {}
        try:
            records = session.run(query, icaos=icao_codes)
            for rec in records:
                data = rec.data()
                icao = data.get("ICAO")
                # Prefer active airlines when multiple operators share an ICAO code
                if icao and (icao not in airline_map or data.get("Active") == "Y"):
                    airline_map[icao] = data
        except Exception:
            airline_map = {}

        for ac in aircraft:
            if ac.airline_icao and ac.airline_icao in airline_map:
                info = airline_map[ac.airline_icao]
                ac.airline_iata = info.get("IATA")
                ac.airline_name = info.get("Name")
                ac.airline_country = info.get("Country")

    # For any aircraft that already has a resolved route, check Neo4j [:ROUTE] & backfill coords
    for ac in aircraft:
        if ac.route and ac.route.origin and ac.route.destination:
            src_iata = ac.route.origin.iata
            dst_iata = ac.route.destination.iata
            if src_iata and dst_iata:
                try:
                    r_rec = session.run(
                        """
                        MATCH (s:Airport {IATA: $src}), (d:Airport {IATA: $dst})
                        OPTIONAL MATCH (s)-[r:ROUTE]->(d)
                        RETURN s.Name AS s_name, s.City AS s_city, s.Latitude AS s_lat, s.Longitude AS s_lon,
                               d.Name AS d_name, d.City AS d_city, d.Latitude AS d_lat, d.Longitude AS d_lon,
                               count(r) > 0 AS has_route, min(r.Distance) AS dist
                        """,
                        src=src_iata.upper(),
                        dst=dst_iata.upper(),
                    ).single()
                    if r_rec:
                        rd = r_rec.data()
                        ac.route.in_neo4j_graph = bool(rd.get("has_route"))
                        ac.route.graph_distance_km = rd.get("dist")
                        if ac.route.origin.latitude is None and rd.get("s_lat") is not None:
                            ac.route.origin.latitude = rd["s_lat"]
                            ac.route.origin.longitude = rd["s_lon"]
                        if ac.route.destination.latitude is None and rd.get("d_lat") is not None:
                            ac.route.destination.latitude = rd["d_lat"]
                            ac.route.destination.longitude = rd["d_lon"]
                except Exception:
                    pass

    return aircraft
