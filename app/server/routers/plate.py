"""plate.py — the Plate align page (Tools menu, F-UNIFY Phase 4 part 3). Thin over
``core/registration/plate_align.py`` (listing, images, jobs) and ``city2stl.registration.align_edit`` (the
shared save / refine / re-fetch code of the standalone drag-align tool).

* ``GET  /api/plate/plates``                       plates that can be placed, with saved flag
* ``GET  /api/plate/plates/{slug}``                shapes, window, auto result, saved placement
* ``GET  /api/plate/plates/{slug}/image/{name}``   a pack raster (stl, buildings, water, satellite)
* ``POST /api/plate/plates/{slug}/score``          overlap and mean edge gap for a matrix
* ``POST /api/plate/plates/{slug}/save``           store the placement with the plate
* ``POST /api/plate/plates/{slug}/refine``         ECC refine, a job
* ``POST /api/plate/plates/{slug}/refetch``        fresh OSM + satellite for a window, a job
* ``GET  /api/plate/jobs/{id}``                    job status with its result

The Auto placement is the existing ``/api/registration/plate/*`` job. Matrices are 2x3 affines
STL px -> OSM px. No Google request is made by any route here.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.api_models.errors import Problem
from app.api_models.plate import PlateDetail, PlateJob, PlateList, PlateSaved, PlateScore
from app.server.core.registration import plate_align as pa
from app.server.core.responses import locate

router = APIRouter(tags=["plate"])
_ERR = {"model": Problem}
_MODEL: dict[str, Any] = {"response_model_exclude_unset": True}


class MatrixRequest(BaseModel):
    matrix: list[list[float]] = Field(min_length=2, max_length=2)


class RefetchRequest(MatrixRequest):
    margin: float = Field(1.5, ge=1.0, le=4.0)
    center: list[float] | None = None


class SaveRequest(BaseModel):
    payload: dict


def _need(slug: str) -> None:
    if not pa.valid_slug(slug):
        raise HTTPException(404, "Unknown plate")


@router.get("/api/plate/plates", response_model=PlateList, **_MODEL)
async def plates():
    """List the printed plates."""
    return {"plates": pa.list_plates()}


@router.get("/api/plate/plates/{slug}", response_model=PlateDetail, responses={404: _ERR}, **_MODEL)
async def plate(slug: str):
    """Details of one plate."""
    _need(slug)
    return pa.plate_detail(slug)


@router.get("/api/plate/plates/{slug}/image/{name}",
            responses={200: {"content": {"image/png": {}}}, 404: _ERR})
async def image(slug: str, name: str):
    """Return one stored image of a plate."""
    p = pa.image_path(slug, name)
    if p is None:
        raise HTTPException(404, "No such image")
    return FileResponse(p, media_type="image/png", headers={"Cache-Control": "no-cache"})


@router.post("/api/plate/plates/{slug}/score", response_model=PlateScore, responses={404: _ERR}, **_MODEL)
async def score(slug: str, req: MatrixRequest):
    """Score a plate against the reference."""
    _need(slug)
    return pa.score(slug, req.matrix)


@router.post("/api/plate/plates/{slug}/save", response_model=PlateSaved, responses={404: _ERR}, **_MODEL)
async def save(slug: str, req: SaveRequest):
    """Save plate edits."""
    _need(slug)
    return pa.save_placement(slug, req.payload)


@router.post("/api/plate/plates/{slug}/refine", response_model=PlateJob, status_code=202,
             responses={404: _ERR}, **_MODEL)
async def refine(slug: str, req: MatrixRequest, response: Response):
    """Refine a plate registration."""
    _need(slug)
    job = pa.start_refine(slug, req.matrix)
    locate(response, job.task_id)
    return pa.snapshot(job)


@router.post("/api/plate/plates/{slug}/refetch", response_model=PlateJob, status_code=202,
             responses={404: _ERR}, **_MODEL)
async def refetch(slug: str, req: RefetchRequest, response: Response):
    """Refetch the source data of a plate."""
    _need(slug)
    job = pa.start_refetch(slug, req.matrix, req.margin, req.center)
    locate(response, job.task_id)
    return pa.snapshot(job)


@router.get("/api/plate/jobs/{task_id}", response_model=PlateJob, deprecated=True, responses={404: _ERR}, **_MODEL)
async def job(task_id: str):
    """Status of a plate background job."""
    j = pa.jobs.get(task_id)
    if j is None:
        raise HTTPException(404, "Unknown or expired job")
    return pa.snapshot(j)
