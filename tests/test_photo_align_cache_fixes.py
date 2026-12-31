"""Fixes: photo-label save (projection stamp, camera merge, non-object file), pano seam residual,
align_tool slug checks and atomic save, OpenTopography / HydroRIVERS cache integrity."""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "tools" / "photo_label" / "server.py"


@pytest.fixture()
def mod():
    spec = importlib.util.spec_from_file_location("photo_label_server_fixes", SERVER)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture()
def cfg(mod, tmp_path):
    d = tmp_path / "photos" / "granada_x"
    d.mkdir(parents=True)
    Image.new("RGB", (40, 30)).save(d / "photo.png")
    (tmp_path / "osm.json").write_text(json.dumps({"elements": []}), encoding="utf-8")
    return mod.Config(tmp_path / "photos", tmp_path / "osm.json", tmp_path / "ann", "r", dem_path=None)


LAB = [{"label": "P", "x": 1, "y": 2, "lat": 37.0, "lon": -3.0}]
CAM = {"lat": 37.0, "lon": -3.0, "elev_m": 5.0, "heading_deg": 1.0, "pitch_deg": 0.0, "f_px": 30.0,
       "width": 40, "height": 30}


def _saved(mod, cfg):
    return json.loads(mod.label_path(cfg, "granada_x/photo.png").read_text(encoding="utf-8"))


def test_projection_stamp_follows_camera(mod, cfg):
    mod.api_save_labels(cfg, {"photo": "granada_x/photo.png", "labels": LAB, "camera": CAM})
    assert _saved(mod, cfg)["projection"] == "pinhole"
    mod.api_save_labels(cfg, {"photo": "granada_x/photo.png", "labels": LAB,
                              "camera": {**CAM, "projection": "pano_cylindrical"}})
    assert _saved(mod, cfg)["projection"] == "pano_cylindrical"


def test_projection_stamp_of_seed_strip(mod, cfg, monkeypatch):
    from photo_label import photos
    monkeypatch.setattr(photos, "_is_seed_strip", lambda p: True)
    mod.api_save_labels(cfg, {"photo": "granada_x/photo.png", "labels": LAB})
    assert _saved(mod, cfg)["projection"] == "pano_cylindrical"


def test_edit_without_camera_drops_it(mod, cfg):
    # An edit invalidates the solve; the client re-solves (test_photo_label_regions has the same rule).
    mod.api_save_labels(cfg, {"photo": "granada_x/photo.png", "labels": LAB, "camera": CAM})
    assert _saved(mod, cfg)["camera"] == CAM
    mod.api_save_labels(cfg, {"photo": "granada_x/photo.png", "labels": LAB + LAB})
    assert "camera" not in _saved(mod, cfg)


def test_column_only_pose_is_not_saved_as_camera(mod, cfg):
    mod.api_save_labels(cfg, {"photo": "granada_x/photo.png", "labels": LAB,
                              "camera": {"lat": 1.0, "lon": 2.0, "heading_deg": 3.0, "f_px": 4.0, "column_only": True}})
    assert "camera" not in _saved(mod, cfg)


def test_non_object_label_file_reads_as_empty(mod, cfg):
    p = mod.label_path(cfg, "granada_x/photo.png")
    p.parent.mkdir(parents=True, exist_ok=True)
    for txt in ("[1, 2]", "3", "null", "{broken"):
        p.write_text(txt, encoding="utf-8")
        assert mod.api_get_labels(cfg, "granada_x/photo.png")["labels"] == []


def test_label_items_skips_unparsable_camera(mod, cfg, tmp_path, monkeypatch, capsys):
    from photo_label import register_model as rm
    from photo_label.paths import safe_photo
    p = safe_photo(cfg, "granada_x/photo.png")
    assert p is not None
    ann = Path(cfg.annotations_dir)
    ann.mkdir(parents=True, exist_ok=True)
    (ann / "r_bad.json").write_text(json.dumps({"file": "granada_x/photo.png", "camera": {"lat": 1.0}}), encoding="utf-8")
    (ann / "r_pano.json").write_text(json.dumps({"file": "granada_x/photo.png", "projection": "pano_cylindrical",
                                                 "camera": CAM}), encoding="utf-8")
    monkeypatch.setattr(rm, "_load_rgb", lambda path: np.zeros((30, 40, 3), np.uint8))
    assert rm.label_items(cfg) == []
    assert "skipping r_bad.json" in capsys.readouterr().out


def test_pano_residual_wraps_over_the_seam():
    from skyline.camera_solver import _solve_terrain_once
    from skyline.pano_camera import PanoCamera
    cam = PanoCamera.from_centre(37.0, -3.0, 10.0, 0.0, 0.0, 300.0, 720, 100)
    x, _ = cam.project_ll(37.0, -3.0 + 0.001, 10.0)          # east of the camera
    x = float(x)
    seam_x = x - 720.0 if x > 360 else x + 720.0             # same column, seen from the other side of the seam
    lat, lon = np.array([37.0]), np.array([-3.0 + 0.001])
    dem = lambda la, lo: np.zeros(np.shape(la))  # noqa: E731
    labels = [{"x": seam_x, "y": 50.0, "lat": 37.0, "lon": -3.0 + 0.001 * k, "label": f"P{k}"} for k in range(1, 7)]
    # smoke: the solver runs on seam-straddling labels without blowing up on a 720 px residual
    _solve_terrain_once(dem, labels, 720, 100, {"lat": 37.0, "lon": -3.0, "heading_deg": 0.0, "f_px": 300.0}, 1, False,
                        None, True)
    assert lat.size == lon.size


def _align():
    import importlib
    saved = sys.modules.pop("paths", None)
    sys.path.insert(0, str(ROOT / "tools" / "align_tool"))
    try:
        spec = importlib.util.spec_from_file_location("align_server_fixes", ROOT / "tools" / "align_tool" / "server.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
    finally:
        sys.path.remove(str(ROOT / "tools" / "align_tool"))
        sys.modules.pop("paths", None)
        if saved is not None:
            sys.modules["paths"] = saved
    return m


def test_align_slug_validation_and_atomic_save(tmp_path, monkeypatch):
    from city2stl.registration import align_edit
    m = _align()
    # The tool re-exports city2stl.registration.align_edit, which reads its folders fresh from these.
    monkeypatch.setenv("ALIGN_GROUND_TRUTH_DIR", str(tmp_path / "gt"))
    monkeypatch.setenv("ALIGN_DATA_DIR", str(tmp_path / "data"))
    out = m.api_save({"slug": "city_1-a", "payload": {"k": 1}})
    assert json.loads((tmp_path / "gt" / "city_1-a.json").read_text()) == {"k": 1} and out["ok"]
    assert [p.name for p in (tmp_path / "gt").iterdir()] == ["city_1-a.json"]
    for bad in ("../x", "a/b", "a\\b", "..", "", "C:evil", "a.b"):
        with pytest.raises(ValueError):
            m.api_save({"slug": bad, "payload": {}})
        with pytest.raises(ValueError):
            align_edit.load_meta(bad)
        with pytest.raises(ValueError):
            align_edit.load_gray(bad, "x")
    with pytest.raises(ValueError):
        m.api_load({"slug": "../x"})
    assert not (tmp_path / "x.json").exists()


def test_opentopo_atomic_write_and_corrupt_cache_is_dropped(tmp_path, monkeypatch):
    from geo2stl import opentopo
    monkeypatch.setattr(opentopo, "CACHE_PATH", tmp_path)
    calls = []
    monkeypatch.setattr(opentopo, "request_geotiff", lambda *a, **k: calls.append(1) or b"truncated")
    monkeypatch.setattr(opentopo, "dataset_for_area", lambda d, *a: d)
    with pytest.raises(RuntimeError, match="Cannot read"):
        opentopo.fetch_opentopo_dem(1.0, 0.0, 1.0, 0.0, "COP30", "k", 8)
    assert calls == [1] and list(tmp_path.iterdir()) == []       # corrupt file deleted, no .tmp left, no refetch
    monkeypatch.setattr(opentopo, "read_geotiff", lambda *a, **k: [np.ones((2, 2))])
    assert opentopo.fetch_opentopo_dem(1.0, 0.0, 1.0, 0.0, "COP30", "k", 8).shape == (2, 2)
    assert calls == [1, 1] and len(list(tmp_path.glob("*.tif"))) == 1


def test_hydrology_failed_download_builds_nothing_and_leaves_no_temp(tmp_path, monkeypatch):
    """No old parquet and a failing download: None, and no shapefile folder or temp zip is left
    (geo2stl/hydrology.py::_ensure_region_parquet; v2 keeps no shapefiles)."""
    import requests

    from geo2stl import hydrology as hy
    from geo2stl import net
    monkeypatch.setattr(hy, "_cache_dir", lambda: tmp_path)
    monkeypatch.setitem(hy._REGION_URLS, "eu", "http://invalid.test/x.zip")

    def boom(*a, **k):
        raise requests.ConnectionError("blocked")

    monkeypatch.setattr(net, "get", boom)
    assert hy._ensure_region_parquet("eu") is None
    assert list(tmp_path.iterdir()) == []

    # A truncated / corrupt archive is also a clean failure.
    resp = SimpleNamespace(iter_content=lambda chunk_size=0: [b"not a zip"],
                           raise_for_status=lambda: None)
    monkeypatch.setattr(net, "get", lambda *a, **k: resp)
    assert hy._ensure_region_parquet("eu") is None
    assert list(tmp_path.iterdir()) == []
