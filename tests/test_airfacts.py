"""Automated unit and API tests for Airfacts v3.0."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any

import httpx
import pytest
import respx
from httpx import ASGITransport

from api.main import app
from api.services.cache import clear_all_caches
from api.services.live_adsb import (
    ADSB_BASE_URL,
    ADSB_FI_BASE_URL,
    ADSBDB_BASE_URL,
    OPENSKY_BASE_URL,
    enrich_aircraft_from_neo4j,
    fetch_aircraft_near,
    resolve_callsign_route,
)
from api.services.weather import NOAA_WEATHER_BASE_URL, fetch_metar, fetch_taf
from mcp_server.server import mcp


class FakeRecord:
    def __init__(self, data: dict[str, Any]):
        self._data = data

    def data(self) -> dict[str, Any]:
        return dict(self._data)


class FakeResult:
    def __init__(self, rows: list[dict[str, Any]]):
        self._rows = [FakeRecord(r) for r in rows]

    def __iter__(self):
        return iter(self._rows)

    def single(self):
        return self._rows[0] if self._rows else None

    def consume(self):
        return None


class FakeNeo4jSession:
    """Deterministic fake Neo4j session verifying Cypher queries and responses."""

    def run(self, query: str, **params: Any) -> FakeResult:
        q = " ".join(query.split())
        if "RETURN 1" in q:
            return FakeResult([{"ok": 1}])
        if "WHERE al.ICAO IN" in q:
            return FakeResult(
                [
                    {
                        "ICAO": "UAL",
                        "IATA": "UA",
                        "Name": "United Airlines",
                        "Country": "United States",
                        "Active": "Y",
                    }
                ]
            )
        if "OPTIONAL MATCH (s)-[r:ROUTE]->(d)" in q:
            return FakeResult(
                [
                    {
                        "s_name": "Los Angeles International Airport",
                        "s_city": "Los Angeles",
                        "s_lat": 33.9425,
                        "s_lon": -118.4081,
                        "d_name": "John F Kennedy International Airport",
                        "d_city": "New York",
                        "d_lat": 40.6398,
                        "d_lon": -73.7789,
                        "has_route": True,
                        "dist": 3974.2,
                    }
                ]
            )
        if "allShortestPaths" in q or "shortestPath" in q:
            return FakeResult(
                [
                    {
                        "airport_codes": ["MEX", "LAX", "NRT"],
                        "legs": [
                            {
                                "source": "MEX",
                                "source_name": "Benito Juarez Intl",
                                "source_city": "Mexico City",
                                "source_lat": 19.4363,
                                "source_lon": -99.0721,
                                "destination": "LAX",
                                "destination_name": "Los Angeles Intl",
                                "destination_city": "Los Angeles",
                                "destination_lat": 33.9425,
                                "destination_lon": -118.4081,
                                "airline": "AM",
                                "airline_name": "Aeromexico",
                                "distance_km": 2498.5,
                                "flight_numbers": ["AMX640", "AMX642"],
                                "flight_count": 6,
                            },
                            {
                                "source": "LAX",
                                "source_name": "Los Angeles Intl",
                                "source_city": "Los Angeles",
                                "source_lat": 33.9425,
                                "source_lon": -118.4081,
                                "destination": "NRT",
                                "destination_name": "Narita Intl",
                                "destination_city": "Tokyo",
                                "destination_lat": 35.7647,
                                "destination_lon": 140.3864,
                                "airline": "NH",
                                "airline_name": "All Nippon Airways",
                                "distance_km": 8752.1,
                                "flight_numbers": ["ANA5", "ANA175"],
                                "flight_count": 4,
                            },
                        ],
                    },
                    {
                        "airport_codes": ["MEX", "SFO", "NRT"],
                        "legs": [
                            {
                                "source": "MEX",
                                "source_city": "Mexico City",
                                "source_lat": 19.4363,
                                "source_lon": -99.0721,
                                "destination": "SFO",
                                "destination_city": "San Francisco",
                                "destination_lat": 37.6213,
                                "destination_lon": -122.379,
                                "airline": "UA",
                                "airline_name": "United Airlines",
                                "distance_km": 3032.0,
                                "flight_numbers": ["UAL820"],
                                "flight_count": 3,
                            },
                            {
                                "source": "SFO",
                                "source_city": "San Francisco",
                                "source_lat": 37.6213,
                                "source_lon": -122.379,
                                "destination": "NRT",
                                "destination_city": "Tokyo",
                                "destination_lat": 35.7647,
                                "destination_lon": 140.3864,
                                "airline": "JL",
                                "airline_name": "Japan Airlines",
                                "distance_km": 8224.0,
                                "flight_numbers": ["JAL1"],
                                "flight_count": 2,
                            },
                        ],
                    },
                ]
            )
        if "PipelineMetadata" in q and "CALL ()" in q:
            return FakeResult(
                [
                    {
                        "airports": 10200,
                        "airlines": 7100,
                        "routes": 185452,
                        "live_routes": 42,
                        "meta": {
                            "pipeline": "ourairports+vrs+wikidata+adsb-live",
                            "last_full_sync_at": "2026-11-29T01:40:00+00:00",
                            "last_harvest_at": "2026-11-29T01:41:00+00:00",
                            "last_harvest_hubs": ["JFK", "LAX"],
                        },
                    }
                ]
            )
        if "MERGE (s:Airport {IATA: $src_iata})" in q:
            return FakeResult(
                [
                    {
                        "s_lat": params.get("src_lat", 33.9425),
                        "s_lon": params.get("src_lon", -118.4081),
                        "d_lat": params.get("dst_lat", 40.6398),
                        "d_lon": params.get("dst_lon", -73.7789),
                        "dist": params.get("dist_km", 3974.2),
                    }
                ]
            )
        if "MATCH (a:Airport)" in q:
            return FakeResult(
                [
                    {
                        "IATA": "JFK",
                        "ICAO": "KJFK",
                        "Name": "John F Kennedy International Airport",
                        "City": "New York",
                        "Country": "United States",
                        "Latitude": 40.6398,
                        "Longitude": -73.7789,
                        "Altitude": 13,
                        "Timezone": -5.0,  # Float stored in Neo4j by load_airport.cypher
                        "DST": "A",
                        "Tz database time zone": "America/New_York",
                        "Type": "airport",
                        "Source": "OurAirports",
                    }
                ]
            )
        return FakeResult([])


@pytest.fixture(autouse=True)
def reset_caches():
    clear_all_caches()
    yield
    clear_all_caches()


@respx.mock
async def test_adsb_lol_parsing_and_ground_handling():
    respx.get(f"{ADSB_BASE_URL}/v2/point/40.6398/-73.7789/50").mock(
        return_value=httpx.Response(
            200,
            json={
                "ac": [
                    {
                        "hex": "a2c35a",
                        "flight": "UAL1611 ",
                        "r": "N27733",
                        "t": "B737",
                        "lat": 40.65,
                        "lon": -73.80,
                        "alt_baro": 18500,
                        "gs": 390.5,
                        "track": 88.2,
                        "baro_rate": 1200,
                        "squawk": "1727",
                    },
                    {
                        "hex": "abc123",
                        "flight": "DAL402 ",
                        "lat": 40.64,
                        "lon": -73.78,
                        "alt_baro": "ground",
                        "gs": 12.0,
                    },
                ]
            },
        )
    )

    aircraft, source = await fetch_aircraft_near(40.6398, -73.7789, radius_nm=50)
    assert source == "adsb.lol"
    assert len(aircraft) == 2
    assert aircraft[0].callsign == "UAL1611"
    assert aircraft[0].airline_icao == "UAL"
    assert aircraft[0].altitude_ft == 18500
    assert aircraft[0].on_ground is False
    assert aircraft[1].on_ground is True
    assert aircraft[1].altitude_ft == 0


@respx.mock
async def test_adsb_fi_automatic_fallback_when_adsb_lol_rate_limited():
    respx.get(url__startswith=f"{ADSB_BASE_URL}/v2/point/").mock(
        return_value=httpx.Response(429)
    )
    respx.get(url__startswith=f"{ADSB_FI_BASE_URL}/v2/lat/").mock(
        return_value=httpx.Response(
            200,
            json={
                "aircraft": [
                    {
                        "hex": "a1b2c3",
                        "flight": "JBU101  ",
                        "r": "N123JB",
                        "t": "A320",
                        "lat": 40.65,
                        "lon": -73.79,
                        "alt_baro": 12000,
                        "gs": 310.0,
                        "track": 95.0,
                    }
                ]
            },
        )
    )

    aircraft, source = await fetch_aircraft_near(40.6398, -73.7789, radius_nm=75)
    assert source == "adsb.fi"
    assert len(aircraft) == 1
    assert aircraft[0].callsign == "JBU101"
    assert aircraft[0].source == "adsb.fi"


@respx.mock
async def test_opensky_automatic_fallback_when_adsb_lol_fails():
    respx.get(url__startswith=f"{ADSB_BASE_URL}/v2/point/").mock(
        return_value=httpx.Response(503)
    )
    respx.get(url__startswith=f"{ADSB_FI_BASE_URL}/v2/lat/").mock(
        return_value=httpx.Response(503)
    )
    respx.get(f"{OPENSKY_BASE_URL}/states/all").mock(
        return_value=httpx.Response(
            200,
            json={
                "time": 1700000000,
                "states": [
                    [
                        "4009f1",
                        "BAW117  ",
                        "United Kingdom",
                        1700000000,
                        1700000000,
                        -0.4619,
                        51.4706,
                        9144.0,
                        False,
                        230.0,
                        275.0,
                        -5.0,
                        None,
                        9200.0,
                        "4512",
                        False,
                        0,
                    ]
                ],
            },
        )
    )

    aircraft, source = await fetch_aircraft_near(51.4706, -0.4619, radius_nm=40)
    assert source == "opensky"
    assert len(aircraft) == 1
    assert aircraft[0].callsign == "BAW117"
    assert aircraft[0].airline_icao == "BAW"
    assert aircraft[0].altitude_ft == 30000


@respx.mock
async def test_graceful_empty_fallback_when_all_adsb_feeds_fail():
    respx.get(url__startswith=f"{ADSB_BASE_URL}/v2/point/").mock(
        return_value=httpx.Response(429)
    )
    respx.get(url__startswith=f"{ADSB_FI_BASE_URL}/v2/lat/").mock(
        return_value=httpx.Response(503)
    )
    respx.get(f"{OPENSKY_BASE_URL}/states/all").mock(
        return_value=httpx.Response(429)
    )

    aircraft, source = await fetch_aircraft_near(40.6398, -73.7789, radius_nm=75)
    assert source == "unavailable"
    assert aircraft == []


@respx.mock
async def test_callsign_route_and_neo4j_enrichment():
    respx.get(f"{ADSBDB_BASE_URL}/callsign/UAL1611").mock(
        return_value=httpx.Response(
            200,
            json={
                "response": {
                    "flightroute": {
                        "callsign": "UAL1611",
                        "callsign_iata": "UA1611",
                        "airline": {"name": "United Airlines", "icao": "UAL", "iata": "UA"},
                        "origin": {
                            "iata_code": "LAX",
                            "icao_code": "KLAX",
                            "name": "Los Angeles Intl",
                            "municipality": "Los Angeles",
                            "country_name": "United States",
                            "latitude": 33.9425,
                            "longitude": -118.408,
                        },
                        "destination": {
                            "iata_code": "JFK",
                            "icao_code": "KJFK",
                            "name": "John F Kennedy Intl",
                            "municipality": "New York",
                            "country_name": "United States",
                            "latitude": 40.6398,
                            "longitude": -73.7789,
                        },
                    }
                }
            },
        )
    )

    route = await resolve_callsign_route("UAL1611")
    assert route is not None
    assert route.origin is not None and route.origin.iata == "LAX"
    assert route.destination is not None and route.destination.iata == "JFK"

    from api.schemas import LiveAircraft

    ac = LiveAircraft(
        hex="a2c35a",
        callsign="UAL1611",
        airline_icao="UAL",
        latitude=39.0,
        longitude=-80.0,
        route=route,
    )
    enrich_aircraft_from_neo4j([ac], FakeNeo4jSession())
    assert ac.airline_name == "United Airlines"
    assert ac.route is not None
    assert ac.route.in_neo4j_graph is True
    assert ac.route.graph_distance_km == 3974.2


@respx.mock
async def test_noaa_weather_metar_and_taf():
    respx.get(f"{NOAA_WEATHER_BASE_URL}/metar").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "icaoId": "KJFK",
                    "name": "New York/JF Kennedy Intl, NY, US",
                    "rawOb": "METAR KJFK 290051Z 24013KT 10SM FEW130 09/04 A2977",
                    "fltCat": "VFR",
                    "temp": 8.9,
                    "dewp": 3.9,
                    "wdir": "VRB",
                    "wspd": 13,
                    "visib": "10+",
                    "altim": 1008.2,
                }
            ],
        )
    )
    respx.get(f"{NOAA_WEATHER_BASE_URL}/taf").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "icaoId": "KJFK",
                    "rawTAF": "TAF KJFK 290020Z 2900/3006 24012KT P6SM FEW150",
                    "issueTime": "2026-11-29T00:20:00Z",
                }
            ],
        )
    )

    metar = await fetch_metar("KJFK")
    taf = await fetch_taf("KJFK")
    assert metar is not None
    assert metar.flight_category == "VFR"
    assert metar.visibility_sm == "10+"
    assert metar.wind_dir_deg == "VRB"
    assert taf is not None
    assert "TAF KJFK" in taf.raw_text


@respx.mock
async def test_fastapi_endpoints_and_edge_cache_headers(monkeypatch: pytest.MonkeyPatch):
    @contextmanager
    def fake_session_ctx():
        yield FakeNeo4jSession()

    monkeypatch.setattr("api.routers.airports.get_db_session", fake_session_ctx)
    monkeypatch.setattr("api.routers.airports.try_get_db_session", fake_session_ctx)
    monkeypatch.setattr("api.routers.routes.get_db_session", fake_session_ctx)
    monkeypatch.setattr("api.routers.live.try_get_db_session", fake_session_ctx)
    monkeypatch.setattr("api.routers.weather.try_get_db_session", fake_session_ctx)

    respx.get(url__startswith=f"{ADSB_BASE_URL}/v2/point/").mock(
        return_value=httpx.Response(
            200,
            json={
                "ac": [
                    {
                        "hex": "a2c35a",
                        "flight": "UAL1611 ",
                        "lat": 40.65,
                        "lon": -73.80,
                        "alt_baro": 12000,
                        "gs": 310.0,
                        "track": 90.0,
                    }
                ]
            },
        )
    )
    respx.get(f"{NOAA_WEATHER_BASE_URL}/metar").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "icaoId": "KJFK",
                    "rawOb": "METAR KJFK 290051Z 24013KT 10SM VFR",
                    "fltCat": "VFR",
                    "temp": 9.0,
                    "wspd": 10,
                }
            ],
        )
    )
    respx.get(f"{NOAA_WEATHER_BASE_URL}/taf").mock(return_value=httpx.Response(204))

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Airport detail handles Neo4j float Timezone cleanly under Pydantic v2
        ap_resp = await client.get("/api/airports/jfk")
        assert ap_resp.status_code == 200
        assert ap_resp.json()["Timezone"] == "-5.0"
        assert "s-maxage=3600" in ap_resp.headers.get("CDN-Cache-Control", "")

        # 2. Multi-hop Neo4j top-3 shortest paths + flight numbers
        sp_resp = await client.get("/api/routes/shortest-path?source=MEX&destination=NRT&max_hops=3")
        assert sp_resp.status_code == 200
        sp_data = sp_resp.json()
        assert sp_data["hops"] == 2
        assert sp_data["airports"] == ["MEX", "LAX", "NRT"]
        assert sp_data["legs"][0]["flight_numbers"] == ["AMX640", "AMX642"]
        assert len(sp_data["alternatives"]) == 1
        assert sp_data["alternatives"][0]["airports"] == ["MEX", "SFO", "NRT"]

        # 3. Live airport radar + weather + Neo4j airline join
        live_resp = await client.get("/api/live/airport/JFK?radius_nm=50")
        assert live_resp.status_code == 200
        assert "s-maxage=15" in live_resp.headers.get("CDN-Cache-Control", "")
        live_data = live_resp.json()
        assert live_data["total_aircraft"] == 1
        assert live_data["aircraft"][0]["airline_name"] == "United Airlines"
        assert live_data["weather"]["flight_category"] == "VFR"

        # 4. Weather endpoint resolves IATA -> ICAO
        wx_resp = await client.get("/api/weather/JFK")
        assert wx_resp.status_code == 200
        assert "s-maxage=300" in wx_resp.headers.get("CDN-Cache-Control", "")
        assert wx_resp.json()["icao"] == "KJFK"


async def test_mcp_server_tools_registered():
    tools = mcp.list_tools()
    if hasattr(tools, "__await__"):
        tools = await tools
    names = {t.name for t in tools}
    assert {
        "search_airports",
        "find_shortest_route",
        "get_airport_live_status",
        "track_live_flight",
        "get_live_airspace",
        "harvest_live_routes",
    }.issubset(names)


def test_live_pipeline_transform_and_write_through():
    from api.schemas import ResolvedFlightRoute, RouteEndpoint
    from api.services.pipeline import transform_live_feeds, upsert_live_route_in_neo4j

    countries_csv = '"id","code","name"\n1,"US","United States"\n2,"JP","Japan"\n'
    ourairports_csv = (
        '"id","ident","type","name","latitude_deg","longitude_deg","elevation_ft",'
        '"iso_country","municipality","scheduled_service","icao_code","iata_code","gps_code"\n'
        '3682,"KLAX","large_airport","Los Angeles International Airport",33.9425,-118.4081,125,'
        '"US","Los Angeles","yes","KLAX","LAX","KLAX"\n'
        '3797,"KJFK","large_airport","John F Kennedy International Airport",40.6398,-73.7789,13,'
        '"US","New York","yes","KJFK","JFK","KJFK"\n'
        '2359,"RJAA","large_airport","Narita International Airport",35.7647,140.3864,141,'
        '"JP","Tokyo","yes","RJAA","NRT","RJAA"\n'
    )
    vrs_airports_csv = "Code,Name,ICAO,IATA,Location,CountryISO2,Latitude,Longitude,AltitudeFeet\n"
    vrs_airlines_csv = (
        "Code,Name,ICAO,IATA,PositioningFlightPattern,CharterFlightPattern\n"
        "UAL,United Airlines,UAL,UA,,\n"
    )
    vrs_routes_csv = (
        "Callsign,Code,Number,AirlineCode,AirportCodes\n"
        "UAL1611,UAL,1611,UAL,KLAX-KJFK\n"
        "UAL514,UAL,514,UAL,KLAX-KJFK\n"
        "UAL32,UAL,32,UAL,KLAX-RJAA\n"
    )
    wikidata_airlines = [
        {
            "Name": "United Airlines",
            "IATA": "UA",
            "ICAO": "UAL",
            "Callsign": "UNITED",
            "Country": "United States",
            "Active": "Y",
        }
    ]

    airports, airlines, routes = transform_live_feeds(
        countries_csv=countries_csv,
        ourairports_csv=ourairports_csv,
        vrs_airports_csv=vrs_airports_csv,
        vrs_airlines_csv=vrs_airlines_csv,
        vrs_routes_csv=vrs_routes_csv,
        wikidata_airlines=wikidata_airlines,
        sync_timestamp="2026-11-29T01:40:00+00:00",
    )

    assert len(airports) == 3
    ua = next(al for al in airlines if al["IATA"] == "UA")
    assert ua["Callsign"] == "UNITED"
    assert ua["Country"] == "United States"

    lax_jfk = next(
        r for r in routes if r["OriginAirport"] == "LAX" and r["Destination"] == "JFK"
    )
    assert lax_jfk["Airline"] == "UA"
    assert lax_jfk["AirlineICAO"] == "UAL"
    assert lax_jfk["FlightCount"] == 2
    assert lax_jfk["FlightNumbers"] == ["UAL1611", "UAL514"]
    assert 3970.0 < lax_jfk["Distance"] < 3990.0

    # Test real-time write-through route upsert
    live_route = ResolvedFlightRoute(
        callsign="UAL1611",
        airline_iata="UA",
        airline_icao="UAL",
        airline_name="United Airlines",
        origin=RouteEndpoint(iata="LAX", icao="KLAX", latitude=33.9425, longitude=-118.4081),
        destination=RouteEndpoint(iata="JFK", icao="KJFK", latitude=40.6398, longitude=-73.7789),
    )
    updated = upsert_live_route_in_neo4j(live_route, FakeNeo4jSession(), aircraft_type="B738")
    assert updated.in_neo4j_graph is True
    assert updated.graph_distance_km is not None and updated.graph_distance_km > 3900.0


@respx.mock
async def test_pipeline_endpoints_and_key_protection(monkeypatch: pytest.MonkeyPatch):
    class FakeDriver:
        def session(self):
            return self

        def __enter__(self):
            return FakeNeo4jSession()

        def __exit__(self, *args):
            return False

    @contextmanager
    def fake_session_ctx():
        yield FakeNeo4jSession()

    monkeypatch.setattr("api.routers.pipeline.get_db_session", fake_session_ctx)
    monkeypatch.setattr("api.services.pipeline.get_driver", lambda: FakeDriver())

    respx.get(url__startswith=f"{ADSB_BASE_URL}/v2/point/").mock(
        return_value=httpx.Response(
            200,
            json={
                "ac": [
                    {
                        "hex": "a2c35a",
                        "flight": "UAL1611 ",
                        "t": "B738",
                        "lat": 40.65,
                        "lon": -73.80,
                        "alt_baro": 15000,
                    }
                ]
            },
        )
    )
    respx.get(f"{ADSBDB_BASE_URL}/callsign/UAL1611").mock(
        return_value=httpx.Response(
            200,
            json={
                "response": {
                    "flightroute": {
                        "callsign": "UAL1611",
                        "airline": {"name": "United Airlines", "icao": "UAL", "iata": "UA"},
                        "origin": {
                            "iata_code": "LAX",
                            "icao_code": "KLAX",
                            "latitude": 33.9425,
                            "longitude": -118.4081,
                        },
                        "destination": {
                            "iata_code": "JFK",
                            "icao_code": "KJFK",
                            "latitude": 40.6398,
                            "longitude": -73.7789,
                        },
                    }
                }
            },
        )
    )

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        status_resp = await client.get("/api/pipeline/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["routes_count"] == 185452
        assert "s-maxage=60" in status_resp.headers.get("CDN-Cache-Control", "")

        # Protect harvest endpoint when PIPELINE_API_KEY is configured
        monkeypatch.setenv("PIPELINE_API_KEY", "secret-token")
        denied = await client.post("/api/pipeline/harvest?hubs=JFK")
        assert denied.status_code == 401

        harvest_resp = await client.post(
            "/api/pipeline/harvest?hubs=JFK&max_callsigns=5",
            headers={"X-Pipeline-Key": "secret-token"},
        )
        assert harvest_resp.status_code == 200
        assert harvest_resp.json()["routes_upserted"] == 1
