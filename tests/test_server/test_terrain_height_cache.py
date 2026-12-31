"""Disk cache of the Final height grid (no network)."""
from __future__ import annotations

import numpy as np

# map2stl/tests is on sys.path (no __init__.py); "tests." would resolve to numpy2stl's package.
from test_terrain_height import _body, _grid

from app.server.core.export import terrain_height as th


def _count_stage(monkeypatch):
    calls = []
    real = th.terrain_stage

    def spy(*a, **k):
        calls.append(1)
        return real(*a, **k)
    monkeypatch.setattr(th, "terrain_stage", spy)
    return calls


def test_second_call_is_cached_and_skips_terrain_stage(client, monkeypatch):
    calls = _count_stage(monkeypatch)
    a = client.post("/api/export/terrain-height", json=_body()).json()
    b = client.post("/api/export/terrain-height", json=_body()).json()
    assert a["cached"] is False and b["cached"] is True
    assert len(calls) == 1
    assert np.array_equal(_grid(a), _grid(b)) and a["min_mm"] == b["min_mm"]


def test_different_body_is_a_different_key(client, monkeypatch):
    calls = _count_stage(monkeypatch)
    client.post("/api/export/terrain-height", json=_body())
    other = client.post("/api/export/terrain-height", json=_body(model_height=30.0)).json()
    assert other["cached"] is False and len(calls) == 2
    assert th.cache_key({"a": 1}) != th.cache_key({"a": 2})
    assert th.cache_key({"a": 1, "b": 2}) == th.cache_key({"b": 2, "a": 1})


def test_cache_key_ignores_dem_id_but_not_dem_values():
    import numpy as np

    from app.server.core.export import terrain_height as th
    z = np.arange(6, dtype=np.float32).reshape(2, 3)
    assert th.cache_key({"a": 1, "dem_id": "x1"}, z) == th.cache_key({"a": 1, "dem_id": "y2"}, z)
    assert th.cache_key({"a": 1}, z) != th.cache_key({"a": 1}, z + 1)


def test_canopy_skipped_result_is_not_cached(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no lidar")
    monkeypatch.setattr(th, "get_city_layers", lambda *a, **k: {})
    monkeypatch.setattr(th, "canopy_layer", boom)
    calls = _count_stage(monkeypatch)
    body = _body(layers={"trees": {"enabled": True}})
    a = client.post("/api/export/terrain-height", json=body).json()
    b = client.post("/api/export/terrain-height", json=body).json()
    assert "Canopy skipped" in a["notes"][0]
    assert a["cached"] is False and b["cached"] is False and len(calls) == 2


def test_corrupt_cache_file_is_recomputed(client):
    client.post("/api/export/terrain-height", json=_body())
    for f in th._cache_dir().glob("*.json.gz"):
        f.write_bytes(b"not gzip")
    js = client.post("/api/export/terrain-height", json=_body()).json()
    assert js["cached"] is False and js["rows"] == 30


def test_region_too_large_for_trees_is_a_short_cached_note(monkeypatch, tmp_path):
    import numpy as np

    from app.server.core.city.city_data import CityAreaTooLarge
    from app.server.core.export import terrain_height as th

    def too_large(*a, **k):
        raise CityAreaTooLarge("long message")

    monkeypatch.setattr(th, "get_city_layers", too_large)
    monkeypatch.setattr(th, "_cache_dir", lambda: tmp_path)
    body = _body()
    body["layers"] = {"trees": {"enabled": True}}
    out = th.terrain_height(body)
    assert out["notes"] == ["Trees left out: the region is too large for city data"]
    assert list(tmp_path.glob("*.json.gz"))
    assert np.isfinite(out["max_mm"])
