import { useEffect, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { Globe, Layers } from "lucide-react";
import {
  AirportDetail,
  buildGreatCircleSegments,
  buildRangeCirclePolygon,
  LiveAircraft,
  MetarReport,
  ShortestPathOption,
} from "../lib/api";

interface RadarMapProps {
  centerLat: number;
  centerLon: number;
  radiusNm: number;
  aircraft: LiveAircraft[];
  selectedAircraft: LiveAircraft | null;
  activeAirport: AirportDetail | null;
  weather: MetarReport | null;
  shortestPath: ShortestPathOption | null;
  onSelectAircraft: (ac: LiveAircraft) => void;
  onScanCoordinate: (lat: number, lon: number) => void;
}

const CARTO_DARK_STYLE =
  "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json";

function flightCategoryColor(cat?: string | null): string {
  switch (cat) {
    case "VFR":
      return "#22c55e";
    case "MVFR":
      return "#3b82f6";
    case "IFR":
      return "#ef4444";
    case "LIFR":
      return "#d946ef";
    default:
      return "#38bdf8";
  }
}

function createPlaneImageData(size = 36): ImageData {
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d")!;
  ctx.clearRect(0, 0, size, size);
  ctx.translate(size / 2, size / 2);
  ctx.fillStyle = "#ffffff";
  ctx.strokeStyle = "#0f172a";
  ctx.lineWidth = 1.5;

  // Crisp upward-pointing jet silhouette (0 deg = North)
  ctx.beginPath();
  ctx.moveTo(0, -14);
  ctx.lineTo(2.6, -6);
  ctx.lineTo(13, 2);
  ctx.lineTo(13, 5);
  ctx.lineTo(2.6, 2);
  ctx.lineTo(2.2, 10);
  ctx.lineTo(6.5, 13);
  ctx.lineTo(6.5, 14.5);
  ctx.lineTo(0, 13);
  ctx.lineTo(-6.5, 14.5);
  ctx.lineTo(-6.5, 13);
  ctx.lineTo(-2.2, 10);
  ctx.lineTo(-2.6, 2);
  ctx.lineTo(-13, 5);
  ctx.lineTo(-13, 2);
  ctx.lineTo(-2.6, -6);
  ctx.closePath();
  ctx.fill();
  ctx.stroke();

  return ctx.getImageData(0, 0, size, size);
}

export function RadarMap({
  centerLat,
  centerLon,
  radiusNm,
  aircraft,
  selectedAircraft,
  activeAirport,
  weather,
  shortestPath,
  onSelectAircraft,
  onScanCoordinate,
}: RadarMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const aircraftLookupRef = useRef<Map<string, LiveAircraft>>(new Map());
  const onSelectRef = useRef(onSelectAircraft);
  const onScanRef = useRef(onScanCoordinate);
  const [mapReady, setMapReady] = useState(false);
  const [isGlobe, setIsGlobe] = useState(true);

  onSelectRef.current = onSelectAircraft;
  onScanRef.current = onScanCoordinate;

  useEffect(() => {
    const map = new Map<string, LiveAircraft>();
    for (const ac of aircraft) {
      map.set(ac.hex, ac);
    }
    if (selectedAircraft) {
      map.set(selectedAircraft.hex, selectedAircraft);
    }
    aircraftLookupRef.current = map;
  }, [aircraft, selectedAircraft]);

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    const map = new maplibregl.Map({
      container: containerRef.current,
      style: CARTO_DARK_STYLE,
      center: [centerLon, centerLat],
      zoom: 7.2,
      attributionControl: { compact: true },
    });

    map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "bottom-right");

    map.on("load", () => {
      try {
        map.setProjection({ type: "globe" });
      } catch {
        // Fallback silently if globe projection unsupported
      }

      if (!map.hasImage("plane-sdf")) {
        map.addImage("plane-sdf", createPlaneImageData(36), { sdf: true });
      }

      map.addSource("radar-range", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "radar-range-fill",
        type: "fill",
        source: "radar-range",
        paint: {
          "fill-color": "#38bdf8",
          "fill-opacity": 0.05,
        },
      });
      map.addLayer({
        id: "radar-range-outline",
        type: "line",
        source: "radar-range",
        paint: {
          "line-color": "#38bdf8",
          "line-width": 1.25,
          "line-dasharray": [3, 3],
          "line-opacity": 0.45,
        },
      });

      map.addSource("route-arcs", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "route-arcs-glow",
        type: "line",
        source: "route-arcs",
        paint: {
          "line-color": ["get", "color"],
          "line-width": 5,
          "line-opacity": 0.22,
        },
      });
      map.addLayer({
        id: "route-arcs-line",
        type: "line",
        source: "route-arcs",
        paint: {
          "line-color": ["get", "color"],
          "line-width": 2.2,
          "line-opacity": 0.92,
        },
      });

      map.addSource("airport-nodes", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "airport-nodes-circle",
        type: "circle",
        source: "airport-nodes",
        paint: {
          "circle-radius": ["get", "radius"],
          "circle-color": "#0f172a",
          "circle-stroke-width": 3,
          "circle-stroke-color": ["get", "color"],
        },
      });
      map.addLayer({
        id: "airport-nodes-label",
        type: "symbol",
        source: "airport-nodes",
        layout: {
          "text-field": ["get", "code"],
          "text-size": 11,
          "text-offset": [0, 1.4],
          "text-font": ["Open Sans Bold", "Arial Unicode MS Bold"],
        },
        paint: {
          "text-color": "#f8fafc",
          "text-halo-color": "#020617",
          "text-halo-width": 1.5,
        },
      });

      map.addSource("live-aircraft", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "live-aircraft-selected-ring",
        type: "circle",
        source: "live-aircraft",
        filter: ["==", ["get", "selected"], true],
        paint: {
          "circle-radius": 16,
          "circle-color": "rgba(250, 204, 21, 0.18)",
          "circle-stroke-width": 2,
          "circle-stroke-color": "#facc15",
        },
      });
      map.addLayer({
        id: "live-aircraft-icons",
        type: "symbol",
        source: "live-aircraft",
        layout: {
          "icon-image": "plane-sdf",
          "icon-size": ["case", ["get", "selected"], 0.82, 0.64],
          "icon-rotate": ["get", "track"],
          "icon-rotation-alignment": "map",
          "icon-allow-overlap": true,
          "icon-ignore-placement": true,
        },
        paint: {
          "icon-color": [
            "case",
            ["get", "selected"],
            "#facc15",
            ["get", "onGround"],
            "#94a3b8",
            ["<", ["get", "altitude"], 10000],
            "#34d399",
            ["<", ["get", "altitude"], 28000],
            "#38bdf8",
            "#a78bfa",
          ],
        },
      });

      map.on("mouseenter", "live-aircraft-icons", () => {
        map.getCanvas().style.cursor = "pointer";
      });
      map.on("mouseleave", "live-aircraft-icons", () => {
        map.getCanvas().style.cursor = "";
      });

      map.on("click", "live-aircraft-icons", (e) => {
        const feat = e.features?.[0];
        const hex = feat?.properties?.hex as string | undefined;
        if (hex) {
          const found = aircraftLookupRef.current.get(hex);
          if (found) onSelectRef.current(found);
        }
      });

      map.on("dblclick", (e) => {
        const hits = map.queryRenderedFeatures(e.point, {
          layers: ["live-aircraft-icons"],
        });
        if (hits.length === 0) {
          e.preventDefault();
          onScanRef.current(e.lngLat.lat, e.lngLat.lng);
        }
      });

      setMapReady(true);
    });

    mapRef.current = map;
    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, []);

  // Toggle 3D Globe vs 2D Mercator
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    try {
      map.setProjection({ type: isGlobe ? "globe" : "mercator" });
    } catch {
      // ignore
    }
  }, [isGlobe, mapReady]);

  // Fly smoothly when radar center changes
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const zoom = radiusNm > 150 ? 5.6 : radiusNm > 85 ? 6.6 : 7.5;
    map.flyTo({ center: [centerLon, centerLat], zoom, duration: 1100 });
  }, [centerLat, centerLon, mapReady]);

  // Center smoothly on the geodesic midpoint of the selected Neo4j route
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady || !shortestPath || shortestPath.legs.length === 0) return;

    const legPoints: [number, number][] = [];
    for (const leg of shortestPath.legs) {
      if (
        leg.source_lon != null &&
        leg.source_lat != null &&
        leg.destination_lon != null &&
        leg.destination_lat != null
      ) {
        const segs = buildGreatCircleSegments(
          leg.source_lon,
          leg.source_lat,
          leg.destination_lon,
          leg.destination_lat,
          64
        );
        for (const seg of segs) {
          legPoints.push(...seg);
        }
      }
    }

    if (legPoints.length > 0) {
      const mid = legPoints[Math.floor(legPoints.length / 2)];
      const distKm = Math.max(shortestPath.total_distance_km || 0, 250);
      const zoom = Math.max(1.8, Math.min(6.5, 6.8 - Math.log2(distKm / 250) * 0.85));
      map.flyTo({ center: mid, zoom, duration: 1200 });
    }
  }, [shortestPath, mapReady]);

  // Update GeoJSON sources whenever live aircraft, route, or weather updates
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;

    // 1. Radar range polygon
    const rangeSource = map.getSource("radar-range") as maplibregl.GeoJSONSource | undefined;
    if (rangeSource) {
      const ring = buildRangeCirclePolygon(centerLat, centerLon, radiusNm);
      rangeSource.setData({
        type: "FeatureCollection",
        features: [
          {
            type: "Feature",
            properties: {},
            geometry: { type: "Polygon", coordinates: [ring] },
          },
        ],
      });
    }

    // 2. Live aircraft features
    const acSource = map.getSource("live-aircraft") as maplibregl.GeoJSONSource | undefined;
    if (acSource) {
      const merged = [...aircraft];
      if (selectedAircraft && !merged.some((a) => a.hex === selectedAircraft.hex)) {
        merged.push(selectedAircraft);
      }
      acSource.setData({
        type: "FeatureCollection",
        features: merged.map((ac) => ({
          type: "Feature" as const,
          properties: {
            hex: ac.hex,
            callsign: ac.callsign ?? ac.hex.toUpperCase(),
            track: ac.track_deg ?? 0,
            altitude: ac.altitude_ft ?? 0,
            onGround: ac.on_ground,
            selected: selectedAircraft?.hex === ac.hex,
          },
          geometry: {
            type: "Point" as const,
            coordinates: [ac.longitude, ac.latitude],
          },
        })),
      });
    }

    // 3. Route arcs & airport markers (selected flight route + Neo4j shortest path + active airport)
    const arcFeatures: GeoJSON.Feature[] = [];
    const airportFeatures: GeoJSON.Feature[] = [];
    const seenAirports = new Set<string>();

    const pushAirport = (
      code: string,
      lon?: number | null,
      lat?: number | null,
      color = "#38bdf8",
      radius = 6
    ) => {
      if (!code || lon == null || lat == null || seenAirports.has(code)) return;
      seenAirports.add(code);
      airportFeatures.push({
        type: "Feature",
        properties: { code, color, radius },
        geometry: { type: "Point", coordinates: [lon, lat] },
      });
    };

    if (activeAirport?.Latitude != null && activeAirport?.Longitude != null) {
      pushAirport(
        activeAirport.IATA,
        activeAirport.Longitude,
        activeAirport.Latitude,
        flightCategoryColor(weather?.flight_category),
        8
      );
    }

    if (selectedAircraft?.route) {
      const orig = selectedAircraft.route.origin;
      const dest = selectedAircraft.route.destination;
      if (orig?.longitude != null && orig?.latitude != null) {
        pushAirport(orig.iata ?? orig.icao ?? "ORIG", orig.longitude, orig.latitude, "#34d399", 7);
        for (const seg of buildGreatCircleSegments(
          orig.longitude,
          orig.latitude,
          selectedAircraft.longitude,
          selectedAircraft.latitude
        )) {
          arcFeatures.push({
            type: "Feature",
            properties: { color: "#facc15" },
            geometry: { type: "LineString", coordinates: seg },
          });
        }
      }
      if (dest?.longitude != null && dest?.latitude != null) {
        pushAirport(dest.iata ?? dest.icao ?? "DEST", dest.longitude, dest.latitude, "#f97316", 7);
        for (const seg of buildGreatCircleSegments(
          selectedAircraft.longitude,
          selectedAircraft.latitude,
          dest.longitude,
          dest.latitude
        )) {
          arcFeatures.push({
            type: "Feature",
            properties: { color: "#38bdf8" },
            geometry: { type: "LineString", coordinates: seg },
          });
        }
      }
    }

    if (shortestPath) {
      for (const leg of shortestPath.legs) {
        if (
          leg.source_lon != null &&
          leg.source_lat != null &&
          leg.destination_lon != null &&
          leg.destination_lat != null
        ) {
          pushAirport(leg.source, leg.source_lon, leg.source_lat, "#a78bfa", 7);
          pushAirport(leg.destination, leg.destination_lon, leg.destination_lat, "#a78bfa", 7);
          for (const seg of buildGreatCircleSegments(
            leg.source_lon,
            leg.source_lat,
            leg.destination_lon,
            leg.destination_lat
          )) {
            arcFeatures.push({
              type: "Feature",
              properties: { color: "#c084fc" },
              geometry: { type: "LineString", coordinates: seg },
            });
          }
        }
      }
    }

    const arcSource = map.getSource("route-arcs") as maplibregl.GeoJSONSource | undefined;
    if (arcSource) {
      arcSource.setData({ type: "FeatureCollection", features: arcFeatures });
    }
    const apSource = map.getSource("airport-nodes") as maplibregl.GeoJSONSource | undefined;
    if (apSource) {
      apSource.setData({ type: "FeatureCollection", features: airportFeatures });
    }
  }, [aircraft, selectedAircraft, activeAirport, weather, shortestPath, centerLat, centerLon, radiusNm, mapReady]);

  return (
    <div className="relative h-full w-full bg-slate-950">
      <div ref={containerRef} className="h-full w-full" />

      {/* Top-right Map Projection & Altitude Legend HUD */}
      <div className="pointer-events-none absolute top-3 right-3 flex flex-col items-end gap-2">
        <button
          type="button"
          onClick={() => setIsGlobe((prev) => !prev)}
          aria-pressed={isGlobe}
          className="pointer-events-auto inline-flex items-center gap-1.5 rounded-lg border border-slate-700/80 bg-slate-900/90 px-3 py-1.5 text-xs font-medium text-slate-100 shadow-lg backdrop-blur hover:border-sky-400/60"
        >
          {isGlobe ? (
            <Globe className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
          ) : (
            <Layers className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
          )}
          {isGlobe ? "3D Globe" : "2D Flat Map"}
        </button>

        <div className="pointer-events-auto rounded-lg border border-slate-800 bg-slate-900/85 px-3 py-2 text-[11px] text-slate-300 shadow-lg backdrop-blur">
          <div className="mb-1 font-semibold tracking-wide text-slate-400 uppercase">
            Altitude Band
          </div>
          <div className="flex items-center gap-3">
            <span className="inline-flex items-center gap-1">
              <span className="h-2 w-2 rounded-full bg-slate-400" aria-hidden="true" /> GND
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2 w-2 rounded-full bg-emerald-400" aria-hidden="true" /> &lt;10k ft
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2 w-2 rounded-full bg-sky-400" aria-hidden="true" /> 10–28k
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2 w-2 rounded-full bg-violet-400" aria-hidden="true" /> &gt;28k ft
            </span>
          </div>
          <p className="mt-1 text-[10px] text-slate-400">
            Click any plane to inspect · Double-click map to scan region
          </p>
        </div>
      </div>
    </div>
  );
}
