"""Defaults, valid-value sets and colour tables. Part of ``app.session.terrain_session`` (split by concern); the names are re-exported there."""

from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger("app.session.terrain_session")

_ALLOWED_HTTP_METHODS = {"get", "post", "put", "delete", "patch"}

#: OSM layer names settings['city']['layers'] may hold (city2stl/fetch.py::_layer_jobs).
CITY_LAYERS = ("buildings", "roads", "waterways", "pois", "walls", "towers", "churches",
               "fortifications", "green", "builtup", "railways", "lakes", "landcover")

# Paths relative to this file (app/session/ → app/ → map2stl/)
_MAP2STL_DIR = Path(__file__).parent.parent.parent.parent   # map2stl/ (app/session/_terrain_session/ -> app/session/ -> app/ -> map2stl/)
_VENV_PYTHON = Path.home() / ".venvs" / "map2stl" / "Scripts" / "python.exe"  # scripts/setup-venv.ps1

_DEFAULT_SETTINGS: dict = {
    # ── Projection ────────────────────────────────────────────────────────
    # Applied to ALL layers (DEM, water mask, satellite, city raster).
    # projection: server-side warp applied to the raw lat/lon grid before returning.
    # maintain_dimensions: True = pad output to dim×dim; False = crop to valid data extent.
    # clip_valid_region: strip all-NaN edge rows/cols after projection — keeps result rectangular.
    "projection": {
        # "none"|"cosine"|"mercator"|"equal_area"|"equidistant"|"lambert"|"sinusoidal"|"miller"|"gall"|"laea"|"lcc"
        "projection":          "none",
        "maintain_dimensions": False,
        "clip_valid_region":   True,
    },
    # ── DEM fetch ─────────────────────────────────────────────────────────
    # Sent to /api/terrain/dem and /api/export/*
    # water_dataset is read from the "water" group — set it there, not here.
    "dem": {
        "dim":                 800,
        "depth_scale":         0.5,
        "water_scale":         0.05,
        "subtract_water":      True,
        # "local"|"h5_local"|"SRTMGL1"|...; the no-key default of geo2stl.dem.default_dem_source.
        # Sessions use default_settings(), which resolves it at use time (a key picks SRTMGL1).
        "dem_source":          "COP_AWS",
        # include ESA/JRC land-cover overlay in DEM response
        "show_sat":            False,
    },
    # ── 3-D model export ──────────────────────────────────────────────────
    # Terrain-stage fields of every mesh export (/api/export/start: puzzle, city).
    # sea_level_cap: clamp ocean surfaces to z=0 (prevents deep-ocean trenches in mesh)
    # z_mode: "auto" (true scale under 20 km diagonal, fit to model_height above) | "true" | "fit"
    "export": {
        "model_height":     30.0,
        "base_height":      10.0,
        "exaggeration":     1.0,
        "mm_per_pixel":     1.0,
        "z_mode":           "auto",
        "median_size":      3,
        "sea_level_cap":    False,
        "engrave_label":    False,
        "label_text":       "",               # empty = use region name
        "contours":         False,
        "contour_interval": 100.0,            # metres between contour lines
        "contour_style":    "engraved",       # "engraved" | "embossed"
    },
    # ── Puzzle split ──────────────────────────────────────────────────────
    # Sent to /api/export/start (format=puzzle): interlocking jigsaw pieces.
    "split": {
        "split_rows":     4,
        "split_cols":     4,
        "knob_width_mm":  20.0,
        "knob_depth_mm":  8.0,
        "clearance_mm":   0.45,
        "corner_radius_mm": 0.5,
        "knob_shape":     "notched",
        "chamfer_mm":     0.4,
    },
    # ── Water mask ────────────────────────────────────────────────────────
    # Sent to /api/terrain/water-mask
    # dim: pixel resolution; the server computes sat_scale from dim and bbox geometry
    # dataset also controls the ESA/JRC land-cover overlay in /api/terrain/dem (show_sat=True)
    "water": {
        "dim":     600,
        "dataset": "esa",    # "esa" | "jrc"
    },
    # ── Satellite imagery ────────────────────────────────────────────────
    # Sent to /api/terrain/satellite (ESRI WMTS real photo tiles)
    # dim: pixel resolution of the returned JPEG; independent from dem.dim
    "satellite": {
        "dim": 600,
    },
    # ── City / OSM features ───────────────────────────────────────────────
    # Sent to /api/cities and /api/cities/raster
    "city": {
        "layers":              ["buildings", "roads", "waterways"],
        # polygon simplification tolerance (metres)
        "simplify_tolerance":  0.5,
        "min_area":            5.0,    # minimum building area (m²) to include
        "building_scale":      1.0,    # building height multiplier (x1 = true height)
        "road_depression_m":   0.0,    # road surface depression (metres)
        "water_depression_m": -2.0,    # waterway depression (metres)
        "simplify_terrain":    True,   # reduce terrain triangle count in 3MF export
        # Street View / photo building heights: "auto" | "off" | a skyline report name
        "panorama_heights":    "auto",
    },
    # ── View / display ────────────────────────────────────────────────────
    # Not sent to any API — used by show_dem() and local visualisation only
    "view": {
        "colormap":               "terrain",
        "rescale_min":            None,    # override elevation min for colour scaling
        "rescale_max":            None,    # override elevation max for colour scaling
        "gridlines_show":         False,
        "gridlines_count":        5,
        "elevation_curve":        None,    # named remap curve
        "elevation_curve_points": None,    # [[x, y], ...] custom curve points
    },
    # ── Hydrology ─────────────────────────────────────────────────────────
    # source: "natural_earth" — global, 3 detail tiers, no download needed
    #         "hydrorivers"   — HydroRIVERS ~500 m detail, regional shapefile
    #                           downloaded on first use (~30–100 MB, cached permanently)
    # depression_m:    max river depression in metres (negative, e.g. -5.0)
    #
    # natural_earth only:
    #   scale_m:       10 (finest), 50, or 110 (coarsest)
    #
    # hydrorivers only:
    #   min_order:     minimum Strahler order to include (1=all streams … 9=Amazon only)
    #   order_exponent: how steeply depression scales with order (default 1.5)
    "hydrology": {
        "source":         "hydrorivers",
        "width_factor":   1.0,   # multiplier on rendered river line width
        "scale_m":        10,
        "depression_m": -5.0,
        "min_order":      3,
        "order_exponent": 1.5,
    },
}


def default_settings() -> dict:
    """A fresh copy of :data:`_DEFAULT_SETTINGS` with ``dem.dem_source`` resolved now.

    The app default depends on whether an OpenTopography key is configured
    (``geo2stl.dem.default_dem_source``), which can change after import, so it is read per call.
    """
    import copy

    from geo2stl import opentopo
    from geo2stl.dem import default_dem_source

    out = copy.deepcopy(_DEFAULT_SETTINGS)
    out["dem"]["dem_source"] = default_dem_source(bool(opentopo.get_api_key()))
    return out

_VALID_PROJECTIONS = frozenset({
    "none", "cosine", "mercator", "equal_area",
    "equidistant", "lambert", "sinusoidal", "miller", "gall", "laea", "lcc",
})
_VALID_DEM_SOURCES = frozenset({
    "local", "h5_local",
    "SRTMGL1", "SRTMGL3", "AW3D30", "COP30", "COP90", "SRTM15Plus",
    "IDEE_MDT", "COP_AWS",
})
_KNOWN_COLORMAPS = frozenset({
    "terrain", "viridis", "plasma", "magma", "inferno",
    "cividis", "gray", "ocean", "hot", "RdBu",
})

# ─────────────────────────────────────────────────────────────────────────────
# ESA WorldCover land-cover class colorization
# ─────────────────────────────────────────────────────────────────────────────
_ESA_CLASS_COLORS = {
    0:   (0,   50,  150),    # no data/ocean → dark blue
    10:  (34,  139, 34),   # tree cover → forest green
    20:  (107, 142, 35),   # shrubland → olive
    30:  (144, 238, 144),  # grassland → light green
    40:  (210, 180, 140),  # cropland → tan/wheat
    50:  (128, 128, 128),  # built-up → grey
    60:  (205, 175, 130),  # bare/sparse → sandy light brown
    70:  (240, 248, 255),  # snow/ice → alice blue-white
    80:  (30,  144, 255),  # water → bright dodge blue
    90:  (0,   206, 209),  # wetland → dark turquoise
    95:  (0,   100, 0),    # mangroves → dark green
    100: (188, 214, 182),  # moss → pale green
}

_ESA_CLASS_LABELS = {
    0:   ("Ocean/No data",  (0,   50,  150)),
    10: ("Tree cover",      (34,  139, 34)),
    20: ("Shrubland",       (107, 142, 35)),
    30: ("Grassland",       (144, 238, 144)),
    40: ("Cropland",        (210, 180, 140)),
    50: ("Built-up",        (128, 128, 128)),
    60: ("Bare/sparse",     (205, 175, 130)),
    70: ("Snow/ice",        (240, 248, 255)),
    80: ("Water",           (30,  144, 255)),
    90: ("Wetland",         (0,   206, 209)),
    95: ("Mangroves",       (0,   100, 0)),
    100: ("Moss/lichen",    (188, 214, 182)),
}

# ─────────────────────────────────────────────────────────────────────────────
# City layer visualization colors
# ─────────────────────────────────────────────────────────────────────────────
_CITY_LAYER_COLORS = {
    "waterways": (30,  144, 255),   # dodger blue
    "roads":     (180, 180, 180),   # light grey
    "walls":     (160,  80, 200),   # purple
    "buildings": (220,  80,  40),   # red-orange
}
