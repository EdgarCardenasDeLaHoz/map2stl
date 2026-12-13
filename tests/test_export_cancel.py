"""Cancelling export/puzzle jobs and temp-file cleanup (core/export.py, city_model_task.py)."""

from __future__ import annotations

import os

import pytest

import app.server.core.export as export_mod
from app.server.core.export_tasks import ExportTask
from app.server.core.jobs import JobCancelled
from tests.test_puzzle_export import _puzzle_request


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

    monkeypatch.setattr("app.server.core.puzzle.cut_to_zip", boom)
    with pytest.raises(RuntimeError):
        export_mod.generate_puzzle(_puzzle_request(), ExportTask(task_id="c3"))
    zips = [p for p in made if p.endswith('.zip')]   # .parts is task-owned, swept with it
    assert zips and not any(os.path.exists(p) for p in zips)


def test_cancelled_puzzle_job_ends_cancelled_via_registry():
    from app.server.core import export_tasks as et

    task = ExportTask(task_id="c4")
    task.cancel()

    def work(t):
        t.update(5, "x")

    job = et._registry.start(lambda tid: task, work)
    job.thread.join(5)
    et._registry.pop(job.task_id)
    assert job.status == "cancelled" and job.error is None
