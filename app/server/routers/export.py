"""
routers/export.py — /api/export/* endpoints.

Extracted from location_picker.py (backend refactor, step 6).
Delegates all generation logic to core/export/export.py.
"""

from __future__ import annotations

import logging
from enum import StrEnum

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from app.api_models.errors import Problem
from app.api_models.export import ExportStarted, ExportStatus

logger = logging.getLogger(__name__)
router = APIRouter(tags=["export"])

_ERR = {"model": Problem}
#: A route that answers with a file (``FileResponse``) rather than JSON.
_FILE = {200: {"description": "The file.", "content": {"application/octet-stream": {}}}}

from app.server.core.export.export import (  # noqa: E402
    generate_3mf,
    generate_crosssection,
    generate_fit_test,
    generate_mesh_preview,
    generate_obj,
    generate_stl,
)
from app.server.core.export.export_params import check_dem_grid  # noqa: E402
from app.server.core.export.export_tasks import (  # noqa: E402
    get_task_file,
    get_task_pieces_file,
    get_task_status,
    get_task_viewer_file,
    start_export_task,
)
from app.server.core.export.preflight import preflight  # noqa: E402
from app.server.core.export.terrain_height import terrain_height  # noqa: E402
from app.server.core.responses import locate  # noqa: E402


async def _off_loop(fn, data):
    """Run a mesh build in the thread pool. A dim-1200 export is ~17 s of CPU;
    run inline it froze every other request, the progress polls included."""
    import asyncio
    loop = asyncio.get_running_loop()
    try:
        return await loop.run_in_executor(None, fn, data)
    except ValueError as exc:
        return JSONResponse(content={"error": str(exc)}, status_code=400)


def _inline_grid_error(data: dict) -> JSONResponse | None:
    """A 400 for an inline ``dem_values`` grid that export would reject, before a task is
    queued for it (the background task would only fail later)."""
    try:
        check_dem_grid(data.get("dem_values"), data.get("height"), data.get("width"))
    except ValueError as exc:
        return JSONResponse(content={"error": str(exc)}, status_code=400)
    return None


@router.post("/api/export/stl", responses={**_FILE, 400: _ERR})
async def export_stl(request: Request):
    """Generate and download an STL file from DEM data."""
    return await _off_loop(generate_stl, await request.json())


@router.post("/api/export/obj", responses={**_FILE, 400: _ERR})
async def export_obj(request: Request):
    """Generate and download an OBJ file from DEM data."""
    return await _off_loop(generate_obj, await request.json())


@router.post("/api/export/3mf", responses={**_FILE, 400: _ERR})
async def export_3mf(request: Request):
    """Generate and download a 3MF file from DEM data."""
    return await _off_loop(generate_3mf, await request.json())


@router.post("/api/export/preview")
async def export_preview(request: Request):
    """Return numpy2stl vertices+faces as JSON for the in-browser 3D viewer."""
    return await _off_loop(generate_mesh_preview, await request.json())


@router.post("/api/export/preflight")
async def export_preflight(request: Request):
    """Fast estimate of a city / puzzle / terrain export before building it:
    size vs bed, scale, pieces, per-layer counts, faces, filament, time, warnings."""
    result = await _off_loop(preflight, await request.json())
    if isinstance(result, JSONResponse):   # a ValueError, already a 400
        return result
    return JSONResponse(content=result)


@router.post("/api/export/terrain-height")
async def export_terrain_height(request: Request):
    """The final terrain height grid (water, rivers, sea cap, optional canopy) as base64
    float32 mm, for the Edit tab's "Final height" layer."""
    result = await _off_loop(terrain_height, await request.json())
    if isinstance(result, JSONResponse):
        return result
    return JSONResponse(content=result)


@router.post("/api/export/crosssection", responses={**_FILE, 400: _ERR})
async def export_crosssection(request: Request):
    """Generate a cross-section STL along a chosen latitude or longitude line."""
    return await _off_loop(generate_crosssection, await request.json())


@router.post("/api/export/fit-test", responses={**_FILE, 400: _ERR})
async def export_fit_test(request: Request):
    """STL of the puzzle fit-test coupon: one joint per clearance (0.2 to 0.5 mm)."""
    return await _off_loop(generate_fit_test, await request.json())


@router.post("/api/export/puzzle", response_model=ExportStarted, response_model_exclude_unset=True,
             status_code=202, responses={400: _ERR})
async def export_puzzle(request: Request, response: Response):
    """Start an async puzzle 3MF export. Returns {task_id} for polling."""
    data = await request.json()
    if err := _inline_grid_error(data):
        return err
    task_id = start_export_task(data, "puzzle")
    locate(response, task_id)
    return {"task_id": task_id}


# ---------------------------------------------------------------------------
# Async export with progress polling
# ---------------------------------------------------------------------------

@router.post("/api/export/start", response_model=ExportStarted, response_model_exclude_unset=True,
             status_code=202, responses={400: _ERR})
async def export_start(request: Request, response: Response):
    """Start an async export task. Returns {task_id} for polling."""
    data = await request.json()
    fmt = data.pop("format", "stl")
    if fmt not in ("stl", "obj", "3mf", "puzzle", "city"):
        return JSONResponse(content={"error": f"Unsupported format: {fmt}"}, status_code=400)
    if err := _inline_grid_error(data):
        return err
    task_id = start_export_task(data, fmt)
    locate(response, task_id)
    return {"task_id": task_id}


@router.get("/api/export/status/{task_id}", response_model=ExportStatus, response_model_exclude_unset=True,
            deprecated=True, responses={404: _ERR})
async def export_status(task_id: str):
    """Poll progress of an async export task."""
    status = get_task_status(task_id)
    if status is None:
        return JSONResponse(content={"error": "Task not found"}, status_code=404)
    return status


class ExportFile(StrEnum):
    """The files a finished export task serves."""

    download = "download"
    pieces = "pieces"
    model_parts = "model-parts"


_NOT_FOUND_MSG = {
    "model-parts": "Task not found, not complete or not a city build",
    "pieces": "Task not found, not complete or has no pieces",
    "download": "Task not found or not complete",
}
_FILE_OF = {"model-parts": get_task_viewer_file, "pieces": get_task_pieces_file, "download": get_task_file}


def _task_file(task_id: str, kind: str):
    response = _FILE_OF[kind](task_id)
    if response is None:
        return JSONResponse(content={"error": _NOT_FOUND_MSG[kind]}, status_code=404)
    return response


@router.get("/api/export/model-parts/{task_id}", deprecated=True, responses={**_FILE, 404: _ERR})
async def export_model_parts(task_id: str):
    """Deprecated: ``GET /api/export/{task_id}/model-parts``. The finished city model's parts for the
    Extrude viewer (binary, see ``numpy2stl.io.write_parts_file``); the task stays for the download."""
    return _task_file(task_id, "model-parts")


@router.get("/api/export/pieces/{task_id}", deprecated=True, responses={**_FILE, 404: _ERR})
async def export_pieces(task_id: str):
    """Deprecated: ``GET /api/export/{task_id}/pieces``. The finished puzzle's pieces as one parts file
    (binary, see ``numpy2stl.io.write_parts_file``; part names are piece keys like ``r1c1``), in the
    model frame. Fetch before the download, which drops the task."""
    return _task_file(task_id, "pieces")


@router.get("/api/export/download/{task_id}", deprecated=True, responses={**_FILE, 404: _ERR})
async def export_download(task_id: str):
    """Deprecated: ``GET /api/export/{task_id}/download``. Download the result file of a completed task."""
    return _task_file(task_id, "download")


@router.get("/api/export/{task_id}/{file}", responses={**_FILE, 404: _ERR})
async def export_task_file(task_id: str, file: ExportFile):
    """A finished export task's file: ``download`` (the result; drops the task), ``pieces`` (the puzzle's
    pieces as one parts file, fetch it before the download) or ``model-parts`` (the city model's parts
    for the Extrude viewer; the task stays)."""
    return _task_file(task_id, file.value)
