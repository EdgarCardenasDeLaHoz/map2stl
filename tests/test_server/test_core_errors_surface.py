"""F-ERRORS step 7: core sites that used to swallow every exception now let real faults out."""

import sys

import pytest

from app.server.core.dem import tile_store


def test_pick_folder_reports_missing_tkinter(monkeypatch):
    monkeypatch.setitem(sys.modules, "tkinter", None)        # import raises ImportError
    out = tile_store.pick_folder()
    assert out["supported"] is False and "No folder dialog" in out["error"]


def test_pick_folder_does_not_hide_other_faults(monkeypatch):
    class Boom:
        def __getattr__(self, name):
            raise RuntimeError("broken tk")
    monkeypatch.setitem(sys.modules, "tkinter", Boom())
    with pytest.raises(RuntimeError):
        tile_store.pick_folder()


# --- export/ ---------------------------------------------------------------------------

def test_contour_and_label_failures_surface():
    import numpy as np

    from app.server.core.export import export as ex
    with pytest.raises(TypeError):
        ex._apply_contour_lines(np.zeros((4, 4)), 0.0, 1.0, 10.0, 1.0, "bad", "engraved")
    with pytest.raises(TypeError):
        ex._apply_label_engraving(np.zeros((4, 4)), None, 1.0)   # label text is not a string


def test_trails_failure_fails_the_city_export(client, monkeypatch):
    import time

    import app.server.core.export.city_model_task as task_mod
    bbox = dict(north=37.19, south=37.172, east=-3.578, west=-3.605)

    def boom(*a, **k):
        raise RuntimeError("overpass down")
    monkeypatch.setattr(task_mod, "get_city_layers", lambda *a, **k: {})
    monkeypatch.setattr(task_mod, "_trails", boom)
    dem_id = client.get("/api/terrain/dem", params={**bbox, "dim": 60, "projection": "none"}).json()["dem_id"]
    task_id = client.post("/api/export/start", json={
        "format": "city", "dem_id": dem_id, "name": "t",
        "layers": {"trails": {"enabled": True}}}).json()["task_id"]
    for _ in range(300):
        st = client.get(f"/api/export/status/{task_id}").json()
        if st["status"] != "running":
            break
        time.sleep(0.2)
    assert st["status"] == "error" and "Trails" in str(st), st


# --- storage/ --------------------------------------------------------------------------

def test_failed_cache_write_cleanup_only_swallows_os_errors(tmp_path, monkeypatch):
    from pathlib import Path

    import app.server.core.storage.cache as cache

    monkeypatch.setattr(cache._gc, "atomic_write", lambda *a, **k: (_ for _ in ()).throw(ValueError("boom")))
    monkeypatch.setattr(cache, "_cache_dir", lambda ns: tmp_path, raising=False)

    def unlink(self, missing_ok=False):
        raise RuntimeError("not an OSError")
    monkeypatch.setattr(Path, "unlink", unlink)
    with pytest.raises(RuntimeError):
        cache.write_array_cache("ns", "k", {"a": [1.0]})
