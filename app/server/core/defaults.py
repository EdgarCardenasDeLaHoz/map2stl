"""Region setting defaults: the one place the grouped defaults are written down.

``GET /api/settings/default``, the SDK (``default_settings``), the DEM cache key
(``dem_cache.DEM_SETTING_DEFAULTS``) and the export request parsers all read these values, so a
region starts the same in the browser, the SDK and a bare API call (F-DEFAULTS).
"""

from __future__ import annotations

import copy

#: ``dem.dem_source`` is ``None`` here: it depends on the box and the OpenTopography key, so
#: :func:`region_defaults` resolves it with ``geo2stl.dem.default_dem_source``.
REGION_DEFAULTS: dict = {
    # F-CUT: named rectangles inside the region; active null = the whole region.
    "cuts": {"active": None, "items": []},
    "dem": {
        "dim": 600,
        "depth_scale": 0.5,
        "water_scale": 0.05,
        "subtract_water": True,
        "dem_source": None,
        "show_sat": False,
    },
    "projection": {
        # Cosine: true east-west distances. "none" stretched every region without a saved
        # projection by 1/cos(lat) (Banff 1.6x, Norway 2.3x; user 2026-10-05).
        "projection": "cosine",
        "maintain_dimensions": False,
        "clip_valid_region": True,
    },
    "view": {
        "colormap": "terrain",
        "rescale_min": None,
        "rescale_max": None,
        "gridlines_show": True,
        "gridlines_count": 10,
        # Every grid starts on (user 2026-10-14). Display only: they never print.
        "pixel_grid_show": True,
        "real_grid_show": True,
        "elevation_curve": None,
        "elevation_curve_points": [],
        "elevation_curve_vmin": None,
        "elevation_curve_vmax": None,
    },
    "water": {"dim": 600, "dataset": "esa"},
    "esa": {
        "dim": 600,
        "refine": True,   # satellite edges + OSM land use (core/dem/landcover.py)
    },
    "satellite": {"dim": 600},
    "export": {
        "model_height": 30.0,
        "base_height": 10.0,
        "exaggeration": 1.0,
        "mm_per_pixel": 1.0,
        # "auto" (true scale under 20 km diagonal, fit to model_height above) | "true" | "fit"
        "z_mode": "auto",
        "median_size": 3,
        "sea_level_cap": False,
        "floor_val": 0.0,
        "engrave_label": False,
        "label_text": "",
        "contours": False,
        "contour_interval": 100.0,
        "contour_style": "engraved",
        "puzzle_z": None,
    },
    "split": {
        "split_rows": 4,
        "split_cols": 4,
        "knob_width_mm": 20.0,
        "knob_depth_mm": 8.0,
        "clearance_mm": 0.45,
        "corner_radius_mm": 0.5,
        "knob_shape": "notched",
        "chamfer_mm": 0.4,
    },
    "city": {
        "layers": ["buildings", "roads", "waterways"],
        "simplify_tolerance": 0.5,
        "min_area": 5.0,
        "roof_shapes": "auto",   # "auto" classifies untagged roofs, "off" leaves them flat
        "reference_landmarks": False,   # the Alhambra reference model (F-DETAIL D4)
        "building_scale": 1.0,
        "road_depression_m": 0.0,
        "water_depression_m": -2.0,
        "simplify_terrain": True,
        # Street View / photo building heights: "auto" | "off" | a skyline report name
        "panorama_heights": "auto",
    },
    "hydrology": {
        # Fetch > Hydrology: which rivers exist and how wide, for the preview and the print
        # alike. ``width_factor`` is the old name of ``width_scale``; readers still accept it.
        "source": "hydrorivers",
        "min_order": 3,
        "width_scale": 1.0,
        "scale_m": 10,
        "depression_m": -5.0,
        "order_exponent": 1.5,
    },
}


def region_defaults(bbox=None, model_height: float | None = None) -> dict:
    """A fresh copy of :data:`REGION_DEFAULTS` with ``dem.dem_source`` resolved now.

    *bbox* is ``(north, south, east, west)``: the best DEM source for that box (a regional
    lidar ground model that covers it, else SRTMGL1 with an OpenTopography key, else Copernicus
    DEM from AWS) at print height *model_height*. The key can change after import, so it is read
    per call.
    """
    from geo2stl import opentopo
    from geo2stl.dem import default_dem_source

    out = copy.deepcopy(REGION_DEFAULTS)
    out["dem"]["dem_source"] = default_dem_source(
        bool(opentopo.get_api_key()), bbox=bbox, model_height_mm=model_height)
    return out
