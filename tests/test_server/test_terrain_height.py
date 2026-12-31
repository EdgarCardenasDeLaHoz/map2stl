"""POST /api/export/terrain-height: the Edit tab's "Final height" grid (no network)."""
from __future__ import annotations

import base64

import numpy as np
from affine import Affine

from app.server.core.export import terrain_height as th
from city2stl.canopy import CanopyLayer

BBOX = dict(north=37.19, south=37.172, east=-3.578, west=-3.605)


def _body(**extra):
    h, w = 30, 40
    y, x = np.mgrid[0:h, 0:w]
    dem = 100 + 50 * np.exp(-(((x - w / 2) / 8) ** 2 + ((y - h / 2) / 6) ** 2))
    return {"dem_values": dem.ravel().tolist(), "height": h, "width": w, "bbox": BBOX,
            "model_height": 20.0, **extra}


def _grid(js):
    return np.frombuffer(base64.b64decode(js["values_b64"]), dtype=np.float32).reshape(
        js["rows"], js["cols"])


def test_route_returns_grid_with_range(client):
    r = client.post("/api/export/terrain-height", json=_body())
    assert r.status_code == 200, r.text
    js = r.json()
    z = _grid(js)
    assert z.shape == (30, 40) and (js["rows"], js["cols"]) == (30, 40)
    assert js["min_mm"] == float(z.min()) and js["max_mm"] == float(z.max())
    assert js["max_mm"] > js["min_mm"] and js["notes"] == []


def test_missing_dem_is_400(client):
    r = client.post("/api/export/terrain-height", json={"bbox": BBOX})
    assert r.status_code == 400


def test_trees_off_never_touches_canopy(client, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("canopy must not be called")
    monkeypatch.setattr(th, "canopy_layer", boom)
    monkeypatch.setattr(th, "get_city_layers", boom)
    plain = client.post("/api/export/terrain-height", json=_body()).json()
    off = client.post("/api/export/terrain-height",
                      json=_body(layers={"trees": {"enabled": False}})).json()
    assert np.array_equal(_grid(plain), _grid(off)) and off["notes"] == []


def test_trees_on_raises_canopy_cells(client, monkeypatch):
    base = client.post("/api/export/terrain-height", json=_body()).json()
    # Canopy grid: 10 x 10 cells over the whole bbox, one crown of 10 m in the top-left.
    hm = np.full((10, 10), np.nan, dtype=np.float32)
    hm[:3, :3] = 10.0
    tr = Affine((BBOX["east"] - BBOX["west"]) / 10, 0, BBOX["west"],
                0, -(BBOX["north"] - BBOX["south"]) / 10, BBOX["north"])
    monkeypatch.setattr(th, "get_city_layers", lambda *a, **k: {})
    monkeypatch.setattr(th, "canopy_layer", lambda *a, **k: CanopyLayer(height_m=hm, transform=tr))
    js = client.post("/api/export/terrain-height",
                     json=_body(layers={"trees": {"enabled": True}})).json()
    diff = _grid(js) - _grid(base)
    assert diff[0, 0] > 0 and diff[-1, -1] == 0 and (diff >= 0).all()


def test_canopy_failure_is_a_note(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no lidar")
    monkeypatch.setattr(th, "get_city_layers", lambda *a, **k: {})
    monkeypatch.setattr(th, "canopy_layer", boom)
    base = client.post("/api/export/terrain-height", json=_body()).json()
    js = client.post("/api/export/terrain-height",
                     json=_body(layers={"trees": {"enabled": True}})).json()
    assert js["notes"] and "no lidar" in js["notes"][0]
    assert np.array_equal(_grid(js), _grid(base))
