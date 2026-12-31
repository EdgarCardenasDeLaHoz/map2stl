"""Response models of ``/api/height/*``."""

from __future__ import annotations

from app.api_models.base import ApiModel, Number


class ProviderInfo(ApiModel):
    name: str
    covers: bool
    confidence: Number
    resolution_m: Number


class HeightSourcesResponse(ApiModel):
    """``POST /api/height/sources``."""

    providers: list[ProviderInfo]


class HeightFetchStats(ApiModel):
    providers_used: list[str]
    providers_failed: list[str]
    min_m: Number | None = None
    max_m: Number | None = None
    mean_m: Number | None = None
    valid_pixels: int
    total_pixels: int


class HeightFetch(ApiModel):
    """``POST /api/height/fetch``: the merged height raster (base64 float32) and its stats."""

    width: int
    height: int
    source_name: str
    resolution_m: Number
    coverage_pct: Number
    stats: HeightFetchStats
    raster_b64: str
    dtype: str
    projection: str
