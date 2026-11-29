# Airfacts 3.0 ✈️

Real-time aviation radar, NOAA METAR/TAF weather, Neo4j route graph API, and Model Context Protocol (MCP) server—powered by **100% free, zero-API-key aviation feeds** and ready for **\$0 deployment on Vercel + Neo4j AuraDB Free**.

## What's New in v3.0

- **Live ADS-B Airspace Radar (`adsb.lol` v2 + OpenSky Fallback):** Track live aircraft positions, altitudes, ground speeds, headings, registrations, and squawks worldwide without API keys.
- **Live Callsign → Route Enrichment (`ADSBdb` + Neo4j):** Click any airborne callsign to resolve its origin/destination airports and cross-check it against your Neo4j `[:ROUTE]` and `:Airline` graph.
- **Live Airport Weather (`aviationweather.gov`):** Real-time NOAA METAR & TAF reports with color-coded flight categories (`VFR`, `MVFR`, `IFR`, `LIFR`).
- **Interactive 3D Globe & 2D Radar Web App (`web/`):** Built with React 19, TypeScript, Vite, Tailwind CSS v4, and MapLibre GL JS v5 (free CARTO Dark Matter vector tiles—no Mapbox token needed).
- **Continuous Live Graph Data Pipeline (`api/services/pipeline.py`):** Replaces frozen static OpenFlights files with live feeds—nightly **OurAirports** airfields, daily **ADSB.lol / Virtual Radar** standing airlines & active route callsigns (~185k unique routes across 630k+ flight schedules), live **Wikidata SPARQL** airline metadata, and **real-time ADS-B + ADSBdb write-through route learning**.
- **Multi-Hop Neo4j Route Pathfinding:** Find shortest flight paths across 185,000+ live routes (`shortestPath((src)-[:ROUTE*1..k]->(dst))`) and visualize geodesic arcs on the globe.
- **Airfacts MCP Server (`mcp_server/`):** Connect Claude, Cursor, or Antigravity directly to your Neo4j graph and live airspace feeds.
- **Free Single-Origin Vercel Deployment:** Serves both the React SPA and FastAPI Python serverless backend on one Vercel Hobby project with Edge CDN caching (`CDN-Cache-Control`).

---

## Quick Start (Local Development)

### Prerequisites
- Python 3.11+ with [`uv`](https://docs.astral.sh/uv/)
- Node.js 20+
- Docker (optional locally—live ADS-B radar & NOAA weather work immediately using built-in hub fallbacks even before Neo4j starts)

### 1. Install Dependencies
```bash
make setup
```

### 2. Start Local Neo4j & Sync Live Graph (Optional for Graph Pathfinding)
```bash
cp .env.example .env
make up
make sync      # Full live sync: OurAirports + ADSB.lol/VRS + Wikidata + live ADS-B harvest
make harvest   # Quick real-time ADS-B airspace route harvest across global hubs
```

### 3. Start Backend & Web Radar
In two terminals:
```bash
make api   # FastAPI at http://localhost:8000 (Swagger docs at /docs)
make web   # React Radar App at http://localhost:5173
```

---

## Deploy Live for Free (Vercel + Neo4j AuraDB Free)

1. **Create a Free Neo4j AuraDB Instance:**
   - Sign up at [neo4j.com/cloud/aura-free](https://neo4j.com/cloud/aura-free/) and copy your `NEO4J_URI` (`neo4j+s://...`), `NEO4J_USERNAME`, and `NEO4J_PASSWORD`.
   - Sync live aviation data into your AuraDB instance:
     ```bash
     NEO4J_URI="neo4j+s://<your-id>.databases.neo4j.io" \
     NEO4J_USERNAME="neo4j" \
     NEO4J_PASSWORD="<your-password>" \
     uv run python database/loader.py --mode full
     ```
2. **Deploy to Vercel (Hobby Free Tier):**
   - Import your `airfacts` GitHub repository in [Vercel](https://vercel.com/new) (leave Root Directory as `.`—`vercel.json` handles building `web/` and routing `/api/*` to FastAPI automatically).
   - Add Environment Variables in Vercel:
     - `NEO4J_URI`
     - `NEO4J_USERNAME`
     - `NEO4J_PASSWORD`
   - Deploy! Vercel's Edge CDN automatically caches live ADS-B (`15s`), weather (`5m`), and graph lookups (`1h`).
3. **Optional Keep-Alive for AuraDB Free:**
   - Add a repository variable `AIRFACTS_LIVE_URL` (e.g. `https://airfacts.vercel.app`) in GitHub **Settings → Secrets and variables → Actions → Variables** so `.github/workflows/keepalive.yml` pings `/api/health` every 48 hours and prevents AuraDB Free from auto-pausing.

---

## Airfacts MCP Server (AI Agent Integration)

Add Airfacts to your MCP configuration (`mcp_config.json` / `claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "airfacts": {
      "command": "uv",
      "args": [
        "--directory",
        "/Users/dhnam/Desktop/Projects/brand-builders/airfacts",
        "run",
        "--extra",
        "mcp",
        "python",
        "-m",
        "mcp_server.server"
      ]
    }
  }
}
```

### Exposed MCP Tools
- `search_airports(query, limit)` — Search Neo4j airports by IATA, ICAO, city, or name.
- `find_shortest_route(source_iata, destination_iata, max_hops)` — Multi-hop Neo4j route pathfinder.
- `get_airport_live_status(airport_code, radius_nm, max_aircraft)` — Combined airport profile + live NOAA METAR/TAF + nearby ADS-B aircraft.
- `track_live_flight(callsign)` — Live position, altitude, speed, heading, and resolved origin → destination route.
- `get_live_airspace(latitude, longitude, radius_nm, limit)` — Regional ADS-B radar snapshot.

---

## Running Tests

```bash
make test
```

## License

MIT © [Do Hyun Nam](https://dhnam.me)
