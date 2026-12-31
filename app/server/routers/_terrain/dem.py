"""The DEM endpoint. Part of ``app.server.routers.terrain`` (split by endpoint group); the names are re-exported there."""


from typing import cast

import numpy as np
from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse

from app.api_models.terrain import DemResponse
from app.server.config import (
    TEST_MODE,
)
from app.server.core.dem.dem_cache import default_source, dem_cache_key
from app.server.core.dem.dem_store import dem_store
from app.server.core.responses import error_response
from app.server.core.storage.cache import read_array_cache, write_array_cache
from app.server.core.validation import (
    BboxQueryParams,
    bbox_from_params,
    merged_params,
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
from app.server.schemas import DemRequest
from geo2stl import net
from geo2stl.dem import (
    copernicus_fallback_note,
    dem_sampling,
    regional_dem_source,
)
from geo2stl.dem import (
    fetch_dem as _fetch_dem,
)
from geo2stl.dem import (
    make_dem_payload as _make_dem_payload,
)
from geo2stl.dem_registry import DEM_SOURCES, UnknownDemSource, get_dem_source
from geo2stl.errors import Map2stlError
from geo2stl.opentopo import OPENTOPO_DATASETS, bbox_area_km2, dataset_for_area
from geo2stl.projections import ProjectionType
from geo2stl.projections import (
    fit_grid as _fit_grid,
)
from geo2stl.projections import (
    project_grid as _project_grid,
)
from geo2stl.projections import (
    source_dim as _source_dim,
)
from geo2stl.projections import (
    source_shape as _source_shape,
)
from geo2stl.sat2stl import (
    fetch_sat_overlay as _fetch_sat_overlay,
)

from ._common import _ERR, _dem_empty_warning, logger, router

# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.get("/api/terrain/dem", tags=["terrain"], operation_id="get_terrain_dem", responses={200: {"model": DemResponse}, 400: _ERR, 410: _ERR, 500: _ERR})
async def get_terrain_dem(
    request: Request,
    bbox: BboxQueryParams = Depends(_parse_bbox_query),
    dim: int | None = Query(
        None, description="Longest side of the returned grid, after projection (pixels)"),
    depth_scale: float | None = Query(
        None, description="Depth scaling factor for ocean/bathymetry"),
    water_scale: float | None = Query(
        None, description="Water subtraction strength"),
    subtract_water: bool | None = Query(
        None, description="Subtract water bodies from terrain"),
    show_sat: bool | None = Query(
        None, description="Include ESA land-use overlay in response"),
    dataset: str | None = Query(
        None, description="Land-use dataset: 'esa' or 'jrc'"),
    projection: ProjectionType | None = Query(
        None, description="Map projection: 'none', 'cosine', 'mercator', 'equidistant', 'lambert', 'sinusoidal', 'miller', 'gall', 'laea' (Lambert azimuthal equal-area), 'lcc' (Lambert conformal conic)"),
    maintain_dimensions: bool | None = Query(
        None, description="Maintain output dimensions after projection"),
    clip_valid_region: bool | None = Query(
        None,
        description="Clip projection padding to valid data extent (recommended).",
    ),
    dem_source: str | None = Query(
        None, description="DEM source: 'local', 'h5_local', or OpenTopography key"),
):
    """
    Fetch a Digital Elevation Model preview for a bounding box.
    Returns raw elevation values for client-side colormap rendering.
    """
    return await _terrain_dem_response(request.query_params, bbox)


@router.post("/api/terrain/dem", tags=["terrain"], operation_id="post_terrain_dem", responses={200: {"model": DemResponse}, 400: _ERR, 410: _ERR, 500: _ERR})
async def post_terrain_dem(request: Request, body: DemRequest | None = None):
    """Same as the GET route, with the parameters as a JSON body (query parameters of the same names are still read, and the body wins)."""
    params = merged_params(request.query_params, body)
    return await _terrain_dem_response(params, bbox_from_params(params))


async def _terrain_dem_response(params, bbox: BboxQueryParams):
    """The body of ``get_terrain_dem`` and ``post_terrain_dem``: *params* is the query string, with a JSON body's fields laid over it."""

    north, south, east, west = bbox.north, bbox.south, bbox.east, bbox.west
    dim = _parse_int(params, "dim", 600)
    depth_scale = _parse_float(params, "depth_scale", 0.5)
    water_scale = _parse_float(params, "water_scale", 0.05)
    subtract_water = _parse_bool(params, "subtract_water", True)
    show_sat = _parse_bool(params, "show_sat", False)
    dataset = params.get("dataset", "esa")
    # 'none' matches every other terrain endpoint's default (water-mask, esa,
    # satellite, hydrology) — this endpoint previously defaulted to 'cosine'
    # alone, a real cross-layer inconsistency masked until now by
    # maintain_dimensions=True forcing every endpoint back to the same (m,n)
    # regardless of which projection was silently applied (F-PROJ-DIMS audit).
    projection = cast(ProjectionType, params.get("projection", "none"))
    maintain_dimensions = _parse_bool(params, "maintain_dimensions", False)
    clip_valid_region = _parse_bool(params, "clip_valid_region", True)
    dem_source = params.get("dem_source") or default_source()
    try:
        get_dem_source(dem_source)
    except UnknownDemSource:
        return error_response(
            f"Unknown dem_source {dem_source!r}. Valid values: {sorted(DEM_SOURCES)}",
            status=400)

    err = _validate_bbox(north, south, east, west) or _validate_dim(dim)
    if err:
        return err

    logger.debug(
        f"GET /api/terrain/dem north={north} south={south} east={east} "
        f"west={west} dim={dim} show_sat={show_sat}")

    # --- DEM disk cache check ---
    # The key is built by core/dem/dem_cache.py, which the export path also calls —
    # the two must agree exactly or a settings-only export fails with
    # "Missing DEM data". Do not inline the key here again.
    # The raw grid is cached once per bbox and sampling size; projection and
    # clipping are applied after the read. The projection is passed only so the
    # key can hold the sampling size (source_dim), which depends on it.
    _dem_cache_key = dem_cache_key(north, south, east, west, {
        "dim": dim,
        "projection": projection,
        "dem_source": dem_source,
        "depth_scale": depth_scale,
        "water_scale": water_scale,
        "subtract_water": subtract_water,
        "maintain_dimensions": maintain_dimensions,
        "show_sat": show_sat,
    })
    # Provenance stored beside the persisted handle (core/dem/dem_store.py).
    _handle_meta = {
        "dem_source": dem_source, "projection": projection,
        "clip_valid_region": clip_valid_region, "dim": dim,
        "maintain_dimensions": maintain_dimensions, "dem_cache_key": _dem_cache_key,
    }
    # npz decompress is CPU work: off the event loop.
    _cached = await run_sync(read_array_cache, "dem", _dem_cache_key)
    im_raw = None
    from_cache = False
    if _cached is not None and _cached[0].get("dem") is not None:
        logger.info(f"DEM cache hit: {_dem_cache_key[:8]}...")
        im_raw = _cached[0]["dem"].astype(np.float32, copy=False)
        from_cache = True

    # ``dim`` is the longest side AFTER projection (user decision 2026-10-13).
    # The raw grid is sampled at the plate-carree size that projects to it
    # (source_dim), so projection only ever shrinks, and target_dim lands the
    # result on exactly projected_shape(bbox, projection, dim).
    _bbox = (north, south, east, west)
    _sdim = _source_dim(dim, _bbox, projection, maintain_dimensions)
    _sshape = _source_shape(dim, _bbox, projection, maintain_dimensions)

    # TEST_MODE: return deterministic gradient without network I/O
    if TEST_MODE:
        im_raw_test = np.linspace(0, 100, num=(_sshape[0] * _sshape[1]),
                                  dtype=float).reshape(_sshape)
        # Write to the same disk cache the real path uses (raw/unprojected),
        # so the settings-only export/preview path — which resolves the DEM by
        # reconstructing this cache key — also works under TEST_MODE. Without
        # this, e2e tests that load a DEM then build the Extrude preview would
        # always miss the cache and get "Missing DEM data" in test mode only.
        if not show_sat and not from_cache:
            write_array_cache(
                "dem", _dem_cache_key,
                {"dem": im_raw_test.astype(np.float32, copy=False)},
                {"min_elevation": float(im_raw_test.min()),
                 "max_elevation": float(im_raw_test.max()),
                 "mean_elevation": float(im_raw_test.mean()),
                 "bbox": list(bbox.to_bbox().as_wsen()),
                 "shape": list(im_raw_test.shape)})

        # Apply projection even in TEST_MODE so tests exercise the full pipeline
        im = await run_sync(
            _project_grid,
            im_raw_test.astype(np.float32), north or 0.0, south or 0.0,
            east or 0.0, west or 0.0,
            projection, clip_valid_region, categorical=False,
            maintain_dimensions=maintain_dimensions, target_dim=dim,
        )
        payload = _make_dem_payload(im, west or 0.0, south or 0.0,
                                    east or 0.0, north or 0.0, show_sat=False)
        payload["sat_available"] = False
        payload["dem_id"] = await run_sync(
            dem_store.put, im, {"north": north, "south": south, "east": east, "west": west},
            _handle_meta)
        payload["source_resolution"] = _source_resolution(
            dem_source, (north or 0.0, south or 0.0, east or 0.0, west or 0.0),
            payload["dimensions"])
        return JSONResponse(content=payload)

    # User-facing notes from the fetch (water subtraction only partly possible:
    # no ESA WorldCover without Earth Engine). Shown as source_note; a DEM with a
    # note is not cached, so it is redone once the water source is set up.
    _water_notes: list[str] = []
    try:
        if im_raw is None:
            im_raw = await run_sync(_fetch_dem, _bbox, _sdim,
                                    dem_source, depth_scale=depth_scale,
                                    water_scale=water_scale,
                                    subtract_water=subtract_water,
                                    maintain_dimensions=maintain_dimensions,
                                    notes=_water_notes, shared_dim=dim)
            # Sources return their native size (h5 up to 2x, a coarse source
            # less): bring it to the exact sampling grid.
            im_raw = _fit_grid(np.asarray(im_raw, dtype=np.float32), _sshape)

        # Apply projection uniformly for ALL sources (fetchers return plate
        # carree); 'none' only checks the shape.
        im = await run_sync(
            _project_grid,
            im_raw.astype(np.float32), north, south, east, west,
            projection, clip_valid_region, categorical=False,
            maintain_dimensions=maintain_dimensions, target_dim=dim,
        )

        response_content = _make_dem_payload(
            im, west, south, east, north, show_sat)
        height_px, width_px = response_content["dimensions"]
        # Handle for the exact grid returned (projected + clipped): export asks for
        # it by id instead of re-deriving the cache key (core/dem/dem_store.py).
        response_content["dem_id"] = await run_sync(
            dem_store.put, im, {"north": north, "south": south, "east": east, "west": west},
            _handle_meta)

        # Pre-projection grid size. Any other layer that must line up with this
        # DEM has to be rasterized at THIS size and then projected once — feeding
        # the already-projected dimensions back in projects the data twice, which
        # both shrinks the grid again and shears its contents relative to the DEM.
        response_content["source_dimensions"] = [
            int(im_raw.shape[0]), int(im_raw.shape[1])]

        # Native resolution of the source and how many real samples span the box,
        # against the grid returned: a 2 km box on SRTM 30 m is ~65 samples across,
        # so a 600 px grid is mostly interpolation (F-UX batch 2).
        response_content["source_resolution"] = _source_resolution(
            dem_source, (north, south, east, west), response_content["dimensions"])

        # Flag DEMs that came back with no real relief (source had no coverage
        # for this bbox) so the client can warn instead of showing a flat map.
        # A box over the dataset's area cap was fetched from a coarser one: say so.
        used = dataset_for_area(dem_source, north, south, east, west)
        if used != dem_source:
            asked, got = OPENTOPO_DATASETS[dem_source], OPENTOPO_DATASETS[used]
            response_content["source_note"] = (
                f"{asked['label']} covers at most {asked['max_area_km2']:,} km²; this "
                f"{bbox_area_km2(north, south, east, west):,.0f} km² area uses {got['label']}.")
        if dem_source == "COP_AWS":
            _cop_note = copernicus_fallback_note(north, south, east, west)
            if _cop_note and _cop_note not in _water_notes:
                _water_notes.append(_cop_note)    # a noted DEM is not cached
        if _water_notes:
            response_content["source_note"] = " ".join(
                [n for n in (response_content.get("source_note"), *_water_notes) if n])
        _budget_note = _opentopo_budget_note(dem_source)
        if _budget_note:    # informational only: it does not stop the DEM being cached
            response_content["source_note"] = " ".join(
                [n for n in (response_content.get("source_note"), _budget_note) if n])
        _empty_warning = _dem_empty_warning(im)
        if _empty_warning:
            response_content["dem_empty"] = True
            response_content["dem_warning"] = _empty_warning

        # Optional satellite/land-use overlay
        if show_sat:
            try:
                sat_result = await run_sync(
                    _fetch_sat_overlay, north, south, east, west,
                    dataset, width_px, height_px, dim)
                if sat_result is not None:
                    sat_values, sat_width, sat_height = sat_result
                    # Project the plate-carree overlay onto the DEM's exact grid
                    sat_arr = np.asarray(sat_values, dtype=np.float32).reshape(
                        sat_height, sat_width)
                    sat_arr = await run_sync(
                        _project_grid,
                        sat_arr, north, south, east, west,
                        projection, clip_valid_region, categorical=True,
                        maintain_dimensions=maintain_dimensions, target_dim=dim)
                    sat_height, sat_width = sat_arr.shape
                    response_content["sat_available"] = True
                    # base64 float32: tolist() took 0.2 s and 4.9 MB of JSON
                    response_content["sat_values_b64"] = _b64(sat_arr)
                    response_content["sat_dimensions"] = [
                        sat_height, sat_width]
            except Exception as sat_err:  # noqa: BLE001 reason: the overlay is optional, the DEM is still returned; the failure is reported in source_note
                logger.warning(f"Satellite fetch failed: {sat_err}")
                response_content["source_note"] = " ".join(
                    [n for n in (response_content.get("source_note"),
                                 f"The satellite overlay could not be fetched: {sat_err}") if n])

        if from_cache:
            response_content["from_cache"] = True

        # Write DEM disk cache (skip when satellite overlay is embedded)
        # Cache raw (unprojected) DEM so projection/clip toggles are honored per request.
        # An empty DEM is a failure, not a result: caching it would keep serving
        # the flat map after the underlying cause is fixed (a repointed tile
        # folder, a newly added API key), and the fix would look like it did
        # nothing until the cache was cleared by hand.
        if not show_sat and not from_cache and not _empty_warning and not _water_notes:
            im_clean = im_raw.astype(np.float32, copy=False)
            # Off the event loop: compressing a 1360x1600 grid took 1.37 s.
            await run_sync(
                write_array_cache,
                "dem", _dem_cache_key,
                {"dem": im_clean},
                {"min_elevation": float(np.nanmin(im_raw)),
                 "max_elevation": float(np.nanmax(im_raw)),
                 "mean_elevation": float(np.nanmean(im_raw)),
                 "bbox": list(bbox.to_bbox().as_wsen()),
                 "shape": list(im_clean.shape)})

        return JSONResponse(content=response_content)

    except Map2stlError:   # a domain error answers with its own status (core/errors.py)
        raise
    except Exception as e:  # noqa: BLE001 reason: route boundary: an unforeseen fault answers 500 (domain errors keep their status)
        logger.error(f"Error in get_terrain_dem: {e}", exc_info=True)
        msg = str(e)
        # OpenTopography rejects requests whose bbox exceeds the per-dataset
        # area cap (e.g. SRTMGL3 = 4,050,000 km2). Surface that as a clear,
        # actionable 400 instead of a generic 500 so the user knows to shrink
        # the region or pick a coarser dataset.
        if "maximum area" in msg or "OpenTopography API error" in msg:
            detail = (
                "This region is too large for the selected OpenTopography "
                "dataset. Choose a smaller area, or use a coarser dataset "
                "(e.g. SRTM15+/COP90)."
            )
            return error_response(f"{detail} (source said: {msg[:200]})", status=400)
        return error_response("DEM processing failed")


_OPENTOPO_HOST = "portal.opentopography.org"


def _opentopo_budget_note(dem_source: str) -> str | None:
    """Say so when an OpenTopography DEM is asked for at or over the daily call budget.

    The budget is warn-only (geo2stl/net.py): the request is still sent, but OpenTopography
    answers 401 once its 50-calls-a-day limit is used up, so the user is told why.
    """
    if dem_source not in OPENTOPO_DATASETS:
        return None
    entry = net.usage().get(_OPENTOPO_HOST)
    if not entry or not entry.get("budget") or entry["calls_24h"] < entry["budget"]:
        return None
    return (f"OpenTopography daily limit reached ({entry['calls_24h']} of "
            f"{entry['budget']} calls in 24 h); new requests may be refused until it resets.")


def _source_resolution(dem_source: str, bbox: tuple, dims) -> dict | None:
    """:func:`geo2stl.dem.dem_sampling`, plus ``finer_source`` when a regional ground model
    covers the whole box and is not the one chosen (in Spain, the 5 m lidar ground model
    beats every global DEM). Same rule as the default source."""

    res = dem_sampling(dem_source, bbox, dims)
    if res:
        best = regional_dem_source(*bbox)
        if best and best != dem_source:
            src = get_dem_source(best)
            res["finer_source"] = {"id": best, "label": src.label,
                                   "native_resolution_m": src.resolution_m}
    return res
