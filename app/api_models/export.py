"""Response models of the async export routes (``/api/export/start``, ``status``, ``puzzle``)."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from app.api_models.base import ApiModel, Number


class ExportStarted(ApiModel):
    """``POST /api/export/start`` and ``/api/export/puzzle``: poll ``/api/export/status/{task_id}``."""

    task_id: str


class PieceInfo(ApiModel):
    """One cut puzzle piece: its key (``r1c1``) and box in mm."""

    key: str
    bbox_mm: list[Number] | None = None


class ExportStatus(ApiModel):
    """``GET /api/export/status/{task_id}``: the job snapshot without ``error`` (the message carries it)."""

    task_id: str
    status: str = Field(description="running | complete | error | cancelled")
    progress: int
    message: str
    alive: bool
    elapsed_s: Number
    idle_s: Number
    pieces: bool = Field(description="True when the finished puzzle has a pieces file to fetch.")
    piece_info: list[PieceInfo | dict[str, Any]] | None = None
