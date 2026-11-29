"""Pydantic v2 schemas for Airfacts graph and live aviation endpoints."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AirportBase(BaseModel):
    """Base schema for Airport (preserves v2 API contract)."""

    IATA: str = Field(..., description="IATA code of the airport", examples=["JFK"])
    Name: str = Field(
        ...,
        description="Name of the airport",
        examples=["John F Kennedy International Airport"],
    )
    City: str | None = Field(
        None, description="City where the airport is located", examples=["New York"]
    )
    Country: str | None = Field(
        None,
        description="Country where the airport is located",
        examples=["United States"],
    )


class AirportDetail(AirportBase):
    """Detailed schema for Airport with all Neo4j properties."""

    model_config = ConfigDict(populate_by_name=True)

    ICAO: str | None = Field(
        None, description="ICAO code of the airport", examples=["KJFK"]
    )
    Latitude: float | None = Field(
        None, description="Latitude of the airport", examples=[40.639751]
    )
    Longitude: float | None = Field(
        None, description="Longitude of the airport", examples=[-73.778925]
    )
    Altitude: int | None = Field(None, description="Altitude in feet", examples=[13])
    Timezone: str | None = Field(
        None, description="Hours offset from UTC", examples=["-5.0"]
    )
    DST: str | None = Field(None, description="Daylight savings time", examples=["A"])
    TzDatabaseTimeZone: str | None = Field(
        None,
        alias="Tz database time zone",
        description="Timezone in Olson format",
        examples=["America/New_York"],
    )
    Type: str | None = Field(
        None, description="Type of airport", examples=["airport"]
    )
    Source: str | None = Field(
        None, description="Source of the data", examples=["OurAirports"]
    )

    @field_validator("Timezone", mode="before")
    @classmethod
    def coerce_timezone_to_str(cls, v: object) -> str | None:
        if v is None:
            return None
        return str(v)


class AirlineBase(BaseModel):
    """Base schema for Airline."""

    IATA: str = Field(..., description="IATA code of the airline", examples=["AA"])
    Name: str = Field(
        ..., description="Name of the airline", examples=["American Airlines"]
    )
    Country: str | None = Field(
        None,
        description="Country where the airline is based",
        examples=["United States"],
    )


class AirlineDetail(AirlineBase):
    """Detailed schema for Airline."""

    model_config = ConfigDict(populate_by_name=True)

    ICAO: str | None = Field(
        None, description="ICAO code of the airline", examples=["AAL"]
    )
    Callsign: str | None = Field(
        None, description="Airline callsign", examples=["AMERICAN"]
    )
    Alias: str | None = Field(None, description="Alias of the airline")
    Active: str | None = Field(
        None, description="'Y' if airline is active, 'N' if inactive", examples=["Y"]
    )


class RouteBase(BaseModel):
    """Base schema for Route."""

    source: str = Field(..., description="IATA code of source airport", examples=["JFK"])
    destination: str = Field(
        ..., description="IATA code of destination airport", examples=["LAX"]
    )
    airline: str = Field(
        ..., description="IATA code of airline operating the route", examples=["AA"]
    )
    distance: float | None = Field(
        None, description="Distance in kilometers", examples=[3983.0]
    )


class RouteDetail(RouteBase):
    """Detailed schema for Route."""

    model_config = ConfigDict(populate_by_name=True)

    stops: int | None = Field(
        None, description="Number of stops (0 for direct)", examples=[0]
    )
    equipment: str | None = Field(
        None, description="Aircraft types used on this route", examples=["737 738 739"]
    )
    codeshare: str | None = Field(None, description="Codeshare indicator")


class ShortestPathLeg(BaseModel):
    """Single leg of a multi-hop Neo4j shortest path."""

    source: str
    source_name: str | None = None
    source_city: str | None = None
    source_lat: float | None = None
    source_lon: float | None = None
    destination: str
    destination_name: str | None = None
    destination_city: str | None = None
    destination_lat: float | None = None
    destination_lon: float | None = None
    airline: str
    airline_name: str | None = None
    distance_km: float | None = None
    flight_numbers: list[str] = Field(default_factory=list)
    flight_count: int | None = None


class ShortestPathOption(BaseModel):
    """Single ranked route option between two airports."""

    hops: int
    total_distance_km: float
    airports: list[str]
    legs: list[ShortestPathLeg]


class ShortestPathResult(BaseModel):
    """Top ranked route(s) between two airports in Neo4j."""

    source: str
    destination: str
    hops: int
    total_distance_km: float
    airports: list[str]
    legs: list[ShortestPathLeg]
    alternatives: list[ShortestPathOption] = Field(default_factory=list)


class RouteEndpoint(BaseModel):
    """Resolved origin or destination airport for a live flight."""

    iata: str | None = None
    icao: str | None = None
    name: str | None = None
    city: str | None = None
    country: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class ResolvedFlightRoute(BaseModel):
    """Origin/destination route resolved for a live callsign + Neo4j graph status."""

    callsign: str
    callsign_iata: str | None = None
    airline_iata: str | None = None
    airline_icao: str | None = None
    airline_name: str | None = None
    origin: RouteEndpoint | None = None
    destination: RouteEndpoint | None = None
    in_neo4j_graph: bool = False
    graph_distance_km: float | None = None


class LiveAircraft(BaseModel):
    """Normalized real-time aircraft state from ADS-B (adsb.lol / OpenSky)."""

    hex: str = Field(..., description="ICAO 24-bit hex address")
    callsign: str | None = Field(None, description="Trimmed flight callsign")
    registration: str | None = Field(None, description="Tail registration")
    aircraft_type: str | None = Field(None, description="ICAO aircraft type code (e.g. B738)")
    latitude: float
    longitude: float
    altitude_ft: int | None = Field(None, description="Barometric altitude in feet")
    on_ground: bool = False
    ground_speed_kt: float | None = Field(None, description="Ground speed in knots")
    track_deg: float | None = Field(None, description="True track heading in degrees")
    vertical_rate_fpm: int | None = Field(None, description="Vertical rate in ft/min")
    squawk: str | None = None
    category: str | None = None
    source: str = Field(default="adsb.lol", description="Live feed source")
    airline_icao: str | None = None
    airline_iata: str | None = None
    airline_name: str | None = None
    airline_country: str | None = None
    route: ResolvedFlightRoute | None = None


class LiveAirspaceResponse(BaseModel):
    """Live aircraft snapshot around a center coordinate or airport."""

    center_lat: float
    center_lon: float
    radius_nm: float
    total_aircraft: int
    feed_source: str
    airport: AirportDetail | None = None
    weather: MetarReport | None = None
    aircraft: list[LiveAircraft]


class MetarReport(BaseModel):
    """Decoded live NOAA METAR weather observation."""

    icao: str
    station_name: str | None = None
    raw_text: str
    flight_category: str | None = Field(
        None, description="VFR, MVFR, IFR, or LIFR"
    )
    temp_c: float | None = None
    dewpoint_c: float | None = None
    wind_dir_deg: int | str | None = None
    wind_speed_kt: int | None = None
    wind_gust_kt: int | None = None
    visibility_sm: str | None = None
    altimeter_hpa: float | None = None
    observed_at: str | None = None


class TafReport(BaseModel):
    """Live NOAA Terminal Aerodrome Forecast (TAF)."""

    icao: str
    raw_text: str
    issued_at: str | None = None
    valid_from: int | str | None = None
    valid_to: int | str | None = None


class WeatherResponse(BaseModel):
    """Combined METAR and TAF weather report for an airport."""

    query_code: str
    icao: str
    iata: str | None = None
    airport_name: str | None = None
    metar: MetarReport | None = None
    taf: TafReport | None = None


class HealthResponse(BaseModel):
    """Service & Neo4j connectivity status."""

    status: str
    version: str
    neo4j_connected: bool
    neo4j_detail: str | None = None


class PipelineStatus(BaseModel):
    """Live Neo4j graph counts and pipeline freshness telemetry."""

    pipeline: str
    airports_count: int
    airlines_count: int
    routes_count: int
    live_harvested_routes_count: int = 0
    last_full_sync_at: str | None = None
    last_harvest_at: str | None = None
    last_harvest_hubs: list[str] = Field(default_factory=list)


class PipelineHarvestResult(BaseModel):
    """Summary of a real-time ADS-B airspace route harvest run."""

    hubs_scanned: list[str]
    aircraft_seen: int
    callsigns_checked: int
    routes_upserted: int
    harvested_at: str
    duration_seconds: float


class PipelineSyncResult(BaseModel):
    """Summary of a full live aviation standing-data + airspace sync."""

    synced_at: str
    airports_upserted: int
    airlines_upserted: int
    routes_upserted: int
    live_routes_harvested: int
    pruned_routes: int = 0
    pruned_nodes: int = 0
    duration_seconds: float
    sources: list[str]


class ErrorResponse(BaseModel):
    """Standard error response."""

    detail: str = Field(..., description="Error message", examples=["Airport not found"])


class PaginationParams(BaseModel):
    """Pagination parameters."""

    limit: int = Field(
        default=50, ge=1, le=1000, description="Maximum number of items to return"
    )
    skip: int = Field(default=0, ge=0, description="Number of items to skip")
