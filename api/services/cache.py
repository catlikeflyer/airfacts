"""Lightweight in-memory TTL caches for live aviation feeds."""

from __future__ import annotations

import os
from typing import Any

from cachetools import TTLCache

LIVE_TTL = int(os.getenv("LIVE_CACHE_TTL_SECONDS", "15"))
ROUTESET_TTL = int(os.getenv("ROUTESET_CACHE_TTL_SECONDS", "600"))
WEATHER_TTL = int(os.getenv("WEATHER_CACHE_TTL_SECONDS", "300"))

adsb_cache: TTLCache[str, Any] = TTLCache(maxsize=256, ttl=LIVE_TTL)
routeset_cache: TTLCache[str, Any] = TTLCache(maxsize=1024, ttl=ROUTESET_TTL)
weather_cache: TTLCache[str, Any] = TTLCache(maxsize=512, ttl=WEATHER_TTL)


def clear_all_caches() -> None:
    """Clear all in-memory caches (useful for unit tests)."""
    adsb_cache.clear()
    routeset_cache.clear()
    weather_cache.clear()
