"""Borders, river lines and trails endpoints. Part of ``app.server.routers.terrain`` (split by endpoint group); the names are re-exported there."""

import asyncio
from typing import cast

import numpy as np
from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse

from app.api_models.terrain import BordersResponse, RiverLinesResponse, TrailsResponse
from app.server.config import (
    TEST_MODE,
)
from app.server.core.dem.river_lines import river_lines_payload
from app.server.core.inflight import dedupe
from app.server.core.responses import error_response
from app.server.core.storage.cache import make_cache_key, read_array_cache, write_array_cache
from app.server.core.validation import (
    BboxQueryParams,
    run_sync,
)
from app.server.core.validation import (
    b64_encode as _b64,
)
from app.server.core.validation import (
    parse_bbox_query as _parse_bbox_query,
)
from app.server.core.validation import (
    parse_bool as _parse_bool,
)
from app.server.core.validation import (
    parse_float as _parse_float,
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
from geo2stl.borders import borders_grid
from geo2stl.errors import Map2stlError
from geo2stl.geo import bbox_size_m
from geo2stl.projections import ProjectionType
from geo2stl.projections import (
    project_grid as _project_grid,
)
from geo2stl.projections import (
    projected_shape as _projected_shape,
)
from geo2stl.projections import (
    source_dim as _source_dim,
)
from geo2stl.projections import (
    source_shape as _source_shape,
)
from geo2stl.trails import (
    SKI_DIFFICULTY_CLASSES,
    TrailsUpstreamError,
)
from geo2stl.trails import (
    fetch_and_rasterize_trails as _fetch_and_rasterize_trails,
)

from ._common import _ERR, logger, router

_TRAILS_INFLIGHT: dict[str, "asyncio.Future"] = {}


# ---------------------------------------------------------------------------
# Trails — ski pistes and hiking paths
# ---------------------------------------------------------------------------

@router.get("/api/terrain/borders", tags=["terrain"],
             responses={200: {"model": BordersResponse}, 400: _ERR, 500: _ERR})
async def get_terrain_borders(
    request: Request,
    bbox: BboxQueryParams = Depends(_parse_bbox_query),
    dim: int | None = Query(None, description="Grid resolution (the longer side, like the DEM)"),
    projection: ProjectionType | None = Query(None, description="Map projection: 'none', 'cosine', 'mercator', ..."),
    clip_valid_region: bool | None = Query(None, description="Clip projection padding to valid data extent"),
    maintain_dimensions: bool | None = Query(None, description="Maintain output dimensions after projection"),
):
    """Country and state/province borders on a grid over the box, for the Edit map (view only).

    Grid codes: 0 none, 1 state/province line, 2 country border (``geo2stl/borders.py``,
    Natural Earth 10 m). The raw grid (``source_shape``, the plate-carree grid that
    projects to ``dim``) is cached per box and size; the projection is applied per
    request onto the DEM's exact grid, nearest-neighbour (the codes are classes).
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
    shape = _source_shape(dim, (north, south, east, west), projection, maintain_dimensions)

    def _compute() -> tuple[np.ndarray, dict]:
        if TEST_MODE:   # no Natural Earth download in tests: a cross of a country and a state line
            g = np.zeros(shape, dtype=np.uint8)
            g[shape[0] // 2, :] = 2
            g[:, shape[1] // 2] = 1
            return g, {"countries": 1, "states": 1}
        key = make_cache_key("borders", north, south, east, west, {"shape": list(shape), "v": 1})
        hit = read_array_cache("borders", key)
        if hit is not None and hit[0].get("grid") is not None:
            return hit[0]["grid"].astype(np.uint8), dict(hit[1].get("counts") or {})
        g, counts = borders_grid(north, south, east, west, shape)
        write_array_cache("borders", key, {"grid": g}, {"counts": counts})
        return g, counts

    def _payload() -> dict:
        grid, counts = _compute()
        grid = np.nan_to_num(_project_grid(
            grid.astype(np.float32), north, south, east, west, projection, clip_valid_region,
            categorical=True, maintain_dimensions=maintain_dimensions, target_dim=dim), nan=0.0)
        h, w = grid.shape
        return {
            "grid_values_b64": _b64(np.asarray(grid, dtype=np.float32)),
            "grid_dimensions": [h, w],
            "codes": {"state": 1, "country": 2},
            "counts": counts,
        }

    try:
        payload = await run_sync(_payload)   # read, project and encode off the event loop
    except Exception as e:  # noqa: BLE001 - offline or a bad archive: say so, don't 500 the page
        logger.warning("Borders unavailable: %s", e)
        return error_response(f"Borders unavailable: {e}")
    return JSONResponse(content=payload)


@router.get("/api/terrain/river-lines", tags=["terrain"],
             responses={200: {"model": RiverLinesResponse}, 400: _ERR, 500: _ERR})
async def get_terrain_river_lines(
    request: Request,
    bbox: BboxQueryParams = Depends(_parse_bbox_query),
    min_order: int | None = Query(None, description="Lowest Strahler order (the Rivers size control), 1-10"),
    view_north: float | None = Query(None, description="Visible area, north (defaults to the region)"),
    view_south: float | None = Query(None, description="Visible area, south"),
    view_east: float | None = Query(None, description="Visible area, east"),
    view_west: float | None = Query(None, description="Visible area, west"),
    width_px: int | None = Query(None, description="Screen pixels across the visible area"),
    height_px: int | None = Query(None, description="Screen pixels down the visible area"),
):
    """HydroRIVERS reaches as simplified polylines for the Edit map's river lines (view only).

    Work and encoding: ``app/server/core/dem/river_lines.py::river_lines_payload``.
    """

    params = request.query_params
    north, south, east, west = bbox.north, bbox.south, bbox.east, bbox.west
    err = _validate_bbox(north, south, east, west)
    if err:
        return err
    view_vals = [_parse_float(params, k, None) for k in ("view_north", "view_south", "view_east", "view_west")]
    view = tuple(view_vals) if all(v is not None for v in view_vals) else None
    try:
        payload = await run_sync(
            river_lines_payload, north, south, east, west,
            min_order=_parse_int(params, "min_order", 3), view=view,
            width_px=_parse_int(params, "width_px", 1000), height_px=_parse_int(params, "height_px", 1000))
    except Exception as e:  # noqa: BLE001 - offline or a bad archive: say so, don't 500 the page
        logger.warning("River lines unavailable: %s", e)
        return error_response(f"River lines unavailable: {e}")
    return JSONResponse(content=payload)


#: Largest region (bbox diagonal) trails are fetched for; see get_terrain_trails.
TRAILS_MAX_DIAG_KM = 300.0


@router.get("/api/terrain/trails", tags=["terrain"],
             responses={200: {"model": TrailsResponse}, 400: _ERR, 500: _ERR})
async def get_terrain_trails(
    request: Request,
    bbox: BboxQueryParams = Depends(_parse_bbox_query),
    dim: int | None = Query(
        None, description="Output grid resolution (pixels per side)"),
    relief_m: float | None = Query(
        None, description="Signed trail relief in metres (negative engraves, default -2.0)"),
    width_m: float | None = Query(
        None, description="Rendered trail width in metres (default 8, floored at 2 px)"),
    source: str | None = Query(
        None, description="Trail source: 'osm', 'usfs', or 'all' (default)"),
    categories: str | None = Query(
        None, description="Comma-separated categories to fetch: 'ski', 'hiking'"),
    projection: ProjectionType | None = Query(
        None, description="Map projection: 'none', 'cosine', 'mercator', 'equidistant', 'lambert', 'sinusoidal', 'miller', 'gall', 'laea' (Lambert azimuthal equal-area), 'lcc' (Lambert conformal conic)"),
    clip_valid_region: bool | None = Query(
        None, description="Clip projection padding to valid data extent (recommended)."),
    maintain_dimensions: bool | None = Query(
        None, description="Maintain output dimensions after projection"),
):
    """
    Fetch ski and hiking trails and rasterize each category to its own relief grid.

    Both categories come back in one response even when the client is showing only
    one of them, so toggling ski/hiking in the UI is a repaint rather than a second
    Overpass round trip.

    Query parameters:
        north, south, east, west: bounding box
        dim:        output grid resolution (pixels per side, default 600)
        relief_m:   signed relief in metres; negative engraves (default -2.0)
        width_m:    rendered trail width in metres (default 8.0)
        source:     'osm' (global, both categories), 'usfs' (US hiking only),
                    or 'all' (default, union of both)
        categories: comma-separated subset of 'ski,hiking' to fetch
    """
    params = request.query_params

    north, south, east, west = bbox.north, bbox.south, bbox.east, bbox.west
    dim = _parse_int(params, "dim", 600)
    relief_m = _parse_float(params, "relief_m", -2.0)
    width_m = _parse_float(params, "width_m", 8.0)
    width_m = max(1.0, min(500.0, width_m))

    source = params.get("source", "all")
    if source not in ("osm", "usfs", "all"):
        source = "all"

    raw_categories = params.get("categories", "ski,hiking")
    categories = tuple(
        c for c in (p.strip() for p in raw_categories.split(","))
        if c in ("ski", "hiking")
    ) or ("ski", "hiking")

    projection = cast(ProjectionType, params.get("projection", "none"))
    clip_valid_region = _parse_bool(params, "clip_valid_region", True)
    maintain_dimensions = _parse_bool(params, "maintain_dimensions", False)

    err = _validate_bbox(north, south, east, west) or _validate_dim(dim)
    if err:
        return err

    logger.debug(f"GET /api/terrain/trails bbox=({north},{south},{east},{west}) "
                 f"dim={dim} source={source} categories={categories}")
    # Rasterised at source_dim, projected onto the DEM's exact grid (dim = the
    # longest side after projection).
    sdim = _source_dim(dim, (north, south, east, west), projection, maintain_dimensions)
    out_dims = list(_projected_shape(
        (north, south, east, west), projection, dim, maintain_dimensions))

    w_m, h_m = bbox_size_m({"north": north, "south": south, "east": east, "west": west})
    diag_km = float(np.hypot(w_m, h_m)) / 1000.0
    if diag_km > TRAILS_MAX_DIAG_KM and not TEST_MODE:
        # A trail is metres wide, far under a pixel of such a box, and Overpass
        # splits the query: Colombia (2,800 km across) became ~2,000 sub-queries
        # that held a worker for over 10 minutes (2026-10-03 perf audit).
        return JSONResponse(content={
            "ski_grid_values_b64": None, "hiking_grid_values_b64": None,
            "ski_area_grid_values_b64": None, "hiking_area_grid_values_b64": None,
            "ski_difficulty_grid_values_b64": None,
            "difficulty_classes": list(SKI_DIFFICULTY_CLASSES),
            "grid_dimensions": out_dims, "ski_count": 0, "hiking_count": 0,
            "feature_count": 0, "sources": [], "source": source, "relief_m": relief_m,
            "skipped": "too_large",
            "error": (f"Trails are skipped for regions over {TRAILS_MAX_DIAG_KM:.0f} km across "
                      f"(this one is {diag_km:,.0f} km): a trail is far thinner than a pixel."),
        })

    def _project_many(*grids, categorical=False):
        """Project every grid onto the DEM's exact grid ('none' only resamples).

        ``categorical`` switches the resampler to nearest-neighbour, which the
        difficulty grid needs: its values are class indices, and interpolating
        between "easy" and "expert" would invent a grade that is neither.
        """
        out = []
        for grid in grids:
            g = _project_grid(
                grid, north, south, east, west, projection, clip_valid_region,
                categorical=categorical, maintain_dimensions=maintain_dimensions,
                target_dim=dim)
            # Projection pads with NaN; here 0 is the "no trail" value.
            out.append(np.nan_to_num(g, nan=0.0))
        return out

    # Cache key covers every parameter that changes the rasterized output.
    # Projection is deliberately excluded and re-applied per request, matching the
    # hydrology endpoint: switching projection must not force a refetch. Categories
    # are excluded too — both grids are always computed, so an entry written for
    # one category request serves the other as well.
    cache_extra = {"dim": sdim, "src": source, "rel": relief_m, "wid": width_m}
    cache_key = make_cache_key("trails", north, south, east, west, cache_extra)
    cached = read_array_cache("trails", cache_key)
    if cached is not None:
        arrs, meta = cached
        # Every grid must be present. The area masks and the difficulty grid were
        # each added after the first entries were written, and an entry missing
        # one is served as a miss rather than backfilled with zeros: an all-zero
        # difficulty grid is indistinguishable from a resort whose pistes carry
        # no grades, so the degradation would be a silent wrong answer. The cost
        # is one refetch per stale entry.
        ski = arrs.get("ski_grid")
        hiking = arrs.get("hiking_grid")
        ski_area = arrs.get("ski_area_grid")
        hiking_area = arrs.get("hiking_area_grid")
        ski_difficulty = arrs.get("ski_difficulty_grid")
        if all(a is not None for a in
               (ski, hiking, ski_area, hiking_area, ski_difficulty)):
            ski, hiking, ski_area, hiking_area = _project_many(
                ski, hiking, ski_area, hiking_area)
            ski_difficulty, = _project_many(ski_difficulty, categorical=True)
            h, w = ski.shape
            logger.info("Trails cache hit: %s (%dx%d)", cache_key[:8], w, h)
            ski_count = int(meta.get("ski_count", 0))
            hiking_count = int(meta.get("hiking_count", 0))
            return JSONResponse(content={
                "ski_grid_values_b64": _b64(ski),
                "hiking_grid_values_b64": _b64(hiking),
                "ski_area_grid_values_b64": _b64(ski_area),
                "hiking_area_grid_values_b64": _b64(hiking_area),
                "ski_difficulty_grid_values_b64": _b64(ski_difficulty),
                "difficulty_classes": list(SKI_DIFFICULTY_CLASSES),
                "grid_dimensions": [h, w],
                "ski_count": ski_count,
                "hiking_count": hiking_count,
                "feature_count": ski_count + hiking_count,
                "sources": meta.get("sources", []),
                "source": source,
                "relief_m": relief_m,
            })

    if TEST_MODE:
        ski = np.zeros((dim, dim), dtype=np.float32)
        hiking = np.zeros((dim, dim), dtype=np.float32)
        ski[dim // 3, :] = relief_m
        hiking[:, dim // 3] = relief_m
        ski_area = np.zeros((dim, dim), dtype=np.float32)
        hiking_area = np.zeros((dim, dim), dtype=np.float32)
        ski_difficulty = np.zeros((dim, dim), dtype=np.uint8)
        ski_difficulty[dim // 3, :] = 3          # one "intermediate" run
        ski, hiking, ski_area, hiking_area = _project_many(
            ski, hiking, ski_area, hiking_area)
        ski_difficulty, = _project_many(ski_difficulty, categorical=True)
        h, w = ski.shape
        return JSONResponse(content={
            "ski_grid_values_b64": _b64(ski),
            "hiking_grid_values_b64": _b64(hiking),
            "ski_area_grid_values_b64": _b64(ski_area),
            "hiking_area_grid_values_b64": _b64(hiking_area),
            "ski_difficulty_grid_values_b64": _b64(ski_difficulty),
            "difficulty_classes": list(SKI_DIFFICULTY_CLASSES),
            "grid_dimensions": [h, w],
            "ski_count": 1,
            "hiking_count": 1,
            "feature_count": 2,
            "sources": ["osm"],
            "source": source,
            "relief_m": relief_m,
        })

    # In-flight dedupe: Overpass trail queries are slow, and the layer can be asked
    # for by the load button and the layer auto-load at the same moment.
    async def _compute() -> dict:
        try:
            result = await run_sync(
                _fetch_and_rasterize_trails,
                north, south, east, west, sdim,
                relief_m, width_m, source, categories)

            if result is None:
                payload = {
                    "ski_grid_values_b64": None,
                    "hiking_grid_values_b64": None,
                    "ski_area_grid_values_b64": None,
                    "hiking_area_grid_values_b64": None,
                    "ski_difficulty_grid_values_b64": None,
                    "difficulty_classes": list(SKI_DIFFICULTY_CLASSES),
                    "grid_dimensions": out_dims,
                    "ski_count": 0,
                    "hiking_count": 0,
                    "feature_count": 0,
                    "sources": [],
                    "source": source,
                    "relief_m": relief_m,
                    "error": "No trails found in region",
                }
                return payload

            # Cache the RAW (unprojected) grids; projection is applied fresh below and
            # on every later cache hit.
            write_array_cache(
                "trails", cache_key,
                {"ski_grid": result["ski_grid"], "hiking_grid": result["hiking_grid"],
                 "ski_area_grid": result["ski_area_grid"],
                 "hiking_area_grid": result["hiking_area_grid"],
                 "ski_difficulty_grid": result["ski_difficulty_grid"]},
                {"ski_count": int(result["ski_count"]),
                 "hiking_count": int(result["hiking_count"]),
                 "sources": result.get("sources", [])},
            )

            ski, hiking, ski_area, hiking_area = _project_many(
                result["ski_grid"], result["hiking_grid"],
                result["ski_area_grid"], result["hiking_area_grid"])
            ski_difficulty, = _project_many(
                result["ski_difficulty_grid"], categorical=True)
            h, w = ski.shape

            payload = {
                "ski_grid_values_b64": _b64(ski),
                "hiking_grid_values_b64": _b64(hiking),
                "ski_area_grid_values_b64": _b64(ski_area),
                "hiking_area_grid_values_b64": _b64(hiking_area),
                # Encoded as float32 like every other grid so the client reuses one
                # decoder; the values are small integers, so the cast is exact.
                "ski_difficulty_grid_values_b64": _b64(ski_difficulty),
                "difficulty_classes": list(SKI_DIFFICULTY_CLASSES),
                "grid_dimensions": [h, w],
                "ski_count": result["ski_count"],
                "hiking_count": result["hiking_count"],
                "feature_count": result["feature_count"],
                "sources": result.get("sources", []),
                "source": source,
                "relief_m": relief_m,
            }
            return payload

        except TrailsUpstreamError as e:
            # Nothing is cached: an outage must not be remembered as an answer. The
            # payload is shaped like the empty one so the client decodes it the same
            # way, but the message says the source could not be reached rather than
            # that the region has no trails - the client shows it verbatim.
            logger.warning(f"Trails upstream unavailable: {e}")
            payload = {
                "ski_grid_values_b64": None,
                "hiking_grid_values_b64": None,
                "ski_area_grid_values_b64": None,
                "hiking_area_grid_values_b64": None,
                "ski_difficulty_grid_values_b64": None,
                "difficulty_classes": list(SKI_DIFFICULTY_CLASSES),
                "grid_dimensions": out_dims,
                "ski_count": 0,
                "hiking_count": 0,
                "feature_count": 0,
                "sources": [],
                "source": source,
                "relief_m": relief_m,
                "upstream_error": True,
                "error": f"Trail data source unreachable - {e}",
            }
            return payload

    if cache_key in _TRAILS_INFLIGHT:
        logger.info("Trails in-flight join: %s", cache_key[:8])
    try:
        payload = await dedupe(_TRAILS_INFLIGHT, cache_key, _compute)
    except Map2stlError:   # a domain error answers with its own status (core/errors.py)
        raise
    except Exception as e:  # noqa: BLE001 reason: route boundary: an unforeseen fault answers 500 (domain errors keep their status)
        logger.error(f"Error in get_terrain_trails: {e}", exc_info=True)
        return error_response("Trails fetch failed")
    return JSONResponse(content=payload)
