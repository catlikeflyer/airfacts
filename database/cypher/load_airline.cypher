UNWIND $rows AS row
MERGE (al:Airline {IATA: row.IATA})
SET al.Name = coalesce(row.Name, al.Name),
    al.Alias = coalesce(row.Alias, al.Alias),
    al.ICAO = coalesce(row.ICAO, al.ICAO),
    al.Callsign = coalesce(row.Callsign, al.Callsign),
    al.Country = coalesce(row.Country, al.Country),
    al.Active = coalesce(row.Active, al.Active, 'Y'),
    al.Source = row.Source,
    al.UpdatedAt = row.UpdatedAt;
