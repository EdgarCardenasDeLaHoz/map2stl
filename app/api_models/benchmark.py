"""Response models of ``/api/benchmark/*`` (the Benchmark page). Scores come from saved summaries,
so the per-row detail stays free-form and only the fields the page reads are typed."""

from __future__ import annotations

from typing import Any

from app.api_models.base import ApiModel, Number


class BenchmarkRegion(ApiModel):
    id: str
    name: str
    sub: str | None = None
    truth: str | None = None
    buildings: int | None = None
    mae_m: Number | None = None
    scored: str | None = None


class BenchmarkRegions(ApiModel):
    """``GET /api/benchmark/regions``."""

    regions: list[BenchmarkRegion]


class BenchmarkPrevious(ApiModel):
    stamp: str
    mae_m: Number | None = None


class BenchmarkHeightsFrom(ApiModel):
    id: str
    label: str


class BenchmarkRegionDetail(ApiModel):
    """``GET /api/benchmark/regions/{region}``; ``current`` is the newest scoring entry (free-form)."""

    id: str
    name: str
    sub: str | None = None
    current: Any = None
    previous: BenchmarkPrevious | None = None
    delta_mae_m: Number | None = None
    history: list[BenchmarkPrevious]
    heights_from: list[BenchmarkHeightsFrom]


class BenchmarkGap(ApiModel):
    buildings: int
    missing: int
    tile_fetches: int


class BenchmarkGapResponse(ApiModel):
    """``GET /api/benchmark/regions/{region}/gap``: ``gap`` is null when no report can be resolved."""

    gap: BenchmarkGap | None = None


class BenchmarkUsage(ApiModel):
    """``GET /api/benchmark/usage``: ``value`` is null while nothing counts the requests."""

    value: int | None = None
    limit: int | None = None
    month: str | None = None


class BenchmarkScoreJob(ApiModel):
    """``POST /api/benchmark/score``: the job snapshot; the scores are in ``result`` of the job status."""

    task_id: str
    status: str
    progress: int
    message: str
    error: str | None = None
    alive: bool
    elapsed_s: Number
    idle_s: Number
