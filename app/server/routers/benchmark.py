"""benchmark.py — the Benchmark page (Tools menu, F-UNIFY Phase 4). Thin: the data and the
scoring live in ``core/city/benchmark_scores.py``.

* ``GET  /api/benchmark/regions`` — every region with truth source, building count, last MAE
  and scored date. Read from the saved summaries; no network.
* ``GET  /api/benchmark/regions/{id}`` — headline numbers, one row per height source, the
  previous score (for the delta), the report link and the reports that can be scored again.
* ``GET  /api/benchmark/regions/{id}/gap?heights_from=`` — how many buildings have no cached
  truth and how many 3D Tiles fetches measuring them would take.
* ``POST /api/benchmark/score`` — ``{region, heights_from, allow_paid_fetches=false}``: a job
  on the shared runner (poll ``GET /api/jobs/{id}``). Cached truth only unless the caller
  allows fetches; without cached truth it fails and says how many fetches it would need.
* ``GET  /api/benchmark/usage`` — 3D Tiles root requests this month vs the free cap
  (``value`` is null while nothing counts them).
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.api_models.benchmark import (
    BenchmarkGapResponse,
    BenchmarkRegionDetail,
    BenchmarkRegions,
    BenchmarkScoreJob,
    BenchmarkUsage,
)
from app.api_models.errors import Problem
from app.server.core.city import benchmark_scores as scores
from app.server.core.jobs import Job, JobRegistry
from app.server.core.responses import accepted


def status_body(job: Job) -> dict:
    """The benchmark job status body (also streamed by ``/api/jobs/{id}/events``)."""
    return {"task_id": job.task_id, **job.snapshot()}


router = APIRouter(tags=["benchmark"])
_ERR = {"model": Problem}
_jobs = JobRegistry("benchmark", ttl=900)


class ScoreRequest(BaseModel):
    region: str
    heights_from: str = "latest"
    allow_paid_fetches: bool = False


@router.get("/api/benchmark/regions", responses={200: {"model": BenchmarkRegions}})
async def list_regions():
    """List the benchmark regions with their stored scores."""
    return {"regions": scores.list_regions()}


@router.get("/api/benchmark/regions/{region}",
            responses={200: {"model": BenchmarkRegionDetail}, 404: _ERR})
async def region_detail(region: str):
    """Scores and metadata for one benchmark region."""
    detail = scores.region_detail(region)
    if detail is None:
        raise HTTPException(404, "Unknown benchmark region")
    return detail


@router.get("/api/benchmark/regions/{region}/gap",
            responses={200: {"model": BenchmarkGapResponse}, 404: _ERR})
async def region_gap(region: str, heights_from: str = "latest"):
    """Gap between the current height model and the benchmark reference for one region."""
    if scores.region_detail(region) is None:
        raise HTTPException(404, "Unknown benchmark region")
    return {"gap": scores.gap_for(region, heights_from)}


@router.post("/api/benchmark/score", status_code=202,
             responses={202: {"model": BenchmarkScoreJob}, 404: _ERR})
async def start_score(req: ScoreRequest):
    """Start a background task that scores the height model against the benchmark."""
    if scores.region_detail(req.region) is None:
        raise HTTPException(404, "Unknown benchmark region")
    params = req.model_dump()

    def work(job: Job) -> None:
        try:
            job.result = scores.score_region(
                req.region, req.heights_from, req.allow_paid_fetches, job
            )
        except (scores.NeedsPaidFetches, ValueError) as exc:
            job.error = str(exc)
            job.finish("error", str(exc))
            return
        job.update(100, "Scored")
        job.finish("done", "Scored")

    job = _jobs.start(lambda tid: Job(task_id=tid, params=params), work, join_identical=params)
    return accepted(status_body(job))


@router.get("/api/benchmark/usage", responses={200: {"model": BenchmarkUsage}})
async def usage():
    """Provider request budget used by benchmark scoring."""
    return scores.tiles_usage()
