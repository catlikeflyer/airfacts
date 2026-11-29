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
    a.UpdatedAt = row.UpdatedAt;
