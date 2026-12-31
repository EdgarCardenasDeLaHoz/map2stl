"""ESA WorldCover from the public AWS tiles: tile maths, ocean tiles, stitching, EE fallback.

No network: ``_tile_exists`` and ``_read_block`` are stubbed.
"""
import numpy as np
import pytest

from geo2stl import sat2stl as sat
from geo2stl import worldcover as wc


def test_tile_name_signs():
    assert wc.tile_name(36, -6) == "N36W006"
    assert wc.tile_name(-3, 12) == "S03E012"
    assert wc.tile_name(0, 0) == "N00E000"
    assert wc.tile_name(-60, -180) == "S60W180"


def test_tiles_for_bbox_single_negative():
    assert wc.tiles_for_bbox(37.1873, 37.1693, -3.5780, -3.6093) == [(36, -6)]


def test_tiles_for_bbox_spans_two_and_four():
    assert wc.tiles_for_bbox(37.0, 36.0, -2.9, -3.1) == [(36, -6), (36, -3)]
    assert len(wc.tiles_for_bbox(39.5, 38.5, -2.9, -3.1)) == 4
    assert wc.tiles_for_bbox(-0.5, -1.0, 0.1, 0.0) == [(-3, 0)]


def test_tiles_edge_on_border_not_extra():
    assert wc.tiles_for_bbox(39.0, 36.5, -3.5, -5.0) == [(36, -6)]


def test_grid_shape_matches_ee_formula():
    N, S, E, W, scale = 37.1873, 37.1693, -3.5780, -3.6093, 10
    h, w = wc.grid_shape(N, S, E, W, scale)
    assert (h, w) == (round((N - S) * sat.M_PER_DEG_LAT / scale),
                      round((E - W) * sat.M_PER_DEG_LAT / scale))


def _stub(monkeypatch, existing):
    monkeypatch.setattr(wc, "_tile_exists", lambda name: name in existing)
    monkeypatch.setattr(wc, "_read_block",
                        lambda name, b, shape: np.full(shape, 10 if name == "N36W006" else 50,
                                                       np.uint8))


def test_missing_tile_is_zero(monkeypatch):
    _stub(monkeypatch, set())
    out = wc.fetch_worldcover(37.0, 36.5, -3.5, -4.0, 1000)
    assert out.dtype == np.uint8 and out.shape == wc.grid_shape(37.0, 36.5, -3.5, -4.0, 1000)
    assert not out.any()


def test_stitch_two_tiles(monkeypatch):
    _stub(monkeypatch, {"N36W006", "N36W003"})
    out = wc.fetch_worldcover(37.0, 36.5, -2.0, -4.0, 1000)    # lon -4..-2, border at -3
    assert set(np.unique(out)) == {10, 50}
    assert (out[:, 0] == 10).all() and (out[:, -1] == 50).all()
    split = int((out[0] == 10).sum())
    assert split == pytest.approx(out.shape[1] / 2, abs=1)


def test_one_tile_ocean_other_land(monkeypatch):
    _stub(monkeypatch, {"N36W003"})
    out = wc.fetch_worldcover(37.0, 36.5, -2.0, -4.0, 1000)
    assert (out[:, 0] == 0).all() and (out[:, -1] == 50).all()


def test_fetch_bbox_image_uses_aws_and_falls_back(monkeypatch, tmp_path):
    monkeypatch.delenv("MAP2STL_TEST_MODE", raising=False)
    monkeypatch.setattr(sat, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(sat, "_from_finer_cache", lambda *a, **k: None)
    args = (37.1873, 37.1693, -3.5780, -3.6093)
    _stub(monkeypatch, {"N36W006"})
    ee_calls = []
    monkeypatch.setattr(sat, "_ee_download", lambda *a, **k: ee_calls.append(1) or "EE")
    out = sat.fetch_bbox_image(*args, scale=10, dataset="esa", use_cache=False)
    assert out.shape == wc.grid_shape(*args, 10) and not ee_calls

    def boom(name):
        raise OSError("network down")
    monkeypatch.setattr(wc, "_tile_exists", boom)
    assert sat.fetch_bbox_image(*args, scale=10, dataset="esa", use_cache=False) == "EE"
    assert ee_calls == [1]


# --- parallel reads ---------------------------------------------------------------

def _slow_stub(monkeypatch, existing, delay=0.0, fail=()):
    import time

    def read(name, b, shape):
        time.sleep(delay)
        if name in fail:
            raise OSError("boom")
        return np.full(shape, 1 + int(name[1:3]) + int(name[4:7]), np.uint8)
    monkeypatch.setattr(wc, "_tile_exists", lambda name: name in existing)
    monkeypatch.setattr(wc, "_read_block", read)


def _names(N, S, E, W):
    return {wc.tile_name(a, o) for a, o in wc.tiles_for_bbox(N, S, E, W)}


def test_tiles_read_concurrently(monkeypatch):
    import time
    N, S, E, W = 11.9, 0.1, 15.9, 0.1    # lat 0..9 (4 rows) x lon 0..15 (6 cols) -> 24 tiles
    names = _names(N, S, E, W)
    _slow_stub(monkeypatch, names, delay=0.2)
    t = time.perf_counter()
    out = wc.fetch_worldcover(N, S, E, W, 20000)
    dt = time.perf_counter() - t
    assert len(names) >= 12
    assert dt < 0.2 * len(names) / 3, dt
    assert out.all()


def test_parallel_equals_sequential_and_ocean_zero(monkeypatch):
    N, S, E, W = 8.0, 1.0, 8.0, 1.0
    names = sorted(_names(N, S, E, W))
    _slow_stub(monkeypatch, set(names[::2]))          # every other tile is ocean
    seq = wc.fetch_worldcover(N, S, E, W, 10000, workers=1)
    par = wc.fetch_worldcover(N, S, E, W, 10000, workers=8)
    assert np.array_equal(seq, par)
    assert (seq == 0).any() and seq.any()


def test_failing_tile_raises_not_dropped(monkeypatch):
    N, S, E, W = 8.0, 1.0, 8.0, 1.0
    names = _names(N, S, E, W)
    _slow_stub(monkeypatch, names, fail={sorted(names)[1]})
    with pytest.raises(OSError):
        wc.fetch_worldcover(N, S, E, W, 10000, workers=8)


def test_bbox_key_canonical():
    assert sat._bbox_key(14, -6, -64, -84) == sat._bbox_key(14.0, -6.0, -64.0, -84.0)
    assert sat._bbox_key(14.0000001, -6, -64, -84.0000001) == sat._bbox_key(14, -6, -64, -84)
    assert sat._bbox_key(0.0, -0.0, 1, 2) == sat._bbox_key(0, 0, 1, 2)
    assert sat._bbox_key(14, -6, -64, -84) == "14.0_-6.0_-64.0_-84.0"
