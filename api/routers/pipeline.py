"""Live aviation data pipeline telemetry and real-time ADS-B route harvesting endpoints."""

from __future__ import annotations

import hmac
import os

from fastapi import APIRouter, Header, HTTPException, Query, Request

from api.database import get_db_session
from api.schemas import PipelineHarvestResult, PipelineStatus
from api.services.pipeline import DEFAULT_HARVEST_HUBS, get_pipeline_status, harvest_live_airspace

router = APIRouter()


def _verify_pipeline_key(x_pipeline_key: str | None) -> None:
    expected = os.getenv("PIPELINE_API_KEY", "").strip()
    if expected and not hmac.compare_digest(x_pipeline_key or "", expected):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Pipeline-Key")


@router.get("/status", response_model=PipelineStatus)
def pipeline_status():
    """Return live Neo4j graph counts and last pipeline sync/harvest timestamps."""
    with get_db_session() as session:
        return get_pipeline_status(session)


@router.post("/harvest", response_model=PipelineHarvestResult)
async def trigger_live_harvest(
    request: Request,
    hubs: str | None = Query(
        default=None,
        description="Comma-separated hub IATA/ICAO codes (defaults to global major hubs)",
    ),
    radius_nm: float = Query(default=120.0, ge=10.0, le=250.0),
    max_callsigns: int = Query(default=30, ge=1, le=100),
    x_pipeline_key: str | None = Header(default=None),
):
    """Scan live ADS-B traffic around hubs, resolve callsign routes, and upsert them into Neo4j."""
    _verify_pipeline_key(x_pipeline_key)
    hub_list = (
        [h.strip().upper() for h in hubs.split(",") if h.strip()][:12]
        if hubs
        else list(DEFAULT_HARVEST_HUBS[:6])
    )
    client = getattr(request.app.state, "http_client", None)
    return await harvest_live_airspace(
        hubs=hub_list,
        radius_nm=radius_nm,
        max_callsigns=max_callsigns,
        http_client=client,
    )
