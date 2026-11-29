"""Route graph endpoints including multi-hop Neo4j shortest path."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from api.database import get_db_session
from api.schemas import ErrorResponse, RouteBase, ShortestPathLeg, ShortestPathResult

router = APIRouter()


@router.get(
    "/shortest-path",
    response_model=ShortestPathResult,
    responses={404: {"model": ErrorResponse}},
)
def get_shortest_route_path(
    source: str = Query(..., description="Origin airport IATA/ICAO code"),
    destination: str = Query(..., description="Destination airport IATA/ICAO code"),
    max_hops: int = Query(default=3, ge=1, le=5, description="Maximum flight legs"),
):
    """Find a shortest-hop path between two airports in Neo4j and return full leg coordinates."""
    src = source.strip().upper()
    dst = destination.strip().upper()
    if src == dst:
        raise HTTPException(status_code=400, detail="Source and destination must differ")

    # Note: Neo4j requires literal upper bound on variable-length shortestPath relationship patterns
    query = f"""
    MATCH (src:Airport), (dst:Airport)
    WHERE (src.IATA = $src OR src.ICAO = $src)
      AND (dst.IATA = $dst OR dst.ICAO = $dst)
    WITH src, dst LIMIT 1
    MATCH p = shortestPath((src)-[:ROUTE*1..{int(max_hops)}]->(dst))
    WITH p, nodes(p) AS ns, relationships(p) AS rs
    UNWIND range(0, size(rs) - 1) AS idx
    WITH ns, idx, ns[idx] AS s, ns[idx + 1] AS d, rs[idx] AS r
    OPTIONAL MATCH (al:Airline {{IATA: r.Airline}})
    RETURN [n IN ns | n.IATA] AS airport_codes,
           idx,
           s.IATA AS source, s.Name AS source_name, s.City AS source_city,
           s.Latitude AS source_lat, s.Longitude AS source_lon,
           d.IATA AS destination, d.Name AS destination_name, d.City AS destination_city,
           d.Latitude AS destination_lat, d.Longitude AS destination_lon,
           r.Airline AS airline, head(collect(al.Name)) AS airline_name,
           coalesce(r.Distance, 0.0) AS distance_km
    ORDER BY idx
    """
    with get_db_session() as session:
        rows = [rec.data() for rec in session.run(query, src=src, dst=dst)]

    if not rows:
        raise HTTPException(
            status_code=404,
            detail=f"No route path found from {src} to {dst} within {max_hops} hops",
        )

    airports = rows[0]["airport_codes"]
    legs = [
        ShortestPathLeg(
            source=row["source"],
            source_name=row.get("source_name"),
            source_city=row.get("source_city"),
            source_lat=row.get("source_lat"),
            source_lon=row.get("source_lon"),
            destination=row["destination"],
            destination_name=row.get("destination_name"),
            destination_city=row.get("destination_city"),
            destination_lat=row.get("destination_lat"),
            destination_lon=row.get("destination_lon"),
            airline=row["airline"],
            airline_name=row.get("airline_name"),
            distance_km=round(float(row.get("distance_km") or 0.0), 2),
        )
        for row in rows
    ]
    total_dist = round(sum(leg.distance_km or 0.0 for leg in legs), 2)
    return ShortestPathResult(
        source=airports[0],
        destination=airports[-1],
        hops=len(legs),
        total_distance_km=total_dist,
        airports=airports,
        legs=legs,
    )


@router.get("/source/{source_iata}", response_model=list[RouteBase])
def get_routes_by_source(
    source_iata: str, limit: int = Query(default=50, ge=1, le=500)
):
    """Return all routes departing from a source airport ordered by distance."""
    source_iata = source_iata.strip().upper()
    query = """
    MATCH (a:Airport {IATA: $source_iata})-[r:ROUTE]->(b:Airport)
    RETURN a.IATA AS source, b.IATA AS destination, r.Airline AS airline, r.Distance AS distance
    ORDER BY r.Distance
    LIMIT $limit
    """
    with get_db_session() as session:
        result = session.run(query, source_iata=source_iata, limit=limit)
        return [record.data() for record in result]


@router.get("/destination/{destination_iata}", response_model=list[RouteBase])
def get_routes_by_destination(
    destination_iata: str, limit: int = Query(default=50, ge=1, le=500)
):
    """Return all routes arriving at a destination airport ordered by distance."""
    destination_iata = destination_iata.strip().upper()
    query = """
    MATCH (a:Airport)-[r:ROUTE]->(b:Airport {IATA: $destination_iata})
    RETURN a.IATA AS source, b.IATA AS destination, r.Airline AS airline, r.Distance AS distance
    ORDER BY r.Distance
    LIMIT $limit
    """
    with get_db_session() as session:
        result = session.run(query, destination_iata=destination_iata, limit=limit)
        return [record.data() for record in result]


@router.get(
    "/source/{source_iata}/destination/{destination_iata}",
    response_model=list[RouteBase],
)
def get_routes_by_source_and_destination(source_iata: str, destination_iata: str):
    """Return direct routes between source and destination airports."""
    source_iata = source_iata.strip().upper()
    destination_iata = destination_iata.strip().upper()
    query = """
    MATCH (a:Airport {IATA: $source_iata})-[r:ROUTE]->(b:Airport {IATA: $destination_iata})
    RETURN a.IATA AS source, b.IATA AS destination, r.Airline AS airline, r.Distance AS distance
    ORDER BY r.Distance
    """
    with get_db_session() as session:
        result = session.run(
            query, source_iata=source_iata, destination_iata=destination_iata
        )
        return [record.data() for record in result]


@router.get("/airline/{airline_iata}", response_model=list[RouteBase])
def get_routes_by_airline(
    airline_iata: str, limit: int = Query(default=50, ge=1, le=500)
):
    """Return routes operated by an airline (IATA or ICAO) ordered by distance."""
    airline_code = airline_iata.strip().upper()
    query = """
    MATCH (a:Airport)-[r:ROUTE]->(b:Airport)
    WHERE r.Airline = $airline_code OR r.AirlineICAO = $airline_code
    RETURN a.IATA AS source, b.IATA AS destination, r.Airline AS airline, r.Distance AS distance
    ORDER BY r.Distance
    LIMIT $limit
    """
    with get_db_session() as session:
        result = session.run(query, airline_code=airline_code, limit=limit)
        return [record.data() for record in result]
