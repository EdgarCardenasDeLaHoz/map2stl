"""Cancelling export/puzzle jobs and temp-file cleanup (core/export/export.py, city_model_task.py)."""

from __future__ import annotations

import os

import numpy as np
import pytest

import app.server.core.export.export as export_mod
from app.server.core.export.export_tasks import ExportTask
from app.server.core.jobs import JobCancelled


def _puzzle_request(cols=2, rows=2, height=60, width=60):
    """A 2 x 2 puzzle request over a simple hill (same as test_puzzle_export's helper;
    copied, because test modules are not importable from a clean checkout)."""
    y, x = np.linspace(0, 1, height), np.linspace(0, 1, width)
    xx, yy = np.meshgrid(x, y)
    dem = 500.0 * np.exp(-((xx - 0.5) ** 2 + (yy - 0.5) ** 2) / 0.1)
    return {"dem_values": dem.ravel().tolist(), "height": height, "width": width,
            "model_height": 20, "base_height": 5, "exaggeration": 1.0,
            "sea_level_cap": False, "name": "test_terrain",
            "split_cols": cols, "split_rows": rows}


def test_export_task_update_raises_once_cancelled():
    task = ExportTask(task_id="c1")
    task.update(10, "ok")
    task.cancel()
    with pytest.raises(JobCancelled):
        task.update(20, "more")


def test_puzzle_stops_when_cancelled_and_leaves_no_temp_zip(monkeypatch, tmp_path):
    made = []
    real = export_mod.tempfile.mkstemp

    def tracking(*a, **kw):
        kw.setdefault("dir", str(tmp_path))
        fd, path = real(*a, **kw)
        made.append(path)
        return fd, path

    monkeypatch.setattr(export_mod.tempfile, "mkstemp", tracking)
    task = ExportTask(task_id="c2")
    seen = []
    real_update = ExportTask.update

    def cancelling(self, progress, message):
        seen.append(progress)
        if progress >= 60:          # inside cut_to_zip
            self.cancel()
        real_update(self, progress, message)

    monkeypatch.setattr(ExportTask, "update", cancelling)
    with pytest.raises(JobCancelled):
        export_mod.generate_puzzle(_puzzle_request(), task)
    assert made, "the zip temp file should have been created before the cut"
    assert not any(os.path.exists(p) for p in made if p.endswith(".zip"))


def test_puzzle_unexpected_error_removes_temp_zip(monkeypatch, tmp_path):
    made = []
    real = export_mod.tempfile.mkstemp

    def tracking(*a, **kw):
        kw.setdefault("dir", str(tmp_path))
        fd, path = real(*a, **kw)
        made.append(path)
        return fd, path

    monkeypatch.setattr(export_mod.tempfile, "mkstemp", tracking)

    def boom(*a, **kw):
        raise RuntimeError("cut exploded")

    monkeypatch.setattr("app.server.core.export.puzzle.cut_to_zip", boom)
    with pytest.raises(RuntimeError):
        export_mod.generate_puzzle(_puzzle_request(), ExportTask(task_id="c3"))
    zips = [p for p in made if p.endswith('.zip')]   # .parts is task-owned, swept with it
    assert zips and not any(os.path.exists(p) for p in zips)


def test_cancelled_puzzle_job_ends_cancelled_via_registry():
    from app.server.core.export import export_tasks as et

    task = ExportTask(task_id="c4")
    task.cancel()

    def work(t):
        t.update(5, "x")

    job = et._registry.start(lambda tid: task, work)
    job.thread.join(5)
    et._registry.pop(job.task_id)
    assert job.status == "cancelled" and job.error is None
