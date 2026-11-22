"""photo-label tool: pano-pipeline seed frames (03_seeds) and panoview manifest frames."""
import importlib.util
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

SERVER = Path(__file__).resolve().parents[1] / "tools" / "photo_label" / "server.py"


@pytest.fixture()
def mod(monkeypatch):
    spec = importlib.util.spec_from_file_location("photo_label_server_seeds", SERVER)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    from city2stl.photo_label import auto_pose
    monkeypatch.setattr(auto_pose, "_dem_sampler", lambda dem: (lambda la, lo: np.full(np.shape(la), 30.0)))
    return m


def _seed(tmp_path, pose=None):
    d = tmp_path / "03_seeds" / "seed_7"
    d.mkdir(parents=True)
    for n in ("7_030.png", "7_060.png", "pano.png", "pano_seg.png", "7_030_mask.png", "7_030_seg.png"):
        Image.new("RGB", (64, 54), "gray").save(d / n)
    (d / "pano.json").write_text(json.dumps({"f_px": 40.0, "pitch_deg": 2.0, "width": 360, "height": 54, "deg_per_col": 1.0}))
    (d / "views.json").write_text(json.dumps([
        {"file": "7_030.png", "heading_deg": 30.0, "heading_raw_deg": 25.0, "pitch_deg": 5.0, "fov_deg": 90.0, "w": 64, "h": 54},
        {"file": "7_060.png", "heading_deg": 60.0, "heading_raw_deg": 55.0, "pitch_deg": 0.0, "fov_deg": 90.0, "w": 64, "h": 54}]))
    base = {"seed": 7, "pano_id": "x", "lat": 10.42, "lon": -75.55, "horizon_tilt_deg": 1.5}
    (d / "pose.json").write_text(json.dumps({**base, **(pose or {"ground_m": 4.0, "cam_height_m": 2.0})}))
    return d


def test_listing_skips_strip_masks_json(mod, tmp_path):
    _seed(tmp_path)
    cfg = SimpleNamespace(photo_roots={"seeds": tmp_path / "03_seeds"})
    names = [p.name for _, _, p in mod._photo_files(cfg)]
    assert names == ["pano.png", "7_030.png", "7_060.png"]      # strip first; masks / segmentations hidden


def test_seed_frame_pose(mod, tmp_path):
    d = _seed(tmp_path)
    cfg = SimpleNamespace(dem=lambda: None)
    c = mod.pano_seed(d / "7_030.png", cfg)
    assert c["heading"] == pytest.approx(30.0) and c["pitch"] == pytest.approx(5.0)
    assert c["roll"] == pytest.approx(1.5) and c["f"] == pytest.approx(32.0)
    assert c["elev"] == pytest.approx(6.0) and c["source"] == "pano_anchor" and c["elev_fitted"] is False
    assert (c["width"], c["height"]) == (64, 54)


def test_seed_strip_pose(mod, tmp_path):
    d = _seed(tmp_path)
    cfg = SimpleNamespace(dem=lambda: None)
    c = mod.pano_seed(d / "pano.png", cfg)
    assert c["projection"] == "pano_cylindrical" and c["col0_heading_deg"] == 180.0
    assert c["heading"] == pytest.approx(0.0) and c["pitch"] == pytest.approx(2.0) and c["elev"] == pytest.approx(6.0)
    assert [f["file"] for f in c["frames"]] == ["7_030.png", "7_060.png"] and c["weak"] is False
    assert mod._is_seed_strip(d / "pano.png") and not mod._is_seed_strip(d / "7_030.png")


def test_seed_elevation_from_dem_and_drone(mod, tmp_path):
    d = _seed(tmp_path, pose={"x": 1})
    c = mod.pano_seed(d / "7_060.png", SimpleNamespace(dem=lambda: object()))
    assert c["elev"] == pytest.approx(30.0 + mod.PANO_CAM_HEIGHT_M)
    assert mod.pano_seed(d / "7_060.png", SimpleNamespace(dem=lambda: None)) is None
    (d / "pose.json").write_text(json.dumps({"seed": 7, "lat": 10.4, "lon": -75.5, "cam_elev_m": 120.0,
                                              "ground_m": 4.0, "drone": True}))
    c = mod.pano_seed(d / "7_060.png", SimpleNamespace(dem=lambda: None))
    assert c["elev"] == pytest.approx(120.0) and c["elev_fitted"] is True      # not snapped to ground


def test_panoview_pose_and_candidates(mod, tmp_path):
    img = tmp_path / "pv" / "images"
    img.mkdir(parents=True)
    Image.new("RGB", (64, 64), "gray").save(img / "1_a.jpg")
    (img.parent / "manifest.json").write_text(json.dumps({"views": [
        {"name": "a", "lat": 37.17, "lon": -3.59, "heading": 353.9, "pitch": 10, "fov": 90, "file": "images/1_a.jpg"}]}))
    cfg = SimpleNamespace(dem=lambda: object())
    c = mod.pano_seed(img / "1_a.jpg", cfg)
    assert c["heading"] == pytest.approx(353.9) and c["pitch"] == pytest.approx(10.0)
    assert c["f"] == pytest.approx(32.0) and c["elev"] == pytest.approx(32.5) and c["source"] == "pano_anchor"
    Image.new("RGB", (64, 64), "gray").save(img / "2_b.jpg")
    assert mod.pano_seed(img / "2_b.jpg", cfg) is None                          # not in the manifest


def test_screen_known_pose_is_screened_without_aspect_rule(mod, tmp_path, monkeypatch):
    d = _seed(tmp_path)
    Image.new("RGB", (480, 100), "gray").save(d / "7_090.png")                 # strip-like, but no pose entry
    cfg = SimpleNamespace(region="r", dem=lambda: None, photo_roots={"seeds": tmp_path / "03_seeds"},
                          screen_state={"r": {"state": "running", "done": 0, "total": 0, "flagged": [], "message": ""}},
                          screen_lock=threading.Lock())
    seen = []
    monkeypatch.setattr(sys.modules["city2stl.photo_label.screen"], "screen_photo",
                        lambda p, labels=True, **kw: seen.append((p.name, kw["known_pose"])) or {"reason": "auto: x"})
    flagged = []
    monkeypatch.setattr(sys.modules["city2stl.photo_label.screening"], "_set_flag", lambda cfg, rel, bad, reason="", keep=False: flagged.append(rel))
    monkeypatch.setattr(sys.modules["city2stl.photo_label.screening"], "load_flags", lambda cfg: {})
    mod._screen_region(cfg)
    names = dict(seen)
    assert names["7_090.png"] is False                                          # no pose entry: full screening
    assert names["7_030.png"] is True and names["7_060.png"] is True            # known pose: screened, no aspect rule
    assert names["pano.png"] is True and "seeds/seed_7/7_090.png" in flagged
    assert len(flagged) == 4


def test_listing_nested_root_and_roofwall(mod, tmp_path):
    """A root inside another (granada `commons` under `runs/photo`) lists its files once, under its own
    key, and the `_roofwall.png` side file is not a photo."""
    (tmp_path / "a").mkdir()
    (tmp_path / "commons" / "granada").mkdir(parents=True)
    for p in (tmp_path / "a" / "photo.png", tmp_path / "a" / "photo_roofwall.png", tmp_path / "commons" / "granada" / "0001_x.jpg"):
        Image.new("RGB", (8, 8), "gray").save(p)
    cfg = SimpleNamespace(photo_roots={"": tmp_path, "commons": tmp_path / "commons" / "granada"})
    got = [mod.photo_rel(k, r, p) for k, r, p in mod._photo_files(cfg)]
    assert got == ["a/photo.png", "commons/0001_x.jpg"]
