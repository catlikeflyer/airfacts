export interface AirportDetail {
  IATA: string;
  Name: string;
  City?: string | null;
  Country?: string | null;
  ICAO?: string | null;
  Latitude?: number | null;
  Longitude?: number | null;
  Altitude?: number | null;
  Timezone?: string | null;
}

export interface RouteEndpoint {
  iata?: string | null;
  icao?: string | null;
  name?: string | null;
  city?: string | null;
  country?: string | null;
  latitude?: number | null;
  longitude?: number | null;
}

export interface ResolvedFlightRoute {
  callsign: string;
  callsign_iata?: string | null;
  airline_iata?: string | null;
  airline_icao?: string | null;
  airline_name?: string | null;
  origin?: RouteEndpoint | null;
  destination?: RouteEndpoint | null;
  in_neo4j_graph: boolean;
  graph_distance_km?: number | null;
}

export interface LiveAircraft {
  hex: string;
  callsign?: string | null;
  registration?: string | null;
  aircraft_type?: string | null;
  latitude: number;
  longitude: number;
  altitude_ft?: number | null;
  on_ground: boolean;
  ground_speed_kt?: number | null;
  track_deg?: number | null;
  vertical_rate_fpm?: number | null;
  squawk?: string | null;
  category?: string | null;
  source: string;
  airline_icao?: string | null;
  airline_iata?: string | null;
  airline_name?: string | null;
  airline_country?: string | null;
  route?: ResolvedFlightRoute | null;
}

export interface MetarReport {
  icao: string;
  station_name?: string | null;
  raw_text: string;
  flight_category?: string | null;
  temp_c?: number | null;
  dewpoint_c?: number | null;
  wind_dir_deg?: number | string | null;
  wind_speed_kt?: number | null;
  wind_gust_kt?: number | null;
  visibility_sm?: string | null;
  altimeter_hpa?: number | null;
  observed_at?: string | null;
}

export interface TafReport {
  icao: string;
  raw_text: string;
  issued_at?: string | null;
}

export interface WeatherResponse {
  query_code: string;
  icao: string;
  iata?: string | null;
  airport_name?: string | null;
  metar?: MetarReport | null;
  taf?: TafReport | null;
}

export interface LiveAirspaceResponse {
  center_lat: number;
  center_lon: number;
  radius_nm: number;
  total_aircraft: number;
  feed_source: string;
  airport?: AirportDetail | null;
  weather?: MetarReport | null;
  aircraft: LiveAircraft[];
}

export interface ShortestPathLeg {
  source: string;
  source_name?: string | null;
  source_city?: string | null;
  source_lat?: number | null;
  source_lon?: number | null;
  destination: string;
  destination_name?: string | null;
  destination_city?: string | null;
  destination_lat?: number | null;
  destination_lon?: number | null;
  airline: string;
  airline_name?: string | null;
  distance_km?: number | null;
  flight_numbers?: string[];
  flight_count?: number | null;
}

export interface ShortestPathOption {
  hops: number;
  total_distance_km: number;
  airports: string[];
  legs: ShortestPathLeg[];
}

export interface ShortestPathResult {
  source: string;
  destination: string;
  hops: number;
  total_distance_km: number;
  airports: string[];
  legs: ShortestPathLeg[];
  alternatives?: ShortestPathOption[];
}

export interface HealthResponse {
  status: string;
  version: string;
  neo4j_connected: boolean;
  neo4j_detail?: string | null;
}

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, "") ?? "";

async function requestJson<T>(path: string): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`);
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const err = (await resp.json()) as { detail?: string };
      if (err.detail) detail = err.detail;
    } catch {
      // ignore non-json error body
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

export const api = {
  getHealth: () => requestJson<HealthResponse>("/api/health"),
  searchAirports: (q: string, limit = 12) =>
    requestJson<AirportDetail[]>(
      `/api/airports/search?q=${encodeURIComponent(q)}&limit=${limit}`
    ),
  getLiveAirport: (code: string, radiusNm: number) =>
    requestJson<LiveAirspaceResponse>(
      `/api/live/airport/${encodeURIComponent(code)}?radius_nm=${radiusNm}&limit=200`
    ),
  getLiveNearby: (lat: number, lon: number, radiusNm: number) =>
    requestJson<LiveAirspaceResponse>(
      `/api/live/nearby?lat=${lat.toFixed(4)}&lon=${lon.toFixed(4)}&radius_nm=${radiusNm}&limit=200`
    ),
  getLiveFlight: (callsign: string) =>
    requestJson<LiveAircraft>(`/api/live/flight/${encodeURIComponent(callsign)}`),
  getResolvedRoute: (callsign: string) =>
    requestJson<ResolvedFlightRoute>(`/api/live/route/${encodeURIComponent(callsign)}`),
  getWeather: (code: string) =>
    requestJson<WeatherResponse>(`/api/weather/${encodeURIComponent(code)}`),
  getShortestPath: (source: string, destination: string, maxHops: number, limit = 3) =>
    requestJson<ShortestPathResult>(
      `/api/routes/shortest-path?source=${encodeURIComponent(source)}&destination=${encodeURIComponent(destination)}&max_hops=${maxHops}&limit=${limit}`
    ),
};

/**
 * Compute geodesic great-circle LineString or MultiLineString segments
 * (splitting cleanly at the antimeridian so transpacific flights never wrap across the globe).
 */
export function buildGreatCircleSegments(
  startLon: number,
  startLat: number,
  endLon: number,
  endLat: number,
  steps = 64
): [number, number][][] {
  const toRad = (d: number) => (d * Math.PI) / 180;
  const toDeg = (r: number) => (r * 180) / Math.PI;

  const lat1 = toRad(startLat);
  const lon1 = toRad(startLon);
  const lat2 = toRad(endLat);
  const lon2 = toRad(endLon);

  const d =
    2 *
    Math.asin(
      Math.min(
        1,
        Math.sqrt(
          Math.sin((lat2 - lat1) / 2) ** 2 +
            Math.cos(lat1) * Math.cos(lat2) * Math.sin((lon2 - lon1) / 2) ** 2
        )
      )
    );

  if (d < 1e-6) {
    return [
      [
        [startLon, startLat],
        [endLon, endLat],
      ],
    ];
  }

  const points: [number, number][] = [];
  for (let i = 0; i <= steps; i++) {
    const f = i / steps;
    const A = Math.sin((1 - f) * d) / Math.sin(d);
    const B = Math.sin(f * d) / Math.sin(d);
    const x = A * Math.cos(lat1) * Math.cos(lon1) + B * Math.cos(lat2) * Math.cos(lon2);
    const y = A * Math.cos(lat1) * Math.sin(lon1) + B * Math.cos(lat2) * Math.sin(lon2);
    const z = A * Math.sin(lat1) + B * Math.sin(lat2);
    const lat = toDeg(Math.atan2(z, Math.hypot(x, y)));
    const lon = toDeg(Math.atan2(y, x));
    points.push([lon, lat]);
  }

  // Split if crossing the +/-180 antimeridian
  const segments: [number, number][][] = [[]];
  for (let i = 0; i < points.length; i++) {
    const pt = points[i];
    const current = segments[segments.length - 1];
    if (current.length > 0 && Math.abs(pt[0] - current[current.length - 1][0]) > 180) {
      segments.push([pt]);
    } else {
      current.push(pt);
    }
  }
  return segments.filter((s) => s.length >= 2);
}

export function buildRangeCirclePolygon(
  centerLat: number,
  centerLon: number,
  radiusNm: number,
  steps = 72
): [number, number][] {
  const radiusKm = radiusNm * 1.852;
  const earthRadiusKm = 6371;
  const latRad = (centerLat * Math.PI) / 180;
  const lonRad = (centerLon * Math.PI) / 180;
  const angDist = radiusKm / earthRadiusKm;

  const coords: [number, number][] = [];
  for (let i = 0; i <= steps; i++) {
    const brng = (2 * Math.PI * i) / steps;
    const sinLat2 =
      Math.sin(latRad) * Math.cos(angDist) +
      Math.cos(latRad) * Math.sin(angDist) * Math.cos(brng);
    const lat2 = Math.asin(Math.max(-1, Math.min(1, sinLat2)));
    const lon2 =
      lonRad +
      Math.atan2(
        Math.sin(brng) * Math.sin(angDist) * Math.cos(latRad),
        Math.cos(angDist) - Math.sin(latRad) * Math.sin(lat2)
      );
    coords.push([(lon2 * 180) / Math.PI, (lat2 * 180) / Math.PI]);
  }
  return coords;
}
