"""
routers/cities.py — /api/cities/* endpoints.

Extracted from location_picker.py (backend refactor, step 6).
Delegates OSM fetching and caching to core/city/city_data.py.
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.api_models.cities import (
    CityCached,
    CityData,
    CityFetchStatus,
    CityLandmarks,
    CityRaster,
    EnhancedBuildings,
    Google3dAvailable,
    HeightReports,
    LandmarkPreview,
    SurveySources,
)
from app.api_models.errors import Problem
from app.server.config import MAX_BBOX_DIAGONAL_KM_COARSE
from app.server.core.city import city_fetch_tasks
from app.server.core.city import landmarks as lm_core
from app.server.core.city.city_data import (
    city_cache_state,
    coarse_min_area,
    get_city_layers,
    read_city_layers_any_tolerance,
    roof_shapes_for_scale,
)
from app.server.core.responses import accepted, error_response
from app.server.core.storage.cache import CACHE_ROOT
from app.server.core.validation import b64_encode, run_sync, validate_bbox_diagonal
from app.server.schemas import (
    CityRasterRequest,
    CityRequest,
    EnhanceHeightsRequest,
    LandmarkPreviewRequest,
    LandmarksRequest,
)
from city2stl.heights import enhance_buildings_with_raster
from city2stl.landmarks import LandmarkError, list_landmarks
from city2stl.panorama_heights import find_reports, photo_rows
from city2stl.rasterize import rasterize_city_data as _rasterize_city_data
from geo2stl.errors import Map2stlError

logger = logging.getLogger(__name__)
router = APIRouter(tags=["cities"])

_ERR = {"model": Problem}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.get("/api/cities/cached",
             responses={200: {"model": CityCached}})
async def check_city_cache(
    north: float, south: float, east: float, west: float,
    simplify_tolerance: float = 2.0, min_area: float = 20.0,
):
    """Whether a city request at these settings is served from the local OSM cache.

    True for the request's own entry or for one it is derived from (raw, finer or equal
    settings, same or enclosing bbox: ``city_data.city_cache_state``), so changing
    ``simplify_tolerance`` / ``min_area`` does not make a cached bbox look uncached.
    ``cache_key`` is the request's own key; ``source_key`` the entry that serves it."""
    key, cached, source = await run_sync(city_cache_state, north, south, east, west,
                                         simplify_tolerance, min_area)
    return JSONResponse(content={"cached": cached, "cache_key": key, "source_key": source})


def _resolve_city_request(city_req: CityRequest):
    """Apply the detail tier and the size guard.

    Returns ``(layers, min_area, diag_km, None)`` or ``(None, None, None, error_response)``.
    """

    north, south, east, west = city_req.north, city_req.south, city_req.east, city_req.west
    layers = city_req.layers or ["buildings", "roads", "waterways"]
    min_area = city_req.min_area

    is_coarse = city_req.detail == "coarse"
    if is_coarse:
        # Coarse tier: infrastructure + large buildings only, no wall detail.
        layers = [lyr for lyr in layers if lyr != "walls"] or ["buildings", "roads", "waterways"]
        min_area = max(min_area, coarse_min_area(city_req.mm_per_m, city_req.coarse_buildings))

    # Server-side size guard (coarse tier gets a larger cap)
    if is_coarse:
        diag_km, diag_err = validate_bbox_diagonal(
            north, south, east, west, max_km=MAX_BBOX_DIAGONAL_KM_COARSE)
    else:
        diag_km, diag_err = validate_bbox_diagonal(north, south, east, west)
    if diag_err:
        return None, None, None, diag_err
    # detail is folded into the cache key (via min_area, which differs
    # between tiers) so full/coarse results never collide.
    return layers, min_area, diag_km, None


@router.post("/api/cities",
             responses={200: {"model": CityData}, 400: _ERR, 500: _ERR})
async def get_city_data(city_req: CityRequest):
    """
    Fetch OSM building, road, waterway, and POI data for a small bounding box.
    Results are cached as .json.gz. Region must be ≤ 15 km diagonal (≤ 25 km
    for ``detail="coarse"`` requests, which drop walls/small buildings).

    Blocks until every layer is in. The browser client uses the background
    variant (``/api/cities/start`` + ``/status`` + ``/result``); this one stays
    for the SDK.
    """
    layers, min_area, diag_km, err = _resolve_city_request(city_req)
    if err:
        return err
    north, south, east, west = city_req.north, city_req.south, city_req.east, city_req.west
    try:
        result = await run_sync(get_city_layers, north, south, east, west, layers,
                                city_req.simplify_tolerance, min_area,
                                roof_shapes=_roof_mode(city_req),
                                panorama_heights=city_req.panorama_heights,
                                refresh=city_req.refresh)
    except Map2stlError:   # a domain error answers with its own status (core/errors.py)
        raise
    except Exception as e:  # noqa: BLE001 reason: route boundary: an unforeseen fetch fault answers 500 with its message (domain errors keep their status)
        logger.error(f"OSM fetch error: {e}")
        return error_response(f"OSM fetch failed: {str(e)}")
    result["diagonal_km"] = round(diag_km, 2)
    if city_req.detail == "coarse":
        result["coarse_min_area_m2"] = min_area
    return JSONResponse(content=result)


# ---------------------------------------------------------------------------
# Background city fetch (per-layer progress, mirror, cancel)
# ---------------------------------------------------------------------------

def _roof_mode(city_req) -> str:
    """The request's roof_shapes, turned off when the model's scale (``mm_per_m``, sent by
    the Edit panel) is too fine for a roof to print (city_data.roof_shapes_for_scale)."""
    return roof_shapes_for_scale(city_req.roof_shapes, city_req.mm_per_m or 0.0)[0]


@router.get("/api/cities/height-reports",
             responses={200: {"model": HeightReports}, 500: _ERR})
async def city_height_reports(north: float, south: float, east: float, west: float,
                              all: bool = False):
    """The Street View height sources for a bbox, for the Extrude page's switch, before (or
    without) loading the city: ``{reports: [...], photo_readings, rows}``.

    ``reports`` is ``city2stl.panorama_heights.find_reports``: the newest report of each region
    whose corroborated / single footprints intersect the bbox (``all=true`` adds the older runs
    with ``superseded_by``), each with ``name``, ``region``, ``generated_at``, ``rows`` (per tier)
    and ``rows_in_bbox``. ``rows`` sums ``rows_in_bbox`` of the reports used plus the photo
    readings: an upper bound on the buildings changed; the city payload's
    ``panorama_heights.buildings`` is the count after matching."""
    bbox = (north, south, east, west)

    def run():
        reports = find_reports(bbox, include_superseded=all)
        photos = photo_rows(bbox)
        keep = ("name", "region", "generated_at", "rows", "rows_in_bbox", "superseded_by",
                "sidecar", "bbox_nsew")
        used = [r for r in reports if not r.get("superseded_by")]
        return {"reports": [{k: r.get(k) for k in keep} for r in reports],
                "photo_readings": len(photos),
                "rows": sum(r["rows_in_bbox"] for r in used) + len(photos)}

    try:
        return JSONResponse(content=await run_sync(run))
    except (OSError, ValueError, KeyError) as exc:   # unreadable or malformed report files
        logger.warning("Height reports failed: %s", exc)
        return error_response(f"Height reports failed: {exc}")


@router.post("/api/cities/start", status_code=202,
             responses={202: {"model": CityFetchStatus}, 400: _ERR})
async def start_city_fetch(city_req: CityRequest):
    """Start the ``POST /api/cities`` fetch in the background.

    Same body and size guard. Returns the status shape of
    ``GET /api/cities/status/{task_id}``; an identical fetch still running is joined.
    """
    layers, min_area, diag_km, err = _resolve_city_request(city_req)
    if err:
        return err
    task = city_fetch_tasks.start_city_fetch(
        city_req.north, city_req.south, city_req.east, city_req.west,
        layers, city_req.simplify_tolerance, min_area, diagonal_km=diag_km,
        roof_shapes=_roof_mode(city_req), panorama_heights=city_req.panorama_heights,
        coarse_min_area=min_area if city_req.detail == "coarse" else None,
        refresh=city_req.refresh)
    return accepted(task.snapshot())


@router.get("/api/cities/status/{task_id}", deprecated=True,
             responses={200: {"model": CityFetchStatus}, 404: _ERR})
async def city_fetch_status(task_id: str):
    """``{task_id, status: running|done|error|cancelled, layers: [{name, state}],
    mirror, message, error, elapsed_s, diagonal_km}``; layer state is one of
    pending, fetching, done, failed, cached, cancelled."""
    task = city_fetch_tasks.get_task(task_id)
    if task is None:
        return error_response("Unknown or expired city fetch task", 404)
    return JSONResponse(content=task.snapshot())


@router.get("/api/cities/result/{task_id}",
             responses={200: {"model": CityData}, 404: _ERR, 409: _ERR})
async def city_fetch_result(task_id: str):
    """The finished fetch's payload — the same body ``POST /api/cities`` returns."""
    task = city_fetch_tasks.get_task(task_id)
    if task is None:
        return error_response("Unknown or expired city fetch task", 404)
    if task.status != "done" or task.result is None:
        return error_response(f"City fetch is {task.status}", 409)
    return JSONResponse(content=task.result)


@router.post("/api/cities/cancel/{task_id}", deprecated=True,
             responses={200: {"model": CityFetchStatus}, 404: _ERR})
async def cancel_city_fetch(task_id: str):
    """Cancel a running fetch; returns its status. Layers already being fetched
    finish in the background and are discarded."""
    task = city_fetch_tasks.cancel_task(task_id)
    if task is None:
        return error_response("Unknown or expired city fetch task", 404)
    return JSONResponse(content=task.snapshot())


@router.post("/api/cities/raster",
             responses={200: {"model": CityRaster}, 400: _ERR, 500: _ERR})
async def get_city_raster(req: CityRasterRequest):
    """
    Burn OSM building/road/waterway GeoJSON onto a dim×dim float32 height-map.
    Buildings are raised by their height_m, roads are flat, waterways depressed.
    Returns a DEM-compatible response: { values, width, height, vmin, vmax, bbox }.
    Cached as .npz alongside other DEM rasters.
    """
    import hashlib

    clip_valid_region = bool(req.clip_valid_region)
    from geo2stl.projections import project_grid, source_dim  # lazy: patched test_cities.py

    # req.dim is the longest side after projection (user decision 2026-10-13):
    # rasterise at the plate-carree size that projects to it, then project onto
    # the DEM's exact grid with target_dim.
    sdim = source_dim(req.dim, (req.north, req.south, req.east, req.west),
                      req.projection, req.maintain_dimensions)

    def _project(grid):
        return project_grid(
            grid, req.north, req.south, req.east, req.west,
            req.projection, clip_valid_region, categorical=False,
            maintain_dimensions=req.maintain_dimensions, target_dim=req.dim)

    # Features: a city fetch task's result (no upload), the request body, or the
    # OSM disk cache when the body is empty.
    if req.city_task_id:
        task = city_fetch_tasks.get_task(req.city_task_id)
        if task is None or task.result is None:
            return error_response(
                "Unknown or expired city fetch task; send the features instead", 409)
        buildings, roads, waterways, features_digest = _task_raster_inputs(task)
    else:
        buildings = req.buildings
        roads = req.roads
        waterways = req.waterways
        if (not buildings.get("features") and not roads.get("features")
                and not waterways.get("features")):
            osm_data, osm_key = read_city_layers_any_tolerance(
                req.north, req.south, req.east, req.west,
                panorama_heights=req.panorama_heights)
            if osm_data:
                buildings = osm_data.get("buildings", buildings)
                roads = osm_data.get("roads", roads)
                waterways = osm_data.get("waterways", waterways)
                logger.debug(
                    "City raster: resolved GeoJSON from OSM cache (%s)", osm_key[:8])
        features_digest = _features_digest(buildings, roads, waterways)

    # Note: Cache key holds the sampling size and the features' digest, not projection
    # or clip_valid_region. Raw city raster is cached once per bbox+features;
    # projection/clipping applied on fetch.
    cache_key = hashlib.md5(
        f"cityRaster|{req.north:.4f}_{req.south:.4f}_{req.east:.4f}_{req.west:.4f}"
        f"_dim{sdim}_bs{req.building_scale}_rd{req.road_depression_m}_wd{req.water_depression_m}"
        f"_f{features_digest}".encode()
    ).hexdigest()

    # Cache check
    cache_path = CACHE_ROOT / "dem" / f"{cache_key}.npz"
    if cache_path.exists():
        try:
            arr = np.load(cache_path)
            raw_h = int(arr["height"])
            raw_w = int(arr["width"])
            grid = np.array(arr["values"], dtype=np.float32).reshape(
                raw_h, raw_w)

            # Projection/clipping is always applied fresh from raw cached raster.
            grid = _project(grid)

            cached_result = _sanitize_raster_result({
                "values": grid,
                "width": int(grid.shape[1]),
                "height": int(grid.shape[0]),
                "bbox": {"north": req.north, "south": req.south,
                         "east": req.east, "west": req.west},
            })
            return JSONResponse(content=_raster_wire_payload(cached_result))
        except Exception as e:  # noqa: BLE001 reason: optional cache read: any failure is a cache miss, the raster is rebuilt below
            logger.debug(f"City raster cache read failed: {e}")

    try:
        result = await run_sync(
            _rasterize_city_data,
            req.north, req.south, req.east, req.west, sdim,
            buildings, roads, waterways,
            req.building_scale, req.road_depression_m, req.water_depression_m,
        )
    except Exception as e:
        logger.error(f"City raster error: {e}", exc_info=True)
        return error_response(str(e))

    # Cache raw unprojected result (cache key has NO projection/clip params).
    raw_result = _sanitize_raster_result(result)
    try:
        cache_path = CACHE_ROOT / "dem" / f"{cache_key}.npz"
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            cache_path,
            values=raw_result["values"].ravel(),
            width=np.array(raw_result["width"]),
            height=np.array(raw_result["height"]),
            vmin=np.array(raw_result["vmin"]),
            vmax=np.array(raw_result["vmax"]),
        )
    except (OSError, ValueError) as e:   # best-effort cache write
        logger.debug(f"City raster cache write failed: {e}")

    # Apply map projection (all raster layers use the same pipeline)
    grid = _project(raw_result["values"])
    h, w = grid.shape
    result = {
        "values": grid,
        "width": w,
        "height": h,
        "bbox": {"north": req.north, "south": req.south,
                 "east": req.east, "west": req.west},
    }

    result = _sanitize_raster_result(result)

    return JSONResponse(content=_raster_wire_payload(result))


# ---------------------------------------------------------------------------
# Google 3D height enhancement
# ---------------------------------------------------------------------------

def _sanitize_raster_result(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize a raster payload so JSON serialization never sees NaN/Inf.

    ``values`` stays a float32 numpy array of shape (height, width); vmin/vmax
    are recomputed from the finite cells.
    """
    grid = np.asarray(payload["values"], dtype=np.float32).reshape(
        int(payload["height"]), int(payload["width"]))

    finite = np.isfinite(grid)
    if not finite.all():
        bad_count = int(grid.size - np.count_nonzero(finite))
        logger.warning(
            f"City raster contained {bad_count} non-finite values; replacing with 0.0")
        grid = np.nan_to_num(grid, nan=0.0, posinf=0.0, neginf=0.0)
        finite = np.isfinite(grid)

    finite_vals = grid[finite]
    if finite_vals.size == 0:
        vmin = 0.0
        vmax = 0.0
    else:
        vmin = float(finite_vals.min())
        vmax = float(finite_vals.max())

    return {
        "values": grid,
        "width": int(payload["width"]),
        "height": int(payload["height"]),
        "vmin": vmin,
        "vmax": vmax,
        "bbox": payload["bbox"],
    }


def _features_digest(*collections: dict) -> str:
    """Content digest of what the rasteriser reads: each feature's geometry,
    ``height_m`` and ``road_width_m`` (``city2stl/rasterize.py::rasterize_city_data``).
    Part of the raster cache key, so edited buildings never hit a stale entry."""
    import hashlib

    import orjson

    h = hashlib.blake2b(digest_size=16)
    for fc in collections:
        rows = []
        for feat in ((fc or {}).get("features") or []):
            props = feat.get("properties") or {}
            rows.append((feat.get("geometry"), props.get("height_m"),
                         props.get("road_width_m")))
        h.update(orjson.dumps(rows, default=str))
        h.update(b"|")
    return h.hexdigest()


_RASTER_POLYGON_LAYERS = ("towers", "churches", "fortifications")


def _task_raster_inputs(task) -> tuple[dict, dict, dict, str]:
    """(buildings, roads, waterways, digest) from a city fetch task's result.

    Mirrors the client's merge after a fetch (city-overlay.js::loadCityData): polygon
    features of towers/churches/fortifications join the buildings. Computed once per
    task and memoised on it, so repeated raster calls cost no hashing.
    """
    memo = getattr(task, "_raster_inputs", None)
    if memo is not None:
        return memo
    res = task.result or {}
    empty = {"type": "FeatureCollection", "features": []}
    buildings = res.get("buildings") or empty
    feats = list(buildings.get("features") or [])
    for key in _RASTER_POLYGON_LAYERS:
        for feat in ((res.get(key) or {}).get("features") or []):
            if ((feat.get("geometry") or {}).get("type")) in ("Polygon", "MultiPolygon"):
                feats.append(feat)
    buildings = {**buildings, "features": feats}
    roads = res.get("roads") or empty
    waterways = res.get("waterways") or empty
    memo = (buildings, roads, waterways, _features_digest(buildings, roads, waterways))
    task._raster_inputs = memo
    return memo


def _raster_wire_payload(result: dict) -> dict:
    """The city raster as sent to clients: ``values`` packed as ``values_b64``
    (little-endian float32, like the terrain layers) instead of a JSON list
    (docs/history/issues-resolved.md §0f)."""
    out = {k: v for k, v in result.items() if k != "values"}
    out["values_b64"] = b64_encode(np.asarray(result["values"], dtype=np.float32))
    return out


@router.get("/api/cities/google3d-available",
             responses={200: {"model": Google3dAvailable}})
async def google3d_available():
    """Check if Google 3D Tiles API key is configured."""
    from city2stl.height.providers.google_3d import get_api_key  # lazy: patched test_google_3d.py
    return JSONResponse(content={"available": get_api_key() is not None})


@router.post("/api/cities/enhance-heights",
             responses={200: {"model": EnhancedBuildings}, 400: _ERR, 500: _ERR})
async def enhance_heights(req: EnhanceHeightsRequest):
    """Enhance building heights using Google 3D photogrammetric tiles.

    Fetches a height raster from Google 3D Tiles, then samples it at
    each building centroid to replace default (10 m) heights with real
    photogrammetric measurements.
    """
    import numpy as np

    from city2stl.height.providers.google_3d import (  # lazy: patched test_google_3d.py
        Google3DProvider,
        get_api_key,
    )

    if not get_api_key():
        return error_response(
            "Google Maps API key not configured. "
            "Set GOOGLE_MAPS_API_KEY env var or add google_maps_api_key to config.json.",
            400,
        )

    diag_km, diag_err = validate_bbox_diagonal(
        req.north, req.south, req.east, req.west
    )
    if diag_err:
        return diag_err

    # Resolve buildings from OSM cache when not provided
    buildings = req.buildings
    if (not buildings or not buildings.get("features")):
        osm_data, osm_key = read_city_layers_any_tolerance(
            req.north, req.south, req.east, req.west)
        if osm_data and osm_data.get("buildings"):
            buildings = osm_data["buildings"]
            logger.debug(
                "Enhance heights: resolved buildings from OSM cache (%s)", osm_key[:8])
        else:
            return error_response("Buildings not found in cache — load city data first", 400)

    bbox = (req.north, req.south, req.east, req.west)
    dim = (req.dim, req.dim)

    try:
        # No external DEM: the provider takes the ground from the mesh itself.
        # The orthometric DEM this used to pass is tens of metres off the
        # tiles' ellipsoidal heights (the provider's own docstring warns of
        # the geoid separation) (audit 2026-10-05).
        provider = Google3DProvider()
        height_result = await run_sync(provider.fetch_heights, bbox, dim)

        valid_px = int(np.count_nonzero(~np.isnan(height_result.raster)))
        logger.info(
            f"Google 3D raster: {valid_px}/{height_result.raster.size} valid pixels "
            f"({valid_px / height_result.raster.size * 100:.1f}% coverage)"
        )

        # Enhance buildings
        result = enhance_buildings_with_raster(
            buildings,
            height_result.raster,
            bbox,
            confidence_raster=height_result.confidence,
            source_name="google3d",
        )

        return JSONResponse(content=result)

    except Exception as e:
        logger.error(f"Height enhancement error: {e}", exc_info=True)
        return error_response(f"Height enhancement failed: {str(e)}")


# ---------------------------------------------------------------------------
# Landmarks (F-LANDMARK §3-§5): list, survey sources, preview
# ---------------------------------------------------------------------------

@router.post("/api/cities/landmarks",
             responses={200: {"model": CityLandmarks}})
async def list_city_landmarks(req: LandmarksRequest):
    """Notable buildings in the posted buildings layer (``city2stl.landmarks.list_landmarks``),
    the nDSM survey sources covering them, and the region's stored overrides."""
    from city2stl.height.providers.survey import (
        available_for_bbox,  # lazy: startup city2stl.height.providers.survey
    )

    feats = (req.buildings or {}).get("features") or []
    items = await run_sync(list_landmarks, feats, req.tallest_n)
    sources = []
    if items:
        n = max(i["bbox"]["north"] for i in items)
        s = min(i["bbox"]["south"] for i in items)
        e = max(i["bbox"]["east"] for i in items)
        w = min(i["bbox"]["west"] for i in items)
        sources = available_for_bbox((n, s, e, w))
    overrides = lm_core.load_region_overrides(req.region) if req.region else {}
    return JSONResponse(content={"landmarks": items, "survey_sources": sources,
                                 "overrides": overrides,
                                 "ids_missing": bool(feats) and not any(
                                     (f.get("properties") or {}).get("osm_id") for f in feats)})


@router.get("/api/cities/survey-sources",
             responses={200: {"model": SurveySources}})
async def survey_sources(north: float, south: float, east: float, west: float):
    """Surveyed nDSM providers and whether each covers the bbox (no network)."""
    from city2stl.height.providers.survey import (
        available_for_bbox,  # lazy: startup city2stl.height.providers.survey
    )
    return JSONResponse(content={"sources": available_for_bbox((north, south, east, west))})


@router.post("/api/cities/landmarks/preview",
             responses={200: {"model": LandmarkPreview}, 400: _ERR, 500: _ERR})
async def preview_city_landmark(req: LandmarkPreviewRequest):
    """One landmark alone as the City Model would build it with ``override`` applied:
    ``{vertices, faces, size_mm, mm_per_m, report}`` (flat lists for three.js)."""

    try:
        out = await run_sync(lm_core.preview, req.buildings, req.osm_id, req.override)
    except LandmarkError as exc:
        return error_response(str(exc), 400)
    except Exception as exc:
        logger.error("Landmark preview failed: %s", exc, exc_info=True)
        return error_response(f"Landmark preview failed: {exc}")
    return JSONResponse(content=out)
