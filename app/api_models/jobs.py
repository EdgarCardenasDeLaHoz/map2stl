"""The status body every background job shares (``app/server/core/jobs.py::Job.snapshot``)."""

from __future__ import annotations

from app.api_models.base import ApiModel, Number


class JobStatus(ApiModel):
    """``GET /api/jobs/{task_id}`` and ``POST /api/jobs/{task_id}/cancel``: ``kind`` plus the job snapshot.

    Kinds add their own fields (an export adds ``pieces`` and ``piece_info``); they are carried as extras.
    """

    kind: str
    task_id: str
    status: str
    progress: int
    message: str
    error: str | None = None
    alive: bool
    elapsed_s: Number
    idle_s: Number
