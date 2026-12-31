"""jobs.py — one status endpoint for every background job (``core/jobs.py``).

* ``GET /api/jobs/{id}`` — ``{kind, ...snapshot}`` for an export, city fetch or plate
  registration; 404 when no registry knows the id (finished jobs are swept after
  their kind's TTL).
* ``GET /api/jobs/{id}/events`` — server-sent events: one ``status`` event per change,
  the same body the kind's own status route returns (``status_body``), closing after a
  terminal state; ``: keepalive`` comments while idle; 404 for an unknown id.
* ``DELETE /api/jobs/{id}`` — cancel a running job of any kind (204); ``POST /api/jobs/{id}/cancel`` is the
  deprecated alias.

Every job start answers 202 with ``Location: /api/jobs/{id}``.

The per-kind endpoints (``/api/export/status``, ``/api/cities/status``,
``/api/registration/tasks``) stay; new pages (the Tools menu) use these.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from app.api_models.jobs import JobStatus
from app.server.core import jobs
from app.server.core.export.export_tasks import get_task_status as _export_status
from app.server.core.registration import plate_align
from app.server.core.storage.region_tags import get_status as _ski_status
from app.server.routers import benchmark as _benchmark
from app.server.routers import photo as _photo
from app.server.routers import skyline as _skyline

KEEPALIVE_S = 15.0   # idle wait before a ``: keepalive`` comment goes out

router = APIRouter(tags=["jobs"])

_NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"description": "No job has this id (finished jobs are swept after their TTL)."}}


def _found(task_id: str):
    hit = jobs.find(task_id)
    if hit is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return hit


# Not a response_model: each kind's own status body (its extra fields, its result) is returned as it is.
@router.get("/api/jobs/{task_id}", responses={**_NOT_FOUND, 200: {"model": JobStatus}})
async def job_status(task_id: str):
    """Snapshot of a background job (state, progress, result or error)."""
    kind, job = _found(task_id)
    return {"kind": kind, **status_body(kind, job)}


@router.delete("/api/jobs/{task_id}", status_code=204, response_class=Response, responses=_NOT_FOUND)
async def job_delete(task_id: str):
    """Cancel a running background job (a finished job is left as it is); answers 204."""
    _, job = _found(task_id)
    job.cancel()
    return Response(status_code=204)


@router.post("/api/jobs/{task_id}/cancel", response_model=JobStatus, response_model_exclude_unset=True,
             deprecated=True, responses=_NOT_FOUND)
async def job_cancel(task_id: str):
    """Deprecated: ``DELETE /api/jobs/{task_id}``. Ask a running background job to stop."""
    kind, job = _found(task_id)
    job.cancel()
    return {"kind": kind, **job.snapshot()}


# Per kind, the same serialiser the kind's own status route uses (kinds not listed
# return ``job.snapshot()`` unchanged, as their routes do).
_BODIES = {
    "export": lambda job: _export_status(job.task_id) or job.snapshot(),
    "benchmark": _benchmark.status_body,
    "skyline": _skyline.status_body,
    "photo": _photo.status_body,
    "plate-align": plate_align.snapshot,
    "ski-detect": lambda job: _ski_status(job.task_id) or job.snapshot(),
    "city-fetch": lambda job: job.snapshot(),
    "plate-reg": lambda job: {**jobs.Job.snapshot(job), **job.snapshot()},   # its own snapshot lacks alive/idle_s
}


def status_body(kind: str, job: jobs.Job) -> dict:
    """The status body of ``job`` as its kind's status route returns it."""
    fn = _BODIES.get(kind)
    return fn(job) if fn else job.snapshot()


@router.get("/api/jobs/{task_id}/events", responses={**_NOT_FOUND, 200: {"description": "Server-sent events.", "content": {"text/event-stream": {}}}})
async def job_events(task_id: str, request: Request):
    """Server-sent stream of a background job's progress events."""
    kind, job = _found(task_id)

    async def stream():
        since = job.version
        while True:
            yield jobs.format_sse(status_body(kind, job))
            if not job.running:
                return
            while True:
                if await request.is_disconnected():
                    return
                now = await run_in_threadpool(job.wait_change, since, KEEPALIVE_S)
                if now != since:
                    since = now
                    break
                yield jobs.format_sse(None)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
