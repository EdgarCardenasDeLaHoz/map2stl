"""
Composite DEM routes - composition operations that combine data layers.

POST /api/composite/city-raster
  Reads OSM buildings/roads/waterways/walls from the disk cache (written by
  /api/cities) and rasterizes them into per-pixel height-delta arrays:
  building footprints with numpy2stl.raster.burn_polygons (tallest wins where
  footprints overlap, holes left empty), lines with PIL/Pillow.  ~50x faster
  than the equivalent JS scanline fill.

  Weights / scales are NOT applied server-side - the client multiplies these
  normalized arrays by the slider values.  This means only a bbox or dimension
  change triggers a new backend call; all slider adjustments are instant
  client-side multiplications.

  Input:  { north, south, east, west, width, height }
  Output: { buildings, roads, waterways, walls, width, height }
            each is a flat float32 list at (width x height) pixels.
              buildings  - per-pixel building height in metres  (scale=1)
              roads      - binary road mask (0 or 1)
              waterways  - binary waterway mask (0 or 1)
              walls      - per-pixel wall height in metres  (scale=1)

  Cached under namespace "composite" by (bbox, width, height, detail).

  The same four channels are also registered as geo2stl layer sources
  ("osm_buildings", "osm_roads", "osm_waterways", "osm_walls") so the composite
  DEM can add and subtract them server-side - see register_city_layer_sources.

POST /api/composite/dem-merge
  Merge multiple elevation/mask layers into one composite DEM with
  per-layer processing (clip, smooth, sharpen, normalize) and blend modes.
"""

import logging

import numpy as np
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.api_models.composite import CompositeCityRaster, DemMerge
from app.api_models.errors import ApiError
from app.server.core.dem.composite import (
    _CITY_CHANNELS,
    CompositeCityRasterRequest,
    _city_raster_arrays,
    compute_composite_dem,
)
from app.server.core.validation import b64_encode, run_sync
from app.server.schemas import MergeRequest

logger = logging.getLogger(__name__)
router = APIRouter(tags=["composite"])
_ERR = {"model": ApiError}




@router.post("/api/composite/city-raster", responses={200: {"model": CompositeCityRaster}})
async def get_city_raster(req: CompositeCityRasterRequest):
    """
    Rasterize OSM features to height-delta grids using PIL.
    Returns normalized arrays (scale=1); client applies slider weights.

    Supports ``projection`` and ``clip_valid_region`` for uniform pipeline
    alignment with all other raster layers (DEM, water, hydrology, satellite,
    city).  Projection is applied fresh on every request, never cached.
    """
    def _json_safe_flat(arr: np.ndarray) -> list[float]:
        safe = np.nan_to_num(arr, nan=0.0, posinf=0.0,
                             neginf=0.0).astype(np.float32)
        return safe.ravel().tolist()

    clip_valid_region = req.clip_valid_region

    out = await run_sync(_city_raster_arrays, req)

    if req.projection != "none" or req.dim:
        from geo2stl.projections import project_grid  # lazy: patched test_cities.py
        for name in _CITY_CHANNELS:
            out[name] = project_grid(
                out[name], req.north, req.south, req.east, req.west,
                req.projection, clip_valid_region, categorical=False,
                maintain_dimensions=req.maintain_dimensions,
                target_dim=req.dim,
            )

    ph, pw = out["buildings"].shape
    payload = {name: _json_safe_flat(out[name]) for name in _CITY_CHANNELS}
    payload["width"] = pw
    payload["height"] = ph
    return JSONResponse(content=payload)


# DEM layer merge: the pipeline is in app/server/core/dem/composite.py (export shares it).


@router.post("/api/composite/dem-merge",
             responses={200: {"model": DemMerge}, 422: _ERR, 500: _ERR})
async def merge_dem_layers(req: MergeRequest):
    """
    Merge multiple elevation/mask layers into one composite DEM.
    Each layer specifies a source, resolution, per-layer processing, and a blend mode.
    Result is cached server-side; the same spec is reused inline by the
    3D preview / export endpoints when ``composite_layers`` is included
    in those requests.
    """

    if not req.layers:
        return JSONResponse(content={"error": "At least one layer required"}, status_code=422)
    if any(req.bbox.get(k) is None for k in ("north", "south", "east", "west")):
        return JSONResponse(content={"error": "bbox must contain north/south/east/west"}, status_code=422)

    warnings: list[str] = []
    try:
        composite = await run_sync(compute_composite_dem,
                                   req.bbox, req.dim, list(req.layers),
                                   req.projection, req.clip_valid_region,
                                   req.maintain_dimensions,
                                   warnings=warnings)
        h, w = composite.shape
        return JSONResponse(content={
            "dem_values_b64": b64_encode(composite),
            "dimensions": [h, w],
            "min_elevation": float(np.nanmin(composite)),
            "max_elevation": float(np.nanmax(composite)),
            "mean_elevation": float(np.nanmean(composite)),
            "bbox": [req.bbox["west"], req.bbox["south"],
                     req.bbox["east"], req.bbox["north"]],
            "source": "merge", "layer_count": len(req.layers),
            "warnings": warnings,
        })
    except Exception as e:
        logger.error(f"DEM merge failed: {e}", exc_info=True)
        return JSONResponse(content={"error": "DEM merge failed"}, status_code=500)
