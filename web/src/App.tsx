import { FormEvent, useCallback, useEffect, useId, useRef, useState } from "react";
import {
  Activity,
  CloudSun,
  Compass,
  Database,
  Navigation,
  Pause,
  Play,
  Plane,
  Radio,
  RefreshCw,
  Route,
  Search,
} from "lucide-react";
import {
  api,
  AirportDetail,
  HealthResponse,
  LiveAircraft,
  MetarReport,
  ShortestPathResult,
  TafReport,
} from "./lib/api";
import { RadarMap } from "./components/RadarMap";

type TabKey = "radar" | "flight" | "routes";

const QUICK_HUBS = ["JFK", "MEX", "LAX", "LHR", "HND", "CDG", "DXB", "SIN"];

function flightCatBadgeClass(cat?: string | null): string {
  switch (cat) {
    case "VFR":
      return "bg-emerald-500/20 text-emerald-300 border-emerald-500/40";
    case "MVFR":
      return "bg-blue-500/20 text-blue-300 border-blue-500/40";
    case "IFR":
      return "bg-red-500/20 text-red-300 border-red-500/40";
    case "LIFR":
      return "bg-fuchsia-500/20 text-fuchsia-300 border-fuchsia-500/40";
    default:
      return "bg-slate-700/50 text-slate-300 border-slate-600";
  }
}

export function App() {
  const uid = useId();
  const radarTabId = `${uid}-radar-tab`;
  const flightTabId = `${uid}-flight-tab`;
  const routesTabId = `${uid}-routes-tab`;

  const radarPanelRef = useRef<HTMLDivElement | null>(null);
  const flightPanelRef = useRef<HTMLDivElement | null>(null);
  const routesPanelRef = useRef<HTMLDivElement | null>(null);
  const rangeInputRef = useRef<HTMLInputElement | null>(null);

  const [activeTab, setActiveTab] = useState<TabKey>("radar");
  const [health, setHealth] = useState<HealthResponse | null>(null);

  // Radar state
  const [airportQuery, setAirportQuery] = useState("");
  const [airportSuggestions, setAirportSuggestions] = useState<AirportDetail[]>([]);
  const [activeAirportCode, setActiveAirportCode] = useState<string | null>("JFK");
  const [activeAirport, setActiveAirport] = useState<AirportDetail | null>(null);
  const [centerLat, setCenterLat] = useState(40.6398);
  const [centerLon, setCenterLon] = useState(-73.7789);
  const [radiusNm, setRadiusNm] = useState(75);
  const [autoRefresh, setAutoRefresh] = useState(true);

  const [aircraft, setAircraft] = useState<LiveAircraft[]>([]);
  const [feedSource, setFeedSource] = useState("adsb.lol");
  const [weather, setWeather] = useState<MetarReport | null>(null);
  const [taf, setTaf] = useState<TafReport | null>(null);
  const [radarLoading, setRadarLoading] = useState(false);
  const [radarError, setRadarError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);

  // Flight inspector state
  const [selectedAircraft, setSelectedAircraft] = useState<LiveAircraft | null>(null);
  const [callsignInput, setCallsignInput] = useState("");
  const [flightLoading, setFlightLoading] = useState(false);
  const [flightError, setFlightError] = useState<string | null>(null);

  // Neo4j shortest path state
  const [routeSrc, setRouteSrc] = useState("JFK");
  const [routeDst, setRouteDst] = useState("NRT");
  const [maxHops, setMaxHops] = useState(3);
  const [shortestPath, setShortestPath] = useState<ShortestPathResult | null>(null);
  const [selectedRouteIdx, setSelectedRouteIdx] = useState(0);
  const [routeLoading, setRouteLoading] = useState(false);
  const [routeError, setRouteError] = useState<string | null>(null);

  // Load focusgroup polyfill only when native browser support is missing
  useEffect(() => {
    if (!Object.hasOwn(HTMLElement.prototype, "focusGroup")) {
      import("@microsoft/focusgroup-polyfill")
        .then((mod) => {
          mod.polyfill(document.documentElement);
        })
        .catch(() => {
          // Non-fatal progressive enhancement
        });
    }
  }, []);

  // Sync tab selection on browser find-in-page (hidden="until-found" beforematch)
  useEffect(() => {
    const entries: [HTMLDivElement | null, TabKey][] = [
      [radarPanelRef.current, "radar"],
      [flightPanelRef.current, "flight"],
      [routesPanelRef.current, "routes"],
    ];
    const cleanups: (() => void)[] = [];
    for (const [el, key] of entries) {
      if (!el) continue;
      const handler = () => setActiveTab(key);
      el.addEventListener("beforematch", handler);
      cleanups.push(() => el.removeEventListener("beforematch", handler));
    }
    return () => cleanups.forEach((fn) => fn());
  }, []);

  // Update dynamic SPA document title
  useEffect(() => {
    if (selectedAircraft?.callsign && activeTab === "flight") {
      document.title = `${selectedAircraft.callsign} Live Flight | Airfacts`;
    } else if (activeAirport?.IATA) {
      document.title = `${activeAirport.IATA} Live Radar (${aircraft.length} aircraft) | Airfacts`;
    } else {
      document.title = "Live Aviation Radar & Route Graph | Airfacts";
    }
  }, [activeAirport, aircraft.length, selectedAircraft, activeTab]);

  // Progressive fallback for range slider progress CSS custom property
  useEffect(() => {
    if (rangeInputRef.current && typeof CSS !== "undefined" && !CSS.supports("accent-color", "auto")) {
      const pct = ((radiusNm - 15) / (250 - 15)) * 100;
      rangeInputRef.current.style.setProperty("--progress", `${pct.toFixed(1)}%`);
    }
  }, [radiusNm]);

  // Initial health check
  useEffect(() => {
    api
      .getHealth()
      .then(setHealth)
      .catch(() => setHealth(null));
  }, []);

  const loadAirportRadar = useCallback(
    async (code: string, rad: number) => {
      setRadarLoading(true);
      setRadarError(null);
      try {
        const res = await api.getLiveAirport(code, rad);
        setActiveAirportCode(code.toUpperCase());
        setActiveAirport(res.airport ?? null);
        setCenterLat(res.center_lat);
        setCenterLon(res.center_lon);
        setAircraft(res.aircraft);
        setFeedSource(res.feed_source);
        setWeather(res.weather ?? null);
        setLastUpdated(new Date().toLocaleTimeString());

        if (res.airport?.ICAO) {
          api
            .getWeather(res.airport.ICAO)
            .then((w) => setTaf(w.taf ?? null))
            .catch(() => setTaf(null));
        } else {
          setTaf(null);
        }
      } catch (err) {
        setRadarError(err instanceof Error ? err.message : "Failed to load radar");
      } finally {
        setRadarLoading(false);
      }
    },
    []
  );

  const loadCoordinateRadar = useCallback(async (lat: number, lon: number, rad: number) => {
    setRadarLoading(true);
    setRadarError(null);
    try {
      const res = await api.getLiveNearby(lat, lon, rad);
      setActiveAirportCode(null);
      setActiveAirport(null);
      setWeather(null);
      setTaf(null);
      setCenterLat(res.center_lat);
      setCenterLon(res.center_lon);
      setAircraft(res.aircraft);
      setFeedSource(res.feed_source);
      setLastUpdated(new Date().toLocaleTimeString());
    } catch (err) {
      setRadarError(err instanceof Error ? err.message : "Failed to scan airspace");
    } finally {
      setRadarLoading(false);
    }
  }, []);

  // Load initial radar + 15s live polling
  useEffect(() => {
    const refresh = () => {
      if (activeAirportCode) {
        void loadAirportRadar(activeAirportCode, radiusNm);
      } else {
        void loadCoordinateRadar(centerLat, centerLon, radiusNm);
      }
    };
    refresh();
    if (!autoRefresh) return;
    const timer = window.setInterval(refresh, 15000);
    return () => window.clearInterval(timer);
  }, [activeAirportCode, radiusNm, autoRefresh, loadAirportRadar, loadCoordinateRadar]);

  // Debounced airport search suggestions
  useEffect(() => {
    const q = airportQuery.trim();
    if (q.length < 2) {
      setAirportSuggestions([]);
      return;
    }
    const handle = window.setTimeout(() => {
      api
        .searchAirports(q, 8)
        .then(setAirportSuggestions)
        .catch(() => setAirportSuggestions([]));
    }, 220);
    return () => window.clearTimeout(handle);
  }, [airportQuery]);

  const handleSelectAircraft = useCallback(async (ac: LiveAircraft) => {
    setSelectedAircraft(ac);
    setActiveTab("flight");
    setFlightError(null);
    if (ac.callsign && !ac.route) {
      setFlightLoading(true);
      try {
        const resolved = await api.getResolvedRoute(ac.callsign);
        setSelectedAircraft((prev) =>
          prev && prev.hex === ac.hex ? { ...prev, route: resolved } : prev
        );
      } catch {
        // Route schedule optional for GA / military / unscheduled flights
      } finally {
        setFlightLoading(false);
      }
    }
  }, []);

  const handleTrackCallsignDirect = async (csRaw: string) => {
    const cs = csRaw.trim().toUpperCase();
    if (!cs) return;
    setCallsignInput(cs);
    setActiveTab("flight");
    setFlightLoading(true);
    setFlightError(null);
    try {
      const live = await api.getLiveFlight(cs);
      setSelectedAircraft(live);
      setCenterLat(live.latitude);
      setCenterLon(live.longitude);
    } catch (err) {
      setFlightError(err instanceof Error ? err.message : "Flight not found");
    } finally {
      setFlightLoading(false);
    }
  };

  const handleTrackCallsign = async (e: FormEvent) => {
    e.preventDefault();
    await handleTrackCallsignDirect(callsignInput);
  };

  const handleFindShortestPath = async (e: FormEvent) => {
    e.preventDefault();
    setRouteLoading(true);
    setRouteError(null);
    try {
      const result = await api.getShortestPath(routeSrc, routeDst, maxHops, 3);
      setShortestPath(result);
      setSelectedRouteIdx(0);
    } catch (err) {
      setShortestPath(null);
      setSelectedRouteIdx(0);
      setRouteError(err instanceof Error ? err.message : "Route query failed");
    } finally {
      setRouteLoading(false);
    }
  };

  const routeOptions = shortestPath
    ? [
        {
          hops: shortestPath.hops,
          total_distance_km: shortestPath.total_distance_km,
          airports: shortestPath.airports,
          legs: shortestPath.legs,
        },
        ...(shortestPath.alternatives ?? []),
      ].slice(0, 3)
    : [];
  const activeRouteOption = routeOptions[selectedRouteIdx] ?? routeOptions[0] ?? null;

  return (
    <div className="flex h-screen w-screen flex-col overflow-hidden bg-slate-950 text-slate-100 lg:flex-row">
      <a href="#radar-heading" className="skip-link visually-hidden">
        Skip to radar controls
      </a>

      {/* Left Command Sidebar */}
      <aside
        aria-label="Aviation radar and graph controls"
        className="flex h-[48vh] w-full shrink-0 flex-col border-b border-slate-800 bg-slate-900/95 lg:h-full lg:w-[410px] lg:border-r lg:border-b-0"
      >
        <header className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/15 text-sky-400 ring-1 ring-sky-500/30">
              <Plane className="h-4 w-4" aria-hidden="true" />
            </span>
            <div>
              <h1
                id="radar-heading"
                tabIndex={-1}
                className="text-base font-bold tracking-tight text-white"
              >
                Airfacts Radar
              </h1>
              <p className="text-[11px] text-slate-400">
                Live ADS-B · NOAA METAR · Neo4j Graph
              </p>
            </div>
          </div>

          <div className="flex items-center gap-1.5">
            <span
              className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium ${
                health?.neo4j_connected
                  ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                  : "border-amber-500/40 bg-amber-500/15 text-amber-300"
              }`}
            >
              <Database className="h-3 w-3" aria-hidden="true" />
              {health?.neo4j_connected ? "Neo4j Live" : "Hub Fallback"}
            </span>
          </div>
        </header>

        {/* Accessible Tablist using focusgroup + aria-selected underline */}
        <div
          {...({ focusgroup: "tablist nomemory" } as Record<string, string>)}
          aria-label="Airfacts views"
          className="tab-scroller px-2"
        >
          <button
            type="button"
            id={radarTabId}
            aria-selected={activeTab === "radar"}
            {...(activeTab === "radar" ? { focusgroupstart: "" } : {})}
            onFocus={() => setActiveTab("radar")}
            onClick={() => setActiveTab("radar")}
            className="tab-btn inline-flex items-center gap-1.5"
          >
            <Radio className="h-3.5 w-3.5" aria-hidden="true" />
            Live Airspace
          </button>

          <button
            type="button"
            id={flightTabId}
            aria-selected={activeTab === "flight"}
            {...(activeTab === "flight" ? { focusgroupstart: "" } : {})}
            onFocus={() => setActiveTab("flight")}
            onClick={() => setActiveTab("flight")}
            className="tab-btn inline-flex items-center gap-1.5"
          >
            <Navigation className="h-3.5 w-3.5" aria-hidden="true" />
            Flight Tracker
          </button>

          <button
            type="button"
            id={routesTabId}
            aria-selected={activeTab === "routes"}
            {...(activeTab === "routes" ? { focusgroupstart: "" } : {})}
            onFocus={() => setActiveTab("routes")}
            onClick={() => setActiveTab("routes")}
            className="tab-btn inline-flex items-center gap-1.5"
          >
            <Route className="h-3.5 w-3.5" aria-hidden="true" />
            Graph Routes
          </button>
        </div>

        {/* Scrollable Tab Panels Wrapper (styles on inner children, never on [role=tabpanel]) */}
        <div className="flex-1 overflow-y-auto">
          {/* PANEL 1: LIVE AIRSPACE RADAR */}
          <div
            ref={radarPanelRef}
            role="tabpanel"
            aria-labelledby={radarTabId}
            {...(activeTab === "radar"
              ? {}
              : ({ hidden: "until-found" } as unknown as Record<string, string>))}
          >
            <div className="space-y-4 p-4">
              <div>
                <label
                  htmlFor={`${uid}-airport-search`}
                  className="mb-1.5 block text-xs font-medium text-slate-300"
                >
                  Search Airport (IATA, ICAO, or City)
                </label>
                <div className="relative">
                  <Search
                    className="pointer-events-none absolute top-2.5 left-3 h-4 w-4 text-slate-400"
                    aria-hidden="true"
                  />
                  <input
                    id={`${uid}-airport-search`}
                    type="search"
                    value={airportQuery}
                    onChange={(e) => setAirportQuery(e.target.value)}
                    placeholder="e.g. JFK, MMMX, Tokyo, London"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 py-2 pr-3 pl-9 text-sm text-slate-100 placeholder:text-slate-500"
                  />
                </div>

                {airportSuggestions.length > 0 && (
                  <ul
                    role="list"
                    className="mt-1.5 max-h-48 divide-y divide-slate-800 overflow-y-auto rounded-lg border border-slate-700 bg-slate-950 text-xs"
                  >
                    {airportSuggestions.map((ap) => (
                      <li key={ap.IATA}>
                        <button
                          type="button"
                          onClick={() => {
                            setAirportQuery("");
                            setAirportSuggestions([]);
                            void loadAirportRadar(ap.IATA, radiusNm);
                          }}
                          className="flex w-full items-center justify-between px-3 py-2 text-left hover:bg-slate-800/80"
                        >
                          <span className="truncate pr-2 font-medium text-slate-100">
                            {ap.Name}
                            <span className="ml-1.5 text-slate-400">
                              ({ap.City}, {ap.Country})
                            </span>
                          </span>
                          <span className="shrink-0 rounded bg-sky-500/15 px-1.5 py-0.5 font-mono font-semibold text-sky-300">
                            {ap.IATA}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              {/* Quick Hub Chips */}
              <div>
                <span className="mb-1.5 block text-[11px] font-medium tracking-wide text-slate-400 uppercase">
                  Major Global Hubs
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {QUICK_HUBS.map((hub) => {
                    const isCurrent = activeAirportCode === hub;
                    return (
                      <button
                        key={hub}
                        type="button"
                        aria-pressed={isCurrent}
                        onClick={() => void loadAirportRadar(hub, radiusNm)}
                        className={`rounded-md border px-2.5 py-1 font-mono text-xs font-semibold transition ${
                          isCurrent
                            ? "border-sky-400 bg-sky-500/20 text-sky-200"
                            : "border-slate-700 bg-slate-800/60 text-slate-300 hover:border-slate-600"
                        }`}
                      >
                        {hub}
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Radius Slider + Auto-Refresh Controls */}
              <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3">
                <div className="mb-2 flex items-center justify-between">
                  <label
                    htmlFor={`${uid}-radius-slider`}
                    className="text-xs font-medium text-slate-300"
                  >
                    Radar Scan Radius:{" "}
                    <span className="font-mono font-semibold text-sky-300">
                      {radiusNm} NM
                    </span>
                  </label>

                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      aria-pressed={autoRefresh}
                      onClick={() => setAutoRefresh((v) => !v)}
                      className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] text-slate-200 hover:border-slate-600"
                    >
                      {autoRefresh ? (
                        <Pause className="h-3 w-3 text-amber-300" aria-hidden="true" />
                      ) : (
                        <Play className="h-3 w-3 text-emerald-300" aria-hidden="true" />
                      )}
                      {autoRefresh ? "Live 15s" : "Paused"}
                    </button>
                    <button
                      type="button"
                      aria-label="Refresh radar now"
                      onClick={() =>
                        activeAirportCode
                          ? void loadAirportRadar(activeAirportCode, radiusNm)
                          : void loadCoordinateRadar(centerLat, centerLon, radiusNm)
                      }
                      className="inline-flex items-center justify-center rounded-md border border-slate-700 bg-slate-800 p-1.5 text-slate-200 hover:border-slate-600"
                    >
                      <RefreshCw
                        className={`h-3.5 w-3.5 ${radarLoading ? "animate-spin text-sky-400" : ""}`}
                        aria-hidden="true"
                      />
                    </button>
                  </div>
                </div>

                <input
                  ref={rangeInputRef}
                  id={`${uid}-radius-slider`}
                  type="range"
                  min={15}
                  max={250}
                  step={5}
                  value={radiusNm}
                  onChange={(e) => setRadiusNm(Number(e.target.value))}
                  className="w-full cursor-pointer"
                />

                <div className="mt-1.5 flex items-center justify-between text-[11px] text-slate-400">
                  <span>
                    Source: <strong className="text-slate-200">{feedSource}</strong>
                  </span>
                  <span>
                    {lastUpdated ? `Updated ${lastUpdated}` : "Scanning airspace..."}
                  </span>
                </div>
              </div>

              {radarError && (
                <div
                  role="alert"
                  className="rounded-lg border border-red-500/40 bg-red-500/10 p-3 text-xs text-red-200"
                >
                  {radarError}
                </div>
              )}

              {/* Active Airport + Live NOAA Weather Card */}
              {activeAirport && (
                <section
                  aria-labelledby={`${uid}-weather-heading`}
                  className="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <h2
                        id={`${uid}-weather-heading`}
                        className="text-sm font-semibold text-white"
                      >
                        {activeAirport.Name}
                      </h2>
                      <p className="text-xs text-slate-400">
                        {activeAirport.City}, {activeAirport.Country} ·{" "}
                        <span className="font-mono text-slate-300">
                          {activeAirport.IATA}
                          {activeAirport.ICAO ? ` / ${activeAirport.ICAO}` : ""}
                        </span>
                      </p>
                    </div>
                    {weather?.flight_category && (
                      <span
                        className={`shrink-0 rounded-md border px-2 py-0.5 font-mono text-xs font-bold ${flightCatBadgeClass(
                          weather.flight_category
                        )}`}
                      >
                        {weather.flight_category}
                      </span>
                    )}
                  </div>

                  {weather ? (
                    <div className="mt-3 space-y-2">
                      <div className="grid grid-cols-3 gap-2 text-center text-xs">
                        <div className="rounded-lg bg-slate-900 p-2">
                          <div className="text-[10px] text-slate-400">TEMP</div>
                          <div className="font-mono font-semibold text-slate-100">
                            {weather.temp_c != null ? `${weather.temp_c}°C` : "—"}
                          </div>
                        </div>
                        <div className="rounded-lg bg-slate-900 p-2">
                          <div className="text-[10px] text-slate-400">WIND</div>
                          <div className="font-mono font-semibold text-slate-100">
                            {weather.wind_speed_kt != null
                              ? `${weather.wind_dir_deg ?? "VRB"}° @ ${weather.wind_speed_kt}kt`
                              : "Calm"}
                          </div>
                        </div>
                        <div className="rounded-lg bg-slate-900 p-2">
                          <div className="text-[10px] text-slate-400">VIS / QNH</div>
                          <div className="font-mono font-semibold text-slate-100">
                            {weather.visibility_sm ?? "—"}sm
                          </div>
                        </div>
                      </div>
                      <p className="rounded bg-slate-900/90 p-2 font-mono text-[11px] leading-relaxed break-words text-slate-300">
                        {weather.raw_text}
                      </p>
                      {taf && (
                        <details className="text-xs text-slate-400">
                          <summary className="cursor-pointer font-medium text-sky-300 hover:text-sky-200">
                            View Terminal Aerodrome Forecast (TAF)
                          </summary>
                          <p className="mt-1.5 rounded bg-slate-900/90 p-2 font-mono text-[11px] break-words text-slate-300">
                            {taf.raw_text}
                          </p>
                        </details>
                      )}
                    </div>
                  ) : (
                    <p className="mt-2 flex items-center gap-1.5 text-xs text-slate-400">
                      <CloudSun className="h-3.5 w-3.5" aria-hidden="true" />
                      No recent NOAA METAR observation reported for this station.
                    </p>
                  )}
                </section>
              )}

              {/* Live Aircraft List */}
              <section aria-labelledby={`${uid}-traffic-heading`}>
                <div className="mb-2 flex items-center justify-between">
                  <h2
                    id={`${uid}-traffic-heading`}
                    className="text-xs font-semibold tracking-wide text-slate-300 uppercase"
                  >
                    Airborne &amp; Surface Traffic ({aircraft.length})
                  </h2>
                </div>

                <ul
                  role="list"
                  className="max-h-72 divide-y divide-slate-800/80 overflow-y-auto rounded-xl border border-slate-800 bg-slate-950/60"
                >
                  {aircraft.slice(0, 60).map((ac) => (
                    <li key={ac.hex}>
                      <button
                        type="button"
                        onClick={() => void handleSelectAircraft(ac)}
                        className="flex w-full items-center justify-between px-3 py-2 text-left text-xs hover:bg-slate-800/70"
                      >
                        <div className="min-w-0 pr-2">
                          <div className="flex items-center gap-2">
                            <span className="font-mono font-bold text-sky-300">
                              {ac.callsign ?? ac.hex.toUpperCase()}
                            </span>
                            {ac.aircraft_type && (
                              <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                {ac.aircraft_type}
                              </span>
                            )}
                          </div>
                          <div className="truncate text-[11px] text-slate-400">
                            {ac.airline_name ??
                              (ac.registration ? `Reg ${ac.registration}` : `ICAO ${ac.hex}`)}
                          </div>
                        </div>

                        <div className="shrink-0 text-right font-mono text-[11px]">
                          <div className="text-slate-200">
                            {ac.on_ground
                              ? "GND"
                              : ac.altitude_ft != null
                                ? `${ac.altitude_ft.toLocaleString()} ft`
                                : "—"}
                          </div>
                          <div className="text-slate-400">
                            {ac.ground_speed_kt != null ? `${Math.round(ac.ground_speed_kt)} kt` : ""}
                          </div>
                        </div>
                      </button>
                    </li>
                  ))}
                  {aircraft.length === 0 && !radarLoading && (
                    <li className="p-4 text-center text-xs text-slate-400">
                      No ADS-B transponders currently within {radiusNm} NM.
                    </li>
                  )}
                </ul>
              </section>
            </div>
          </div>

          {/* PANEL 2: FLIGHT TRACKER */}
          <div
            ref={flightPanelRef}
            role="tabpanel"
            aria-labelledby={flightTabId}
            {...(activeTab === "flight"
              ? {}
              : ({ hidden: "until-found" } as unknown as Record<string, string>))}
          >
            <div className="space-y-4 p-4">
              <form onSubmit={handleTrackCallsign} className="space-y-2">
                <label
                  htmlFor={`${uid}-callsign-input`}
                  className="block text-xs font-medium text-slate-300"
                >
                  Track Live Callsign
                </label>
                <div className="flex gap-2">
                  <input
                    id={`${uid}-callsign-input`}
                    type="text"
                    required
                    value={callsignInput}
                    onChange={(e) => setCallsignInput(e.target.value)}
                    placeholder="e.g. UAL1611, AAL100, BAW117"
                    className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-sm uppercase text-slate-100 placeholder:font-sans placeholder:normal-case placeholder:text-slate-500"
                  />
                  <button
                    type="submit"
                    className="rounded-lg bg-sky-500 px-3.5 py-2 text-xs font-semibold text-slate-950 hover:bg-sky-400"
                  >
                    Track
                  </button>
                </div>
              </form>

              {flightError && (
                <div
                  role="alert"
                  className="rounded-lg border border-red-500/40 bg-red-500/10 p-3 text-xs text-red-200"
                >
                  {flightError}
                </div>
              )}

              {selectedAircraft ? (
                <section
                  aria-labelledby={`${uid}-selected-flight-heading`}
                  className="space-y-3 rounded-xl border border-slate-800 bg-slate-950/80 p-4"
                >
                  <div className="flex items-start justify-between">
                    <div>
                      <h2
                        id={`${uid}-selected-flight-heading`}
                        className="font-mono text-lg font-bold text-amber-300"
                      >
                        {selectedAircraft.callsign ?? selectedAircraft.hex.toUpperCase()}
                      </h2>
                      <p className="text-xs text-slate-300">
                        {selectedAircraft.airline_name ??
                          selectedAircraft.route?.airline_name ??
                          "Unscheduled / General Aviation"}
                      </p>
                    </div>
                    <span className="rounded-md border border-slate-700 bg-slate-900 px-2 py-0.5 font-mono text-xs text-slate-300">
                      {selectedAircraft.aircraft_type ?? "ADS-B"}
                    </span>
                  </div>

                  {/* Resolved Origin -> Destination Route Card */}
                  {flightLoading ? (
                    <p className="text-xs text-sky-300">Resolving flight schedule &amp; Neo4j route...</p>
                  ) : selectedAircraft.route?.origin && selectedAircraft.route?.destination ? (
                    <div className="rounded-lg border border-slate-800 bg-slate-900/90 p-3">
                      <div className="flex items-center justify-between text-center">
                        <div>
                          <div className="font-mono text-base font-bold text-emerald-300">
                            {selectedAircraft.route.origin.iata ??
                              selectedAircraft.route.origin.icao}
                          </div>
                          <div className="max-w-[110px] truncate text-[11px] text-slate-400">
                            {selectedAircraft.route.origin.city}
                          </div>
                        </div>
                        <div className="flex flex-col items-center px-2 text-[10px] text-slate-400">
                          <Plane className="h-4 w-4 rotate-90 text-sky-400" aria-hidden="true" />
                          {selectedAircraft.route.graph_distance_km != null && (
                            <span className="mt-0.5 font-mono">
                              {Math.round(selectedAircraft.route.graph_distance_km).toLocaleString()} km
                            </span>
                          )}
                        </div>
                        <div>
                          <div className="font-mono text-base font-bold text-orange-300">
                            {selectedAircraft.route.destination.iata ??
                              selectedAircraft.route.destination.icao}
                          </div>
                          <div className="max-w-[110px] truncate text-[11px] text-slate-400">
                            {selectedAircraft.route.destination.city}
                          </div>
                        </div>
                      </div>

                      <div className="mt-2 border-t border-slate-800 pt-2 text-center text-[11px]">
                        {selectedAircraft.route.in_neo4j_graph ? (
                          <span className="text-emerald-300">
                            Verified in Neo4j [:ROUTE] graph
                          </span>
                        ) : (
                          <span className="text-slate-400">
                            Live ADSBdb schedule route
                          </span>
                        )}
                      </div>
                    </div>
                  ) : (
                    <p className="rounded-lg bg-slate-900/60 p-2.5 text-xs text-slate-400">
                      Origin/destination schedule not published for this transponder.
                    </p>
                  )}

                  {/* Telemetry Grid */}
                  <div className="grid grid-cols-2 gap-2 text-xs">
                    <div className="rounded-lg bg-slate-900 p-2.5">
                      <div className="text-[10px] text-slate-400 uppercase">Baro Altitude</div>
                      <div className="mt-0.5 font-mono font-semibold text-white">
                        {selectedAircraft.on_ground
                          ? "On Ground"
                          : selectedAircraft.altitude_ft != null
                            ? `${selectedAircraft.altitude_ft.toLocaleString()} ft`
                            : "—"}
                      </div>
                    </div>
                    <div className="rounded-lg bg-slate-900 p-2.5">
                      <div className="text-[10px] text-slate-400 uppercase">Ground Speed</div>
                      <div className="mt-0.5 font-mono font-semibold text-white">
                        {selectedAircraft.ground_speed_kt != null
                          ? `${Math.round(selectedAircraft.ground_speed_kt)} kt`
                          : "—"}
                      </div>
                    </div>
                    <div className="rounded-lg bg-slate-900 p-2.5">
                      <div className="text-[10px] text-slate-400 uppercase">Track / V-Rate</div>
                      <div className="mt-0.5 font-mono font-semibold text-white">
                        {selectedAircraft.track_deg != null
                          ? `${Math.round(selectedAircraft.track_deg)}°`
                          : "—"}
                        {selectedAircraft.vertical_rate_fpm != null
                          ? ` · ${selectedAircraft.vertical_rate_fpm > 0 ? "+" : ""}${selectedAircraft.vertical_rate_fpm} fpm`
                          : ""}
                      </div>
                    </div>
                    <div className="rounded-lg bg-slate-900 p-2.5">
                      <div className="text-[10px] text-slate-400 uppercase">Tail / Squawk</div>
                      <div className="mt-0.5 font-mono font-semibold text-white">
                        {selectedAircraft.registration ?? selectedAircraft.hex.toUpperCase()}
                        {selectedAircraft.squawk ? ` · ${selectedAircraft.squawk}` : ""}
                      </div>
                    </div>
                  </div>
                </section>
              ) : (
                <div className="rounded-xl border border-dashed border-slate-800 p-6 text-center text-xs text-slate-400">
                  <Compass className="mx-auto mb-2 h-6 w-6 text-slate-500" aria-hidden="true" />
                  Click any aircraft icon on the radar map or search a flight callsign above to
                  inspect live telemetry and great-circle route arcs.
                </div>
              )}
            </div>
          </div>

          {/* PANEL 3: NEO4J SHORTEST-PATH GRAPH ROUTER */}
          <div
            ref={routesPanelRef}
            role="tabpanel"
            aria-labelledby={routesTabId}
            {...(activeTab === "routes"
              ? {}
              : ({ hidden: "until-found" } as unknown as Record<string, string>))}
          >
            <div className="space-y-4 p-4">
              {!health?.neo4j_connected && (
                <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-200">
                  <strong>Neo4j Graph Offline:</strong> Start local Neo4j (`make up &amp;&amp; make
                  sync`) or set `NEO4J_URI` to Neo4j AuraDB Free to enable multi-hop graph
                  pathfinding across 185,000+ live routes.
                </div>
              )}

              <form onSubmit={handleFindShortestPath} className="space-y-3">
                <div className="grid grid-cols-2 gap-2.5">
                  <div>
                    <label
                      htmlFor={`${uid}-route-src`}
                      className="mb-1 block text-xs font-medium text-slate-300"
                    >
                      Origin (IATA)
                    </label>
                    <input
                      id={`${uid}-route-src`}
                      type="text"
                      required
                      maxLength={4}
                      value={routeSrc}
                      onChange={(e) => setRouteSrc(e.target.value.toUpperCase())}
                      placeholder="JFK"
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-sm uppercase text-white"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor={`${uid}-route-dst`}
                      className="mb-1 block text-xs font-medium text-slate-300"
                    >
                      Destination (IATA)
                    </label>
                    <input
                      id={`${uid}-route-dst`}
                      type="text"
                      required
                      maxLength={4}
                      value={routeDst}
                      onChange={(e) => setRouteDst(e.target.value.toUpperCase())}
                      placeholder="NRT"
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-sm uppercase text-white"
                    />
                  </div>
                </div>

                <div>
                  <label
                    htmlFor={`${uid}-max-hops`}
                    className="mb-1 block text-xs font-medium text-slate-300"
                  >
                    Maximum Flight Legs
                  </label>
                  <select
                    id={`${uid}-max-hops`}
                    value={maxHops}
                    onChange={(e) => setMaxHops(Number(e.target.value))}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100"
                  >
                    <option value={1}>Direct only (1 leg)</option>
                    <option value={2}>Up to 1 stop (2 legs)</option>
                    <option value={3}>Up to 2 stops (3 legs)</option>
                    <option value={4}>Up to 3 stops (4 legs)</option>
                  </select>
                </div>

                <div className="flex gap-2">
                  <button
                    type="submit"
                    className="flex-1 rounded-lg bg-violet-500 px-3 py-2 text-xs font-semibold text-slate-950 hover:bg-violet-400"
                  >
                    {routeLoading ? "Querying Neo4j..." : "Find Top 3 Graph Routes"}
                  </button>
                  {shortestPath && (
                    <button
                      type="button"
                      onClick={() => {
                        setShortestPath(null);
                        setSelectedRouteIdx(0);
                      }}
                      className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs text-slate-200 hover:border-slate-600"
                    >
                      Clear
                    </button>
                  )}
                </div>
              </form>

              {routeError && (
                <div
                  role="alert"
                  className="rounded-lg border border-red-500/40 bg-red-500/10 p-3 text-xs text-red-200"
                >
                  {routeError}
                </div>
              )}

              {routeOptions.length > 0 && (
                <section
                  aria-labelledby={`${uid}-path-result-heading`}
                  className="space-y-2.5"
                >
                  <div className="flex items-center justify-between">
                    <h2
                      id={`${uid}-path-result-heading`}
                      className="text-xs font-semibold uppercase tracking-wider text-slate-400"
                    >
                      Top {routeOptions.length} Graph Route{routeOptions.length > 1 ? "s" : ""}
                    </h2>
                    <span className="text-[11px] text-slate-400">
                      Click a route to preview on globe
                    </span>
                  </div>

                  <div className="space-y-2.5">
                    {routeOptions.map((option, optIdx) => {
                      const isSelected = optIdx === selectedRouteIdx;
                      return (
                        <div
                          key={`${option.airports.join("-")}-${option.legs.map((l) => l.airline).join("-")}-${optIdx}`}
                          onClick={() => setSelectedRouteIdx(optIdx)}
                          role="button"
                          tabIndex={0}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" || e.key === " ") {
                              e.preventDefault();
                              setSelectedRouteIdx(optIdx);
                            }
                          }}
                          className={`cursor-pointer space-y-2.5 rounded-xl border p-3 transition ${
                            isSelected
                              ? "border-violet-400/70 bg-slate-950/95 ring-1 ring-violet-500/40"
                              : "border-slate-800 bg-slate-950/60 hover:border-slate-700"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-2">
                              <span
                                className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-bold ${
                                  isSelected
                                    ? "bg-violet-500 text-slate-950"
                                    : "bg-slate-800 text-slate-300"
                                }`}
                              >
                                #{optIdx + 1}
                              </span>
                              <span className="font-mono text-sm font-bold text-violet-300">
                                {option.airports.join(" → ")}
                              </span>
                            </div>
                            <span className="font-mono text-xs text-slate-300">
                              {Math.round(option.total_distance_km).toLocaleString()} km
                            </span>
                          </div>

                          <ol role="list" className="space-y-1.5 text-xs">
                            {option.legs.map((leg, idx) => (
                              <li
                                key={`${leg.source}-${leg.destination}-${idx}`}
                                className="rounded-lg border border-slate-800/90 bg-slate-900/90 p-2"
                              >
                                <div className="flex items-center justify-between font-mono font-semibold text-slate-100">
                                  <span>
                                    Leg {idx + 1}: {leg.source} → {leg.destination}
                                  </span>
                                  <span className="text-violet-300">
                                    {leg.distance_km != null
                                      ? `${Math.round(leg.distance_km)} km`
                                      : ""}
                                  </span>
                                </div>
                                <div className="mt-0.5 text-[11px] text-slate-400">
                                  {leg.source_city ?? leg.source} to{" "}
                                  {leg.destination_city ?? leg.destination} · Airline:{" "}
                                  <span className="text-slate-200">
                                    {leg.airline_name ?? leg.airline} ({leg.airline})
                                  </span>
                                </div>
                                {leg.flight_numbers && leg.flight_numbers.length > 0 && (
                                  <div className="mt-1.5 flex flex-wrap items-center gap-1">
                                    <span className="text-[10px] font-medium uppercase tracking-wide text-slate-400">
                                      Flights:
                                    </span>
                                    {leg.flight_numbers.slice(0, 5).map((fn) => (
                                      <button
                                        key={fn}
                                        type="button"
                                        title={`Track live flight ${fn}`}
                                        onClick={(e) => {
                                          e.stopPropagation();
                                          void handleTrackCallsignDirect(fn);
                                        }}
                                        className="rounded border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-sky-300 hover:border-sky-400 hover:bg-sky-500/20"
                                      >
                                        {fn}
                                      </button>
                                    ))}
                                    {leg.flight_count && leg.flight_count > leg.flight_numbers.length && (
                                      <span className="text-[10px] text-slate-500">
                                        +{leg.flight_count - leg.flight_numbers.length} more
                                      </span>
                                    )}
                                  </div>
                                )}
                              </li>
                            ))}
                          </ol>
                        </div>
                      );
                    })}
                  </div>
                </section>
              )}
            </div>
          </div>
        </div>

        <footer className="flex items-center justify-between border-t border-slate-800 px-4 py-2 text-[11px] text-slate-400">
          <span className="inline-flex items-center gap-1">
            <Activity className="h-3 w-3 text-sky-400" aria-hidden="true" />
            Zero-Key Free Feeds
          </span>
          <a
            href="/docs"
            target="_blank"
            rel="noreferrer"
            className="text-sky-400 hover:underline"
          >
            OpenAPI Docs
          </a>
        </footer>
      </aside>

      {/* Main Radar Canvas */}
      <main className="relative h-[52vh] flex-1 lg:h-full">
        <RadarMap
          centerLat={centerLat}
          centerLon={centerLon}
          radiusNm={radiusNm}
          aircraft={aircraft}
          selectedAircraft={selectedAircraft}
          activeAirport={activeAirport}
          weather={weather}
          shortestPath={activeRouteOption}
          onSelectAircraft={(ac) => void handleSelectAircraft(ac)}
          onScanCoordinate={(lat, lon) => void loadCoordinateRadar(lat, lon, radiusNm)}
        />
      </main>
    </div>
  );
}
