"""Response models of ``/api/composite/*``."""

from __future__ import annotations

from app.api_models.base import ApiModel, Number


class CompositeCityRaster(ApiModel):
    """``POST /api/composite/city-raster``: four flat float32 lists of ``width * height`` pixels."""

    buildings: list[Number]
    roads: list[Number]
    waterways: list[Number]
    walls: list[Number]
    width: int
    height: int


class DemMerge(ApiModel):
    """``POST /api/composite/dem-merge``: the merged DEM (base64 float32) and its stats."""

    dem_values_b64: str
    dimensions: list[int]
    min_elevation: Number | None = None
    max_elevation: Number | None = None
    mean_elevation: Number | None = None
    bbox: list[Number]
    source: str
    layer_count: int
    warnings: list[str]
