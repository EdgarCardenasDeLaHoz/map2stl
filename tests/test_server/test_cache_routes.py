"""POST /api/cache/prune: dry run by default, deletes only with dry_run=false."""
from fastapi.testclient import TestClient

import geo2stl.cache as cache_mod
from app.server import server
from app.server.core.storage.cache import NAMESPACE_TTL


def _expired(tmp_path, monkeypatch):
    import os
    import time
    monkeypatch.setattr(cache_mod, "CACHE_ROOT", tmp_path)
    f = tmp_path / "dem" / "old.tif"
    f.parent.mkdir()
    f.write_bytes(b"x")
    past = time.time() - NAMESPACE_TTL["dem"] - 60
    os.utime(f, (past, past))
    return f


def test_prune_defaults_to_dry_run(tmp_path, monkeypatch):
    f = _expired(tmp_path, monkeypatch)
    r = TestClient(server.app).post("/api/cache/prune")
    assert r.status_code == 200
    body = r.json()
    assert body["dry_run"] is True
    assert body["by_namespace"]["dem"]["ttl"] == 1
    assert f.exists()


def test_prune_deletes_with_dry_run_false(tmp_path, monkeypatch):
    f = _expired(tmp_path, monkeypatch)
    r = TestClient(server.app).post("/api/cache/prune?dry_run=false")
    assert r.json()["by_namespace"]["dem"] == 1
    assert not f.exists()


def test_inventory_lists_every_spec_and_keeps_sdk_keys(tmp_path, monkeypatch):
    from geo2stl.cache_registry import CACHES
    monkeypatch.setattr(cache_mod, "CACHE_ROOT", tmp_path)
    d = tmp_path / "dem"
    d.mkdir()
    (d / "k.npz").write_bytes(b"xx")
    (d / "k.json").write_bytes(b"{}")
    body = TestClient(server.app).get("/api/cache").json()
    assert {"total_cached_files", "total_size_mb", "caches", "max_files"} <= set(body)
    rows = {r["name"]: r for r in body["registry"]}
    assert {c.name for c in CACHES if not c.is_family} <= set(rows)
    assert rows["dem"]["entries"] == 1 and rows["dem"]["bytes"] == 4
    assert rows["dem"]["bbox_clear"] is True and rows["dem"]["newest_age_s"] is not None
