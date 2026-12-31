"""Pieces parts file of a puzzle job (core/export/puzzle.cut_to_zip ``pieces_path``) and
``GET /api/export/pieces/{task_id}``."""

import os

import numpy as np
import pytest
from test_puzzle_export import _puzzle_request

from app.server.core.export.export import _prepare_export_mesh, generate_puzzle
from app.server.core.export.export_params import _parse_export_params
from app.server.core.export.export_tasks import ExportTask, _export_tasks, _unlink_files


def _job(**overrides):
    data = _puzzle_request(cols=3, rows=2, height=60, width=90, clearance_mm=0.0,
                           corner_radius_mm=0.0, chamfer_mm=0.0, **overrides)
    task = ExportTask(task_id="pieces-test")
    generate_puzzle(data, task)
    assert task.status == "complete", task.message
    return data, task


def _cleanup(task):
    _unlink_files(task)


@pytest.mark.parametrize("method", ["mask", "boolean"])
def test_pieces_file_matches_model_frame(method):
    from numpy2stl.io import read_parts_file
    data, task = _job(puzzle_method=method)
    try:
        assert task.pieces_path and os.path.exists(task.pieces_path)
        parts = read_parts_file(task.pieces_path)
        assert sorted(parts) == sorted(f"r{r}c{c}" for r in (0, 1) for c in (0, 1, 2))
        lo = np.min([m.bounds[0] for m in parts.values()], axis=0)
        hi = np.max([m.bounds[1] for m in parts.values()], axis=0)
        model = _prepare_export_mesh(_parse_export_params(data), data)
        mlo = model.bounds[0]
        mhi = model.bounds[1]
        # x/y: the model starts at the origin in the pieces' frame; z: base at the same floor
        assert np.allclose(hi - lo, mhi - mlo, atol=1.0)
        assert np.allclose(lo[:2], 0.0, atol=1.0)
        assert abs(lo[2] - (mlo[2] - 0.0)) < 1.0
        assert abs(hi[2] - mhi[2]) < 1.0
        assert len(task.piece_info) == 6
        assert all(len(p["bbox_mm"]) == 3 for p in task.piece_info)
        snap = task.snapshot()
        assert snap["pieces"] is True and len(snap["piece_info"]) == 6
    finally:
        _cleanup(task)


def test_unlink_removes_pieces_file():
    _, task = _job()
    path = task.pieces_path
    _cleanup(task)
    assert not os.path.exists(path)


def test_status_without_pieces():
    assert ExportTask(task_id="x").snapshot()["pieces"] is False


def test_pieces_route_serves_file_and_keeps_task(client):
    _, task = _job()
    task.task_id = "pieces-route"
    _export_tasks["pieces-route"] = task
    try:
        r = client.get("/api/export/pieces/pieces-route")
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/octet-stream"
        with open(task.pieces_path, "rb") as f:
            assert r.content == f.read()
        assert client.get("/api/export/status/pieces-route").json()["pieces"] is True
        assert client.get("/api/export/pieces/pieces-route").status_code == 200
    finally:
        _export_tasks.pop("pieces-route", None)
        _cleanup(task)


def test_pieces_route_404(client):
    r = client.get("/api/export/pieces/nope")
    assert r.status_code == 404
    assert "error" in r.json()
    t = ExportTask(task_id="nopieces")
    t.complete("x", "x.zip")
    _export_tasks["nopieces"] = t
    try:
        assert client.get("/api/export/pieces/nopieces").status_code == 404
    finally:
        _export_tasks.pop("nopieces", None)


def test_city_pieces_frame_matches_parts_frame(tmp_path):
    """City path: cut_pieces on model.merged lands in the frame of model.parts
    (the model-parts viewer file): min x/y at the origin, base z unchanged."""
    import zipfile

    from numpy2stl.io import read_parts_file
    from test_city_model import BBOX, LAYERS, _hill

    from app.server.core.export.puzzle import cut_to_zip
    from city2stl.city_model import build_city_model

    model = build_city_model(_hill(), BBOX, LAYERS)
    path = str(tmp_path / "p.parts")
    with zipfile.ZipFile(tmp_path / "z.zip", "w") as zf:
        info = cut_to_zip(model.merged, {"cols": 2, "rows": 2, "clearance_mm": 0.0,
                                         "corner_radius_mm": 0.0, "chamfer_mm": 0.0},
                          "c", zf, pieces_path=path)
    parts = read_parts_file(path)
    assert len(parts) == 4 == len(info["piece_info"])
    lo = np.min([m.bounds[0] for m in parts.values()], axis=0)
    hi = np.max([m.bounds[1] for m in parts.values()], axis=0)
    mlo, mhi = model.merged.bounds
    assert np.allclose(mlo[:2], 0.0, atol=1.0)          # model itself starts at the origin
    assert np.allclose(lo, mlo, atol=1.0) and np.allclose(hi, mhi, atol=1.0)
