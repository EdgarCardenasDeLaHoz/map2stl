"""
routers/print.py — /api/print/* endpoints: slice a piece or the model in CuraEngine, read the
gcode, open it in the Cura app (F-VIEWMODES Phase C, Print view).

The mesh comes from a finished export task: ``pieces_path`` (puzzle pieces, keys ``r0c0``) or
``viewer_path`` (city model parts). Slicing is a job in its own ``JobRegistry`` ("print");
the work itself is ``app/server/core/export/slicer.py``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from numpy2stl.io import read_parts_file, write3MF
from pydantic import BaseModel

from app.api_models.errors import ApiError
from app.api_models.print import CuraOpened, PrintProfiles, PrintSliceStarted, PrintStatus
from app.server.core.export import export_tasks, slicer
from app.server.core.jobs import Job, JobRegistry

logger = logging.getLogger(__name__)
router = APIRouter(tags=["print"])
_ERR = {"model": ApiError}

_REPO_ROOT = Path(__file__).resolve().parents[3]
CURA_EXPORT_DIR = _REPO_ROOT / "exports" / "cura"
_LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


@dataclass
class PrintJob(Job):
    """A slice job (statuses: running | complete | error | cancelled)."""
    piece: str = ""
    name: str = "model"
    gcode_path: str | None = None
    stats: dict | None = None

    def snapshot(self) -> dict:
        snap = super().snapshot()
        snap.update(piece=self.piece, done=self.status == "complete",
                    stats=self.stats if self.status == "complete" else None)
        return snap


def _unlink_gcode(job: PrintJob) -> None:
    if job.gcode_path and os.path.exists(job.gcode_path):
        try:
            os.unlink(job.gcode_path)
        except OSError:
            pass


_registry = JobRegistry("print", ttl=300, on_sweep=_unlink_gcode)


class SliceRequest(BaseModel):
    task_id: str
    piece: str
    profile: str = ""    # a slicer.PRINT_PROFILES key; blank = slicer.DEFAULT_PRINT_PROFILE


def _err(message: str, status: int) -> JSONResponse:
    return JSONResponse(content={"error": message}, status_code=status)


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_") or "model"


def _task_name(task) -> str:
    return _safe(Path(task.filename).stem) if task.filename else "model"


def resolve_mesh(task, piece: str):
    """The trimesh to print for *piece* ("model" or a piece key) of an export task.

    Raises ``ValueError`` (message for the client) when the task has no such mesh. Blocking
    (reads the parts file): call it off the event loop.
    """
    import trimesh

    def _read(path) -> dict:
        return read_parts_file(path) if path and os.path.exists(path) else {}

    if piece == "model":
        city = _read(task.viewer_path)
        if city:
            return trimesh.util.concatenate(list(city.values()))
        pieces = _read(task.pieces_path)
        if len(pieces) == 1:
            return next(iter(pieces.values()))
        raise ValueError("This task has no whole model to print; choose a piece")
    pieces = _read(task.pieces_path)
    if piece not in pieces:
        raise ValueError(f"Unknown piece {piece!r} (have: {', '.join(sorted(pieces)) or 'none'})")
    return pieces[piece]


def _find_task(task_id: str):
    task = export_tasks._registry.get(task_id)
    if task is None or task.status != "complete":
        return None
    return task


@router.post("/api/print/slice",
             responses={200: {"model": PrintSliceStarted}, 400: _ERR, 404: _ERR, 501: _ERR})
async def print_slice(body: SliceRequest):
    """Start slicing *piece* ("model" or a piece key) of a finished export task.
    ``{job_id}``; 404 unknown/unfinished task, 400 unknown piece, 501 Cura not installed."""
    task = _find_task(body.task_id)
    if task is None:
        return _err("Export task not found or not complete", 404)
    if slicer.cura_paths() is None:
        return _err("Cura is not installed (set MAP2STL_CURA_DIR)", 501)
    try:
        overrides = slicer.profile_overrides(body.profile)
    except ValueError as exc:
        return _err(str(exc), 400)
    loop = asyncio.get_running_loop()
    try:
        mesh = await loop.run_in_executor(None, resolve_mesh, task, body.piece)
    except ValueError as exc:
        return _err(str(exc), 400)
    name = _task_name(task)

    def work(job: PrintJob) -> None:
        fd, path = tempfile.mkstemp(suffix=".gcode", prefix="map2stl_")
        os.close(fd)
        job.gcode_path = path

        def report(pct: int, msg: str) -> None:
            job.update(pct, msg)

        try:
            job.stats = slicer.slice_mesh(mesh, path, progress=report, settings_overrides=overrides,
                                          cancel=job.cancel_event)
        except slicer.SlicerError as exc:
            job.error = str(exc)
            job.finish("error", str(exc))
            return
        job.progress = 100
        job.finish("complete", "Complete")

    job = _registry.start(lambda tid: PrintJob(task_id=tid, piece=body.piece, name=name), work)
    return {"job_id": job.task_id}


@router.get("/api/print/profiles", responses={200: {"model": PrintProfiles}})
async def print_profiles():
    """``{default, profiles: [{id, label, note}]}``: the print profiles the slice accepts."""
    return {"default": slicer.DEFAULT_PRINT_PROFILE,
            "profiles": [{"id": k, "label": v["label"], "note": v["note"]}
                         for k, v in slicer.PRINT_PROFILES.items()]}


@router.get("/api/print/status/{task_id}", responses={200: {"model": PrintStatus}, 404: _ERR})
async def print_status(task_id: str):
    """``{status, progress, message, done, error, piece, stats?}``; ``stats`` (when done) is
    ``{print_time_s, filament_mm, filament_g, layer_count, seconds}``."""
    job = _registry.get(task_id)
    if job is None:
        return _err("Print job not found", 404)
    return job.snapshot()


@router.get("/api/print/gcode/{task_id}",
            responses={200: {"content": {"text/plain": {}}}, 404: _ERR, 409: _ERR})
async def print_gcode(task_id: str, download: int = 0):
    """The gcode of a finished slice as ``text/plain`` (the job stays); ``?download=1`` makes it
    an attachment named ``<name>_<piece>.gcode``."""
    job = _registry.get(task_id)
    if job is None:
        return _err("Print job not found", 404)
    if job.status != "complete" or not job.gcode_path or not os.path.exists(job.gcode_path):
        return _err("Slice not complete", 409)
    if download:
        return FileResponse(job.gcode_path, media_type="text/plain",
                            filename=f"{job.name}_{_safe(job.piece)}.gcode")
    return FileResponse(job.gcode_path, media_type="text/plain")


def _write_cura_file(mesh, task, piece: str) -> str:
    CURA_EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = CURA_EXPORT_DIR / f"{_task_name(task)}_{_safe(piece)}.3mf"
    write3MF(str(path), {_safe(piece): (mesh.vertices, mesh.faces)})
    return str(path)


@router.post("/api/print/open-in-cura",
             responses={200: {"model": CuraOpened}, 400: _ERR, 403: _ERR, 404: _ERR, 500: _ERR, 501: _ERR})
async def print_open_in_cura(body: SliceRequest, request: Request):
    """Write the piece/model as 3MF to ``exports/cura/`` and start the Cura app on it.
    ``{path}``; 403 unless the request is from localhost, 404/400 as for slice, 501 no Cura."""
    host = request.client.host if request.client else ""
    if host not in _LOCAL_HOSTS:
        return _err("Open in Cura works only from the machine running the server", 403)
    task = _find_task(body.task_id)
    if task is None:
        return _err("Export task not found or not complete", 404)
    paths = slicer.cura_paths()
    if paths is None or not paths["app"]:
        return _err("Cura is not installed (set MAP2STL_CURA_DIR)", 501)
    loop = asyncio.get_running_loop()

    def work() -> str:
        path = _write_cura_file(resolve_mesh(task, body.piece), task, body.piece)
        slicer.launch_cura(path)
        return path

    try:
        path = await loop.run_in_executor(None, work)
    except ValueError as exc:
        return _err(str(exc), 400)
    except (slicer.SlicerError, OSError) as exc:
        return _err(str(exc), 501 if isinstance(exc, slicer.SlicerError) else 500)
    return {"path": path}
