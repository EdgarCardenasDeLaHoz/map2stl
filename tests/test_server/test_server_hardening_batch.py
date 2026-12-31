"""Config-file safety, region cache clear, async upload, upload pruning."""
import asyncio
import json
import os
import time

import pytest

from app.server.core.dem import tile_store
from app.server.core.registration import mesh_import
from app.server.core.storage import cache as app_cache


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    p = tmp_path / "config.json"
    monkeypatch.setattr(tile_store, "CONFIG_PATH", p)
    return p


def test_update_config_merges_and_is_atomic(cfg):
    cfg.write_text(json.dumps({"opentopo_api_key": "k", "x": 1}))
    tile_store.update_config({"ocean_root": "/t/"})
    assert json.loads(cfg.read_text()) == {"opentopo_api_key": "k", "x": 1, "ocean_root": "/t/"}
    assert not list(cfg.parent.glob("*.tmp"))


def test_update_config_refuses_unparseable(cfg):
    cfg.write_text("{broken")
    with pytest.raises(tile_store.ConfigUnreadableError):
        tile_store.update_config({"ocean_root": "/t/"})
    assert cfg.read_text() == "{broken"


def test_update_config_creates_missing(cfg):
    tile_store.update_config({"a": 1})
    assert json.loads(cfg.read_text()) == {"a": 1}


def test_opentopo_key_endpoint_keeps_other_keys_and_refuses_broken(client, cfg):
    cfg.write_text(json.dumps({"ocean_root": "/t/"}))
    r = client.post("/api/auth/opentopo-key", json={"key": "abc"})
    assert r.status_code == 200
    assert json.loads(cfg.read_text()) == {"ocean_root": "/t/", "opentopo_api_key": "abc"}
    cfg.write_text("nope")
    r = client.post("/api/auth/opentopo-key", json={"key": "abc"})
    assert r.status_code == 503  # ConfigUnreadableError (F-ERRORS 6a)
    assert cfg.read_text() == "nope"


def _osm(root, key, bbox, age=0):
    d = root / "osm"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{key}.json.gz").write_bytes(b"x")
    (d / f"{key}.params.json").write_text(json.dumps(bbox))


def test_clear_region_only_intersecting(client, tmp_data_dir):
    import geo2stl.cache as gc
    root = gc.CACHE_ROOT
    _osm(root, "near", dict(north=1.0, south=0.0, east=1.0, west=0.0))
    _osm(root, "far", dict(north=51.0, south=50.0, east=11.0, west=10.0))
    (root / "opentopo").mkdir(parents=True, exist_ok=True)
    (root / "opentopo" / "abc.tif").write_bytes(b"t")
    r = client.delete("/api/cache/region", params=dict(north=2, south=-1, east=2, west=-1))
    assert r.status_code == 200
    body = r.json()
    assert body["by_namespace"] == {"osm": 2}
    assert body["skipped_no_bbox"] == {}      # opentopo is not bbox_clear: never walked
    assert not (root / "osm" / "near.json.gz").exists()
    assert (root / "osm" / "far.json.gz").exists()
    assert (root / "opentopo" / "abc.tif").exists()


class _Fake:
    def __init__(self, n, chunk=1024):
        self.left, self.chunk, self.reads = n, chunk, 0

    async def read(self, size=-1):
        self.reads += 1
        k = min(self.left, self.chunk, size if size > 0 else self.chunk)
        self.left -= k
        return b"a" * k


def test_save_upload_stream_rejects_oversize_early(tmp_data_dir, monkeypatch):
    monkeypatch.setattr(mesh_import, "MAX_UPLOAD_BYTES", 3000)
    monkeypatch.setattr(mesh_import, "UPLOAD_CHUNK_BYTES", 1024)
    f = _Fake(10**6)
    with pytest.raises(mesh_import.UploadTooLarge):
        asyncio.run(mesh_import.save_upload_stream("m.stl", f))
    assert f.reads == 3
    assert not list(mesh_import._mesh_upload_root().glob("*"))


def test_save_upload_stream_ok_and_empty(tmp_data_dir):
    uid, fmt, size = asyncio.run(mesh_import.save_upload_stream("m.stl", _Fake(2500)))
    assert (fmt, size) == ("stl", 2500)
    assert mesh_import.upload_mesh_path(uid).stat().st_size == 2500
    with pytest.raises(mesh_import.MeshImportError):
        asyncio.run(mesh_import.save_upload_stream("m.stl", _Fake(0)))


def test_upload_endpoint_413(client, monkeypatch):
    monkeypatch.setattr(mesh_import, "MAX_UPLOAD_BYTES", 10)
    r = client.post("/api/layers/mesh/upload", files={"file": ("a.stl", b"x" * 50)})
    assert r.status_code == 413


def test_prune_upload_dirs(tmp_data_dir):
    root = mesh_import._mesh_upload_root()
    old, new = root / ("a" * 32), root / ("b" * 32)
    for d in (old, new):
        d.mkdir(parents=True)
        (d / "mesh.stl").write_bytes(b"x")
    t = time.time() - 30 * 86400
    os.utime(old / "mesh.stl", (t, t))
    os.utime(old, (t, t))
    assert app_cache.prune_upload_dirs() == 1
    assert not old.exists() and new.exists()
