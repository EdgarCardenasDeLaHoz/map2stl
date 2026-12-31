"""Water mask, ESA land cover, satellite and source-list endpoints. Part of ``app.server.routers.terrain`` (split by endpoint group); the names are re-exported there."""

import math
from typing import cast

import numpy as np
from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse

from app.api_models.terrain import (
    EsaLandCoverResponse,
    SatelliteResponse,
    TerrainSources,
    WaterMaskResponse,
)
from app.defaults import region_defaults
from app.server.config import (
    H5_SRTM_AVAILABLE as _H5_SRTM_AVAILABLE,
)
from app.server.config import (
    TEST_MODE,
)
from app.server.core.dem import tile_store
from app.server.core.dem.landcover import refine_land_cover
from app.server.core.responses import error_response
from app.server.core.storage.cache import make_cache_key, read_array_cache, write_array_cache
from app.server.core.validation import (
    BboxQueryParams,
    bbox_from_params,
    merged_params,
    run_sync,
)
from app.server.core.validation import (
    b64_encode_u8 as _b64u8,
)
from app.server.core.validation import (
    parse_bbox_query as _parse_bbox_query,
)
from app.server.core.validation import (
    parse_bool as _parse_bool,
)
from app.server.core.validation import (
    parse_int as _parse_int,
)
from app.server.core.validation import (
    validate_bbox as _validate_bbox,
)
from app.server.core.validation import (
    validate_dim as _validate_dim,
)
from app.server.schemas import EsaLandCoverRequest, WaterMaskRequest
from geo2stl import opentopo as _opentopo
from geo2stl.dem_registry import DEM_SOURCES
from geo2stl.errors import Map2stlError
from geo2stl.geo import BBox, bbox_size_m
from geo2stl.projections import ProjectionType
from geo2stl.projections import (
    project_grid as _project_grid,
)
from geo2stl.projections import (
    project_rgb_image as _project_rgb_image,
)
from geo2stl.projections import (
    project_water_arrays as _project_water_arrays,
)
from geo2stl.projections import (
    source_dim as _source_dim,
)
from geo2stl.sat2stl import (
    fetch_satellite_tiles as _fetch_satellite_tiles,
)
from geo2stl.sat2stl import (
    fetch_water_mask as _fetch_water_mask,
)
from geo2stl.sat2stl import (
    fetch_water_mask_images as _fetch_water_mask_images,
)

from ._common import _ERR, _layer_source_dim, logger, router


@router.get("/api/terrain/water-mask", tags=["terrain"], operation_id="get_terrain_water_mask",
             responses={200: {"model": WaterMaskResponse}, 400: _ERR, 500: _ERR})
async def get_terrain_water_mask(
    request: Request,
    bbox: BboxQueryParams = Depends(_parse_bbox_query),
    dim: int | None = Query(
        None, description="Output grid resolution (pixels per side)"),
    dataset: str | None = Query(
        None, description="Water dataset: 'esa' or 'jrc'"),
    projection: ProjectionType | None = Query(
        None, description="Map projection: 'none', 'cosine', 'mercator', 'equidistant', 'lambert', 'sinusoidal', 'miller', 'gall', 'laea' (Lambert azimuthal equal-area), 'lcc' (Lambert conformal conic)"),
    clip_valid_region: bool | None = Query(
        None,
        description="Clip projection padding to valid data extent (recommended).",
    ),
    maintain_dimensions: bool | None = Query(
        None, description="Maintain output dimensions after projection"),
):
    """Fetch a binary water mask and ESA WorldCover land-cover data."""
    return await _terrain_water_mask_response(request.query_params, bbox)


@router.post("/api/terrain/water-mask", tags=["terrain"], operation_id="post_terrain_water_mask",
             responses={200: {"model": WaterMaskResponse}, 400: _ERR, 500: _ERR})
async def post_terrain_water_mask(request: Request, body: WaterMaskRequest | None = None):
    """Same as the GET route, with the parameters as a JSON body (query parameters of the same names are still read, and the body wins)."""
    params = merged_params(request.query_params, body)
    return await _terrain_water_mask_response(params, bbox_from_params(params))


async def _terrain_water_mask_response(params, bbox: BboxQueryParams):
    """The body of ``get_terrain_water_mask`` and ``post_terrain_water_mask``: *params* is the query string, with a JSON body's fields laid over it."""
    logger.info("Received request for /api/terrain/water-mask")
    try:

        north, south, east, west = bbox.north, bbox.south, bbox.east, bbox.west
        dim = _parse_int(params, "dim", 600)
        water_dataset = params.get("dataset", "esa")
        if water_dataset not in ("esa", "jrc"):
            water_dataset = "esa"
        projection = cast(ProjectionType, params.get("projection", "none"))
        clip_valid_region = _parse_bool(params, "clip_valid_region", True)
        maintain_dimensions = _parse_bool(params, "maintain_dimensions", False)

        err = _validate_bbox(north, south, east, west)
        if err:
            return err

        # Sampled on the shared source grid (one fetch serves every projection),
        # then projected onto the DEM's exact grid.
        # Scale clamping (50 MB / 32768 px limits) is handled inside fetch_water_mask.
        _sdim = _layer_source_dim(dim, (north, south, east, west), projection,
                                  maintain_dimensions)
        _longer_m = max(*bbox_size_m({"north": north or 0.0, "south": south or 0.0,
                                      "east": east or 0.0, "west": west or 0.0}), 1.0)
        sat_scale = max(10, int(math.ceil(_longer_m / _sdim)))

        # --- Water mask disk cache check ---
        # Keyed on the sampling size, not projection or clip_valid_region:
        # raw data is cached once per bbox; projection/clipping applied per request.
        # v2: ESA no-data (the open sea) counts as water (sat2stl.esa_water, 2026-10-14)
        # Keyed by the fetch scale (2026-12-12): every size at or under ESA's 10 m fetches
        # the same grid. Older entries were keyed by sampling size; reuse a matching one.
        _water_cache_key = make_cache_key("water", north, south, east, west, {
            "scale_m": sat_scale, "ds": water_dataset, "v": 2})
        _water_legacy_keys = [
            make_cache_key("water", north, south, east, west,
                           {"dim": sd, "ds": water_dataset, "v": 2})
            for sd in dict.fromkeys(
                _layer_source_dim(d, (north, south, east, west), projection, maintain_dimensions)
                for d in (dim, 600, 1000, 800, 1200, 1500, 2000, 400, 300))
            if max(10, int(math.ceil(_longer_m / sd))) == sat_scale]
        def _water_payload(water_mask: np.ndarray, esa: np.ndarray, **extra) -> dict:
            # Project onto the DEM's exact grid ('none' only resamples to it)
            water_mask, esa = _project_water_arrays(
                water_mask.astype(np.float32), esa.astype(np.float32),
                north, south, east, west, projection, clip_valid_region,
                maintain_dimensions=maintain_dimensions, target_dim=dim)
            h, w = water_mask.shape
            wp = int(np.sum(water_mask > 0.5))
            tp = h * w
            return {
                "water_mask_values_b64": _b64u8(water_mask),
                "water_mask_dtype": "uint8",
                "water_mask_dimensions": [h, w],
                "water_pixels": wp,
                "total_pixels": tp,
                "water_percentage": 100.0 * wp / tp if tp else 0.0,
                "esa_values_b64": _b64u8(esa),
                "esa_dtype": "uint8",
                "esa_dimensions": [h, w],
                **extra,
            }

        def _water_from_cache() -> dict | None:
            hit = next((h for h in (read_array_cache("water", k)
                                    for k in (_water_cache_key, *_water_legacy_keys))
                        if h is not None), None)
            if hit is None:
                return None
            wm, esa = hit[0].get("water_mask"), hit[0].get("esa")
            if wm is None or esa is None:
                return None
            logger.info(f"Water mask cache hit: {_water_cache_key[:8]}...")
            return _water_payload(wm, esa, from_cache=True)

        # Off the event loop: a hit still reads, projects and encodes two grids,
        # which queued behind other layers for 0.35-1.0 s during a region open.
        _hit = await run_sync(_water_from_cache)
        if _hit is not None:
            return JSONResponse(content=_hit)

        if TEST_MODE:
            h, w = 50, 50
            water_arr = np.zeros((h, w), dtype=float)
            water_arr[h // 4:h // 2, w // 4:w // 2] = 1.0
            esa_arr = water_arr.copy()
            # Apply projection even in TEST_MODE
            water_arr, esa_arr = _project_water_arrays(
                water_arr.astype(np.float32), esa_arr.astype(np.float32),
                north, south, east, west, projection, clip_valid_region,
                maintain_dimensions=maintain_dimensions, target_dim=dim)
            h, w = water_arr.shape
            wp = int(np.sum(water_arr > 0.5))
            tp = h * w
            return JSONResponse(content={
                "water_mask_values_b64": _b64u8(water_arr),
                "water_mask_dtype": "uint8",
                "water_mask_dimensions": [h, w],
                "water_pixels": wp,
                "total_pixels": tp,
                "water_percentage": 100.0 * wp / tp,
                "esa_values_b64": _b64u8(esa_arr),
                "esa_dtype": "uint8",
                "esa_dimensions": [h, w],
                "resolution_m": sat_scale,
            })

        try:
            water_mask, img, sat_scale = await run_sync(
                _fetch_water_mask, north, south, east, west,
                sat_scale, water_dataset)
        except RuntimeError as fetch_err:
            return error_response(str(fetch_err))

        def _water_store() -> dict:
            write_array_cache("water", _water_cache_key,
                              {"water_mask": water_mask.astype(np.float32),
                               "esa": img.astype(np.float32)},
                              {"shape": list(water_mask.shape),
                               "bbox": list(bbox.to_bbox().as_wsen())})
            return _water_payload(water_mask, img, resolution_m=sat_scale)

        return JSONResponse(content=await run_sync(_water_store))

    except Map2stlError:   # a domain error answers with its own status (core/errors.py)
        raise
    except ValueError as ve:
        return error_response(str(ve), 400)
    except Exception as e:  # noqa: BLE001 reason: route boundary: an unforeseen fault answers 500 (domain errors keep their status)
        logger.error(f"Unhandled error in get_terrain_water_mask: {e}")
        return error_response(str(e))


@router.get("/api/terrain/esa-land-cover", tags=["terrain"], operation_id="get_terrain_esa_land_cover",
             responses={200: {"model": EsaLandCoverResponse}, 400: _ERR, 500: _ERR})
async def get_terrain_esa_land_cover(
    request: Request,
    bbox: BboxQueryParams = Depends(_parse_bbox_query),
    dim: int | None = Query(
        None, description="Output grid resolution (pixels per side)"),
    projection: ProjectionType | None = Query(
        None, description="Map projection: 'none', 'cosine', 'mercator', 'equidistant', 'lambert', 'sinusoidal', 'miller', 'gall', 'laea' (Lambert azimuthal equal-area), 'lcc' (Lambert conformal conic)"),
    clip_valid_region: bool | None = Query(
        None,
        description="Clip projection padding to valid data extent (recommended).",
    ),
    maintain_dimensions: bool | None = Query(
        None, description="Maintain output dimensions after projection"),
    refine: bool | None = Query(
        None, description="Refine to the output grid (default true): satellite-guided "
                          "class edges, then OSM land-use polygons on boxes up to 25 km"),
):
    """Fetch ESA WorldCover land-cover class data independently of the water mask.

    With ``refine`` (default) the projected grid goes through
    ``app.server.core.dem.landcover.refine_land_cover``; the response's ``refined`` names what
    each step did. The raw ESA cache is unchanged: refinement runs after projection."""
    return await _terrain_esa_land_cover_response(request.query_params, bbox)


@router.post("/api/terrain/esa-land-cover", tags=["terrain"], operation_id="post_terrain_esa_land_cover",
             responses={200: {"model": EsaLandCoverResponse}, 400: _ERR, 500: _ERR})
async def post_terrain_esa_land_cover(request: Request, body: EsaLandCoverRequest | None = None):
    """Same as the GET route, with the parameters as a JSON body (query parameters of the same names are still read, and the body wins)."""
    params = merged_params(request.query_params, body)
    return await _terrain_esa_land_cover_response(params, bbox_from_params(params))


async def _terrain_esa_land_cover_response(params, bbox: BboxQueryParams):
    """The body of ``get_terrain_esa_land_cover`` and ``post_terrain_esa_land_cover``: *params* is the query string, with a JSON body's fields laid over it."""
    logger.info("Received request for /api/terrain/esa-land-cover")
    try:
        north, south, east, west = bbox.north, bbox.south, bbox.east, bbox.west
        dim = _parse_int(params, "dim", 600)
        projection = cast(ProjectionType, params.get("projection", "none"))
        clip_valid_region = _parse_bool(params, "clip_valid_region", True)
        maintain_dimensions = _parse_bool(params, "maintain_dimensions", False)
        refine = _parse_bool(params, "refine", True)

        err = _validate_bbox(north, south, east, west)
        if err:
            return err

        # Sampled on the shared source grid: one fetch serves every projection.
        _sdim = _layer_source_dim(dim, (north, south, east, west), projection,
                                  maintain_dimensions)
        _longer_m = max(*bbox_size_m({"north": north or 0.0, "south": south or 0.0,
                                      "east": east or 0.0, "west": west or 0.0}), 1.0)
        sat_scale = max(10, int(math.ceil(_longer_m / _sdim)))

        # Cache key does NOT include projection/clip_valid_region/maintain_dimensions —
        # raw (unprojected) data is cached once per bbox; projection is (re-)applied
        # on every request, including cache hits, so switching projection or
        # maintain_dimensions for an already-cached bbox reflects the new setting
        # instead of silently returning a stale shape from a prior request.
        # Keyed by the fetch scale (metres per pixel), not the requested size: ESA is 10 m
        # native, so every size at or under 10 m per pixel fetches the identical grid.
        _esa_cache_key = make_cache_key("esa_lc", north, south, east, west, {
            "scale_m": sat_scale})
        # Entries written before 2026-12-12 were keyed by grid size; reuse one whose size
        # gave this same scale (common sizes only).
        _legacy_sdims = dict.fromkeys(
            _layer_source_dim(d, (north, south, east, west), projection, maintain_dimensions)
            for d in (dim, 600, 1000, 800, 1200, 1500, 2000, 400, 300))
        _esa_legacy_keys = [
            make_cache_key("esa_lc", north, south, east, west, {"dim": sd})
            for sd in _legacy_sdims
            if max(10, int(math.ceil(_longer_m / sd))) == sat_scale]
        def _esa_payload(esa: np.ndarray, **extra) -> dict:
            esa = _project_grid(
                esa.astype(np.float32), north, south, east, west,
                projection, clip_valid_region, categorical=True,
                maintain_dimensions=maintain_dimensions, target_dim=dim)
            if refine:
                esa, extra["refined"] = refine_land_cover(
                    esa, north, south, east, west, dim=dim, projection=projection,
                    clip_valid_region=clip_valid_region,
                    maintain_dimensions=maintain_dimensions, source_m=sat_scale)
            h, w = esa.shape
            return {"esa_values_b64": _b64u8(esa), "esa_dtype": "uint8",
                    "esa_dimensions": [h, w],
                    "resolution_m": sat_scale, **extra}

        def _esa_from_cache() -> dict | None:
            for key in (_esa_cache_key, *_esa_legacy_keys):
                hit = read_array_cache("esa_lc", key)
                if hit is not None and hit[0].get("esa") is not None:
                    logger.info(f"ESA land cover cache hit: {key[:8]}...")
                    return _esa_payload(hit[0]["esa"], from_cache=True)
            return None

        _hit = await run_sync(_esa_from_cache)   # off the event loop, as for water
        if _hit is not None:
            return JSONResponse(content=_hit)

        if TEST_MODE:
            h, w = 50, 50
            esa_arr = np.full((h, w), 10, dtype=np.float32)
            # Apply projection even in TEST_MODE
            esa_arr = _project_grid(
                esa_arr, north, south, east, west,
                projection, clip_valid_region, categorical=True,
                maintain_dimensions=maintain_dimensions, target_dim=dim)
            h, w = esa_arr.shape
            return JSONResponse(content={
                "esa_values_b64": _b64u8(esa_arr),
                "esa_dtype": "uint8",
                "esa_dimensions": [h, w],
                "resolution_m": sat_scale,
            })

        # Fetch ESA image directly — skip the water mask pipeline
        # (fetch_water_mask would also download SRTM tiles for bathymetry,
        # build a water mask, and apply JRC logic — all discarded here).
        # Apply the same scale-clamping guards as fetch_water_mask.
        bbox_w_m, bbox_h_m = bbox_size_m(
            {"north": north, "south": south, "east": east, "west": west})
        _MAX_ESA_PX = 50_331_648 // 2
        est_px = (bbox_w_m / sat_scale) * (bbox_h_m / sat_scale)
        if est_px > _MAX_ESA_PX:
            sat_scale = max(sat_scale, int(
                math.ceil(math.sqrt(bbox_w_m * bbox_h_m / _MAX_ESA_PX))))
        min_safe_dim = max(
            int(math.ceil(bbox_w_m / 32768)),
            int(math.ceil(bbox_h_m / 32768)), 1)
        if sat_scale < min_safe_dim:
            sat_scale = min_safe_dim

        try:
            img, _jrc, _elev = await run_sync(
                _fetch_water_mask_images, north, south, east, west,
                sat_scale, "esa")
        except RuntimeError as fetch_err:
            return error_response(str(fetch_err))

        if img is None:
            return error_response("Failed to fetch ESA land cover data")

        # Cache the RAW (unprojected) fetch — projection is applied fresh
        # below, after the write, so it never gets baked into the cached
        # value (see the cache-hit path above for why: baking it in made
        # a later request with a different projection/maintain_dimensions
        # silently return the first request's shape).
        def _esa_store() -> dict:
            raw = img.astype(np.float32)
            write_array_cache("esa_lc", _esa_cache_key,
                              {"esa": raw},
                              {"shape": list(raw.shape)})
            return _esa_payload(raw)

        return JSONResponse(content=await run_sync(_esa_store))

    except Map2stlError:   # a domain error answers with its own status (core/errors.py)
        raise
    except ValueError as ve:
        return error_response(str(ve), 400)
    except Exception as e:  # noqa: BLE001 reason: route boundary: an unforeseen fault answers 500 (domain errors keep their status)
        logger.error(f"Unhandled error in get_terrain_esa_land_cover: {e}")
        return error_response(str(e))


def _satellite_payload(b64: str, north: float, south: float,
                       east: float, west: float) -> dict:
    """Satellite response: the JPEG, its bbox, and ``dimensions`` ``[h, w]`` (the
    DEM payload's convention) so a client can check it lines up with the DEM grid
    (docs/history/issues-resolved.md §0f). The size comes from the JPEG header; nothing is decoded."""
    import base64
    from io import BytesIO

    from PIL import Image
    with Image.open(BytesIO(base64.b64decode(b64))) as img:
        w, h = img.size
    return {"image": b64, "bbox": list(BBox(north, south, east, west).as_wsen()), "dimensions": [h, w]}


@router.get("/api/terrain/satellite", tags=["terrain"],
             responses={200: {"model": SatelliteResponse}, 400: _ERR, 500: _ERR})
async def get_terrain_satellite(
    request: Request,
    bbox: BboxQueryParams = Depends(_parse_bbox_query),
    dim: int | None = Query(
        None, description="Output image resolution (pixels per side)"),
    projection: ProjectionType | None = Query(
        None, description="Map projection: 'none', 'cosine', 'mercator', 'equidistant', 'lambert', 'sinusoidal', 'miller', 'gall', 'laea' (Lambert azimuthal equal-area), 'lcc' (Lambert conformal conic)"),
    clip_valid_region: bool | None = Query(
        None,
        description="Clip projection padding to valid data extent (recommended).",
    ),
    maintain_dimensions: bool | None = Query(
        None, description="Maintain output dimensions after projection"),
):
    """
    Fetch real satellite imagery (ESRI World Imagery WMTS tiles) for a bounding box.
    Returns a base64-encoded JPEG string.

    Supports map projection via ``projection`` and ``clip_valid_region`` query params,
    consistent with all other raster endpoints.
    """
    params = request.query_params
    north, south, east, west = bbox.north, bbox.south, bbox.east, bbox.west
    dim = _parse_int(params, "dim", 600)
    projection = cast(ProjectionType, params.get("projection", "none"))
    clip_valid_region = _parse_bool(params, "clip_valid_region", True)
    maintain_dimensions = _parse_bool(params, "maintain_dimensions", False)

    err = _validate_bbox(north, south, east, west) or _validate_dim(dim)
    if err:
        return err

    if TEST_MODE:
        import base64
        from io import BytesIO

        from PIL import Image
        img = Image.new("RGB", (dim, dim), color=(80, 120, 60))
        # Apply projection even in TEST_MODE
        projected = _project_rgb_image(
            np.array(img), north, south, east, west, projection, clip_valid_region,
            maintain_dimensions=maintain_dimensions, target_dim=dim)
        img = Image.fromarray(projected)
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=80)
        b64 = base64.b64encode(buf.getvalue()).decode()
        return JSONResponse(content=_satellite_payload(b64, north, south, east, west))

    try:
        # On the DEM's unprojected grid at the DEM's sampling size (source_dim),
        # so the projection below lands it on the DEM's exact grid.
        _sdim = _source_dim(dim, (north, south, east, west), projection, maintain_dimensions)
        b64 = await run_sync(
            _fetch_satellite_tiles, north, south, east, west, _sdim, degree_grid=True)

        # Project channel-by-channel ('none' only resamples to the DEM's shape).
        # JPEG decode, projection and re-encode all run off the event loop.
        def _decode_project_encode() -> str:
            import base64 as _b64mod
            from io import BytesIO as _BytesIO

            from PIL import Image as _Image

            raw_bytes = _b64mod.b64decode(b64)
            img_arr = np.array(_Image.open(_BytesIO(raw_bytes)).convert("RGB"))
            projected = _project_rgb_image(
                img_arr, north, south, east, west, projection, clip_valid_region,
                maintain_dimensions, dim)
            if projection == "none" and projected.shape[:2] == img_arr.shape[:2]:
                return b64
            buf = _BytesIO()
            _Image.fromarray(projected).save(buf, format="JPEG", quality=85)
            return _b64mod.b64encode(buf.getvalue()).decode()

        b64 = await run_sync(_decode_project_encode)

        return JSONResponse(content=_satellite_payload(b64, north, south, east, west))
    except Map2stlError:   # a domain error answers with its own status (core/errors.py)
        raise
    except Exception as e:  # noqa: BLE001 reason: route boundary: an unforeseen fault answers 500 (domain errors keep their status)
        logger.error(f"Error fetching satellite tiles: {e}", exc_info=True)
        return error_response(str(e))


@router.get("/api/terrain/sources", tags=["terrain"],
             responses={200: {"model": TerrainSources}})
async def get_terrain_sources():
    """List available DEM data sources with availability status."""
    # The local tile store is only "available" if it actually has tiles: with an
    # empty or missing folder the fetch quietly returns zeros and exports a flat
    # slab, so reporting it as ready is worse than reporting nothing at all.
    local_status = tile_store.status()
    # One row per registered source (geo2stl.dem_registry.DEM_SOURCES). resolution_m is kept
    # for older clients; native_resolution_m is the figure the DEM response's sampling uses.
    sources = []
    for src in DEM_SOURCES.values():
        ok, note = src.available()
        if src.id == "local":
            ok, note = local_status["available"], local_status["note"]
        row = {
            "id": src.id, "label": src.label, "provider": src.provider,
            "resolution_m": src.resolution_m, "native_resolution_m": src.resolution_m,
            "requires_api_key": src.needs_key, "available": ok, "note": note,
        }
        extents = src.coverage(None).extents
        if extents:
            row["coverage"] = [list(e) for e in extents]
        sources.append(row)
    has_key = bool(_opentopo.get_api_key())
    return JSONResponse(content={
        "sources": sources,
        "default_source": region_defaults()["dem"]["dem_source"],
        "opentopo_api_key_configured": has_key,
        "h5_srtm_available": _H5_SRTM_AVAILABLE,
        "local_tile_store": local_status,
    })

