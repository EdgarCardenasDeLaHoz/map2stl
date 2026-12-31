"""
routers/settings.py — /api/settings/* endpoints.

Extracted from location_picker.py (backend refactor, step 6).
"""

from __future__ import annotations

import logging

from fastapi import APIRouter

from app.api_models.settings import (
    AllSettings,
    ColormapInfo,
    ColormapList,
    DatasetInfo,
    DatasetList,
    DefaultSettings,
    ProjectionInfo,
    ProjectionList,
)
from app.defaults import region_defaults
from app.server.core.validation import model_to_dict

logger = logging.getLogger(__name__)
router = APIRouter(tags=["settings"])


def _default_region_settings(bbox=None, model_height: float | None = None) -> dict:
    """Return the grouped region settings defaults (``app/defaults.py``; for the region box
    *bbox* ``(north, south, east, west)`` when given: its best DEM source)."""

    return region_defaults(bbox, model_height)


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
        from geo2stl.projections import get_projection_info  # lazy: optional geo2stl.projections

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

@router.get("/api/settings/projections", response_model=ProjectionList, response_model_exclude_unset=True)
async def list_projections():
    """Return available map projections."""
    return {"projections": _load_projections()}


@router.get("/api/settings/colormaps", response_model=ColormapList, response_model_exclude_unset=True)
async def list_colormaps():
    """Return available colormaps for DEM rendering."""
    return {"colormaps": _list_colormaps()}


@router.get("/api/settings/datasets", response_model=DatasetList, response_model_exclude_unset=True)
async def list_datasets():
    """Return available elevation and land-cover datasets."""
    return {"datasets": _list_datasets()}


@router.get("/api/settings/default", response_model=DefaultSettings, response_model_exclude_unset=True)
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
    return {"settings": _default_region_settings(bbox, model_height)}


@router.get("/api/settings", response_model=AllSettings, response_model_exclude_unset=True)
async def get_all_settings():
    """Combined settings endpoint for SDK initialization.

    Returns all available configuration at once (projections, colormaps, datasets).
    This is a convenience endpoint for clients that need all settings during startup.
    Fine-grained clients should use the individual /api/settings/* endpoints instead.
    """
    return {
        "projections": _load_projections(),
        "colormaps": _list_colormaps(),
        "datasets": _list_datasets(),
    }
