"""Response models of ``/api/plate/*`` (the Plate align page). Field order follows what the routes
return, so the bytes on the wire do not change."""

from __future__ import annotations

from typing import Any

from app.api_models.base import ApiModel, Number


class PlateSummary(ApiModel):
    slug: str
    city: str | None = None
    region: str | None = None
    verdict: str | None = None
    saved: bool


class PlateList(ApiModel):
    """``GET /api/plate/plates``."""

    plates: list[PlateSummary]


class PlateDetail(ApiModel):
    """``GET /api/plate/plates/{slug}``: shapes, window, auto result, saved placement."""

    slug: str
    city: str | None = None
    region: str | None = None
    stl_shape: list[int]
    osm_shape: list[int]
    bbox_nsew: list[Number]
    cell_size_m: Number | None = None
    resolution: int
    guess: Any = None
    images: dict[str, str]
    saved: Any = None


class PlateScore(ApiModel):
    """``POST /api/plate/plates/{slug}/score``: overlap and mean edge gap for a matrix."""

    ok: bool
    iou: Number | None = None
    edge_gap_m: Number | None = None
    cell_size_m: Number | None = None


class PlateSaved(ApiModel):
    """``POST /api/plate/plates/{slug}/save``."""

    ok: bool
    path: str
    bytes: int


class PlateJob(ApiModel):
    """A plate job (refine, refetch): the job snapshot plus its ``result`` once done."""

    task_id: str
    status: str
    progress: int
    message: str
    error: str | None = None
    result: Any = None
