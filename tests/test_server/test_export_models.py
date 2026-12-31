"""``/api/export/start|status|puzzle`` and ``/api/jobs/*`` response models: bytes unchanged (F-APICONTRACT 4)."""

from __future__ import annotations

import types

import pytest
from fastapi.responses import JSONResponse

import app.server.core.export.export_tasks as et
from app.api_models.export import ExportStarted, ExportStatus
from app.api_models.jobs import JobStatus
from app.server.routers import export as export_router


def _old(content: dict) -> bytes:
    """What the routes sent before they had a response model: ``JSONResponse(content=...)``."""
    return JSONResponse(content=content).body


@pytest.fixture
def frozen_task(monkeypatch):
    """A registered export task with a frozen clock, so elapsed/idle seconds are repeatable."""
    from app.server.core import jobs

    monkeypatch.setattr(jobs, "time", types.SimpleNamespace(time=lambda: 1000.0))
    task = et.ExportTask(task_id="model-t1")
    with et._export_tasks_lock:
        et._export_tasks[task.task_id] = task
    yield task
    with et._export_tasks_lock:
        et._export_tasks.pop(task.task_id, None)


def test_start_and_puzzle_bytes(client, monkeypatch):
    monkeypatch.setattr(export_router, "start_export_task", lambda data, fmt: f"id-{fmt}")
    r = client.post("/api/export/start", json={"format": "stl"})
    assert r.content == _old({"task_id": "id-stl"})
    ExportStarted.model_validate(r.json())
    r = client.post("/api/export/puzzle", json={})
    assert r.content == _old({"task_id": "id-puzzle"})
    r = client.post("/api/export/start", json={"format": "zip"})
    assert r.status_code == 400 and r.json()["detail"] == "Unsupported format: zip"


def test_status_bytes(client, frozen_task):
    r = client.get("/api/export/status/model-t1")
    assert r.status_code == 200
    assert r.content == _old(et.get_task_status("model-t1"))
    body = ExportStatus.model_validate(r.json())
    assert not body.model_extra
    assert "error" not in r.json()


def test_status_bytes_with_pieces(client, frozen_task):
    frozen_task.pieces_path = "x.parts"
    frozen_task.piece_info = [{"key": "r1c1", "bbox_mm": [0, 0.5, 10, 20.25]}]
    r = client.get("/api/export/status/model-t1")
    assert r.content == _old(et.get_task_status("model-t1"))
    ExportStatus.model_validate(r.json())


def test_status_not_found(client):
    r = client.get("/api/export/status/nope")
    assert r.status_code == 404 and r.json()["detail"] == "Task not found"


def test_job_status_and_cancel_bytes(client, frozen_task):
    r = client.get("/api/jobs/model-t1")
    from app.server.core.export.export_tasks import get_task_status
    assert r.json() == {"kind": "export", **get_task_status("model-t1")}     # the export status body
    JobStatus.model_validate(r.json())
    r = client.post("/api/jobs/model-t1/cancel")
    assert r.content == _old({"kind": "export", **frozen_task.snapshot()})
    assert r.json()["status"] == "cancelled"
    assert client.get("/api/jobs/missing").status_code == 404
