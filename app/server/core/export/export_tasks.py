"""
core/export/export_tasks.py — Async export task tracking (status, download, viewer and pieces files) and lifecycle.

Manages the state of long-running export jobs (STL/OBJ/3MF generation).
Tracks progress, stores results in temp files, handles cleanup.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from starlette.background import BackgroundTask

from app.server.core.export import terrain_warmup
from app.server.core.jobs import Job, JobRegistry


@dataclass
class ExportTask(Job):
    """An async export job (statuses: running | complete | error)."""
    message: str = "Starting..."
    result_path: str | None = None
    # City builds: the model's parts for the Extrude viewer (numpy2stl.io.write_parts_file).
    viewer_path: str | None = None
    # Puzzle builds: the cut pieces as one parts file (puzzle.write_pieces_file) and
    # their [{key, bbox_mm}] summary, for the Pieces view.
    pieces_path: str | None = None
    piece_info: list = field(default_factory=list)
    filename: str | None = None
    media_type: str = "application/octet-stream"
    headers: dict[str, str] = field(default_factory=dict)

    def update(self, progress: int, message: str) -> None:
        """Report progress; also the cancel point of every export worker.

        Workers call this between their major steps (and between puzzle stages), so a
        cancelled job stops at the next report by raising ``JobCancelled``.
        """
        self.check_cancel()
        super().update(progress, message)

    def snapshot(self) -> dict:
        snap = super().snapshot()
        snap["pieces"] = bool(self.pieces_path)
        if self.pieces_path:
            snap["piece_info"] = self.piece_info
        return snap

    def complete(self, result_path: str, filename: str, headers: dict = None) -> None:
        self.progress = 100
        self.result_path = result_path
        self.filename = filename
        if headers:
            self.headers = headers
        self.finish("complete", "Complete")

    def fail(self, message: str) -> None:
        self.finish("error", message)


def _unlink_files(task: ExportTask) -> None:
    for path in (task.result_path, task.viewer_path, task.pieces_path):
        if path and os.path.exists(path):
            try:
                os.unlink(path)
            except OSError:
                pass


# Finished tasks are swept after 300 s; running ones never are (a city model can
# take several minutes, and sweeping by creation time deleted it before download).
_registry = JobRegistry("export", ttl=300, on_sweep=_unlink_files)
_export_tasks = _registry.tasks
_export_tasks_lock = _registry.lock


def get_task_status(task_id: str) -> dict | None:
    """Return progress info for a task, or None if not found.

    ``alive`` is the heartbeat (the worker thread is still running), ``elapsed_s``
    the time since the task started and ``idle_s`` the time since progress or
    message last changed. export-handlers.js keeps polling while ``alive`` or
    the status changes, instead of giving up after a fixed wall-clock time.
    """
    task = _registry.get(task_id)
    if task is None:
        return None
    snap = task.snapshot()
    snap.pop("error")
    return snap


def get_task_file(task_id: str):
    """Return a FileResponse for a completed task, or None."""
    from fastapi.responses import FileResponse
    task = _registry.get(task_id)
    if not task or task.status != "complete" or not task.result_path:
        return None

    def _cleanup():
        _unlink_files(task)
        _registry.pop(task_id)

    return FileResponse(
        task.result_path,
        filename=task.filename,
        media_type=task.media_type,
        background=BackgroundTask(_cleanup),
        headers=task.headers,
    )


def get_task_viewer_file(task_id: str):
    """The finished city model's parts for the viewer (``numpy2stl.io.write_parts_file``), or None.

    Unlike the download, reading it keeps the task: the viewer reads it, the user may
    still download, and the TTL sweep removes both files.
    """
    from fastapi.responses import FileResponse
    task = _registry.get(task_id)
    if not task or task.status != "complete" or not task.viewer_path             or not os.path.exists(task.viewer_path):
        return None
    return FileResponse(task.viewer_path, media_type="application/octet-stream")


def get_task_pieces_file(task_id: str):
    """The finished puzzle's pieces parts file, or None. Like the viewer file, reading it
    keeps the task (the client fetches it before the download, which drops the task)."""
    from fastapi.responses import FileResponse
    task = _registry.get(task_id)
    if not task or task.status != "complete" or not task.pieces_path \
            or not os.path.exists(task.pieces_path):
        return None
    return FileResponse(task.pieces_path, media_type="application/octet-stream")


def new_pieces_path(task: ExportTask) -> str:
    """A temp ``.parts`` path recorded on the task so the sweep deletes it."""
    import tempfile
    fd, path = tempfile.mkstemp(suffix=".parts")
    os.close(fd)
    task.pieces_path = path
    return path


def start_export_task(data: dict, fmt: str) -> str:
    """Start an export in a background thread. Returns task_id."""
    terrain_warmup.cancel()  # a pending preview warm-up would only compete with this export
    # Lazy imports to avoid circular dependency with export.py
    from app.server.core.export.export import (  # lazy: cycle app.server.core.export.export_tasks|app.server.core.export.export
        _run_export_pipeline,
        generate_puzzle,
    )

    def work(task: ExportTask) -> None:
        if fmt == "puzzle":
            generate_puzzle(data, task)
        elif fmt == "city":
            from app.server.core.export.city_model_task import (
                run_city_model,  # lazy: cycle app.server.core.export.export_tasks|app.server.core.export.city_model_task
            )
            run_city_model(data, task)
        else:
            _run_export_pipeline(data, fmt, task)

    # A city build identical to a running one joins it: the viewer and the Download
    # button can both ask for the same model a moment apart, and two identical builds
    # at once double the wait. The body nests dicts, so its JSON is the key.
    # Other formats never join: their download pops the task, which would leave a
    # second caller with nothing to fetch.
    params = {"body": json.dumps(data, sort_keys=True)} if fmt == "city" else {}
    return _registry.start(lambda tid: ExportTask(task_id=tid, params=params), work,
                           join_identical=params if fmt == "city" else None).task_id
