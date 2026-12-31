"""Response models of ``/api/diagnostics``."""

from __future__ import annotations

from typing import Any

from app.api_models.base import ApiModel, Number


class DiagnosticsAuth(ApiModel):
    opentopo_key: bool
    earth_engine: Any = None


class DemSourceStatus(ApiModel):
    label: str
    available: bool
    note: str | None = None


class DiagnosticsCache(ApiModel):
    path: str
    size_mb: Number
    size_complete: bool


class RegionProbe(ApiModel):
    bbox: dict[str, Number]
    span_deg: dict[str, Number]
    likely_local_coverage: bool
    recommendation: str


class Diagnostics(ApiModel):
    """``GET /api/diagnostics``: a status snapshot; ``region_probe`` only when a bbox is given."""

    ok: bool
    auth: DiagnosticsAuth
    dem_sources: dict[str, DemSourceStatus]
    cache: DiagnosticsCache
    region_probe: RegionProbe | None = None
