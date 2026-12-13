"""Audit fixes in city2stl/height/providers: ndsm, wsf3d, gba, open_buildings, google_3d."""
from __future__ import annotations

import numpy as np
import pytest

from city2stl.height.providers import gba, ndsm, open_buildings, wsf3d

# ── ndsm ─────────────────────────────────────────────────────────

def test_ndsm_missing_dtm_not_cached(monkeypatch):
    bbox = (41.5, 41.2, 2.5, 2.1)
    monkeypatch.setattr(ndsm, "read_height_result", lambda *a, **k: None)
    monkeypatch.setattr(ndsm, "_get_tile", lambda la, lo: np.ones((100, 100), np.float32))
    monkeypatch.setattr(ndsm, "_fetch_srtm_opentopo", lambda *a: None)
    writes = []
    monkeypatch.setattr(ndsm, "write_height_result", lambda *a, **k: writes.append(a))
    res = ndsm.NDSMProvider().fetch_heights(bbox, (8, 8))
    assert np.isnan(res.raster).all() and not writes


def test_ndsm_stitch_mixed_widths():
    tiles = {(49, 0): np.ones((3600, 3600), np.float32),
             (50, 0): np.full((3600, 2400), 2.0, np.float32)}
    out = ndsm._stitch_tiles(tiles, (51.0, 49.0, 1.0, 0.0))
    assert out.ndim == 2 and out.shape[0] > 0 and np.isfinite(out).all()


def test_ndsm_download_uses_timeout_and_atomic(monkeypatch, tmp_path):
    seen = {}

    class R:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def iter_content(self, chunk_size): yield b"abc"

    import requests
    def fake_get(url, **kw):
        seen.update(kw)
        return R()
    monkeypatch.setattr(requests, "get", fake_get)
    dest = tmp_path / "t.tif"
    assert ndsm._download_tile("http://x", dest)
    assert seen["timeout"] and dest.read_bytes() == b"abc"
    assert not list(tmp_path.glob("*.part"))


# ── wsf3d ────────────────────────────────────────────────────────

def test_wsf3d_mixed_tiles_fill_from_global(monkeypatch):
    bbox = (1.9, 0.1, 1.9, 0.1)  # lon 0..1 and 1..2 tiles, lat 0..1 and 1..2
    bbox = (1.9, 0.1, 1.9, 0.1)
    def dl(lon, lat):
        return np.full((10, 10), 7.0, np.float32) if (lon, lat) == (0, 0) else None
    monkeypatch.setattr(wsf3d, "_download_tile", dl)
    from city2stl.height import HeightResult
    monkeypatch.setattr(wsf3d, "_global_result",
                        lambda b, d: HeightResult(np.full(d, 3.0, np.float32),
                                                  np.ones(d, np.float32), "wsf3d", 90.0))
    res = wsf3d.WSF3DProvider().fetch_heights(bbox, (20, 20))
    assert res.raster[-1, 0] == pytest.approx(7.0)   # SW cell, real tile
    assert res.raster[0, -1] == pytest.approx(3.0)   # NE cell, from global mosaic


def test_wsf3d_non404_is_unavailable(monkeypatch):
    class R:
        status_code = 503
        content = b""
        def raise_for_status(self): raise RuntimeError("boom")
    monkeypatch.setattr(wsf3d, "read_array_cache", lambda *a, **k: None)
    monkeypatch.setattr(wsf3d.requests, "get", lambda *a, **k: R())
    assert wsf3d._download_tile(0, 0) is None


# ── gba / open_buildings ─────────────────────────────────────────

def test_gba_listing_failure_not_cached(monkeypatch):
    gba._available_tiles.cache_clear()
    calls = []
    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("down")
        return frozenset({"a.parquet"})
    monkeypatch.setattr(gba, "_list_tiles_cached", flaky)
    assert gba._available_tiles() == frozenset()
    assert gba._available_tiles() == frozenset({"a.parquet"})


def test_overture_release_fallback_not_cached(monkeypatch):
    open_buildings._fetch_latest_overture_release.cache_clear()
    n = {"c": 0}
    class R:
        def raise_for_status(self):
            if n["c"] == 1:
                raise OSError("down")
        def json(self): return {"latest": "2099-01-01.0"}
    def get(*a, **k):
        n["c"] += 1
        return R()
    monkeypatch.setattr(open_buildings.requests, "get", get)
    assert open_buildings._latest_overture_release() == open_buildings._DEFAULT_RELEASE
    assert open_buildings._latest_overture_release() == "2099-01-01.0"
    open_buildings._fetch_latest_overture_release.cache_clear()


# ── google_3d ────────────────────────────────────────────────────
