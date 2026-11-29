"""Route graph endpoints including multi-hop Neo4j shortest path."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from api.database import get_db_session
from api.schemas import (
    ErrorResponse,
    RouteBase,
    ShortestPathLeg,
    ShortestPathOption,
    ShortestPathResult,
)

router = APIRouter()


def _build_leg(row: dict) -> ShortestPathLeg:
    return ShortestPathLeg(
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
        flight_numbers=[str(fn) for fn in (row.get("flight_numbers") or []) if fn],
        flight_count=row.get("flight_count"),
    )


def _rows_to_options(rows: list[dict]) -> list[ShortestPathOption]:
    """Convert either legacy flat leg rows or grouped path rows into ShortestPathOption list."""
    if not rows:
        return []
    if "legs" in rows[0]:
        options: list[ShortestPathOption] = []
        for path_row in rows:
            legs = [_build_leg(leg_row) for leg_row in (path_row.get("legs") or [])]
            if not legs:
                continue
            airports = path_row.get("airport_codes") or (
                [legs[0].source] + [leg.destination for leg in legs]
            )
            total_dist = round(sum(leg.distance_km or 0.0 for leg in legs), 2)
            options.append(
                ShortestPathOption(
                    hops=len(legs),
                    total_distance_km=total_dist,
                    airports=airports,
                    legs=legs,
                )
            )
        return options

    # Legacy flat rows (one row per leg for a single path)
    airports = rows[0]["airport_codes"]
    legs = [_build_leg(row) for row in rows]
    total_dist = round(sum(leg.distance_km or 0.0 for leg in legs), 2)
    return [
        ShortestPathOption(
            hops=len(legs),
            total_distance_km=total_dist,
            airports=airports,
            legs=legs,
        )
    ]


@router.get(
    "/shortest-path",
    response_model=ShortestPathResult,
    responses={404: {"model": ErrorResponse}},
)
def get_shortest_route_path(
    source: str = Query(..., description="Origin airport IATA/ICAO code"),
    destination: str = Query(..., description="Destination airport IATA/ICAO code"),
    max_hops: int = Query(default=3, ge=1, le=5, description="Maximum flight legs"),
    limit: int = Query(default=3, ge=1, le=5, description="Number of top routes to return"),
):
    """Find the top ranked shortest paths between two airports in Neo4j with flight numbers."""
    src = source.strip().upper()
    dst = destination.strip().upper()
    if src == dst:
        raise HTTPException(status_code=400, detail="Source and destination must differ")

    def _path_projection(match_clause: str, extra_where: str = "", candidate_cap: int = 30) -> str:
        return f"""
        MATCH (src:Airport), (dst:Airport)
        WHERE (src.IATA = $src OR src.ICAO = $src)
          AND (dst.IATA = $dst OR dst.ICAO = $dst)
        WITH src, dst LIMIT 1
        CALL (src, dst) {{
            {match_clause}
            {extra_where}
            RETURN p
            LIMIT {candidate_cap}
        }}
        WITH p,
             reduce(d = 0.0, r IN relationships(p) | d + coalesce(r.Distance, 0.0)) AS total_dist,
             reduce(fc = 0, r IN relationships(p) | fc + coalesce(r.FlightCount, 1)) AS total_flights
        ORDER BY length(p) ASC, total_dist ASC, total_flights DESC
        LIMIT $limit
        WITH collect(p) AS top_paths
        UNWIND range(0, size(top_paths) - 1) AS path_idx
        WITH path_idx, top_paths[path_idx] AS p
        WITH path_idx, nodes(p) AS ns, relationships(p) AS rs
        UNWIND range(0, size(rs) - 1) AS idx
        WITH path_idx, ns, idx, ns[idx] AS s, ns[idx + 1] AS d, rs[idx] AS r
        OPTIONAL MATCH (al:Airline {{IATA: r.Airline}})
        WITH path_idx, ns, idx, s, d, r, head(collect(al.Name)) AS airline_name
        ORDER BY path_idx, idx
        RETURN path_idx,
               [n IN ns | n.IATA] AS airport_codes,
               collect({{
                   source: s.IATA,
                   source_name: s.Name,
                   source_city: s.City,
                   source_lat: s.Latitude,
                   source_lon: s.Longitude,
                   destination: d.IATA,
                   destination_name: d.Name,
                   destination_city: d.City,
                   destination_lat: d.Latitude,
                   destination_lon: d.Longitude,
                   airline: r.Airline,
                   airline_name: airline_name,
                   distance_km: coalesce(r.Distance, 0.0),
                   flight_numbers: coalesce(r.FlightNumbers, []),
                   flight_count: coalesce(r.FlightCount, 1)
               }}) AS legs
        ORDER BY path_idx
        """

    primary_query = _path_projection(
        f"MATCH p = allShortestPaths((src)-[:ROUTE*1..{int(max_hops)}]->(dst))"
    )

    with get_db_session() as session:
        primary_rows = [rec.data() for rec in session.run(primary_query, src=src, dst=dst, limit=limit)]
        options = _rows_to_options(primary_rows)

        if options and len(options) < limit and options[0].hops < max_hops:
            next_hop = options[0].hops + 1
            extra_query = _path_projection(
                f"MATCH p = (src)-[:ROUTE*{next_hop}]->(dst)",
                extra_where="WHERE all(n IN nodes(p) WHERE single(x IN nodes(p) WHERE x = n))",
                candidate_cap=25,
            )
            extra_rows = [
                rec.data()
                for rec in session.run(extra_query, src=src, dst=dst, limit=limit)
            ]
            seen = {
                (tuple(opt.airports), tuple(leg.airline for leg in opt.legs))
                for opt in options
            }
            for opt in _rows_to_options(extra_rows):
                sig = (tuple(opt.airports), tuple(leg.airline for leg in opt.legs))
                if sig not in seen:
                    seen.add(sig)
                    options.append(opt)
                    if len(options) >= limit:
                        break

    if not options:
        raise HTTPException(
            status_code=404,
            detail=f"No route path found from {src} to {dst} within {max_hops} hops",
        )

    best = options[0]
    return ShortestPathResult(
        source=best.airports[0],
        destination=best.airports[-1],
        hops=best.hops,
        total_distance_km=best.total_distance_km,
        airports=best.airports,
        legs=best.legs,
        alternatives=options[1:],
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
