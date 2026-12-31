"""
core/export/export_params.py — Export parameter parsing and DEM cache resolution.

Extracts, validates, and type-casts export parameters from client requests.
Supports both inline DEM arrays and cache-based DEM resolution.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import numpy as np

from app.defaults import REGION_DEFAULTS
from app.server.core.dem.dem_cache import dem_cache_key, normalize_dem_settings
from app.server.core.export.cut import crop_grid, cut_filename, cut_size, parse_cut
from city2stl.city_model import AUTO_TRUE_SCALE_MAX_KM
from geo2stl.geo import bbox_diagonal_km, bbox_size_m
from geo2stl.projections import largest_valid_rect
from geo2stl.water_layers import RIVER_FETCH

_EXPORT_DEFAULTS = REGION_DEFAULTS["export"]

logger = logging.getLogger(__name__)


def resolve_dem(data: dict) -> tuple[list, int, int] | None:
    """Find the DEM an export refers to, without the client resending the array.

    Preferred: ``dem_id``, the handle /api/terrain/dem returned; it names the
    exact grid the user saw (see core/dem/dem_store.py) and raises DemGone if it
    has expired. Fallback while clients migrate: rebuild the disk-cache key from
    bbox + DEM settings, which misses if any setting disagrees.

    Returns ``(dem_values_list, height, width)``, or ``None`` on a cache miss.
    """
    from app.server.core.dem.dem_store import DemGone, dem_store  # lazy: patched test_dem_store.py
    from app.server.core.storage.cache import (
        read_array_cache,  # lazy: patched test_registration_street_place.py
    )

    gone = None
    if data.get("dem_id"):
        try:
            grid, _ = dem_store.get(data["dem_id"])
            h, w = grid.shape
            return grid.ravel().tolist(), h, w
        except DemGone as exc:
            # Handles do not survive a restart; the disk cache does. Try it
            # before telling the user to reload.
            gone = exc

    bbox = data.get("bbox") or data
    north = bbox.get("north")
    south = bbox.get("south")
    east  = bbox.get("east")
    west  = bbox.get("west")
    if None in (north, south, east, west):
        if gone is not None:
            raise gone
        return None

    # The key and its defaults live in core/dem/dem_cache.py, which the terrain
    # router also calls when it writes the entry. Reconstructing the key here
    # by hand is what made this path fail twice before; do not reintroduce a
    # local copy of the field list or the defaults.
    dem = data.get("dem") or data
    cache_key = dem_cache_key(north, south, east, west, dem)

    cached = read_array_cache("dem", cache_key)
    if cached is None or cached[0].get("dem") is None:
        logger.debug("DEM cache miss for export (key %s)", cache_key[:8])
        if gone is not None:
            raise gone
        return None

    dem_arr = cached[0]["dem"]  # np.ndarray (H, W), raw Plate Carree

    # The cache holds the grid before projection (projection is deliberately
    # not in the key, see core/dem/dem_cache.py), and /api/terrain/dem projects it
    # on the way out. Returning it as-is meant the mesh and every export were
    # built from the unprojected grid - a different shape from the map the user
    # was looking at whenever a projection was selected, which is the default.
    # ``target_dim`` gives the same exact shape the route returned: ``dim`` is
    # the longest side after projection (user decision 2026-10-13).
    from geo2stl.projections import project_grid  # lazy: patched test_cities.py
    projection = dem.get("projection") or "none"
    norm = normalize_dem_settings(dem)
    clip = dem.get("clip_valid_region", True)
    dem_arr = project_grid(
        dem_arr.astype("float32"), north, south, east, west, projection,
        bool(clip), categorical=False,
        maintain_dimensions=norm["maintain_dimensions"],
        target_dim=norm["dim"],
    )

    h, w = dem_arr.shape
    logger.info("DEM resolved from cache for export (key %s, %dx%d, %s)",
                cache_key[:8], w, h, projection)
    return dem_arr.ravel().tolist(), h, w


#: ``vector_rivers: "auto"`` cuts rivers as vector solids when the bbox's longest
#: ground side is at least this long (km), and keeps the raster carve below it.
#: No existing cutoff marks where the river network turns large: HydroRIVERS is the
#: river source at every size, and the nearest thresholds answer other questions
#: (OSM lakes 500 km2, carve prewarm 500,000 km2, trails 300 km diagonal). At 200 km
#: and up the raster carve is at most a few pixels wide per river and steps along
#: the pixel grid, which is what the vector solids fix (user, 2026-10-17: vector
#: rivers on by default for large regions); below it a box is usually a valley or
#: a city, where the raster carve is fine and the vector cut only adds faces and time.
VECTOR_RIVERS_AUTO_MIN_SIDE_KM = 200.0

#: Projections whose grid is a linear map of lon/lat (city2stl.city_model.Terrain.project
#: places vector features with one); the others fall back to the raster river carve.
_LINEAR_PROJECTIONS = ("none", "cosine")


def resolve_vector_rivers(value, bbox: dict | None) -> bool:
    """The request's ``vector_rivers`` ("auto", true / false, or their string forms) as a bool.

    "auto" (the default, also for a missing or unknown value) is on when the bbox's
    longest ground side is at least :data:`VECTOR_RIVERS_AUTO_MIN_SIDE_KM`; without a
    bbox it is off.
    """
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower() if value is not None else "auto"
    if text in ("true", "on", "1", "yes"):
        return True
    if text in ("false", "off", "0", "no"):
        return False
    if not bbox:
        return False
    return max(bbox_size_m(bbox)) / 1000.0 >= VECTOR_RIVERS_AUTO_MIN_SIDE_KM


def vector_rivers_blocker(dem_settings: dict) -> str | None:
    """Why the grid cannot carry vector rivers (None when it can).

    Vector features are placed by a linear lon/lat map, exact only for an unprojected
    grid and for "cosine" without maintain_dimensions (a plain resize).
    """
    projection = dem_settings.get("projection") or "none"
    if projection not in _LINEAR_PROJECTIONS or (
            projection == "cosine" and dem_settings.get("maintain_dimensions")):
        return f"projection {projection!r} is not a linear lon/lat grid"
    return None


# Composite sources that rasterise OSM features. Meshes get those features from
# the vector stage (city2stl.city_model); baked into the terrain as well, every
# building would print twice, once as a pixel block. They stay available for
# the 2D composite preview and ML rasters.
FEATURE_SOURCES = frozenset({"osm_buildings", "osm_roads", "osm_waterways", "osm_walls"})


def mesh_composite_layers(layers: list | None) -> list | None:
    """The terrain-stage part of a composite spec (feature channels removed)."""
    kept = [spec for spec in (layers or [])
            if (spec.get("source") if isinstance(spec, dict) else getattr(spec, "source", None))
            not in FEATURE_SOURCES]
    return kept or None


def check_dem_grid(dem_values, height, width, max_dim: int | None = None) -> None:
    """Raise ``ValueError`` unless ``dem_values`` is a ``height`` x ``width`` grid with
    each side at most ``max_dim`` (default ``config.MAX_DIM``), as the DEM endpoints allow.

    Export used to reshape whatever the request sent (PA-5): a mismatched count failed
    deep in numpy, and an oversized grid could run the server out of memory. An empty
    ``dem_values`` passes (callers report "Missing DEM data" themselves).
    """
    if dem_values is None or len(dem_values) == 0:
        return
    if max_dim is None:
        from app.server.config import MAX_DIM as max_dim  # lazy: patched test_export.py
    try:
        h, w = int(height), int(width)
    except (TypeError, ValueError):
        raise ValueError(f"DEM height/width must be integers, got {height!r} x {width!r}") from None
    if h < 1 or w < 1 or h != height or w != width:
        raise ValueError(f"DEM height/width must be positive integers, got {height!r} x {width!r}")
    if h > max_dim or w > max_dim:
        raise ValueError(f"DEM grid {h} x {w} is over the {max_dim} px limit per side")
    if len(dem_values) != h * w:
        raise ValueError(f"DEM has {len(dem_values)} values, expected {h} x {w} = {h * w}")


@dataclass
class ExportContext:
    """Typed container for parsed export parameters.

    Replaces the raw dict returned by _parse_export_params, giving IDE
    autocompletion and catching typos at attribute-access time.
    """
    dem_values: list[float]
    height: int
    width: int
    model_height: float = _EXPORT_DEFAULTS["model_height"]
    base_height: float = _EXPORT_DEFAULTS["base_height"]
    exaggeration: float = _EXPORT_DEFAULTS["exaggeration"]
    sea_level_cap: bool = _EXPORT_DEFAULTS["sea_level_cap"]
    name: str = "terrain"
    # Horizontal scale: 1 DEM pixel → mm_per_pixel mm in the printed model.
    # Default 1.0 means "1 px = 1 mm" — i.e. an N×M DEM produces an N×M mm STL.
    mm_per_pixel: float = _EXPORT_DEFAULTS["mm_per_pixel"]
    # Optional composite layer spec — when present the server runs the merge
    # pipeline before scaling/extrusion so the 3D model matches what the user
    # configured in the Composite tab.
    composite_layers: list | None = None
    bbox: dict | None = None
    # Set when a composite spec was sent but could not be built. The request
    # still succeeds on the plain DEM, so callers must surface this; a model
    # that silently lacks the configured layers looks like a correct one.
    composite_error: str | None = None
    # Vertical scale: "auto" (true scale under 20 km diagonal, fit above), "true", "fit".
    z_mode: str = _EXPORT_DEFAULTS["z_mode"]
    median_size: int = _EXPORT_DEFAULTS["median_size"]
    # Terrain-relative carve (rivers, lakes; negative m, same grid as dem_values)
    # from the composite spec. Kept out of dem_values so the terrain stage can
    # add it after the median filter, which would erase a one-pixel channel.
    carve_m: Any = None
    # Print depth (mm) of the main river (99.5th-percentile carve); the rest keeps its ratios.
    # None: the carve stays in metres and shrinks with the vertical scale, which made
    # the Amazon's rivers 0.016 mm deep at 30 mm of relief (2026-10-02).
    river_depth_mm: float | None = None
    # Standing water (lakes, ESA open water) on the composite grid, for the viewer's colours.
    still_water: Any = None
    # Rivers cut as vector solids (the feature stage) instead of the raster carve. The
    # request's "auto" / true / false is resolved here (resolve_vector_rivers); it is
    # True only when the composite has a river layer and the grid can place vectors.
    vector_rivers: bool = False
    # Vector rivers: reaches cut shallower than this (mm) are left out.
    vector_rivers_min_depth_mm: float = 0.1
    # Vector rivers: the carve without the river layers (lakes), and the river layers
    # ({"source", "options", "weight"}) whose reaches the feature stage cuts.
    lake_carve_m: Any = None
    river_layers: list | None = None
    # Why vector rivers were asked for (explicitly or by "auto") but not used; and,
    # after the export, what the feature stage cut (see export.mesh_terrain_stage).
    vector_rivers_note: str | None = None
    vector_rivers_report: dict | None = None
    # F-CUT (core/export/cut.py): the active cut (None = whole region), the whole region's bbox and
    # grid shape before the crop, and its elevation relief (m) so "fit" keeps the region's
    # vertical scale.
    cut: Any = None
    region_bbox: dict | None = None
    region_shape: tuple | None = None
    region_relief_m: float | None = None

    @classmethod
    def from_request(cls, data: dict) -> ExportContext:
        """Construct from an incoming request dict.

        The DEM comes from, in priority order: a composite spec, an inline
        ``dem_values`` array (edited grids), or :func:`resolve_dem` (``dem_id``
        handle, else bbox + settings).
        """
        dem_values = data.get("dem_values", [])
        height = data.get("height", 0)
        width = data.get("width", 0)

        # Composite mode (highest priority): rebuild the DEM from the merge spec
        # so the 3D output reflects the user's Composite-tab configuration.
        composite_layers = mesh_composite_layers(data.get("composite_layers"))
        composite_error = None
        carve_m = None
        water: dict = {}
        dem_settings = data.get("dem") or {}
        vector_rivers = resolve_vector_rivers(data.get("vector_rivers", "auto"), data.get("bbox"))
        river_layers = [
            {"source": src, "options": dict(_spec_field(s, "options") or {}),
             "weight": float(_spec_field(s, "weight") if _spec_field(s, "weight") is not None
                             else 1.0)}
            for s in (composite_layers or [])
            if (src := _spec_field(s, "source")) in _river_sources()]
        vector_note = None
        if vector_rivers and not river_layers:
            vector_rivers = False   # nothing to cut: no river layer in the composite
        elif vector_rivers and (blocker := vector_rivers_blocker(dem_settings)):
            vector_rivers, vector_note = False, f"raster river carve: {blocker}"
        if vector_rivers:
            water["need_lake_carve"] = True
        if composite_layers and data.get("bbox"):
            try:
                from app.server.core.dem.composite import (
                    compute_composite_dem,  # lazy: optional app.server.core.dem.composite
                )
                dim = int(data.get("composite_dim") or dem_settings.get("dim") or 600)
                composite, carve = compute_composite_dem(
                    data["bbox"], dim, composite_layers,
                    projection=dem_settings.get("projection") or "none",
                    clip_valid_region=bool(dem_settings.get("clip_valid_region", True)),
                    maintain_dimensions=bool(
                        dem_settings.get("maintain_dimensions", False)),
                    split_carve=True,
                    water_out=water,
                )
                dem_values = composite.flatten().tolist()
                height, width = composite.shape
                carve_m = carve if carve.any() else None
            except Exception as exc:
                logger.exception("Composite resolve failed; falling back: %s", exc)
                composite_error = f"{type(exc).__name__}: {exc}"[:300]

        # Settings-only mode: resolve DEM from cache
        if not dem_values:
            resolved = resolve_dem(data)
            if resolved is not None:
                dem_values, height, width = resolved

        check_dem_grid(dem_values, height, width)

        bbox = data.get("bbox") or None
        if not bbox and data.get("dem_id"):
            from app.server.core.dem.dem_store import (  # lazy: patched test_dem_store.py
                DemGone,
                dem_store,
            )
            try:
                bbox = dem_store.get(data["dem_id"])[1]
            except DemGone:
                logger.warning("dem_id %s is gone and the request carries no bbox; "
                               "continuing without a cut bbox", data["dem_id"])
                bbox = None

        # F-CUT: crop the region's grid to the active cut (before the wings crop, which
        # then works on the cut piece). mm_per_pixel is corrected so mm per metre stays the
        # region's (cut.cut_size); "auto" vertical scale is decided on the whole region.
        cut = parse_cut(data, bbox)
        mm_per_pixel = float(data.get("mm_per_pixel", _EXPORT_DEFAULTS["mm_per_pixel"]))
        z_mode = str(data.get("z_mode", _EXPORT_DEFAULTS["z_mode"]))
        region_bbox = region_shape = region_relief = None
        name = data.get("name", "terrain")
        if cut is not None:
            region_bbox, region_shape = dict(bbox), (height, width)
            arr = np.asarray(dem_values, dtype=np.float64)
            arr = arr[np.isfinite(arr)]
            if data.get("sea_level_cap"):
                arr = np.maximum(arr, 0.0)
            region_relief = float(arr.max() - arr.min()) if arr.size else None
            if z_mode == "auto":
                z_mode = "true" if bbox_diagonal_km(bbox) < AUTO_TRUE_SCALE_MAX_KM else "fit"
            dem_values, height, width, bbox, carve_m = crop_grid(
                dem_values, height, width, region_bbox, cut, dem_settings, water, carve_m)
            mm_per_pixel = cut_size(mm_per_pixel, region_bbox, region_shape, bbox,
                                    (height, width))
            name = cut_filename(name, cut)

        # Opt-in: the largest wing-free rectangle keeps only ~43% of a Europe-sized LAEA
        # region (user, 2026-10-17), so it stays off until the projected frame's Inside mode
        # (F-FRAME) turns it on.
        if bool(dem_settings.get("crop_wings", False)):
            dem_values, height, width, bbox = _crop_wings(
                dem_values, height, width, bbox, water, carve_m)
            carve_m = water.pop("_carve_m", carve_m)

        return cls(
            dem_values=dem_values,
            height=height,
            width=width,
            model_height=float(data.get("model_height", _EXPORT_DEFAULTS["model_height"])),
            base_height=float(data.get("base_height", _EXPORT_DEFAULTS["base_height"])),
            exaggeration=float(data.get("exaggeration", _EXPORT_DEFAULTS["exaggeration"])),
            sea_level_cap=bool(data.get("sea_level_cap", _EXPORT_DEFAULTS["sea_level_cap"])),
            name=name,
            mm_per_pixel=mm_per_pixel,
            composite_layers=composite_layers,
            bbox=bbox,
            composite_error=composite_error,
            z_mode=z_mode,
            median_size=int(data.get("median_size", _EXPORT_DEFAULTS["median_size"])),
            carve_m=carve_m,
            river_depth_mm=float(data["river_depth_mm"]) if data.get("river_depth_mm") else None,
            still_water=water.get("still"),
            vector_rivers=vector_rivers and carve_m is not None,
            vector_rivers_min_depth_mm=max(0.0, float(
                data["vector_rivers_min_depth_mm"])
                if data.get("vector_rivers_min_depth_mm") is not None else 0.1),
            lake_carve_m=water.get("lake_carve") if vector_rivers else None,
            river_layers=river_layers if vector_rivers else None,
            vector_rivers_note=vector_note,
            cut=cut, region_bbox=region_bbox, region_shape=region_shape,
            region_relief_m=region_relief,
        )


def _crop_wings(dem_values, height: int, width: int, bbox: dict | None,
                water: dict, carve_m):
    """Crop a projected grid to the largest rectangle free of projection wings.

    sinusoidal / laea / lcc return a full rectangle whose out-of-bbox cells are NaN
    ("wings", joined to the border). ``prepare_dem`` would fill them with the lowest
    elevation, printing a flat slab in the corners, so the grid is cut to the largest
    axis-aligned rectangle with none (``geo2stl.projections.largest_valid_rect``).
    Interior NaN voids are not wings and keep the fill. Interim, until the projected
    frame feature (docs/issues.md, Projections).

    Every array on the grid (``water["still"]``, ``water["lake_carve"]``, ``carve_m``) is
    cropped alike (``carve_m`` comes back as ``water["_carve_m"]``), and ``bbox``
    shrinks by the kept fraction of rows / columns (plate carree, the way
    ``GeoGrid`` reads it), so ``m_per_px`` and vector features stay on the cropped grid.
    A grid without wings is returned untouched. Returns ``(dem_values, height, width, bbox)``.
    """
    import numpy as np


    if not height or not width or len(dem_values) != height * width:
        return dem_values, height, width, bbox
    grid = np.asarray(dem_values, dtype=np.float64).reshape(height, width)
    r0, r1, c0, c1 = largest_valid_rect(grid)
    if (r0, r1, c0, c1) == (0, height, 0, width):
        return dem_values, height, width, bbox
    logger.info("Cropped projection wings: %dx%d -> %dx%d", width, height, c1 - c0, r1 - r0)
    for key in ("still", "lake_carve"):
        arr = water.get(key)
        if arr is not None and np.shape(arr) == (height, width):
            water[key] = np.asarray(arr)[r0:r1, c0:c1]
    if carve_m is not None and np.shape(carve_m) == (height, width):
        carve_m = np.asarray(carve_m)[r0:r1, c0:c1]
    water["_carve_m"] = carve_m
    if bbox and all(bbox.get(k) is not None for k in ("north", "south", "east", "west")):
        dlon = (bbox["east"] - bbox["west"]) / width
        dlat = (bbox["north"] - bbox["south"]) / height
        bbox = {**bbox, "west": bbox["west"] + c0 * dlon, "east": bbox["west"] + c1 * dlon,
                "north": bbox["north"] - r0 * dlat, "south": bbox["north"] - r1 * dlat}
    return grid[r0:r1, c0:c1].ravel().tolist(), r1 - r0, c1 - c0, bbox


def _spec_field(spec, name: str):
    """A composite layer spec's field, whether the spec is a dict or a model."""
    return spec.get(name) if isinstance(spec, dict) else getattr(spec, name, None)


def _river_sources() -> frozenset:
    return frozenset(RIVER_FETCH)


def _parse_export_params(data: dict) -> ExportContext:
    """Extract and type-cast the common export parameters from a request dict."""
    return ExportContext.from_request(data)
