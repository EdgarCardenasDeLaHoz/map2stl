"""Server startup prunes the cache only with ``MAP2STL_CACHE_PRUNE=1`` (and not with ``MAP2STL_NO_CACHE_MAINTENANCE``)."""
import time

from fastapi.testclient import TestClient

from app.server import server


def _start(monkeypatch, settings_override, prune=None, no_maint=None):
    calls = []
    monkeypatch.setattr(server, "prune_all_caches", lambda: calls.append("prune") or {})
    settings_override(cache_prune=prune, no_cache_maintenance=no_maint)
    with TestClient(server.app):
        time.sleep(0.5)  # maintenance runs in an executor thread
    return calls


def test_startup_does_not_prune_by_default(monkeypatch, settings_override):
    assert _start(monkeypatch, settings_override) == []


def test_prune_switch_enables_pruning(monkeypatch, settings_override):
    assert "prune" in _start(monkeypatch, settings_override, prune="1")


def test_no_maintenance_switch_wins_over_prune(monkeypatch, settings_override):
    assert _start(monkeypatch, settings_override, prune="1", no_maint="1") == []


def test_prune_zero_does_not_prune(monkeypatch, settings_override):
    assert _start(monkeypatch, settings_override, prune="0") == []


def _old_spill_dir(tmp_path, monkeypatch):
    import geo2stl.cache as cache_mod
    monkeypatch.setattr(cache_mod, "CACHE_ROOT", tmp_path)
    old = tmp_path / "dem_handles"
    old.mkdir()
    (old / "deadbeef.npy").write_bytes(b"x")
    return old


def test_old_dem_spill_folder_is_kept_without_the_prune_switch(tmp_path, monkeypatch, settings_override):
    old = _old_spill_dir(tmp_path, monkeypatch)
    _start(monkeypatch, settings_override)
    assert old.exists()


def test_old_dem_spill_folder_is_removed_with_the_prune_switch(tmp_path, monkeypatch, settings_override):
    old = _old_spill_dir(tmp_path, monkeypatch)
    _start(monkeypatch, settings_override, prune="1")
    assert not old.exists()
