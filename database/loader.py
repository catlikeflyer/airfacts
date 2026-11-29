"""CLI entry point for the Airfacts live aviation data pipeline.

Replaces the legacy static OpenFlights loader with live feeds:
- Nightly OurAirports airfields & countries
- Daily ADSB.lol / Virtual Radar standing airlines & active route callsigns
- Live Wikidata SPARQL airline metadata (country, callsign, active status)
- Real-time ADS-B + ADSBdb hub route harvesting
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

# Ensure repository root is importable when invoked as `python database/loader.py`
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

try:
    import certifi

    if os.environ.get("SSL_CERT_FILE") in (None, "", "/etc/ssl/cert.pem"):
        os.environ["SSL_CERT_FILE"] = certifi.where()
except ImportError:
    pass

from dotenv import load_dotenv

load_dotenv()

from api.database import check_neo4j_health, close_db  # noqa: E402
from api.services.pipeline import harvest_live_airspace, run_full_live_sync  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync live aviation datasets & real-time ADS-B routes into Neo4j."
    )
    parser.add_argument(
        "--mode",
        choices=("full", "harvest"),
        default="full",
        help="'full' syncs nightly/daily standing feeds + live ADS-B harvest; 'harvest' scans live airspace only.",
    )
    parser.add_argument(
        "--hubs",
        default=None,
        help="Comma-separated hub codes for live ADS-B harvesting (e.g. JFK,LAX,LHR,NRT).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=int(os.getenv("BATCH_SIZE", "2500")),
        help="Neo4j UNWIND batch size (default: 2500).",
    )
    parser.add_argument(
        "--no-prune",
        action="store_true",
        help="Keep existing routes/nodes not present in the latest standing feed.",
    )
    parser.add_argument(
        "--no-harvest",
        action="store_true",
        help="Skip real-time ADS-B airspace hub harvesting after full standing sync.",
    )
    return parser.parse_args()


async def _main() -> int:
    args = parse_args()
    print("=" * 70)
    print("Airfacts Live Aviation Data Pipeline")
    print("=" * 70)

    ok, err = check_neo4j_health()
    if not ok:
        print(f"✗ Neo4j connection failed: {err}")
        return 1
    print("✓ Neo4j connection verified\n")

    hubs = [h.strip().upper() for h in args.hubs.split(",") if h.strip()] if args.hubs else None

    try:
        if args.mode == "harvest":
            res = await harvest_live_airspace(hubs=hubs, log=print)
            print("\n" + "=" * 70)
            print(
                f"✅ Harvest complete in {res.duration_seconds}s: "
                f"{res.routes_upserted} live routes upserted from {res.aircraft_seen} aircraft"
            )
            print("=" * 70)
        else:
            res = await run_full_live_sync(
                prune_stale=not args.no_prune,
                harvest_live=not args.no_harvest,
                batch_size=args.batch_size,
                log=print,
            )
            print("\n" + "=" * 70)
            print(f"✅ Live graph sync completed in {res.duration_seconds}s!")
            print(f"  • Airports upserted:      {res.airports_upserted:,}")
            print(f"  • Airlines upserted:      {res.airlines_upserted:,}")
            print(f"  • Standing routes synced: {res.routes_upserted:,}")
            print(f"  • Live routes harvested:  {res.live_routes_harvested:,}")
            print(f"  • Stale routes pruned:    {res.pruned_routes:,}")
            print("=" * 70)
        return 0
    finally:
        close_db()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
