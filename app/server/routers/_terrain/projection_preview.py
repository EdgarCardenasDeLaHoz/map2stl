"""``GET /api/terrain/projection-preview``: one projection of the DEM Edit has loaded, as a PNG.

Part of ``app.server.routers.terrain`` (F-PROJCOMPARE). The DEM is the region's cached raw grid
(the same disk-cache entry ``/api/terrain/dem`` wrote, found with ``core/dem/dem_cache.py``); a
region without one answers 409, this route never fetches.
"""

from __future__ import annotations

import hashlib
import json

from fastapi import Query, Request
from fastapi.responses import Response

from app.api_models.terrain import ProjectionId
from app.defaults import region_defaults
from app.server.core.dem.dem_cache import dem_cache_key
from app.server.core.dem.projection_preview import render_preview
from app.server.core.storage.cache import read_array_cache
from app.server.core.storage.db import get_db, init_db
from app.server.core.validation import run_sync
from geo2stl.errors import ConflictError, NotFoundError
from geo2stl.proj._base import ProjectionType
from geo2stl.projections import projected_shape

from ._common import _ERR, router

_HEADERS = {
    "X-Scale-Error-Max": {"description": "Largest scale error over the box, as a fraction (0.05 = 5 %).",
                          "schema": {"type": "number"}},
    "X-Area-Error-Max": {"description": "Largest area error over the box, as a fraction.",
                         "schema": {"type": "number"}},
    "X-Print-Width-Mm": {"description": "Printed width in mm, at the current projection's print scale.",
                         "schema": {"type": "number"}},
    "X-Print-Height-Mm": {"description": "Printed height in mm, at the same scale.",
                          "schema": {"type": "number"}},
    "X-Aspect": {"description": "Projected width / height.", "schema": {"type": "number"}},
    "ETag": {"description": "From the DEM cache key, the projection and the width.",
             "schema": {"type": "string"}},
}


def _region(name: str) -> tuple[dict, dict]:
    """``(bbox, settings)`` of a saved region; NotFoundError when there is none."""
    init_db()
    with get_db() as conn:
        row = conn.execute("SELECT north, south, east, west FROM regions WHERE name=?", (name,)).fetchone()
        if row is None:
            raise NotFoundError(f"Region {name!r} not found")
        srow = conn.execute("SELECT settings_json FROM region_settings WHERE region_name=?",
                            (name,)).fetchone()
    try:
        settings = json.loads(srow["settings_json"] or "{}") if srow else {}
    except ValueError:
        settings = {}
    return dict(row), settings if isinstance(settings, dict) else {}


def _group(settings: dict, defaults: dict, name: str) -> dict:
    saved = settings.get(name)
    return {**defaults[name], **(saved if isinstance(saved, dict) else {})}


@router.get(
    "/api/terrain/projection-preview", tags=["terrain"], operation_id="get_terrain_projection_preview",
    responses={200: {"description": "Hillshaded relief in the projection (PNG, transparent outside the "
                                    "projected footprint), with the distortion numbers in headers.",
                     "content": {"image/png": {}}, "headers": _HEADERS},
               304: {"description": "Not modified."}, 404: _ERR, 409: _ERR})
async def get_terrain_projection_preview(
    request: Request,
    region: str = Query(description="Saved region whose cached DEM is rendered."),
    projection: ProjectionId = Query(description="Projection to render."),
    width: int = Query(400, ge=64, le=1600, description="Longest side of the image, in pixels."),
):
    """Render the DEM Edit has loaded for *region* in *projection* at one common print scale.

    The region's printed width applies to its current projection; every other projection is
    sized by its projected extent against it. 404 when the region is unknown, 409 when its DEM
    is not cached yet (load it in Edit first).
    """
    bbox, saved = await run_sync(_region, region)
    defaults = region_defaults()
    dem_group = _group(saved, defaults, "dem")
    proj_group = _group(saved, defaults, "projection")
    export_group = _group(saved, defaults, "export")
    current: ProjectionType = proj_group["projection"]
    maintain = bool(proj_group["maintain_dimensions"])
    north, south, east, west = bbox["north"], bbox["south"], bbox["east"], bbox["west"]
    key = dem_cache_key(north, south, east, west,
                        {**dem_group, "projection": current, "maintain_dimensions": maintain})

    etag = '"' + hashlib.sha1(f"{key}|{projection}|{width}".encode()).hexdigest()[:20] + '"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})

    cached = await run_sync(read_array_cache, "dem", key)
    if cached is None or cached[0].get("dem") is None:
        raise ConflictError("The region's DEM is not loaded yet; load it in Edit first.")

    nsew = (north, south, east, west)
    dim = int(dem_group["dim"])
    current_cols = projected_shape(nsew, current, dim, maintain)[1]
    current_width_mm = current_cols * float(export_group["mm_per_pixel"])
    preview = await run_sync(render_preview, cached[0]["dem"], nsew, projection, current,
                             current_width_mm, width, key, maintain)
    return Response(content=preview.png, media_type="image/png", headers={
        "X-Scale-Error-Max": f"{preview.scale_error_max:.6f}",
        "X-Area-Error-Max": f"{preview.area_error_max:.6f}",
        "X-Print-Width-Mm": f"{preview.print_width_mm:.2f}",
        "X-Print-Height-Mm": f"{preview.print_height_mm:.2f}",
        "X-Aspect": f"{preview.aspect:.6f}",
        "Cache-Control": "private, max-age=300",
        "ETag": etag,
    })
