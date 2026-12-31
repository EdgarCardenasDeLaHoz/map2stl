"""Response models of ``/api/reports/*``. The inventories are scans of report folders, so the
per-report rows stay free-form; only the envelope the pages read is typed."""

from __future__ import annotations

from typing import Any

from app.api_models.base import ApiModel, Number


class ReportsIndex(ApiModel):
    """``GET /api/reports/index``: everything the Reports page needs, in one request."""

    generated: str
    totals: dict[str, Any]
    regions: list[dict[str, Any]]
    height_reports: list[dict[str, Any]]
    traces: list[dict[str, Any]]
    pdfs: list[dict[str, Any]]
    legacy_landing_url: str | None = None


class HeightsSummary(ApiModel):
    """``GET /api/reports/heights/{region_dir}``: a report's header and height statistics."""

    region: str | None = None
    bbox_nsew: Any = None
    n_building_records: int | None = None
    known_heights: Any = None
    n_known_heights: int
    schema_version: int
    tier_counts: dict[str, int]
    n_verified: int
    n_withheld: int
    tiers: dict[str, dict[str, Any]]
    survey: dict[str, Any]
    n_buildings: int
    height_sources: dict[str, int]
    height_p10: Number | None = None
    height_p90: Number | None = None
    height_median: Number | None = None
    height_max: Number | None = None


class RegistrationInventory(ApiModel):
    """``GET /api/reports/registration``: registration reports and align-tool packs."""

    generated: str
    roots: list[dict[str, Any]]
    reports: list[dict[str, Any]]
    packs: list[dict[str, Any]]
    totals: dict[str, Any]
