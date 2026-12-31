"""Response models of ``/api/geocode/*``."""

from __future__ import annotations

from typing import Any

from app.api_models.base import ApiModel, Number


class GeocodeResults(ApiModel):
    """``GET /api/geocode``: place matches, each ``{name, display_name, lat, lon, bbox, class, type, ...}``."""

    query: str
    results: list[dict[str, Any]]


class EdgeLandmarks(ApiModel):
    """``GET /api/geocode/edge-landmarks``: landmarks near the region's edge.

    ``skipped`` is set when the region is too large to check, ``unavailable`` when Overpass failed.
    """

    landmarks: list[dict[str, Any]]
    warn_m: Number
    band_m: Number
    skipped: str | None = None
    unavailable: str | None = None
