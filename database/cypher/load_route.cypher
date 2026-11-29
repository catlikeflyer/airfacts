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
    r.LastSeenAt = coalesce(row.LastSeenAt, r.LastSeenAt);
