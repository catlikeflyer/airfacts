CREATE INDEX airport_iata_idx IF NOT EXISTS FOR (a:Airport) ON (a.IATA);
CREATE INDEX airport_icao_idx IF NOT EXISTS FOR (a:Airport) ON (a.ICAO);
CREATE INDEX airline_iata_idx IF NOT EXISTS FOR (al:Airline) ON (al.IATA);
CREATE INDEX airline_icao_idx IF NOT EXISTS FOR (al:Airline) ON (al.ICAO);
CREATE INDEX pipeline_meta_id_idx IF NOT EXISTS FOR (m:PipelineMetadata) ON (m.id);
