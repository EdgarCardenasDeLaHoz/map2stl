"""DEM handles (core/dem/dem_store.py): persisted in the dem_handle cache namespace."""

import json
import time

import numpy as np
import pytest

import app.server.core.dem.dem_store as dem_store_mod
from app.server.core.dem.dem_store import DemGone, DemStore
from app.server.core.storage.cache import NAMESPACE_TTL

_BBOX = {"north": 40.01, "south": 40.0, "east": -75.0, "west": -75.01}


@pytest.fixture(autouse=True)
def _cache_root(tmp_path, monkeypatch):
    import geo2stl.cache as cache_mod
    monkeypatch.setattr(cache_mod, "CACHE_ROOT", tmp_path)
    return tmp_path


def _files(root, dem_id):
    d = root / "dem_handle"
    return d / f"{dem_id}.npz", d / f"{dem_id}.json"


class TestDemStore:
    def test_round_trip(self):
        store = DemStore()
        grid = np.arange(12, dtype=np.float32).reshape(3, 4)
        dem_id = store.put(grid, _BBOX)
        got, bbox = store.get(dem_id)
        np.testing.assert_array_equal(got, grid)
        assert bbox == _BBOX

    def test_put_writes_npz_and_sidecar_with_meta(self, _cache_root):
        dem_id = DemStore().put(np.zeros((3, 4)), _BBOX, {"dem_source": "x", "dem_cache_key": "k"})
        npz, js = _files(_cache_root, dem_id)
        assert npz.exists()
        meta = json.loads(js.read_text())
        assert meta["bbox"] == _BBOX and meta["shape"] == [3, 4] and meta["format"] == 1
        assert meta["dem_source"] == "x" and meta["dem_cache_key"] == "k"
        assert "_cached_at" in meta

    def test_namespace_ttl_is_seven_days(self):
        assert NAMESPACE_TTL["dem_handle"] == 7 * 86400

    def test_unknown_id_raises(self):
        with pytest.raises(DemGone, match="reload the DEM"):
            DemStore().get("nope")
        with pytest.raises(DemGone):
            DemStore().get("0123456789abcdef")

    def test_id_is_not_used_as_a_path(self):
        with pytest.raises(DemGone):
            DemStore().get("../../etc/passwd")

    def test_restart_returns_equal_grid_and_bbox(self):
        grid = np.random.default_rng(0).normal(100, 20, (7, 9)).astype(np.float32)
        dem_id = DemStore().put(grid, _BBOX)
        got, bbox = DemStore().get(dem_id)      # a new instance: empty memory
        np.testing.assert_array_equal(got, grid)
        assert got.dtype == np.float32
        assert bbox == _BBOX

    def test_nan_survives(self):
        grid = np.ones((4, 4), dtype=np.float32)
        grid[1, 2] = np.nan
        dem_id = DemStore().put(grid, _BBOX)
        got, _ = DemStore().get(dem_id)
        np.testing.assert_array_equal(got, grid)    # NaN == NaN here

    def test_stale_sidecar_raises(self, _cache_root):
        dem_id = DemStore().put(np.zeros((2, 2)), _BBOX)
        _, js = _files(_cache_root, dem_id)
        meta = json.loads(js.read_text())
        meta["_cached_at"] = time.time() - NAMESPACE_TTL["dem_handle"] - 10
        js.write_text(json.dumps(meta))
        with pytest.raises(DemGone):
            DemStore().get(dem_id)

    def test_truncated_npz_raises(self, _cache_root):
        dem_id = DemStore().put(np.arange(400, dtype=np.float32).reshape(20, 20), _BBOX)
        npz, _ = _files(_cache_root, dem_id)
        npz.write_bytes(npz.read_bytes()[:50])
        with pytest.raises(DemGone):
            DemStore().get(dem_id)

    def test_missing_bbox_in_sidecar_raises(self, _cache_root):
        dem_id = DemStore().put(np.zeros((2, 2)), _BBOX)
        _, js = _files(_cache_root, dem_id)
        meta = json.loads(js.read_text())
        del meta["bbox"]
        js.write_text(json.dumps(meta))
        with pytest.raises(DemGone):
            DemStore().get(dem_id)

    def test_memory_entry_expires_with_the_ttl(self, monkeypatch, _cache_root):
        store = DemStore()
        dem_id = store.put(np.zeros((2, 2)), _BBOX)
        for p in _files(_cache_root, dem_id):
            p.unlink()                              # only the memory copy is left
        store.get(dem_id)
        monkeypatch.setattr(dem_store_mod, "TTL_SECONDS", -1)
        with pytest.raises(DemGone):
            store.get(dem_id)

    def test_lru_eviction_then_get_reloads_from_disk(self, monkeypatch):
        monkeypatch.setattr(dem_store_mod, "MEMORY_LIMIT", 1)
        store = DemStore()
        first = store.put(np.full((2, 2), 7.0), _BBOX)
        second = store.put(np.full((2, 2), 9.0), _BBOX)
        assert list(store._entries) == [second]     # first was dropped from memory
        assert float(store.get(first)[0][0, 0]) == 7.0
        assert list(store._entries) == [first]
        assert float(store.get(second)[0][0, 0]) == 9.0
