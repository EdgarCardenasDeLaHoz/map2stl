"""Server startup prunes the cache unless ``MAP2STL_NO_CACHE_MAINTENANCE`` is set."""
import time

from fastapi.testclient import TestClient

from app.server import server


def _start(monkeypatch, env):
    calls = []
    monkeypatch.setattr(server, "prune_all_caches", lambda: calls.append("prune") or {})
    if env is None:
        monkeypatch.delenv("MAP2STL_NO_CACHE_MAINTENANCE", raising=False)
    else:
        monkeypatch.setenv("MAP2STL_NO_CACHE_MAINTENANCE", env)
    with TestClient(server.app):
        time.sleep(0.5)  # maintenance runs in an executor thread
    return calls


def test_startup_prunes_by_default(monkeypatch):
    assert "prune" in _start(monkeypatch, None)


def test_switch_skips_pruning(monkeypatch):
    assert _start(monkeypatch, "1") == []


def test_zero_keeps_maintenance_on(monkeypatch):
    assert "prune" in _start(monkeypatch, "0")


def _old_spill_dir(tmp_path, monkeypatch):
    import geo2stl.cache as cache_mod
    monkeypatch.setattr(cache_mod, "CACHE_ROOT", tmp_path)
    old = tmp_path / "dem_handles"
    old.mkdir()
    (old / "deadbeef.npy").write_bytes(b"x")
    return old


def test_old_dem_spill_folder_is_kept_without_the_prune_switch(tmp_path, monkeypatch):
    old = _old_spill_dir(tmp_path, monkeypatch)
    monkeypatch.delenv("MAP2STL_CACHE_PRUNE", raising=False)
    _start(monkeypatch, None)
    assert old.exists()


def test_old_dem_spill_folder_is_removed_with_the_prune_switch(tmp_path, monkeypatch):
    old = _old_spill_dir(tmp_path, monkeypatch)
    monkeypatch.setenv("MAP2STL_CACHE_PRUNE", "1")
    _start(monkeypatch, None)
    assert not old.exists()
