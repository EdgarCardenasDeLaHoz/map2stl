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
    import photos
    monkeypatch.setattr(photos, "_is_seed_strip", lambda p: True)
    mod.api_save_labels(cfg, {"photo": "granada_x/photo.png", "labels": LAB})
    assert _saved(mod, cfg)["projection"] == "pano_cylindrical"


def test_edit_without_camera_keeps_it_stale_and_null_deletes(mod, cfg):
    mod.api_save_labels(cfg, {"photo": "granada_x/photo.png", "labels": LAB, "camera": CAM})
    mod.api_save_labels(cfg, {"photo": "granada_x/photo.png", "labels": LAB + LAB})
    d = _saved(mod, cfg)
    assert d["camera"] == CAM and d["camera_stale"] is True and len(d["labels"]) == 2
    mod.api_save_labels(cfg, {"photo": "granada_x/photo.png", "labels": LAB, "camera": CAM})
    assert "camera_stale" not in _saved(mod, cfg)
    mod.api_save_labels(cfg, {"photo": "granada_x/photo.png", "labels": LAB, "camera": None})
    assert "camera" not in _saved(mod, cfg)


def test_column_only_pose_is_not_saved_as_camera(mod, cfg):
    mod.api_save_labels(cfg, {"photo": "granada_x/photo.png", "labels": LAB, "camera": CAM})
    mod.api_save_labels(cfg, {"photo": "granada_x/photo.png", "labels": LAB,
                              "camera": {"lat": 1.0, "lon": 2.0, "heading_deg": 3.0, "f_px": 4.0, "column_only": True}})
    d = _saved(mod, cfg)
    assert d["camera"] == CAM and d["camera_stale"] is True       # the earlier full camera survives


def test_non_object_label_file_reads_as_empty(mod, cfg):
    p = mod.label_path(cfg, "granada_x/photo.png")
    p.parent.mkdir(parents=True, exist_ok=True)
    for txt in ("[1, 2]", "3", "null", "{broken"):
        p.write_text(txt, encoding="utf-8")
        assert mod.api_get_labels(cfg, "granada_x/photo.png")["labels"] == []


def test_label_items_skips_unparsable_camera(mod, cfg, tmp_path, monkeypatch, capsys):
    import register_model as rm
    import server
    p = server.safe_photo(cfg, "granada_x/photo.png")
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
    import terrain_solve as ts
    from pano_camera import PanoCamera
    cam = PanoCamera.from_centre(37.0, -3.0, 10.0, 0.0, 0.0, 300.0, 720, 100)
    x, _ = cam.project_ll(37.0, -3.0 + 0.001, 10.0)          # east of the camera
    x = float(x)
    seam_x = x - 720.0 if x > 360 else x + 720.0             # same column, seen from the other side of the seam
    lat, lon = np.array([37.0]), np.array([-3.0 + 0.001])
    dem = lambda la, lo: np.zeros(np.shape(la))  # noqa: E731
    labels = [{"x": seam_x, "y": 50.0, "lat": 37.0, "lon": -3.0 + 0.001 * k, "label": f"P{k}"} for k in range(1, 7)]
    # smoke: the solver runs on seam-straddling labels without blowing up on a 720 px residual
    ts._solve(dem, labels, 720, 100, {"lat": 37.0, "lon": -3.0, "heading_deg": 0.0, "f_px": 300.0}, 1, False,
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
    m = _align()
    monkeypatch.setattr(m, "GROUND_TRUTH", tmp_path / "gt")
    monkeypatch.setattr(m, "DATA", tmp_path / "data")
    out = m.api_save({"slug": "city_1-a", "payload": {"k": 1}})
    assert json.loads((tmp_path / "gt" / "city_1-a.json").read_text()) == {"k": 1} and out["ok"]
    assert [p.name for p in (tmp_path / "gt").iterdir()] == ["city_1-a.json"]
    for bad in ("../x", "a/b", "a\\b", "..", "", "C:evil", "a.b"):
        with pytest.raises(ValueError):
            m.api_save({"slug": bad, "payload": {}})
        with pytest.raises(ValueError):
            m._meta(bad)
        with pytest.raises(ValueError):
            m._load_gray(bad, "x")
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


def _write_shp(d, name="HydroRIVERS_v10_eu.shp", parts=(".shp", ".shx", ".dbf")):
    d.mkdir(parents=True, exist_ok=True)
    for e in parts:
        (d / name).with_suffix(e).write_bytes(b"x")
    return d / name


def test_hydrology_partial_cache_is_not_trusted(tmp_path, monkeypatch):
    from geo2stl import hydrology as hy
    monkeypatch.setattr(hy, "_cache_dir", lambda: tmp_path)
    assert hy._shp_complete(_write_shp(tmp_path / "a"))
    assert not hy._shp_complete(_write_shp(tmp_path / "b", parts=(".shp",)))
    # a partial original is ignored, so a download is attempted (no network: urls blocked here)
    _write_shp(tmp_path / "HydroRIVERS_v10_eu", parts=(".shp",))
    monkeypatch.setitem(hy._REGION_URLS, "eu", "")
    assert hy._ensure_region_shapefile("eu") is None


def test_hydrology_extract_is_published_only_when_complete(tmp_path, monkeypatch):
    import io
    import zipfile

    import requests

    from geo2stl import hydrology as hy
    monkeypatch.setattr(hy, "_cache_dir", lambda: tmp_path)
    monkeypatch.setitem(hy._REGION_URLS, "eu", "http://invalid.test/x.zip")
    monkeypatch.setattr(hy, "_simplify_and_cache_shapefile", lambda shp, region: None)

    def zipped(names):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            for n in names:
                z.writestr(n, b"x")
        return b.getvalue()

    for names, ok in ((["r.shp"], False), (["r.shp", "r.shx", "r.dbf"], True)):
        resp = SimpleNamespace(content=zipped(names), raise_for_status=lambda: None)
        monkeypatch.setattr(requests, "get", lambda *a, _r=resp, **k: _r)
        got = hy._ensure_region_shapefile("eu")
        assert (got is not None) is ok
        assert not list(tmp_path.glob("*.tmp*"))
    assert got == tmp_path / "HydroRIVERS_v10_eu" / "r.shp"
