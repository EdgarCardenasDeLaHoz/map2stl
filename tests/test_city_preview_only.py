"""Extrude viewer builds: ``preview_only``, per-layer progress and cancel
(app/server/core/export/city_model_task.py::run_city_model, city2stl/city_model.py::build_on_terrain)."""

import os

import pytest
from test_city_model_reduce_cache import BBOX, FLAT, ROAD, _b, _fc

import app.server.core.export.city_model_task as task_mod
import city2stl.city_model as cm
from app.server.core.export.export_tasks import ExportTask
from city2stl.fetch import FetchCancelled


def _terrain_args():
    scale = cm.choose_scale(BBOX, FLAT.shape, 100, 100)
    return scale.z_mm(FLAT), scale


def test_build_on_terrain_reports_each_layer_then_assembly_and_simplify():
    z, scale = _terrain_args()
    calls = []
    cm.build_on_terrain(z, BBOX, scale, {"buildings": _fc(_b(0)), "roads": _fc(ROAD)},
                        cache=False, progress=lambda f, m: calls.append((f, m)))
    msgs = [m for _, m in calls]
    assert msgs[0].startswith("Building terrain")
    assert any(m.startswith("Building buildings") for m in msgs)
    assert any(m.startswith("Building roads") for m in msgs)
    assert msgs[-2].startswith("Assembling") and msgs[-1].startswith("Simplifying")
    fracs = [f for f, _ in calls]
    assert fracs == sorted(fracs) and 0 <= fracs[0] and fracs[-1] < 1


def test_build_on_terrain_without_progress_is_unchanged():
    z, scale = _terrain_args()
    m = cm.build_on_terrain(z, BBOX, scale, {"buildings": _fc(_b(0))}, cache=False)
    assert "buildings" in m.parts


def test_progress_callback_can_stop_the_build():
    z, scale = _terrain_args()
    seen = []

    def stop(frac, msg):
        seen.append(msg)
        if msg.startswith("Building buildings"):
            raise FetchCancelled("stop")

    with pytest.raises(FetchCancelled):
        cm.build_on_terrain(z, BBOX, scale, {"buildings": _fc(_b(0)), "roads": _fc(ROAD)},
                            cache=False, progress=stop)
    assert not any(m.startswith("Assembling") for m in seen)


@pytest.fixture
def city_body(client, monkeypatch):
    monkeypatch.setattr(task_mod, "get_city_layers", lambda *a, **k: {"buildings": _fc(_b(0))})
    r = client.get("/api/terrain/dem", params={**BBOX, "dim": 60, "projection": "none"})
    return {"format": "city", "dem_id": r.json()["dem_id"], "name": "t"}


def _cleanup(task):
    for p in (task.result_path, task.viewer_path):
        if p and os.path.exists(p):
            os.unlink(p)


def test_preview_only_writes_the_parts_file_and_no_zip_or_puzzle(city_body, monkeypatch):
    monkeypatch.setattr(task_mod, "cut_to_zip", lambda *a, **k: pytest.fail("puzzle must not be cut"))
    monkeypatch.setattr(task_mod, "write3MF", lambda *a, **k: pytest.fail("no 3MF for a preview"))
    task = ExportTask("p1")
    seen = []
    orig = task.update
    task.update = lambda p, m: (seen.append((p, m)), orig(p, m))[1]
    task_mod.run_city_model({**city_body, "preview_only": True,
                             "puzzle": {"cols": 2, "rows": 2}}, task)
    try:
        assert task.status == "complete" and task.progress == 100
        assert task.viewer_path and os.path.getsize(task.viewer_path) > 0
        assert task.result_path is None and task.pieces_path is None
        assert any(30 < p < 75 for p, _ in seen)        # layer steps between 30 and 75
    finally:
        _cleanup(task)


def test_preview_only_task_has_no_download(city_body):
    from app.server.core.export import export_tasks as et
    task = ExportTask("p2")
    task_mod.run_city_model({**city_body, "preview_only": True}, task)
    et._registry.add(task)
    try:
        assert et.get_task_file("p2") is None
        assert et.get_task_viewer_file("p2") is not None
    finally:
        et._registry.pop("p2")
        _cleanup(task)


def test_normal_request_still_writes_the_zip(city_body):
    task = ExportTask("n1")
    task_mod.run_city_model(dict(city_body), task)
    try:
        assert task.status == "complete"
        assert task.result_path and os.path.getsize(task.result_path) > 0
        assert task.filename == "t_city.zip" and task.viewer_path
    finally:
        _cleanup(task)


def test_cancel_between_layers_ends_the_task_cancelled(city_body, monkeypatch):
    task = ExportTask("c1")

    def fake_build(*a, progress=None, **k):
        task.cancel()                                   # POST /api/jobs/{id}/cancel
        progress(0.1, "Building buildings...")
        pytest.fail("the build must stop at the callback")

    monkeypatch.setattr(task_mod, "build_on_terrain", fake_build)
    task_mod.run_city_model({**city_body, "preview_only": True}, task)
    assert task.status == "cancelled" and task.viewer_path is None
