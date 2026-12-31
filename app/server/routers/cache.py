"""
routers/cache.py — /api/cache/* endpoints.

Extracted from location_picker.py (backend refactor, step 6).
"""

from __future__ import annotations

import asyncio
import logging
import time

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from app.api_models.cache import CacheCleared, CachePruned, CacheStatus, RegionCacheCleared
from app.server.config import CACHE_CLEAR_INTERVAL, CACHE_DIRS, CACHE_MAX_FILES
from app.server.core.storage.cache import cache_inventory, clear_bbox_cache, prune_all_caches

logger = logging.getLogger(__name__)
router = APIRouter(tags=["cache"])

_last_cache_clear: float = 0.0


# ---------------------------------------------------------------------------
# Route helpers
# ---------------------------------------------------------------------------

async def _clear_cache():
    global _last_cache_clear
    cleared = []
    for cache_dir in CACHE_DIRS:
        if cache_dir.exists() and cache_dir.is_dir():
            cache_files = list(cache_dir.glob("*"))
            deleted = 0
            for f in cache_files:
                try:
                    f.unlink()
                    deleted += 1
                except Exception:
                    logger.debug('Could not delete cache file', exc_info=True)
            cleared.append({"path": str(
                cache_dir), "files_deleted": deleted, "total_files": len(cache_files)})
            logger.info(
                f"Cleared cache: {cache_dir} ({deleted}/{len(cache_files)} files)")
    _last_cache_clear = time.time()
    return JSONResponse(content={"status": "success", "cleared": cleared})


async def _get_cache_status():
    inventory = await asyncio.to_thread(cache_inventory)
    cache_info = []
    total_files = 0
    total_size = 0
    for cache_dir in CACHE_DIRS:
        if cache_dir.exists() and cache_dir.is_dir():
            cache_files = list(cache_dir.glob("*.jbl"))
            dir_size = sum(f.stat().st_size for f in cache_files if f.exists())
            total_files += len(cache_files)
            total_size += dir_size
            recent = sorted(
                cache_files, key=lambda f: f.stat().st_mtime, reverse=True)[:5]
            recent_info = [
                {"name": f.name, "size_kb": round(f.stat().st_size / 1024, 1),
                 "age_minutes": round((time.time() - f.stat().st_mtime) / 60, 1)}
                for f in recent
            ]
            cache_info.append({
                "path": str(cache_dir), "file_count": len(cache_files),
                "size_mb": round(dir_size / (1024 * 1024), 2), "recent_files": recent_info,
            })
    return JSONResponse(content={
        "status": "ok", "total_cached_files": total_files,
        "total_size_mb": round(total_size / (1024 * 1024), 2),
        "max_files": CACHE_MAX_FILES, "caches": cache_info,
        "last_clear": _last_cache_clear,
        "clear_interval_hours": CACHE_CLEAR_INTERVAL / 3600,
        "registry": inventory,
    })


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.get("/api/cache", responses={200: {"model": CacheStatus}})
async def get_cache_info():
    """Return Earth Engine cache status (top-level keys) plus ``registry``: one row per
    declared cache (owner, policy, entries, bytes, ages, ``bbox_clear``)."""
    return await _get_cache_status()


@router.delete("/api/cache", responses={200: {"model": CacheCleared}})
async def clear_cache_endpoint():
    """Clear all cached Earth Engine tiles."""
    return await _clear_cache()


@router.delete("/api/cache/region", responses={200: {"model": RegionCacheCleared}})
async def clear_region_cache(
    north: float = Query(..., description="Bounding box north"),
    south: float = Query(..., description="Bounding box south"),
    east: float = Query(..., description="Bounding box east"),
    west: float = Query(..., description="Bounding box west"),
):
    """Clear cached entries whose recorded bbox intersects the given region.

    Expects bbox query params: north, south, east, west. Entries that record no
    bbox are left alone and reported under ``skipped_no_bbox``.
    """

    results = await asyncio.to_thread(clear_bbox_cache, north, south, east, west)
    return JSONResponse(content={
        "status": "success",
        "files_deleted": sum(results["deleted"].values()),
        "by_namespace": results["deleted"],
        "skipped_no_bbox": results["skipped_no_bbox"],
    })


async def _prune(dry_run: bool):
    results = await asyncio.to_thread(prune_all_caches, dry_run)
    return JSONResponse(content={"status": "success", "dry_run": dry_run,
                                 "by_namespace": results})


@router.post("/api/cache/prune", deprecated=True, responses={200: {"model": CachePruned}})
async def prune_cache_endpoint(
    dry_run: bool = Query(True, description="Report what would be deleted and delete "
                                            "nothing (default). Pass false to delete."),
):
    """Deprecated: ``POST /api/cache/prunes``. Prune expired, orphaned and over-cap cache entries."""
    return await _prune(dry_run)


@router.post("/api/cache/prunes", responses={200: {"model": CachePruned}})
async def create_cache_prune(
    dry_run: bool = Query(True, description="Report what would be deleted and delete "
                                            "nothing (default). Pass false to delete."),
):
    """Prune expired, orphaned and over-cap cache entries, per namespace.

    A dry run returns, per namespace, the files each reason (``orphan``, ``ttl``,
    ``count_cap``) would remove and their ``bytes``. ``dry_run=false`` deletes and
    returns the files deleted per namespace.
    """
    return await _prune(dry_run)
