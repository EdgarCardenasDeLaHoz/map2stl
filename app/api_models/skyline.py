"""Response models of ``/api/skyline/*`` (the Street View heights page)."""

from __future__ import annotations

from typing import Any

from app.api_models.base import ApiModel, Number


class SkylineReport(ApiModel):
    dir: str
    title: str
    version: int | None = None
    modified: str
    mtime: Number
    n_buildings: int | None = None
    tier_counts: Any = None
    index_url: str | None = None


class SkylineReports(ApiModel):
    """``GET /api/skyline/regions/{region}/reports``."""

    region: str
    reports: list[SkylineReport]
    next_report: str


class SkylineMap(ApiModel):
    """``GET /api/skyline/reports/{dir}/map``: footprints (``ring``) with their height and tier."""

    dir: str
    bbox_nsew: Any = None
    tier_counts: Any = None
    tiers: dict[str, Any]
    buildings: list[dict[str, Any]]


class SkylineEstimate(ApiModel):
    """``GET /api/skyline/estimate``: what a run would fetch and cost, before it starts."""

    region: str
    known: bool
    panoramas: int
    cached_panoramas: int
    images: int
    cached_images: int
    paid_fetches: int
    basis: str
    rough: bool
    basis_report: str | None = None
    month: str
    month_count: int
    cap: int
    share_of_cap: Number
    over_warn: bool
    note: str


class SkylineRun(ApiModel):
    """``POST /api/skyline/runs`` and ``GET /api/skyline/runs/{task_id}``; ``result`` once done."""

    task_id: str
    status: str
    progress: int
    message: str
    error: str | None = None
    alive: bool
    elapsed_s: Number
    idle_s: Number
    report: str | None = None
    step: int
    n_steps: int
    step_label: str | None = None
    done: int | None = None
    total: int | None = None
    gpu: str
    result: Any = None
