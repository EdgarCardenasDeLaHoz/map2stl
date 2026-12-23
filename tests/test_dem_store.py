"""DEM handles (core/dem_store.py): export by id instead of by re-derived cache key."""

import threading

import numpy as np
import pytest

import app.server.core.dem_store as dem_store_mod
from app.server.core.dem_store import DemGone, DemStore

_BBOX = {"north": 40.01, "south": 40.0, "east": -75.0, "west": -75.01}


@pytest.fixture(autouse=True)
def _store_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(dem_store_mod, "STORE_DIR", tmp_path / "dem_handles")


class TestDemStore:
    def test_round_trip(self):
        store = DemStore()
        grid = np.arange(12, dtype=np.float32).reshape(3, 4)
        dem_id = store.put(grid, _BBOX)
        got, bbox = store.get(dem_id)
        np.testing.assert_array_equal(got, grid)
        assert bbox == _BBOX

    def test_unknown_id_raises(self):
        with pytest.raises(DemGone, match="reload the DEM"):
            DemStore().get("nope")

    def test_expired_id_raises_and_is_dropped(self, monkeypatch):
        store = DemStore()
        dem_id = store.put(np.zeros((2, 2)), _BBOX)
        monkeypatch.setattr(dem_store_mod, "TTL_SECONDS", -1)
        with pytest.raises(DemGone):
            store.get(dem_id)
        monkeypatch.setattr(dem_store_mod, "TTL_SECONDS", 3600)
        with pytest.raises(DemGone):   # dropped, not merely hidden
            store.get(dem_id)

    def test_lru_spills_to_disk_and_reloads(self, monkeypatch):
        monkeypatch.setattr(dem_store_mod, "MEMORY_LIMIT", 1)
        store = DemStore()
        first = store.put(np.full((2, 2), 1.0), _BBOX)
        store.put(np.full((2, 2), 2.0), _BBOX)           # evicts `first` to disk
        assert store._entries[first].array is None
        assert (dem_store_mod.STORE_DIR / f"{first}.npy").exists()
        got, _ = store.get(first)
        assert float(got[0, 0]) == 1.0


class TestExportByHandle:
    def _load_dem(self, client):
        r = client.get("/api/terrain/dem", params={**_BBOX, "dim": 40, "projection": "none"})
        assert r.status_code == 200
        body = r.json()
        assert body.get("dem_id"), "DEM response must carry a handle"
        return body

    def test_dem_response_carries_handle(self, client):
        self._load_dem(client)

    def test_export_stl_by_handle_only(self, client):
        dem_id = self._load_dem(client)["dem_id"]
        # No bbox, no settings: the handle alone identifies the grid.
        r = client.post("/api/export/stl", json={"dem_id": dem_id, "name": "t"})
        assert r.status_code == 200, r.text
        assert len(r.content) > 84   # binary STL header + at least one triangle

    def test_unknown_handle_is_410(self, client):
        r = client.post("/api/export/stl", json={"dem_id": "0000000000000000"})
        assert r.status_code == 410
        assert "reload the DEM" in r.json()["error"]

    def test_stale_handle_falls_back_to_settings(self, client):
        """After a restart the handle is gone but the disk cache still has the grid."""
        body = self._load_dem(client)
        r = client.post("/api/export/stl", json={
            "dem_id": "0000000000000000",
            "bbox": _BBOX,
            "dem": {"dim": 40, "projection": "none"},
        })
        assert r.status_code == 200, r.text
        assert body["dem_id"] != "0000000000000000"


class TestSpillLifecycle:
    """Disk I/O stays outside the lock, and spill files do not outlive their handle."""

    def test_spill_file_deleted_when_handle_expires(self, monkeypatch):
        monkeypatch.setattr(dem_store_mod, "MEMORY_LIMIT", 1)
        store = DemStore()
        first = store.put(np.full((2, 2), 1.0), _BBOX)
        store.put(np.full((2, 2), 2.0), _BBOX)
        path = dem_store_mod.STORE_DIR / f"{first}.npy"
        assert path.exists()
        monkeypatch.setattr(dem_store_mod, "TTL_SECONDS", -1)
        with pytest.raises(DemGone):
            store.get(first)
        assert not path.exists()

    def test_sweep_on_put_deletes_spill_files(self, monkeypatch):
        monkeypatch.setattr(dem_store_mod, "MEMORY_LIMIT", 1)
        store = DemStore()
        first = store.put(np.zeros((2, 2)), _BBOX)
        store.put(np.zeros((2, 2)), _BBOX)
        path = dem_store_mod.STORE_DIR / f"{first}.npy"
        assert path.exists()
        monkeypatch.setattr(dem_store_mod, "TTL_SECONDS", -1)
        store.put(np.zeros((2, 2)), _BBOX)
        assert not path.exists()

    def test_purge_removes_leftovers_from_earlier_runs(self):
        dem_store_mod.STORE_DIR.mkdir(parents=True)
        stale = dem_store_mod.STORE_DIR / "deadbeef.npy"
        np.save(stale, np.zeros(2))
        dem_store_mod.purge_spill_dir()
        assert not stale.exists()

    def test_np_save_runs_without_the_store_lock(self, monkeypatch):
        monkeypatch.setattr(dem_store_mod, "MEMORY_LIMIT", 1)
        store = DemStore()
        store.put(np.zeros((2, 2)), _BBOX)
        held = []
        real_save = np.save

        def spy(path, arr):
            # RLock: another thread can only take it if this thread does not hold it.
            got = []

            def probe():
                ok = store._lock.acquire(timeout=2)
                got.append(ok)
                if ok:
                    store._lock.release()

            t = threading.Thread(target=probe)
            t.start()
            t.join()
            held.append(got == [True])
            real_save(path, arr)

        monkeypatch.setattr(dem_store_mod.np, "save", spy)
        store.put(np.ones((2, 2)), _BBOX)
        assert held == [True]

    def test_get_during_spill_reads_the_resident_copy(self, monkeypatch):
        monkeypatch.setattr(dem_store_mod, "MEMORY_LIMIT", 1)
        store = DemStore()
        first = store.put(np.full((2, 2), 7.0), _BBOX)
        in_save, release = threading.Event(), threading.Event()
        real_save = np.save

        def slow_save(path, arr):
            in_save.set()
            release.wait(5)
            real_save(path, arr)

        monkeypatch.setattr(dem_store_mod.np, "save", slow_save)
        t = threading.Thread(target=store.put, args=(np.zeros((2, 2)), _BBOX))
        t.start()
        assert in_save.wait(5)
        got, _ = store.get(first)          # does not block on the in-flight spill
        assert float(got[0, 0]) == 7.0
        release.set()
        t.join(5)
        assert float(store.get(first)[0][0, 0]) == 7.0

    def test_drop_during_spill_leaves_no_file(self, monkeypatch):
        monkeypatch.setattr(dem_store_mod, "MEMORY_LIMIT", 1)
        store = DemStore()
        first = store.put(np.zeros((2, 2)), _BBOX)
        in_save, release = threading.Event(), threading.Event()
        real_save = np.save

        def slow_save(path, arr):
            in_save.set()
            release.wait(5)
            real_save(path, arr)

        monkeypatch.setattr(dem_store_mod.np, "save", slow_save)
        t = threading.Thread(target=store.put, args=(np.ones((2, 2)), _BBOX))
        t.start()
        assert in_save.wait(5)
        monkeypatch.setattr(dem_store_mod, "TTL_SECONDS", -1)
        with pytest.raises(DemGone):
            store.get(first)
        release.set()
        t.join(5)
        assert not (dem_store_mod.STORE_DIR / f"{first}.npy").exists()
