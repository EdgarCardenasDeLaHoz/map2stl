"""
routers/diagnostics.py — /api/diagnostics endpoint.

Returns a snapshot of server-side status so the browser client can show the
user *why* something isn't working (auth keys, DEM source availability, cache
size, and an optional coverage probe for a given bbox). Powers the header's
"Diagnostics" button.
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.server.core.dem import tile_store
from geo2stl import copernicus_aws, idee_mdt
from geo2stl.dem import DEM_SOURCE_INFO

logger = logging.getLogger(__name__)
router = APIRouter(tags=["diagnostics"])


# The cache can hold hundreds of thousands of files (and sit in a synced folder), so walking it
# all took long enough that the panel stayed on "Loading...". Measure for a bounded time and report
# a lower bound when the walk is cut short.
SIZE_BUDGET_S = 2.0


def _dir_size(path: Path, budget_s: float = SIZE_BUDGET_S) -> tuple[float, bool]:
    """Size of a directory tree in MB and whether the walk finished within `budget_s`."""
    if not path or not path.exists():
        return 0.0, True
    deadline = time.monotonic() + budget_s
    total = 0
    try:
        for p in path.rglob("*"):
            if time.monotonic() >= deadline:
                return round(total / (1024 * 1024), 1), False
            try:
                if p.is_file():
                    total += p.stat().st_size
            except OSError:
                pass
    except OSError:
        pass
    return round(total / (1024 * 1024), 1), True


def _dir_size_mb(path: Path) -> float:
    """Total size of a directory tree in MB (0.0 if missing); a lower bound for a huge tree."""
    return _dir_size(path)[0]


def _auth_summary() -> dict:
    """Key/auth status without importing the auth router's heavy EE check."""
    from app.server.config import OPENTOPO_API_KEY  # lazy: patched test_routes_auth.py
    return {"opentopo_key": bool(OPENTOPO_API_KEY), "earth_engine": None}


def _dem_sources() -> dict:
    """Which DEM sources are usable right now."""
    has_key = _auth_summary()["opentopo_key"]
    try:
        from app.server.config import H5_SRTM_FILE  # lazy: optional app.server.config
        h5_ok = bool(H5_SRTM_FILE and Path(H5_SRTM_FILE).exists())
    except Exception:
        h5_ok = False
    local = tile_store.status()
    return {
        "local": {"label": "Local SRTM Tiles", "available": local["available"],
                  "note": local["note"] if not local["available"] else
                  f"{local['note']}. Coverage is limited; large/continent-scale boxes may be empty."},
        "h5_local": {"label": "Local SRTM H5 (~90m)", "available": h5_ok},
        "opentopo": {"label": "OpenTopography (SRTM/COP/ALOS)", "available": has_key,
                     "note": None if has_key else "Add an API key in the Keys panel to enable."},
        # Keyless sources, labelled from geo2stl.dem.DEM_SOURCE_INFO (the table the
        # /api/terrain/sources list is built on), so a new source cannot be left out here.
        copernicus_aws.SOURCE_ID: {
            "label": DEM_SOURCE_INFO[copernicus_aws.SOURCE_ID]["label"],
            "available": True, "note": copernicus_aws.NOTE},
        idee_mdt.SOURCE_ID: {
            "label": DEM_SOURCE_INFO[idee_mdt.SOURCE_ID]["label"],
            "available": True, "note": idee_mdt.NOTE},
    }


def _coverage_probe(request: Request) -> dict | None:
    """If bbox query params are present, report its size + a coverage guess."""
    q = request.query_params
    try:
        north = float(q["north"])
        south = float(q["south"])
        east = float(q["east"])
        west = float(q["west"])
    except (KeyError, ValueError, TypeError):
        return None
    span_ns = abs(north - south)
    span_ew = abs(east - west)
    # Local SRTM tiles realistically cover roughly city-to-small-country scale.
    too_large = span_ns > 12 or span_ew > 12
    return {
        "bbox": {"north": north, "south": south, "east": east, "west": west},
        "span_deg": {"ns": round(span_ns, 3), "ew": round(span_ew, 3)},
        "likely_local_coverage": not too_large,
        "recommendation": (
            "This region is large; the local DEM likely has no data for it. "
            "Use an OpenTopography source (needs an API key)."
            if too_large else
            "Region size is within the range the local DEM usually covers."
        ),
    }


@router.get("/api/diagnostics")
async def diagnostics(request: Request):
    """Return a server status snapshot for the Diagnostics panel.

    Optional query params ``north/south/east/west`` add a coverage probe for
    the currently-selected region.
    """
    from app.server.core.storage.cache import CACHE_ROOT  # lazy: patched conftest.py
    cache_path = Path(CACHE_ROOT)

    size_mb, size_complete = await asyncio.to_thread(_dir_size, cache_path)
    payload = {
        "ok": True,
        "auth": _auth_summary(),
        "dem_sources": _dem_sources(),
        "cache": {
            "path": str(cache_path),
            "size_mb": size_mb,
            "size_complete": size_complete,
        },
    }
    probe = _coverage_probe(request)
    if probe is not None:
        payload["region_probe"] = probe
    return JSONResponse(content=payload)
