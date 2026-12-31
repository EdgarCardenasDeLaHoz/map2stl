"""Response models of ``/api/print/*`` (slice a piece in CuraEngine, read the gcode, open Cura)."""

from __future__ import annotations

from app.api_models.base import ApiModel, Number


class PrintSliceStarted(ApiModel):
    """``POST /api/print/slice``."""

    job_id: str


class PrintProfile(ApiModel):
    id: str
    label: str
    note: str


class PrintProfiles(ApiModel):
    """``GET /api/print/profiles``."""

    default: str
    profiles: list[PrintProfile]


class SliceStats(ApiModel):
    print_time_s: Number | None = None
    filament_mm: Number | None = None
    filament_g: Number | None = None
    layer_count: int | None = None
    seconds: Number | None = None


class PrintStatus(ApiModel):
    """``GET /api/print/status/{task_id}``: the job snapshot plus the piece; ``stats`` once done."""

    task_id: str
    status: str
    progress: int
    message: str
    error: str | None = None
    alive: bool
    elapsed_s: Number
    idle_s: Number
    piece: str
    done: bool
    stats: SliceStats | None = None


class CuraOpened(ApiModel):
    """``POST /api/print/open-in-cura``."""

    path: str
