"""Hydrology endpoints. Part of ``app.server.routers.terrain`` (split by endpoint group); the names are re-exported there."""

import asyncio
from typing import cast

import numpy as np
from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse

from app.server.config import (
    TEST_MODE,
)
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
from geo2stl.cache import json_cache_key, read_json_cache, write_json_cache
from geo2stl.errors import Map2stlError
from geo2stl.hydrology import (
    fetch_and_rasterize_hydrology as _fetch_and_rasterize_hydrology,
)
from geo2stl.hydrology import order_depth_grid, union_water_surface, water_surface_mask
from geo2stl.perf import perf_step
from geo2stl.projections import (
    ProjectionType,
    shared_covers,
    shared_source_dim,
    shared_source_shape,
)
from geo2stl.projections import (
    fit_grid as _fit_grid,
)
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
from geo2stl.water_layers import (
    RIVER_CARVE_VERSION,
    RIVER_FETCH,
    ocean_mask,
    pool_river_stack,
    river_carve,
    river_carve_layers,
    river_order_grid,
)

from ._common import _layer_source_dim, logger, router

# In-flight request dedupe registry (see app.server.core.inflight.dedupe):
_HYDRO_INFLIGHT: dict[str, "asyncio.Future"] = {}


# ---------------------------------------------------------------------------
# Hydrology endpoints
# ---------------------------------------------------------------------------

HYDRO_ORDERS_VERSION = 2   # 2: HydroRIVERS v2 data, merged tier at coarse pixels (2026-12-23); bump when the order grid or water mask changes
HYDRO_ORDER_BASE = 3       # fetch at least orders >= 3 so 3..9 reuse one raster
WATER_CODE = 100           # open water in the order grid sent to the client


def _hydrorivers_layers(north, south, east, west, dim, width_factor, min_order,
                        water_dim=None):
    """(order grid uint8, water bool | None, reach counts per order) for HydroRIVERS.

    ``water_dim`` is the ESA sampling size for the open-water union
    (``geo2stl.hydrology.water_surface_mask`` ``fetch_dim``).

    Cached without min order, depth or exponent - those are lookups on the order
    grid (geo2stl.hydrology.order_depth_grid) - so stepping the min order
    reuses one raster. The cached base covers orders >= min(min_order,
    HYDRO_ORDER_BASE); a lower min order needs (and caches) a finer base.
    """
    from geo2stl.hydrology import (  # lazy: patched test_vector_rivers.py
        fetch_hydrorivers,
        grid_pixel_m,
        rasterize_hydrorivers_orders,
        water_surface_mask,
    )

    def key(base):
        return make_cache_key("hydro_orders", north, south, east, west,
                              {"dim": dim, "wf": width_factor, "base": base,
                               "v": HYDRO_ORDERS_VERSION})

    for base in range(min_order, 0, -1):
        hit = read_array_cache("hydro_orders", key(base))
        if hit is not None:
            arrs, meta = hit
            water = arrs.get("water")
            return (arrs["orders"], None if water is None or not water.any() else water.astype(bool),
                    {int(k): v for k, v in meta.get("counts", {}).items()})
    base = min(min_order, HYDRO_ORDER_BASE)
    gdf = fetch_hydrorivers(north, south, east, west, min_order=base,
                            px_m=grid_pixel_m(north, south, east, west, dim))
    if gdf is None or len(gdf) == 0:
        orders, counts = np.zeros((dim, dim), np.uint8), {}
    else:
        orders = rasterize_hydrorivers_orders(gdf, north, south, east, west, dim, width_factor)
        vc = gdf["ORD_STRA"].clip(lower=1, upper=10).astype(int).value_counts()
        counts = {int(k): int(v) for k, v in vc.items()}
    water = water_surface_mask(north, south, east, west, orders.shape, fetch_dim=water_dim)
    write_array_cache("hydro_orders", key(base),
                      {"orders": orders,
                       "water": (water if water is not None else np.zeros_like(orders, bool)).astype(np.uint8)},
                      {"counts": {str(k): v for k, v in counts.items()}})
    return orders, water, counts


def _hydrorivers_payload(north, south, east, west, dim, depression_m, min_order,
                         order_exponent, width_factor, projection, clip_valid_region,
                         maintain_dimensions):
    """The HydroRIVERS hydrology response: depression grid (rivers united with the
    open water) and the Strahler-order grid for the colour-by-order view.

    Rasterised at source_dim and projected onto the DEM's exact grid (``dim`` is
    the longest side after projection)."""

    sdim = _source_dim(dim, (north, south, east, west), projection, maintain_dimensions)
    orders, water, counts = _hydrorivers_layers(
        north, south, east, west, sdim, width_factor, min_order,
        _layer_source_dim(dim, (north, south, east, west), projection, maintain_dimensions))
    depth = order_depth_grid(orders, depression_m, order_exponent, min_order)
    shown = np.where(orders >= min_order, orders, 0).astype(np.float32)
    if water is not None:
        depth = union_water_surface(depth, water, depression_m)
        shown[(shown == 0) & water] = WATER_CODE
    features = sum(v for k, v in counts.items() if k >= min_order)
    depth = np.nan_to_num(_project_grid(
        depth, north, south, east, west, projection, clip_valid_region,
        categorical=False, maintain_dimensions=maintain_dimensions,
        target_dim=dim), nan=0.0)
    shown = np.nan_to_num(_project_grid(
        shown, north, south, east, west, projection, clip_valid_region,
        categorical=True, maintain_dimensions=maintain_dimensions,
        target_dim=dim), nan=0.0)
    h, w = depth.shape
    return {
        "river_grid_values_b64": _b64(depth.astype(np.float32)),
        "river_grid_dimensions": [h, w],
        "order_grid_b64": _b64(shown.astype(np.float32)),
        "order_water_code": WATER_CODE,
        "order_counts": {str(k): v for k, v in sorted(counts.items()) if k >= min_order},
        "feature_count": int(features),
        "water_surface": water is not None,
        "source": "hydrorivers",
        "depression_m": depression_m,
    }


def _river_print_payload(north, south, east, west, dim, dem_source, river_source,
                         min_order, width_scale, depth_scale, projection,
                         clip_valid_region, maintain_dimensions):
    """Hydrology preview = what prints: the composite's river carve.

    Same steps as ``composite.compute_composite_dem`` for a river layer: the base
    DEM on the shared grid (``geo2stl.dem.shared_base_grid``; ``dim`` is the
    longest side after projection), the reaches snapped onto it, carved per
    discharge once for every projection (``geo2stl.water_layers.river_carve_layers``,
    cached per order), the stack pooled to the projection's source_shape
    (``pool_river_stack``) while the DEM is fitted to it, zeroed on the open sea,
    projected categorically. Adds the Strahler-order grid
    and the open water for the colour-by-order view.
    """
    from geo2stl.dem import (  # lazy: patched test_copernicus_aws.py
        fetch_layer_data,
        is_shared_base_source,
        shared_base_grid,
    )

    bbox = (north, south, east, west)
    sdim = _source_dim(dim, bbox, projection, maintain_dimensions)
    sshape = _source_shape(dim, bbox, projection, maintain_dimensions)
    options = {"min_order": min_order, "width_scale": width_scale}
    if is_shared_base_source(dem_source) and shared_covers(
            shared_source_shape(dim, bbox, maintain_dimensions), sshape):
        # The composite's path: DEM and carve on the projection-independent shared
        # grid (same key, so the two requests share one carve), pooled per projection.
        shared = shared_base_grid(dem_source, north, south, east, west, dim, {},
                                  maintain_dimensions)
        base_raw = np.asarray(_fit_grid(shared, sshape), dtype=np.float64)
        orders, stack = river_carve_layers(
            river_source, RIVER_FETCH[river_source], north, south, east, west,
            shared_source_dim(dim, bbox, maintain_dimensions), options, shared)
        stack = pool_river_stack(stack, sshape)
    else:
        base_raw = _fit_grid(
            np.asarray(fetch_layer_data(dem_source, north, south, east, west, sdim, {}),
                       dtype=np.float64), sshape)
        orders, stack = river_carve_layers(river_source, RIVER_FETCH[river_source], north,
                                           south, east, west, sdim, options, base_raw)
    if len(orders):
        carve = river_carve(orders, stack, min_order, depth_scale)
        shown = river_order_grid(orders, stack, min_order).astype(np.float32)
    else:
        carve = np.zeros(base_raw.shape, dtype=np.float64)
        shown = np.zeros(base_raw.shape, dtype=np.float32)
    water = water_surface_mask(
        north, south, east, west, base_raw.shape,
        fetch_dim=_layer_source_dim(dim, bbox, projection, maintain_dimensions))
    terrain = base_raw
    water_f = (water.astype(np.float32) if water is not None
               else np.zeros(base_raw.shape, dtype=np.float32))
    # The composite's order: project each grid (rivers categorically, the
    # terrain continuously) onto the exact output grid, then mask the sea on
    # the projected terrain.
    def proj(a, categorical):
        return np.nan_to_num(_project_grid(
            a, north, south, east, west, projection, clip_valid_region,
            categorical=categorical, maintain_dimensions=maintain_dimensions,
            target_dim=dim), nan=0.0)
    carve, shown, water_f = proj(carve, True), proj(shown, True), proj(water_f, True)
    terrain = _project_grid(base_raw, north, south, east, west, projection,
                            clip_valid_region, categorical=False,
                            maintain_dimensions=maintain_dimensions, target_dim=dim)
    sea = ocean_mask(np.nan_to_num(terrain, nan=1.0))
    carve[sea] = 0.0
    shown[sea] = 0.0
    deepest = float(carve.min()) if carve.size and carve.min() < 0 else -1.0
    if water is not None:
        wet = water_f > 0.5
        shown[(shown == 0) & wet] = WATER_CODE
        carve = np.where(wet & (carve == 0), deepest, carve)
    present = sorted({int(o) for o in np.unique(shown) if 0 < o < WATER_CODE})
    h, w = carve.shape
    return {
        "river_grid_values_b64": _b64(carve.astype(np.float32)),
        "river_grid_dimensions": [h, w],
        "order_grid_b64": _b64(shown.astype(np.float32)),
        "order_water_code": WATER_CODE,
        "order_counts": {str(o): int(np.count_nonzero(shown == o)) for o in present},
        "order_counts_unit": "px",
        "feature_count": int(np.count_nonzero((shown > 0) & (shown < WATER_CODE))),
        "water_surface": water is not None,
        "model": "print",
        "source": river_source,
        "depression_m": deepest,
    }


def _print_payload_complete(payload: dict) -> bool:
    """Whether a rivers preview may be cached: it has the open water and a river.

    A payload built while a source was down (Earth Engine, the local sea store,
    HydroRIVERS) has no water surface or no reach; cached, it froze a hollow sea
    with no rivers on Europa for good (2026-10-14). Such a payload is served but
    rebuilt next time; a box that truly has no river only costs that rebuild.
    """
    return bool(payload.get("water_surface")) and int(payload.get("feature_count") or 0) > 0


@router.get("/api/terrain/hydrology", tags=["terrain"])
async def get_terrain_hydrology(
    request: Request,
    bbox: BboxQueryParams = Depends(_parse_bbox_query),
    dim: int | None = Query(
        None, description="Output grid resolution (pixels per side)"),
    depression_m: float | None = Query(
        None, description="Max river depression in metres (negative, default -5.0)"),
    source: str | None = Query(
        None, description="River data source: 'natural_earth' or 'hydrorivers'"),
    scale_m: int | None = Query(
        None, description="Natural Earth dataset tier: 10 (finest), 50, or 110"),
    min_order: int | None = Query(
        None, description="HydroRIVERS minimum Strahler order 1-9 (1=all, 9=major only)"),
    order_exponent: float | None = Query(
        None, description="HydroRIVERS depression scaling exponent"),
    width_factor: float | None = Query(
        None, description="HydroRIVERS line width multiplier (default 1.0; higher = thicker rivers)"),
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
    Fetch river hydrology and rasterize as an elevation depression grid.

    Query parameters:
        north, south, east, west: bounding box
        dim:            output grid resolution (pixels per side, default 600)
        depression_m:   max river depression in metres, negative (default -5.0)
        source:         'natural_earth' (default, global, coarse) or
                        'hydrorivers'   (HydroRIVERS ~500 m detail, downloaded on first use)

    natural_earth-only:
        scale_m:        Natural Earth dataset tier — 10, 50, or 110 (default 10 = finest)

    hydrorivers-only:
        min_order:      minimum Strahler order to include, 1–9 (default 3; 1=all streams,
                        5=major rivers only, 9=Amazon/Nile/Congo only)
        order_exponent: how steeply depression scales with order (default 1.5)
    """
    params = request.query_params

    north, south, east, west = bbox.north, bbox.south, bbox.east, bbox.west
    dim = _parse_int(params, "dim", 600)
    depression_m = _parse_float(params, "depression_m", -5.0)
    source = params.get("source", "natural_earth")
    if source not in ("natural_earth", "hydrorivers"):
        source = "natural_earth"

    # natural_earth params
    scale_m = _parse_int(params, "scale_m", 10)
    if scale_m not in (10, 50, 110):
        scale_m = 10

    # hydrorivers params
    min_order = _parse_int(params, "min_order", 3)
    min_order = max(1, min(9, min_order))
    order_exponent = _parse_float(params, "order_exponent", 1.5)
    width_factor = _parse_float(params, "width_factor", 1.0)
    width_factor = max(0.1, min(20.0, width_factor))

    projection = cast(ProjectionType, params.get("projection", "none"))
    clip_valid_region = _parse_bool(params, "clip_valid_region", True)
    maintain_dimensions = _parse_bool(params, "maintain_dimensions", False)

    err = _validate_bbox(north, south, east, west) or _validate_dim(dim)
    if err:
        return err

    logger.debug(f"GET /api/terrain/hydrology bbox=({north},{south},{east},{west}) "
                 f"dim={dim} source={source} depression={depression_m}")

    dem_source = params.get("dem_source")
    if dem_source and not TEST_MODE:
        # Preview = print: the composite's own river carve on the base DEM.
        river_source = "hydrorivers" if source == "hydrorivers" else "natural_earth_rivers"
        width_scale = _parse_float(params, "width_scale", 1.0)
        depth_scale = _parse_float(params, "depth_scale", 1.0)
        key = (f"print:{north}:{south}:{east}:{west}:{dim}:{dem_source}:{river_source}:"
               f"{min_order}:{width_scale}:{depth_scale}:{projection}:{clip_valid_region}:"
               f"{maintain_dimensions}")

        def _cached_print() -> dict:
            # The finished preview is cached too, not only the river carve inside
            # it: a repeat open still re-fetched the DEM and water mask and
            # rebuilt the payload (~3 s for Colombia_2).
            # v3: carve on the shared grid, pooled per projection (2026-10-14);
            # v2: dim is the longest side after projection (2026-10-13)
            ck = json_cache_key("hydrology", "print", 3, RIVER_CARVE_VERSION, key)
            hit = read_json_cache("hydrology", ck)
            if hit is not None and _print_payload_complete(hit):
                return hit
            with perf_step("rivers_preview", key=ck):
                payload = _river_print_payload(
                    north, south, east, west, dim, dem_source, river_source, min_order,
                    width_scale, depth_scale, projection, clip_valid_region,
                    maintain_dimensions)
            if _print_payload_complete(payload):
                write_json_cache("hydrology", ck, payload)
            return payload

        async def _compute_print() -> dict:
            return await run_sync(_cached_print)
        try:
            payload = await dedupe(_HYDRO_INFLIGHT, key, _compute_print)
        except Map2stlError:   # a domain error answers with its own status (core/errors.py)
            raise
        except Exception as e:  # noqa: BLE001 reason: route boundary: an unforeseen fault answers 500 (domain errors keep their status)
            logger.error(f"Error in get_terrain_hydrology: {e}", exc_info=True)
            return error_response("Hydrology fetch failed")
        return JSONResponse(content=payload)

    if source == "hydrorivers" and not TEST_MODE:
        inflight_key = f"orders:{north}:{south}:{east}:{west}:{dim}:{width_factor}:{min_order}"

        async def _compute_orders() -> dict:
            return await run_sync(
                _hydrorivers_payload, north, south, east, west, dim, depression_m,
                min_order, order_exponent, width_factor, projection, clip_valid_region,
                maintain_dimensions)
        try:
            payload = await dedupe(_HYDRO_INFLIGHT, inflight_key + f":{depression_m}:"
                                   f"{order_exponent}:{projection}:{clip_valid_region}:"
                                   f"{maintain_dimensions}", _compute_orders)
        except Map2stlError:   # a domain error answers with its own status (core/errors.py)
            raise
        except Exception as e:  # noqa: BLE001 reason: route boundary: an unforeseen fault answers 500 (domain errors keep their status)
            logger.error(f"Error in get_terrain_hydrology: {e}", exc_info=True)
            return error_response("Hydrology fetch failed")
        return JSONResponse(content=payload)

    # Cache key covers every parameter that affects the rasterized output.
    # Cache key does NOT include projection/clip_valid_region/maintain_dimensions —
    # raw (unprojected) data is cached once per bbox; projection is (re-)applied
    # on every request, including cache hits, so switching projection or
    # maintain_dimensions for an already-cached bbox reflects the new setting
    # instead of silently returning whichever projection was baked in first.
    # Rasterised at source_dim, projected onto the DEM's exact grid below.
    sdim = _source_dim(dim, (north, south, east, west), projection, maintain_dimensions)
    cache_extra = {
        "dim": sdim, "src": source, "dep": depression_m,
        "scl": scale_m, "mo": min_order, "oe": order_exponent,
        "wf": width_factor,
        "ws": 1,   # rivers united with the open water surface (sea, lakes), 2026-09-30
    }
    cache_key = make_cache_key(
        "hydrology", north, south, east, west, cache_extra)
    def _river_payload(river_grid: np.ndarray, feature_count: int, src: str) -> dict:
        # Project onto the DEM's exact grid. NaN fill (from projection) becomes
        # 0 (= no river) so JSON serialisation produces 0.0 instead of null.
        river_grid = np.nan_to_num(_project_grid(
            river_grid, north, south, east, west, projection, clip_valid_region,
            categorical=False, maintain_dimensions=maintain_dimensions,
            target_dim=dim), nan=0.0)
        h, w = river_grid.shape
        return {
            "river_grid_values_b64": _b64(river_grid),
            "river_grid_dimensions": [h, w],
            "feature_count": int(feature_count),
            "source": src,
            "depression_m": depression_m,
        }

    def _river_from_cache() -> dict | None:
        hit = read_array_cache("hydrology", cache_key)
        if hit is None or hit[0].get("river_grid") is None:
            return None
        arrs, meta = hit
        payload = _river_payload(arrs["river_grid"], meta.get("feature_count", 0),
                                 meta.get("source", source))
        logger.info("Hydrology cache hit: %s (%dx%d)", cache_key[:8],
                    *payload["river_grid_dimensions"][::-1])
        return payload

    _hit = await run_sync(_river_from_cache)   # off the event loop
    if _hit is not None:
        return JSONResponse(content=_hit)

    if TEST_MODE:
        h, w = dim, dim
        river_arr = np.zeros((h, w), dtype=np.float32)
        river_arr[h//4:h//3, w//4:3*w//4] = depression_m
        # Apply projection even in TEST_MODE
        river_arr = np.nan_to_num(_project_grid(
            river_arr, north, south, east, west,
            projection, clip_valid_region, categorical=False,
            maintain_dimensions=maintain_dimensions, target_dim=dim), nan=0.0)
        h, w = river_arr.shape
        return JSONResponse(content={
            "river_grid_values_b64": _b64(river_arr),
            "river_grid_dimensions": [h, w],
            "feature_count": 5,
            "source": source,
            "depression_m": depression_m,
        })

    # In-flight dedupe: if an identical request is already running, await its result
    # instead of starting a duplicate ~150-second pipeline.
    async def _compute() -> dict:
        result = await run_sync(
            _fetch_and_rasterize_hydrology,
            north, south, east, west, sdim,
            scale_m, depression_m,
            source, min_order, order_exponent, width_factor)

        if result is None:
            payload = {
                "river_grid_values": [],
                "river_grid_dimensions": list(_projected_shape(
                    (north, south, east, west), projection, dim, maintain_dimensions)),
                "feature_count": 0,
                "source": source,
                "depression_m": depression_m,
                "error": "No rivers found in region",
            }
            return payload

        # Cache the RAW (unprojected) river grid — projection is applied fresh
        # below (and on every future cache hit above), never baked into the
        # cached value. See the cache-hit path's comment for why.
        def _store() -> dict:
            write_array_cache(
                "hydrology", cache_key,
                {"river_grid": result["river_grid"]},
                {"feature_count": int(result["feature_count"]),
                 "source": result.get("source", source)},
            )
            return _river_payload(result["river_grid"], result["feature_count"],
                                  result.get("source", source))

        # a missing return here once answered `null` to every cache miss (2026-09-30)
        return await run_sync(_store)

    if cache_key in _HYDRO_INFLIGHT:
        logger.info("Hydrology in-flight join: %s", cache_key[:8])
    try:
        payload = await dedupe(_HYDRO_INFLIGHT, cache_key, _compute)
    except Map2stlError:   # a domain error answers with its own status (core/errors.py)
        raise
    except Exception as e:  # noqa: BLE001 reason: route boundary: an unforeseen fault answers 500 (domain errors keep their status)
        logger.error(f"Error in get_terrain_hydrology: {e}", exc_info=True)
        return error_response("Hydrology fetch failed")
    return JSONResponse(content=payload)

