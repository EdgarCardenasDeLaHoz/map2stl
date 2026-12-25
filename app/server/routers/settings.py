"""
routers/settings.py — /api/settings/* endpoints.

Extracted from location_picker.py (backend refactor, step 6).
"""

from __future__ import annotations

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.server.core.validation import model_to_dict
from app.server.schemas import ColormapInfo, DatasetInfo, ProjectionInfo

logger = logging.getLogger(__name__)
router = APIRouter(tags=["settings"])


def _default_dem_source(bbox=None, model_height: float | None = None) -> str:
    """The best DEM source for *bbox*: a regional lidar ground model that covers it (Spain:
    IDEE MDT), else SRTMGL1 with an OpenTopography key, else Copernicus DEM from AWS (no key)."""
    from geo2stl import opentopo
    from geo2stl.dem import default_dem_source

    return default_dem_source(bool(opentopo.get_api_key()), bbox=bbox, model_height_mm=model_height)


def _default_region_settings(bbox=None, model_height: float | None = None) -> dict:
    """Return the browser client default grouped settings payload (for the region box
    *bbox* ``(north, south, east, west)`` when given: its best DEM source)."""
    return {
        # F-CUT: named rectangles inside the region; active null = the whole region.
        "cuts": {"active": None, "items": []},
        "dem": {
            "dim": 600,
            "depth_scale": 0.5,
            "water_scale": 0.05,
            "subtract_water": True,
            # The best source for the box: a regional lidar ground model, else SRTM 30 m
            # with an OpenTopography key, else the best local store.
            "dem_source": _default_dem_source(bbox, model_height),
            "show_sat": False,
        },
        "projection": {
            # Cosine: true east-west distances. "none" stretched every region without a
            # saved projection by 1/cos(lat) (Banff 1.6x, Norway 2.3x; user 2026-10-05).
            "projection": "cosine",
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
        "water": {
            "dim": 600,
            "dataset": "esa",
        },
        "esa": {
            "dim": 600,
            "refine": True,   # satellite edges + OSM land use (core/landcover.py)
        },
        "satellite": {
            "dim": 600,
        },
        "export": {
            "model_height": 30.0,
            "base_height": 10.0,
            "exaggeration": 1.0,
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
        },
        "hydrology": {
            # Fetch > Hydrology: which rivers exist and how wide, for the preview and
            # the print alike (depth: Composite "Depth x"); see decisions/frontend.md.
            "source": "hydrorivers",
            "min_order": 3,
            "width_scale": 1.0,
        },
    }


def _default_projections() -> list[dict]:
    return [
        model_to_dict(
            ProjectionInfo(
                id="none",
                name="None",
                description="No projection applied",
            )
        ),
        model_to_dict(
            ProjectionInfo(
                id="cosine",
                name="Cosine",
                description="Cosine latitude correction",
            )
        ),
    ]


def _load_projections() -> list[dict]:
    """Load projections from geo2stl; fall back to defaults on failure."""
    try:
        from geo2stl.projections import get_projection_info

        info = get_projection_info()
        return [
            model_to_dict(
                ProjectionInfo(
                    id=projection_id,
                    name=projection_meta.get("name", projection_id),
                    description=projection_meta.get("description", ""),
                )
            )
            for projection_id, projection_meta in info.items()
        ]
    except Exception:
        logger.exception("Failed to load dynamic projections; using defaults")
        return _default_projections()


def _list_colormaps() -> list[dict]:
    colormaps = [
        ColormapInfo(
            id="terrain",  description="Classic green-brown-white terrain"),
        ColormapInfo(
            id="viridis",  description="Perceptually uniform, colorblind-safe"),
        ColormapInfo(id="plasma",   description="High-contrast warm gradient"),
        ColormapInfo(
            id="magma",    description="Dark background, bright peaks"),
        ColormapInfo(
            id="inferno",  description="Black-to-yellow fire gradient"),
        ColormapInfo(id="cividis",  description="Colorblind-safe blue-yellow"),
        ColormapInfo(id="gray",     description="Grayscale hillshade"),
        ColormapInfo(id="ocean",    description="Blue depth gradient"),
        ColormapInfo(id="hot",      description="Black-red-yellow-white"),
        ColormapInfo(
            id="RdBu",     description="Diverging red-blue for anomaly maps"),
    ]
    return [model_to_dict(c) for c in colormaps]


def _list_datasets() -> list[dict]:
    datasets = [
        DatasetInfo(id="esa",       name="ESA WorldCover 2020",       description="10 m land cover classification",
                    source="ESA/WorldCover/v100/2020",          requires_auth=True),
        DatasetInfo(id="copernicus", name="Copernicus DEM GLO-30",     description="30 m global elevation model",
                    source="COPERNICUS/DEM/GLO30",              requires_auth=True),
        DatasetInfo(id="nasadem",   name="NASA SRTM / NASADEM",       description="30 m void-filled SRTM elevation",
                    source="NASA/NASADEM_HGT/001",             requires_auth=True),
        DatasetInfo(id="usgs",      name="USGS 3DEP 10 m",            description="10 m elevation (CONUS only)",
                    source="USGS/3DEP/10m",                    requires_auth=True),
        DatasetInfo(id="gebco",     name="GEBCO 2022",                 description="450 m global ocean bathymetry + land",
                    source="Local GEBCO GeoTIFFs",             requires_auth=False),
        DatasetInfo(id="jrc",       name="JRC Global Surface Water",   description="Water occurrence 1984–2021",
                    source="JRC/GSW1_4/GlobalSurfaceWater",    requires_auth=True),
    ]
    return [model_to_dict(d) for d in datasets]


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.get("/api/settings/projections")
async def list_projections():
    """Return available map projections."""
    return JSONResponse(content={"projections": _load_projections()})


@router.get("/api/settings/colormaps")
async def list_colormaps():
    """Return available colormaps for DEM rendering."""
    return JSONResponse(content={"colormaps": _list_colormaps()})


@router.get("/api/settings/datasets")
async def list_datasets():
    """Return available elevation and land-cover datasets."""
    return JSONResponse(content={"datasets": _list_datasets()})


@router.get("/api/settings/default")
async def get_default_settings(north: float | None = None, south: float | None = None,
                               east: float | None = None, west: float | None = None,
                               model_height: float | None = None):
    """Return the canonical grouped browser-client settings defaults.

    With the region's box (and its print height *model_height*, default 30 mm), the DEM source
    is the best one for that box where it would show in the print (user 2026-12-23: "make the
    best model available the default for all regions", "only use the finer meshes if it adds
    value at the resolution of the region").
    """
    bbox = None if None in (north, south, east, west) else (north, south, east, west)
    return JSONResponse(content={"settings": _default_region_settings(bbox, model_height)})


@router.get("/api/settings")
async def get_all_settings():
    """Combined settings endpoint for SDK initialization.

    Returns all available configuration at once (projections, colormaps, datasets).
    This is a convenience endpoint for clients that need all settings during startup.
    Fine-grained clients should use the individual /api/settings/* endpoints instead.
    """
    return JSONResponse(content={
        "projections": _load_projections(),
        "colormaps": _list_colormaps(),
        "datasets": _list_datasets(),
    })
