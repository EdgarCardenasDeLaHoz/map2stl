"""
geo2stl/dem_sources.py - DEM source metadata, the regional/default source choice and the
layer source registry.

Split out of geo2stl/dem.py (F-SPLITFILES 13); ``geo2stl.dem`` re-exports every name.
``_LAYER_SOURCES`` is one dict, shared by the registry functions here and by
``geo2stl.dem.fetch_layer_data``.
"""

from __future__ import annotations

import logging
import math

from geo2stl import copernicus_aws, dem_adapters, idee_mdt  # noqa: F401 (dem_adapters registers)
from geo2stl.dem_registry import DEM_SOURCES

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# DEM source metadata: native resolution and the default source
# ---------------------------------------------------------------------------

# The native grid of every DEM source lives on its ``geo2stl.dem_registry.DEM_SOURCES`` entry:
# ``arcsec`` is the sample spacing (exact for counting samples across a bbox);
# ``resolution_m`` its nominal ground size at the equator, for display ("~30 m"). ``local`` is
# whatever GeoTIFF store ``config.json``'s ``ocean_root`` points at; the project's store is
# GEBCO 2025 (15 arc-second, ~460 m), not SRTM, despite the source's historical label.


def native_resolution_m(source: str) -> float | None:
    """Nominal native ground resolution of *source* in metres (None if unknown)."""
    src = DEM_SOURCES.get(source)
    return float(src.resolution_m) if src else None


def dem_sampling(source: str, bbox, grid_shape) -> dict | None:
    """How many real samples of *source* span *bbox*, against the returned grid.

    Returns ``{source, native_resolution_m, native_samples: [rows, cols],
    grid: [rows, cols], upsample: float}`` where ``upsample`` is the larger of the
    two per-axis ratios grid / native (> 1 means the grid is interpolated from
    fewer real samples). None for an unknown source.

    Args:
        bbox: ``(north, south, east, west)`` or a dict with those keys.
        grid_shape: ``(rows, cols)`` of the array actually returned.
    """
    src = DEM_SOURCES.get(source)
    if src is None:
        return None
    info = {"arcsec": src.arcsec, "native_resolution_m": src.resolution_m}
    if isinstance(bbox, dict):
        north, south, east, west = bbox["north"], bbox["south"], bbox["east"], bbox["west"]
    else:
        north, south, east, west = bbox
    if source == idee_mdt.SOURCE_ID:
        # A large box is served from a coarser coverage (server cap): count that one.
        step = idee_mdt.coverage_for(north, south, east, west)[1]
        info = {"arcsec": step * 3600.0, "native_resolution_m": round(step * 111_320)}
    elif source == copernicus_aws.SOURCE_ID:
        # The 90 m bucket (3 arcsec) serves a coarse or huge box; a box over the tile cap
        # is read from the coarser source it falls back to (15 arcsec, ~460 m).
        try:
            rows_g, cols_g = max(1, int(grid_shape[0])), max(1, int(grid_shape[1]))
            bucket = copernicus_aws.bucket_for(north, south, east, west, (rows_g, cols_g))
        except copernicus_aws.TooManyTiles:
            info = {"arcsec": 15, "native_resolution_m": 460}
        else:
            if bucket == "90m":
                info = {"arcsec": 3, "native_resolution_m": 90}
    per_deg = 3600.0 / float(info["arcsec"])
    rows = max(1, int(round(abs(north - south) * per_deg)))
    cols = max(1, int(round(abs(east - west) * per_deg)))
    g_rows, g_cols = int(grid_shape[0]), int(grid_shape[1])
    return {
        "source": source,
        "native_resolution_m": float(info["native_resolution_m"]),
        "native_samples": [rows, cols],
        "grid": [g_rows, g_cols],
        "upsample": round(max(g_rows / rows, g_cols / cols), 2),
    }


# Regional ground models are the registry's ``regional`` sources, each with
# covers_whole_box(north, south, east, west) (data for the whole box, not just its centre).
# Where one covers a region it beats every global DEM
# (Spain: IDEE MDT 5 m, ground error on the Alhambra 0.5 m vs SRTM's 3.2 m, 2026-12-23).
#: Typical error of the global models (SRTMGL1, Copernicus 30 m) against lidar ground: p90 over
#: 14 Spanish towns, 4.5-12 m, median 8 m, and it hardly falls with coarser pixels (building and
#: tree tops, not resolution; docs/plans/README.md, 2026-12-23).
GLOBAL_ERROR_M = 9.0
#: One print layer. A regional ground model is worth it only where the global error would show:
#: GLOBAL_ERROR_M at the region's vertical scale (model height over relief) is over a layer
#: (user 2026-12-23: "only use the finer meshes if it adds value at the resolution of the region").
PRINT_LAYER_MM = 0.2
#: Model height when the caller does not say (export.model_height default).
DEFAULT_MODEL_HEIGHT_MM = 30.0


def regional_dem_source(north: float, south: float, east: float, west: float,
                        model_height_mm: float | None = None) -> str | None:
    """The finest regional ground model covering the whole box, when the global models' error
    would show in a *model_height_mm* print of the box's relief; else None. When the relief
    cannot be read, the regional model is used (never worse, only a download)."""
    height = float(model_height_mm or DEFAULT_MODEL_HEIGHT_MM)
    for src in sorted((s for s in DEM_SOURCES.values() if s.regional),
                      key=lambda s: s.resolution_m):
        if not src.covers_whole_box(north, south, east, west):
            continue
        try:
            relief = src.relief_m(north, south, east, west)
        except Exception as exc:  # noqa: BLE001 - offline or refused: keep the better model
            logger.warning("Relief of %s unknown (%s); using it anyway", src.id, exc)
            return src.id
        if relief > 0 and GLOBAL_ERROR_M * height / relief < PRINT_LAYER_MM:
            return None
        return src.id
    return None


#: A global source is skipped as the default when less of the box than this lies inside its latitudes.
MIN_COVERED_FRACTION = 0.95


def covered_fraction(src, north: float, south: float) -> float:
    """Share of the box's area (a lat/lon box, area ~ sin(lat)) inside *src*'s latitude range;
    1.0 for a source with no ``lat_range``."""
    limits = getattr(src, "lat_range", None)
    if not limits:
        return 1.0
    lo, hi = limits
    n, s = max(north, south), min(north, south)
    total = math.sin(math.radians(n)) - math.sin(math.radians(s))
    if total <= 0:
        return 1.0 if lo <= s <= hi else 0.0
    inside = math.sin(math.radians(min(n, hi))) - math.sin(math.radians(max(s, lo)))
    return max(0.0, inside) / total


def default_dem_source(api_key_configured: bool,
                       bbox=None, model_height_mm: float | None = None) -> str:
    """The DEM source a new region starts with: the best one available for its box.

    A regional lidar ground model that covers *bbox* (``(north, south, east, west)`` or a
    dict) comes first, where the global models' error would show in a *model_height_mm*
    print (:func:`regional_dem_source`); then the usable global source with the lowest
    ``default_rank``: SRTM 30 m (``SRTMGL1``) when an OpenTopography key is configured, else
    Copernicus DEM from AWS Open Data (``COP_AWS``: global, free, no key, needs only the network).
    A source whose latitudes cover under ``MIN_COVERED_FRACTION`` of the box is skipped (SRTM stops
    at 60 degrees north: Norway came back mostly empty), which leaves ``COP_AWS``.
    """
    if bbox is not None:
        if isinstance(bbox, dict):
            bbox = (bbox["north"], bbox["south"], bbox["east"], bbox["west"])
        regional = regional_dem_source(*bbox, model_height_mm=model_height_mm)
        if regional:
            return regional
    ranked = sorted((s for s in DEM_SOURCES.values()
                     if not s.regional and s.default_rank is not None),
                    key=lambda s: s.default_rank)
    for src in ranked:
        if bbox is not None and covered_fraction(src, bbox[0], bbox[1]) < MIN_COVERED_FRACTION:
            continue
        if api_key_configured or not src.needs_key:
            return src.id
    return copernicus_aws.SOURCE_ID


# ---------------------------------------------------------------------------
# Layer source registry
# ---------------------------------------------------------------------------
#
# The composite DEM draws on layers this library cannot reach: the OSM
# rasterizers read the server-side OSM cache, and geo2stl must not import from
# app.server (the dependency runs the other way). The registry inverts that -
# the server registers its own sources here at import, and fetch_layer_data
# resolves them alongside the built-in elevation and water sources.
#
# A provider is called as provider(north, south, east, west, dim, options) and
# must return a 2-D float array. ``options`` is the per-layer parameter bag
# from MergeLayerSpec, for anything a scalar weight cannot express (the ESA
# class-to-height table, a trails difficulty filter).

_LAYER_SOURCES: dict = {}


def register_layer_source(name: str, provider) -> None:
    """Register a named layer source for fetch_layer_data.

    Registering a name that already exists replaces it, so a server module can
    be re-imported without raising.
    """
    _LAYER_SOURCES[name] = provider


def registered_layer_sources() -> list:
    """Names of every source registered beyond the built-in ones."""
    return sorted(_LAYER_SOURCES)


def is_terrain_relative_source(name: str) -> bool:
    """True for a registered source whose grid is a depth relative to the ground.

    Such a provider (``provider.terrain_relative = True``; the rivers and lakes
    of ``geo2stl.water_layers``) is called with ``base=`` the base DEM layer's
    raw grid, returns negative metres on that grid, and is blended with ``add``.
    """
    return bool(getattr(_LAYER_SOURCES.get(name), "terrain_relative", False))


def is_shared_grid_source(name: str) -> bool:
    """True for a terrain-relative source that may be built once on the shared grid.

    Such a provider (``provider.shared_grid = True``: the river sources) gives the
    same answer on any grid at least as fine, so ``compute_composite_dem`` calls it
    on :func:`shared_base_grid` and pools the result down to each projection's
    source grid, deepest kept (``geo2stl.water_layers.pool_deepest``).
    """
    return bool(getattr(_LAYER_SOURCES.get(name), "shared_grid", False))
