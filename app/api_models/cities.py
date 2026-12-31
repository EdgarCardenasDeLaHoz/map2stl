"""Response models of ``/api/cities/*`` (OSM city data, background fetch, raster, landmarks)."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from app.api_models.base import ApiModel, Number


class CityCached(ApiModel):
    """``GET /api/cities/cached``."""

    cached: bool
    cache_key: str
    source_key: str | None = None


class CityData(ApiModel):
    """``POST /api/cities``, ``GET /api/cities/result/{task_id}``: the layers as GeoJSON collections
    (``buildings``, ``roads``, ...), with the fetch's notes carried as extras."""

    diagonal_km: Number | None = None
    coarse_min_area_m2: Number | None = None


class HeightReports(ApiModel):
    """``GET /api/cities/height-reports``."""

    reports: list[dict[str, Any]]
    photo_readings: int
    rows: int


class CityLayerState(ApiModel):
    name: str
    state: str = Field(description="pending | fetching | done | failed | cached | cancelled")


class CityFetchStatus(ApiModel):
    """``POST /api/cities/start``, ``GET /status/{task_id}`` and ``POST /cancel/{task_id}``."""

    task_id: str
    status: str = Field(description="running | done | error | cancelled")
    layers: list[CityLayerState]
    mirror: str | None = None
    message: str | None = None
    error: str | None = None
    elapsed_s: Number
    diagonal_km: Number | None = None


class CityRasterBox(ApiModel):
    north: Number
    south: Number
    east: Number
    west: Number


class CityRaster(ApiModel):
    """``POST /api/cities/raster``: the burned height-delta grid (float32, base64)."""

    width: int
    height: int
    vmin: Number
    vmax: Number
    bbox: CityRasterBox
    values_b64: str


class Google3dAvailable(ApiModel):
    """``GET /api/cities/google3d-available``."""

    available: bool


class EnhancedBuildings(ApiModel):
    """``POST /api/cities/enhance-heights``: the buildings collection with the measured heights."""


class CityLandmarks(ApiModel):
    """``POST /api/cities/landmarks``."""

    landmarks: list[dict[str, Any]]
    survey_sources: list[Any]
    overrides: dict[str, Any]
    ids_missing: bool


class SurveySources(ApiModel):
    """``GET /api/cities/survey-sources``."""

    sources: list[Any]


class LandmarkPreview(ApiModel):
    """``POST /api/cities/landmarks/preview``: flat lists for three.js."""

    vertices: list[Number]
    faces: list[int]
    size_mm: Any = None
    mm_per_m: Number | None = None
    report: Any = None
