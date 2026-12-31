"""
geo2stl/dem.py â€” DEM fetch and layer-blend helpers.

Covers elevation data only:
  - fetch_dem               — DEM for a bbox from any source (local / h5 / OpenTopography)
  - fetch_layer_data        â€” dispatcher for all DEM sources
  - fetch_local_dem         â€” local SRTM tiles via numpy2stl
  - fetch_h5_dem            â€” local SRTM HDF5 tile store
  - fetch_esa_water_layer   â€” ESA WorldCover water band as float array
  - water_fraction_for_dem  - water (0..1) on a DEM's plate-carree grid, with a
    note when ESA is unavailable and only the sea (from elevation) could be found
  - apply_water_and_depth   - depth scale + water subtraction, the one block every
    DEM source goes through (fetch_dem, make_dem_image)
  - fetch_opentopo_dem      â€” re-exported from geo2stl.opentopo (cached GeoTIFF)
  - apply_layer_processing  â€” clip / smooth / sharpen / normalise pipeline
  - blend_layers            â€” blend two arrays with a named mode
  - upsample_dem            â€” cv2 upscale to display resolution
  - make_dem_payload        â€” build standard DEM JSON response dict
  - compute_raw_dem         â€” unprocessed DEM array (call via run_in_executor)
  - DEM_SOURCE_INFO / dem_sampling / default_dem_source — native resolution per
    source, real samples across a bbox vs the returned grid, the default source

Satellite and water-mask imagery lives in geo2stl/sat.py.
"""

from __future__ import annotations

import logging
import math
import threading

import cv2 as _cv2
import numpy as np
from skimage import filters as _ski_filters

from geo2stl import copernicus_aws, idee_mdt
from geo2stl.dem_h5 import (  # noqa: F401 (re-exports)
    _FALLBACK_FAILED,
    _FALLBACK_RETRY_S,
    _H5_BAND_ROWS,
    _H5_SRTM_AVAILABLE,
    _H5_SRTM_FILE,
    _H5_SRTM_ROOT,
    _H5_TILE_DEG,
    _H5_TILE_PX,
    _SRTM_VOID,
    _fetch_h5_with_fallback,
    _geo_to_tile_pixel,
    _h5_fill_source,
    fetch_esa_water_layer,
    fetch_h5_dem,
)
from geo2stl.dem_payload import (  # noqa: F401 (re-exports)
    compute_raw_dem,
    create_dem_model,
    make_dem_payload,
    process_region,
)
from geo2stl.dem_sources import (  # noqa: F401 (re-exports)
    _LAYER_SOURCES,
    DEFAULT_MODEL_HEIGHT_MM,
    DEM_SOURCE_INFO,
    GLOBAL_ERROR_M,
    PRINT_LAYER_MM,
    REGIONAL_SOURCES,
    default_dem_source,
    dem_sampling,
    is_shared_grid_source,
    is_terrain_relative_source,
    native_resolution_m,
    regional_dem_source,
    register_layer_source,
    registered_layer_sources,
)
from geo2stl.geo import bbox_size_m
from geo2stl.opentopo import OPENTOPO_DATASETS, fetch_opentopo_dem  # noqa: F401 (re-export)
from geo2stl.processing import apply_layer_processing, blend_layers, upsample_dem  # noqa: F401
from geo2stl.projections import (
    fit_grid,
    project_coordinates,
    projected_shape,
    shared_covers,
    shared_source_dim,
    shared_source_shape,
)
from geo2stl.sat2stl import fetch_bbox_image
from geo2stl.sat2stl import get_aquatic_regions as _get_aquatic_regions
from geo2stl.tiles import stitch_tiles_no_rasterio

logger = logging.getLogger(__name__)



# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------

def fetch_layer_data(
    source: str,
    north: float, south: float, east: float, west: float,
    dim: int,
    options: dict | None = None,
    *,
    api_key: str | None = None,
    base: np.ndarray | None = None,
    notes: list[str] | None = None,
) -> np.ndarray:
    """
    Fetch a 2-D float64 numpy array for one merge layer.

    Built-in sources:
      "local"     - local SRTM elevation tiles (metres)
      "h5_local"  - the local HDF5 SRTM store, falling back to SRTMGL3
      "water_esa" - ESA WorldCover water mask (0/1 float)
      Any key in OPENTOPO_DATASETS - OpenTopography elevation (metres)
      "IDEE_MDT"  - Spain's lidar ground model, 5 m (geo2stl.idee_mdt; Spain only)
      "COP_AWS"   - Copernicus DEM 30/90 m from AWS Open Data, no key (geo2stl.copernicus_aws)

    Anything registered through register_layer_source resolves first, so
    the server can supply layers this library cannot reach on its own -
    the OSM rasterizers, which read the server-side OSM cache. *options*
    is the per-layer parameter bag those providers receive; the built-in
    sources ignore it. *api_key* is the OpenTopography key (None:
    ``geo2stl.opentopo.get_api_key()``). *base* is the base DEM layer's raw
    grid, passed only to terrain-relative providers
    (:func:`is_terrain_relative_source`), which rasterise onto it. *notes*
    receives user-facing warnings (``h5_local`` coverage incomplete).
    """
    provider = _LAYER_SOURCES.get(source)
    if provider is not None:
        if getattr(provider, "terrain_relative", False):
            return provider(north, south, east, west, dim, options or {}, base=base)
        return provider(north, south, east, west, dim, options or {})

    if source == "water_esa":
        return fetch_esa_water_layer(north, south, east, west, dim)
    elif source == "h5_local":
        try:
            return _fetch_h5_with_fallback(north, south, east, west, dim,
                                           api_key=api_key, notes=notes)
        except FileNotFoundError as exc:
            logger.warning(
                "h5_local DEM unavailable (%s); falling back to SRTMGL3 via OpenTopography", exc
            )
            return fetch_opentopo_dem(north, south, east, west,
                                      demtype="SRTMGL3",
                                      api_key=api_key,
                                      dim=dim)
    elif source == idee_mdt.SOURCE_ID:
        return idee_mdt.fetch_idee_mdt(north, south, east, west, dim)
    elif source == copernicus_aws.SOURCE_ID:
        return _fetch_copernicus_aws(north, south, east, west, dim, api_key=api_key,
                                     notes=notes)
    elif source in OPENTOPO_DATASETS:
        return fetch_opentopo_dem(north, south, east, west,
                                  demtype=source,
                                  api_key=api_key,
                                  dim=dim)
    else:  # "local" or unknown â†’ local SRTM
        # Explicitly no water subtraction: a merge layer is raw elevation (the
        # composite carves water with its own layers), whatever fetch_local_dem's
        # default.
        return fetch_local_dem(north, south, east, west, dim, subtract_water=False)


def _copernicus_fallback_label() -> str:
    from geo2stl.tiles import get_tile_files  # lazy: patched geo2stl.tiles.get_tile_files
    return "the local tile store (GEBCO)" if get_tile_files() else "OpenTopography SRTM15+"


def copernicus_fallback_note(north, south, east, west) -> str | None:
    """User-facing note when a COP_AWS box is over the tile cap and a coarser source is used.

    None when the box is within :data:`geo2stl.copernicus_aws.MAX_TILES`. Pure arithmetic
    on the bbox, so a memoised or cached grid can still be explained.
    """
    n = len(copernicus_aws.tiles_for_bbox(north, south, east, west))
    if n <= copernicus_aws.MAX_TILES:
        return None
    return (f"Copernicus DEM: box needs {n:,} tiles (max {copernicus_aws.MAX_TILES:,}); "
            f"used {_copernicus_fallback_label()} instead.")


def _fetch_copernicus_aws(north, south, east, west, dim, *, api_key=None, notes=None):
    """Copernicus DEM from AWS; a box over its MAX_TILES tiles falls back to the local tile
    store (GEBCO) when it has tiles, else to OpenTopography's SRTM15Plus (needs a key).
    Only the tile cap falls back; every other error propagates. The fallback is added to
    *notes* so the caller can tell the user."""
    try:
        return copernicus_aws.fetch_copernicus_aws(north, south, east, west, dim)
    except copernicus_aws.TooManyTiles as exc:
        from geo2stl.tiles import get_tile_files  # lazy: optional geo2stl
        logger.info("COP_AWS refused the box (%s); using a coarser source", exc)
        if notes is not None:
            notes.append(f"Copernicus DEM: box needs {exc.n_tiles:,} tiles "
                         f"(max {exc.max_tiles:,}); used {_copernicus_fallback_label()} instead.")
        if get_tile_files():
            return fetch_local_dem(north, south, east, west, dim, subtract_water=False)
        return fetch_opentopo_dem(north, south, east, west, demtype="SRTM15Plus",
                                  api_key=api_key, dim=dim)


SHARED_BASE_VERSION = 1   # bump when shared_base_grid's output changes
_SHARED_BASE_MEMO: dict = {}          # key -> float32 grid, insertion order = age
_SHARED_BASE_MEMO_MAX = 4
_SHARED_BASE_GUARD = threading.Lock()
_SHARED_BASE_LOCKS: dict[str, list] = {}   # key -> [lock, callers holding or waiting]


def is_shared_base_source(source: str) -> bool:
    """Whether *source* is a built-in elevation source :func:`shared_base_grid` serves.

    Registered providers (OSM rasters, rivers, lakes) and ``water_esa`` are not:
    they are categorical or relative grids that an area resample would smear.
    """
    return source not in _LAYER_SOURCES and source != "water_esa"


def shared_base_grid(source: str, north: float, south: float, east: float, west: float,
                     dim: int, options: dict | None = None,
                     maintain_dimensions: bool = False) -> np.ndarray:
    """The base elevation layer on the projection-independent shared grid.

    ``fetch_layer_data(source, ..., shared_source_dim(dim))`` fitted to
    ``geo2stl.projections.shared_source_shape(dim)`` as float32 (half the memory
    of the float64 copy it once was; same values, so the same carve hash), held in memory (the last :data:`_SHARED_BASE_MEMO_MAX` boxes) and, for
    OpenTopography sources (an immutable GeoTIFF per box), on disk. Each
    projection takes its own source grid from it with ``fit_grid`` instead of
    decoding the GeoTIFF again: Europa's SRTM15+ file (15272 x 9796 px, 376 MB)
    cost 3.6 s per read, once for the composite and once for the rivers preview
    on every projection switch. Concurrent callers for one key wait for one read.
    Use only for :func:`is_shared_base_source` sources.
    """
    from geo2stl.cache import (  # lazy: patched geo2stl.cache.read_array_cache
        make_cache_key,
        read_array_cache,
        write_array_cache,
    )

    bbox = (north, south, east, west)
    sdim = shared_source_dim(dim, bbox, maintain_dimensions)
    shape = shared_source_shape(dim, bbox, maintain_dimensions)
    key = make_cache_key("shared_base", north, south, east, west, {
        "src": source, "sd": sdim, "shape": list(shape), "opts": options or {},
        "v": SHARED_BASE_VERSION})
    with _SHARED_BASE_GUARD:
        hit = _SHARED_BASE_MEMO.get(key)
        if hit is not None:
            return hit
        entry = _SHARED_BASE_LOCKS.setdefault(key, [threading.Lock(), 0])
        entry[1] += 1
    on_disk = source in OPENTOPO_DATASETS or source == copernicus_aws.SOURCE_ID
    if source == copernicus_aws.SOURCE_ID and copernicus_fallback_note(
            north, south, east, west):
        on_disk = False    # a coarser source's grid must not sit under the COP_AWS key
    try:
        with entry[0]:
            with _SHARED_BASE_GUARD:
                hit = _SHARED_BASE_MEMO.get(key)
            if hit is not None:
                return hit
            cached = read_array_cache("shared_base", key) if on_disk else None
            if cached is not None and cached[0].get("dem") is not None:
                grid = np.asarray(cached[0]["dem"], dtype=np.float32)
            else:
                from geo2stl.perf import perf_step  # lazy: optional geo2stl
                with perf_step("shared_base", key=key, src=source, shape=list(shape)):
                    raw = fetch_layer_data(source, north, south, east, west, sdim, options)
                    # float32, as the disk cache stores it: the river carve hashes
                    # this grid (as float64 bytes, water_layers.river_carve_layers),
                    # and a memory hit must hash the same as a disk hit.
                    grid = fit_grid(np.asarray(raw, dtype=np.float32), shape)
                if on_disk and np.ptp(grid) != 0:     # a flat grid is no data, not a result
                    write_array_cache("shared_base", key, {"dem": grid})
            with _SHARED_BASE_GUARD:
                _SHARED_BASE_MEMO[key] = grid
                while len(_SHARED_BASE_MEMO) > _SHARED_BASE_MEMO_MAX:
                    _SHARED_BASE_MEMO.pop(next(iter(_SHARED_BASE_MEMO)))
            return grid
    finally:
        with _SHARED_BASE_GUARD:
            entry[1] -= 1
            if entry[1] == 0:
                _SHARED_BASE_LOCKS.pop(key, None)


#: Earth Engine's request cap (50 MB at ~2 bytes/px) and its 32768 px axis limit.
_EE_MAX_PX = 50_331_648 // 2
_EE_MAX_AXIS_PX = 32768

#: Shown when ESA WorldCover cannot be read (Earth Engine not set up or refused,
#: and no cached image): land-cover lakes and rivers stay at land height. The city
#: model's OpenStreetMap water is cut in separately, so the notes say so.
WATER_NOTE_SEA_ONLY = (
    "Water subtraction: ESA WorldCover could not be read from Earth Engine (see the "
    "Keys panel), so only the sea, read from the elevation data, was lowered. The city "
    "model still cuts in the OpenStreetMap rivers and lakes.")
WATER_NOTE_NONE = (
    "Water subtraction skipped: ESA WorldCover could not be read from Earth Engine "
    "(see the Keys panel) and the elevation data has no sea in this box. The city "
    "model still cuts in the OpenStreetMap rivers and lakes.")


def _ee_scale_floor(north, south, east, west) -> int:
    """Smallest metres/pixel Earth Engine will serve for the box (continental
    boxes need a coarse scale or the request is refused)."""
    w_m, h_m = bbox_size_m({"north": north, "south": south, "east": east, "west": west})
    by_size = int(math.ceil(math.sqrt(w_m * h_m / _EE_MAX_PX)))
    by_axis = int(math.ceil(max(w_m, h_m) / _EE_MAX_AXIS_PX))
    return max(by_size, by_axis, 1)


def water_fraction_for_dem(
    bbox, shape, *, dataset: str = "esa", sat_scale: float | None = None,
    elevation: np.ndarray | None = None,
) -> tuple[np.ndarray | None, str | None]:
    """Water on a DEM's plate-carree grid: ``(fraction, note)``.

    *fraction* is a float array of *shape* in 0..1 (row 0 north), or None when no
    water source answered. *note* is a user-facing sentence when the mask is
    incomplete, for the DEM response (``source_note``); None when ESA was read.

    Sources, first that answers:
      1. ESA WorldCover (``dataset="esa"``: class 80 water plus class 0, its
         no-data, where the ocean lies) or JRC surface water, through
         :func:`geo2stl.sat2stl.fetch_bbox_image`, which serves its disk cache
         before trying Earth Engine. *sat_scale* (m/px; None: one ESA pixel per
         DEM pixel, at least 10 m) is raised to Earth Engine's floor for the box.
      2. The sea in *elevation* itself (the DEM being processed, so it is
         aligned): cells at or below 0 m connected to the box edge
         (:func:`geo2stl.water_layers.ocean_mask`). No lakes or rivers.
    """
    north, south, east, west = bbox
    h, w = int(shape[0]), int(shape[1])
    if sat_scale is None:
        w_m, h_m = bbox_size_m({"north": north, "south": south, "east": east, "west": west})
        sat_scale = max(10, int(math.ceil(max(w_m, h_m, 1.0) / max(h, w, 1))))
    scale = max(int(math.ceil(sat_scale)), _ee_scale_floor(north, south, east, west))
    try:
        if dataset == "jrc":
            img = _get_aquatic_regions(north, south, east, west, dataset="jrc", scale=None,
                                       target_dim=min(max(h, w), 500))
            if img is not None:
                frac = _ski_filters.median(np.asarray(img).astype(np.uint8), np.ones((3, 3)))
                frac = _cv2.resize(frac, (w, h), interpolation=_cv2.INTER_LINEAR).astype(float)
                if elevation is not None:
                    frac[np.asarray(elevation) < 0] = 200     # the sea counts as water
                    frac[np.asarray(elevation) > 500] = 0     # JRC noise on mountains
                return (frac / 100).clip(0, 1), None
        else:
            sat = fetch_bbox_image(north, south, east, west, scale=scale, dataset="esa")
            if sat is not None and np.size(sat):
                sat = np.asarray(sat)
                if sat.ndim == 3:
                    sat = sat[:, :, 0]
                sat = sat.clip(0, 100)
                water = 1.0 * ((sat == 80) | (sat == 0))
                water = _ski_filters.median(water, np.ones((3, 3)))
                water = _cv2.resize(water.astype(np.float32), (w, h),
                                    interpolation=_cv2.INTER_LINEAR)
                return np.clip(water.astype(np.float64), 0.0, 1.0), None
    except Exception as exc:     # Earth Engine missing / not authenticated / offline
        logger.warning("water_fraction_for_dem: %s water unavailable (%s)", dataset, exc)

    if elevation is not None and np.size(elevation):
        from geo2stl.water_layers import ocean_mask  # lazy: cycle geo2stl.dem|geo2stl.water_layers

        z = np.asarray(elevation, dtype=np.float64)
        if z.shape != (h, w):
            z = _cv2.resize(z.astype(np.float32), (w, h),
                            interpolation=_cv2.INTER_LINEAR).astype(np.float64)
        sea = ocean_mask(z)
        if sea.any():
            return sea.astype(np.float64), WATER_NOTE_SEA_ONLY
    return None, WATER_NOTE_NONE


def apply_water_and_depth(
    im: np.ndarray, bbox, *,
    depth_scale: float = 0.5, water_scale: float = 0.05, subtract_water: bool = True,
    water_dataset: str = "esa", sat_scale: float | None = None,
    dtype=np.float32,
) -> tuple[np.ndarray, str | None]:
    """Depth scaling and water subtraction on a plate-carree DEM: ``(im, note)``.

    The one definition, for every DEM source (:func:`fetch_dem` runs it on local,
    h5 and OpenTopography grids alike; :func:`make_dem_image` on its stitch).

      * Cells below 0 m are multiplied by *depth_scale*.
      * *subtract_water*: the water fraction (:func:`water_fraction_for_dem`) times
        ``relief * water_scale`` is subtracted, so water sits below the shore.
        *note* says so when only the sea, or no water, could be found.
      * otherwise land above 0 m is raised by ``relief * water_scale`` (the old
        "no subtraction" step, kept so the setting means the same on every source).

    ``relief`` is the finite range of the grid after depth scaling; NaN no-data
    (OpenTopography) is left as NaN.

    The result is a new *dtype* array (float32: the DEM response sends float32,
    and a float64 copy of a large grid cost 18-107 ms). :func:`make_dem_image`
    asks for float64: its output is the ``local`` source's raw grid, whose bytes
    key the river carve cache (``water_layers.river_carve_layers``).
    """
    im = np.array(im, dtype=dtype, copy=True)
    finite = np.isfinite(im)
    below = finite & (im < 0)
    im[below] = im[below] * depth_scale
    relief = float(np.ptp(im[finite])) if finite.any() else 0.0
    note = None
    if subtract_water:
        water, note = water_fraction_for_dem(bbox, im.shape, dataset=water_dataset,
                                             sat_scale=sat_scale, elevation=im)
        if water is not None:
            # In place, computed in float64 (water is float64) and stored as *dtype*.
            im -= water * relief * water_scale
    else:
        above = finite & (im > 0)
        im[above] = im[above] + relief * water_scale
    return im, note


def make_dem_image(
    target_bbox,
    dim=600,
    depth_scale=0.5,
    sat_scale=400,
    water_scale=0.1,
    base=0.1,
    height=25,
    subtract_water=True,
    water_dataset="esa",
    clip=None,
    smooth=None,
    projection="cosine",
    maintain_dimensions=True,
    clip_nans=False,
):
    """Create a processed DEM array from a geographic bounding box.

    Stitches local SRTM tiles, optionally subtracts water bodies, applies a
    map projection and resizes to *dim* pixels on the longest axis.

    Migrated from numpy2stl/oceans.py â€” all dependencies are in geo2stl.
    """
    N, S, E, W = target_bbox
    result = stitch_tiles_no_rasterio(target_bbox)

    # Depth scale and water subtraction: the shared block (apply_water_and_depth).
    # float64 kept: this is the ``local`` layer's raw grid, and the river carve
    # cache is keyed by its bytes (float32 arithmetic would move the last bit).
    im, _note = apply_water_and_depth(
        result, (N, S, E, W), depth_scale=depth_scale, water_scale=water_scale,
        subtract_water=subtract_water, water_dataset=water_dataset, sat_scale=sat_scale,
        dtype=np.float64)

    if projection != "none":
        im, _ = project_coordinates(
            im,
            (N, S, E, W),
            projection=projection,
            maintain_dimensions=maintain_dimensions,
            fill_value=np.nan,
            clip_nans=clip_nans,
        )

    if dim:
        h, w = im.shape
        scale = dim / max(h, w)
        new_size = (int(w * scale), int(h * scale))
        im = _cv2.resize(im, new_size, interpolation=_cv2.INTER_LINEAR)

    return im


def fetch_local_dem(
    north: float, south: float, east: float, west: float, dim: int,
    *,
    depth_scale: float = 0.5,
    water_scale: float = 0.05,
    subtract_water: bool = True,
    maintain_dimensions: bool = True,
) -> np.ndarray:
    """Fetch local SRTM elevation tiles and return as a float64 array.

    Water is subtracted by default (user, 2026-10-13: "that should be enabled by
    default"); pass ``subtract_water=False`` for elevation without it (plus the
    land step of :func:`apply_water_and_depth`).
    """
    target_bbox = (north, south, east, west)
    im = make_dem_image(
        target_bbox, dim=dim,
        depth_scale=depth_scale,
        water_scale=water_scale,
        subtract_water=subtract_water,
        projection="none",
        maintain_dimensions=maintain_dimensions,
        clip_nans=False,
    )
    return im.astype(np.float64, copy=False)


def fetch_dem(
    bbox,
    dim: int,
    source: str = "local",
    api_key: str | None = None,
    *,
    depth_scale: float = 0.5,
    water_scale: float = 0.05,
    subtract_water: bool = True,
    maintain_dimensions: bool = True,
    water_dataset: str = "esa",
    notes: list[str] | None = None,
    shared_dim: int | None = None,
) -> np.ndarray:
    """Fetch a plate-carrée DEM for *bbox* from any DEM source.

    Every source then goes through :func:`apply_water_and_depth` (depth scale,
    water subtraction) on the grid it returned, so ``subtract_water``,
    ``water_scale`` and ``depth_scale`` mean the same for local, h5 and
    OpenTopography (before 2026-10-13 only ``local`` honoured them). A note for
    the user (water only partly found) is appended to *notes* when given.

    Routing:
      ``h5_local``, ``COP_AWS`` or an ``OPENTOPO_DATASETS`` key -> :func:`fetch_layer_data`
      (``h5_local`` falls back to OpenTopography SRTMGL3 when the store is missing);
      ``local`` or unknown -> :func:`fetch_local_dem` (local SRTM tiles, with the
      depth / water options). A local failure (usually no tile coverage) returns
      a zero array with the bbox aspect, longer side *dim*; callers detect the
      flat result and warn.

    Args:
        bbox: ``(north, south, east, west)`` or a dict with those keys.
        dim: Longer output side in pixels (sources may return their native size;
            upsample with :func:`upsample_dem`).
        source: DEM source id.
        api_key: OpenTopography key; None means ``geo2stl.opentopo.get_api_key()``.
        shared_dim: the target (projected) dim when *dim* is one projection's
            source_dim. Then an OpenTopography grid is taken from
            :func:`shared_base_grid` (the GeoTIFF decoded once per box, not once per
            projection: Colorado's 352 MB file cost 4.7 s on every switch) when that
            grid covers this one, and the water mask is read at the shared grid's
            scale for every projection, so a switch reuses the cached ESA image
            instead of asking Earth Engine for a finer one (Norway: 7 s).
    """
    if isinstance(bbox, dict):
        north, south, east, west = bbox["north"], bbox["south"], bbox["east"], bbox["west"]
    else:
        north, south, east, west = bbox
    bbox_t = (north, south, east, west)
    sat_scale = None
    shared_shape = None
    if shared_dim is not None and not maintain_dimensions:
        shared_shape = shared_source_shape(int(shared_dim), bbox_t)
        w_m, h_m = bbox_size_m({"north": north, "south": south, "east": east, "west": west})
        sat_scale = max(10, int(math.ceil(max(w_m, h_m, 1.0) / max(shared_shape))))

    def _finish(raw: np.ndarray) -> np.ndarray:
        im, note = apply_water_and_depth(
            raw, bbox_t, depth_scale=depth_scale, water_scale=water_scale,
            subtract_water=subtract_water, water_dataset=water_dataset,
            sat_scale=sat_scale)
        if note and notes is not None:
            notes.append(note)
        return im

    if (source in OPENTOPO_DATASETS or source == copernicus_aws.SOURCE_ID) \
            and shared_shape is not None:
        shape = projected_shape(bbox_t, 'none', dim)
        if shared_covers(shared_shape, shape):
            base = shared_base_grid(source, north, south, east, west, int(shared_dim))
            return _finish(fit_grid(np.asarray(base, dtype=np.float32), shape))
    if source in ("h5_local", idee_mdt.SOURCE_ID, copernicus_aws.SOURCE_ID, *OPENTOPO_DATASETS):
        return _finish(fetch_layer_data(source, north, south, east, west, dim,
                                        api_key=api_key, notes=notes))

    try:
        # Raw elevation at dim (no water, unit depth scale, no land step); the
        # shared block runs once below, as for every other source.
        raw = fetch_local_dem(
            north, south, east, west, dim,
            depth_scale=1.0, water_scale=0.0, subtract_water=False,
            maintain_dimensions=maintain_dimensions,
        )
    except Exception as dem_err:
        logger.warning("Local DEM failed: %s, returning zeros", dem_err)
        lat_r = abs(north - south)
        lon_r = abs(east - west)
        if lat_r == 0 or lon_r == 0:
            raise ValueError(
                f"Degenerate bounding box (north={north}, south={south}, east={east}, "
                f"west={west}): it has no area, so there is no DEM to fetch.") from dem_err
        if lat_r > lon_r:
            mh, mw = dim, max(1, int(dim * lon_r / lat_r))
        else:
            mw, mh = dim, max(1, int(dim * lat_r / lon_r))
        return np.zeros((mh, mw), dtype=np.float32)
    return _finish(raw)


# apply_layer_processing, blend_layers, upsample_dem are re-exported above
# (imported from geo2stl.processing via the noqa: F401 import at the top).


