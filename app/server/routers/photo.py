"""photo.py — the Photo solve page (Tools menu, F-UNIFY Phase 4 part 3). Thin over
``core/registration/photo_solve.py``, which calls the same ``api_*`` functions as the standalone pairing tool
(``tools/photo_label/server.py``).

* ``GET  /api/photo/regions``                         regions with photo count and map start
* ``GET  /api/photo/regions/{r}/photos``              photos with pair count and solve state
* ``POST /api/photo/regions/{r}/photos?name=``        add a photo (raw image bytes in the body)
* ``GET  /api/photo/regions/{r}/image?path=``         one photo's bytes
* ``GET  /api/photo/regions/{r}/labels?path=``        saved pairs (and camera) of a photo
* ``POST /api/photo/regions/{r}/labels``              save pairs (+ solved camera)
* ``POST /api/photo/regions/{r}/flag``                mark a photo unusable / usable
* ``POST /api/photo/regions/{r}/solve``               camera fit on the pairs + the heights table
* ``POST /api/photo/regions/{r}/project``             buildings the solved camera sees (outlines, ids)
* ``GET  /api/photo/regions/{r}/footprints``          footprints near a point, for the map
* ``POST /api/photo/regions/{r}/register``            auto start pose (skyline vs terrain), a job
* ``POST /api/photo/regions/{r}/screen`` / ``GET``    screen the region's photos (panorama, street level)
* ``GET/POST /api/photo/regions/{r}/heights``         read / keep the heights read from a photo
* ``POST /api/photo/regions/{r}/commons``             search Wikimedia Commons, a job
* ``POST /api/photo/regions/{r}/commons/add``         download one found photo into the region
* ``GET  /api/photo/jobs/{id}``                       job status with its result

No Google request is made by any route: jobs run inside ``google_usage.cache_only()`` and the
tool's Google 3D proxy and render-based registration are not exposed.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.api_models.photo import (
    Footprints,
    HeightsSaved,
    PhotoAdded,
    PhotoJob,
    PhotoList,
    PhotoRegionList,
    PhotoResult,
)
from app.server.core.jobs import Job, JobRegistry
from app.server.core.registration import photo_solve as ps
from app.server.core.responses import locate
from geo2stl import google_usage

router = APIRouter(tags=["photo"])

_NO_REGION = {404: {"description": "Unknown region (or photo)."}}
_BAD = {400: {"description": "The request was refused (message in detail)."}}
_jobs = JobRegistry("photo", ttl=900)


class PairIn(BaseModel):
    x: float
    y: float
    lat: float
    lon: float
    label: str | None = None
    h_ellipsoid_m: float | None = None
    auto: bool | None = None


class LabelsIn(BaseModel):
    photo: str
    labels: list[PairIn]
    image_px: list[int] | None = None
    camera: dict | None = None
    camera_source: str | None = None


class SolveIn(BaseModel):
    photo: str
    labels: list[PairIn]
    image_px: list[int] = Field(min_length=2, max_length=2)


class ProjectIn(BaseModel):
    camera: dict
    image_px: list[int] = Field(min_length=2, max_length=2)


class FlagIn(BaseModel):
    photo: str
    bad: bool = True
    reason: str = ""


class RegisterIn(BaseModel):
    photo: str
    refresh: bool = False


class HeightsIn(BaseModel):
    photo: str
    rows: list[dict]


class CommonsAddIn(BaseModel):
    url: str
    title: str


def _region(r: str) -> str:
    try:
        ps.cfg(r)
    except ps.UnknownRegion as exc:
        raise HTTPException(404, "Unknown region") from exc
    return r


def _photo(r: str, path: str) -> None:
    if ps.photo_file(r, path) is None:
        raise HTTPException(404, "No such photo")


def status_body(job: Job) -> dict:
    """The photo job status body (also streamed by ``/api/jobs/{id}/events``)."""
    return {**job.snapshot(), "result": job.result if job.status == "done" else None}


def _started(response: Response, body: dict) -> dict:
    """A job start: ``202`` is the route's status, ``Location`` points at the shared job API."""
    locate(response, body["task_id"])
    return body


def _start(op: str, params: dict, run) -> dict:
    """Run ``run(job)`` on the shared job runner; no Google request can leave from it."""
    def work(job: Job) -> None:
        try:
            with google_usage.cache_only():
                job.result = run(job)
        except Exception as exc:  # noqa: BLE001 reason: job boundary, any failure becomes the job error
            job.error = str(exc)
            job.finish("error", f"Failed: {exc}")
            return
        job.update(100, "Done")
        job.finish("done", "Done")

    p = {"op": op, **params}
    job = _jobs.start(lambda tid: Job(task_id=tid, params=p), work, join_identical=p)
    return status_body(job)


@router.get("/api/photo/regions",
             responses={200: {"model": PhotoRegionList}})
def regions():
    """List the regions that have photo data."""
    return {"regions": ps.list_regions()}


@router.get("/api/photo/regions/{region}/photos",
             responses={200: {"model": PhotoList}, **_NO_REGION})
def photos(region: str):
    """List the photos stored for a region."""
    return {"photos": ps.list_photos(_region(region))}


@router.post("/api/photo/regions/{region}/photos",
             responses={200: {"model": PhotoAdded}, **_NO_REGION, **_BAD})
async def add_photo(region: str, request: Request, name: str = "photo.jpg"):
    """Upload a photo to a region."""
    _region(region)
    data = await request.body()
    try:
        return ps.add_photo(region, name, data)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/api/photo/regions/{region}/image")
def image(region: str, path: str):
    """Return a stored photo image for a region."""
    _region(region)
    p = ps.photo_file(region, path)
    if p is None:
        raise HTTPException(404, "No such photo")
    return FileResponse(p, headers={"Cache-Control": "no-cache"})


@router.get("/api/photo/regions/{region}/labels",
             responses={200: {"model": PhotoResult}, **_NO_REGION})
def get_labels(region: str, path: str):
    """Read the saved labels of a region photo."""
    _region(region)
    _photo(region, path)
    return ps.get_labels(region, path)


@router.post("/api/photo/regions/{region}/labels",
             responses={200: {"model": PhotoResult}, **_NO_REGION, **_BAD})
def save_labels(region: str, req: LabelsIn):
    """Save labels for a region photo."""
    _region(region)
    _photo(region, req.photo)
    try:
        return ps.save_labels(region, req.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/api/photo/regions/{region}/flag",
             responses={200: {"model": PhotoResult}, **_NO_REGION})
def flag(region: str, req: FlagIn):
    """Flag or unflag a region photo."""
    _region(region)
    res = ps.flag(region, req.photo, req.bad, req.reason)
    if not res.get("ok"):
        raise HTTPException(404, res.get("error", "No such photo"))
    return res


@router.post("/api/photo/regions/{region}/solve",
             responses={200: {"model": PhotoResult}, **_NO_REGION})
def solve(region: str, req: SolveIn):
    """Solve the camera pose for a labelled photo."""
    _region(region)
    _photo(region, req.photo)
    with google_usage.cache_only():
        return ps.solve(region, req.model_dump(exclude_none=True))


@router.post("/api/photo/regions/{region}/project",
             responses={200: {"model": PhotoResult}, **_NO_REGION})
def project(region: str, req: ProjectIn):
    """Project region geometry into a photo using its solved pose."""
    _region(region)
    with google_usage.cache_only():
        return ps.project(region, req.model_dump())


@router.get("/api/photo/regions/{region}/footprints",
             responses={200: {"model": Footprints}, **_NO_REGION})
def footprints(region: str, lat: float, lon: float, radius_m: float = 1500.0):
    """Building footprints visible in a region photo."""
    _region(region)
    return ps.footprints(region, lat, lon, min(max(radius_m, 50.0), 6000.0))


@router.post("/api/photo/regions/{region}/register", status_code=202,
             responses={202: {"model": PhotoJob}, **_NO_REGION})
def register(region: str, req: RegisterIn, response: Response):
    """Register a photo against the region model."""
    _region(region)
    _photo(region, req.photo)
    return _started(response, _start("register", {"region": region, "photo": req.photo, "refresh": req.refresh},
                                     lambda job: ps.candidates(region, req.photo, req.refresh, job.update)))


@router.post("/api/photo/regions/{region}/screen",
             responses={200: {"model": PhotoResult}, **_NO_REGION})
def screen_start(region: str):
    """Start the photo screening background task for a region."""
    return ps.screen_start(_region(region))


@router.get("/api/photo/regions/{region}/screen",
             responses={200: {"model": PhotoResult}, **_NO_REGION})
def screen_state(region: str):
    """State of the photo screening task for a region."""
    return ps.screen_state(_region(region))


@router.get("/api/photo/regions/{region}/heights",
             responses={200: {"model": PhotoResult}, **_NO_REGION})
def get_heights(region: str):
    """Read the saved building heights of a region photo."""
    return ps.load_heights(_region(region))


@router.post("/api/photo/regions/{region}/heights",
             responses={200: {"model": HeightsSaved}, **_NO_REGION})
def save_heights(region: str, req: HeightsIn):
    """Save building heights for a region photo."""
    _region(region)
    try:
        return ps.save_heights(region, req.photo, req.rows)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/api/photo/regions/{region}/commons", status_code=202,
             responses={202: {"model": PhotoJob}, **_NO_REGION})
def commons(region: str, response: Response):
    """Search Wikimedia Commons for photos of a region."""
    _region(region)
    return _started(response, _start("commons", {"region": region},
                                     lambda job: {"photos": ps.commons_search(region)}))


@router.post("/api/photo/regions/{region}/commons/add",
             responses={200: {"model": PhotoAdded}, **_NO_REGION, **_BAD})
def commons_add(region: str, req: CommonsAddIn):
    """Add a Wikimedia Commons photo to a region."""
    _region(region)
    try:
        return ps.commons_add(region, req.url, req.title)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/api/photo/jobs/{task_id}",
             responses={200: {"model": PhotoJob}, **_NO_REGION})
def job(task_id: str):
    """Status of a photo background job."""
    j = _jobs.get(task_id)
    if j is None:
        raise HTTPException(404, "Unknown or expired job")
    return status_body(j)
