"""Airfacts FastAPI application (local dev & Vercel Python serverless ready)."""

from __future__ import annotations

from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from api.database import check_neo4j_health, close_db
from api.routers import airlines, airports, live, pipeline, routes, weather
from api.schemas import HealthResponse
from api.services.live_adsb import USER_AGENT


@asynccontextmanager
async def lifespan(application: FastAPI):
    application.state.http_client = httpx.AsyncClient(
        timeout=8.0,
        headers={"User-Agent": USER_AGENT},
    )
    try:
        yield
    finally:
        await application.state.http_client.aclose()
        close_db()


app = FastAPI(
    title="Airfacts API",
    description="Real-time aviation radar, NOAA weather, and Neo4j flight route graph API",
    version="3.0.0",
    lifespan=lifespan,
    contact={
        "name": "Do Hyun Nam",
        "url": "https://dhnam.me",
        "email": "dhnam@aol.com",
    },
    license_info={
        "name": "MIT",
        "url": "https://opensource.org/licenses/MIT",
    },
)

origins = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:8501",
    "http://127.0.0.1:8501",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_origin_regex=r"https://.*\.vercel\.app|http://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_edge_cache_headers(request: Request, call_next):
    """Attach Vercel Edge CDN cache headers to protect free upstream aviation feeds."""
    response = await call_next(request)
    if request.method == "GET" and response.status_code == 200:
        path = request.url.path
        if path.startswith("/api/live/route/"):
            response.headers["CDN-Cache-Control"] = "public, s-maxage=600, stale-while-revalidate=1800"
        elif path.startswith("/api/live/"):
            response.headers["CDN-Cache-Control"] = "public, s-maxage=15, stale-while-revalidate=30"
        elif path.startswith("/api/weather/"):
            response.headers["CDN-Cache-Control"] = "public, s-maxage=300, stale-while-revalidate=600"
        elif path.startswith("/api/pipeline/"):
            response.headers["CDN-Cache-Control"] = "public, s-maxage=60, stale-while-revalidate=300"
        elif path.startswith(("/api/airports", "/api/airlines", "/api/routes")):
            response.headers["CDN-Cache-Control"] = "public, s-maxage=3600, stale-while-revalidate=86400"
    return response


app.include_router(airports.router, prefix="/api/airports", tags=["Airports"])
app.include_router(airlines.router, prefix="/api/airlines", tags=["Airlines"])
app.include_router(routes.router, prefix="/api/routes", tags=["Routes"])
app.include_router(live.router, prefix="/api/live", tags=["Live Radar"])
app.include_router(weather.router, prefix="/api/weather", tags=["Live Weather"])
app.include_router(pipeline.router, prefix="/api/pipeline", tags=["Live Data Pipeline"])


@app.get("/")
async def root():
    return {
        "message": "Welcome to Airfacts!",
        "version": "3.0.0",
        "docs": "/docs",
    }


@app.get("/api/health", response_model=HealthResponse, tags=["Health"])
async def health():
    connected, detail = check_neo4j_health()
    return HealthResponse(
        status="ok" if connected else "degraded",
        version="3.0.0",
        neo4j_connected=connected,
        neo4j_detail=detail,
    )
