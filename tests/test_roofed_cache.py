"""Per-building roof solids: the cached / pooled path returns what ``_roofed`` returns."""
import numpy as np
import pytest
from shapely.geometry import Polygon

from city2stl import city_model, roofed_cache
from city2stl.city_model import DEFAULT_LAYERS, _roofed

STYLE = DEFAULT_LAYERS["buildings"]


def _jobs(n=6):
    out = []
    for i in range(n):
        x = 20.0 * i
        poly = Polygon([(x, 0), (x + 12, 0), (x + 12, 8 + i), (x, 8 + i)])
        props = {"height_m": 12.0 + i, "roof:shape": "gabled" if i % 2 else "hipped"}
        out.append((poly, props, 1.0, 2.0, 40.0, 0.0))
    return out


def _same(a, b):
    assert len(a) == len(b)
    for (va, fa), (vb, fb) in zip(a, b, strict=True):
        assert np.array_equal(va, vb) and np.array_equal(fa, fb)
        assert va.dtype == vb.dtype and fa.dtype == fb.dtype


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr("geo2stl.cache.CACHE_ROOT", tmp_path)
    monkeypatch.setenv("MAP2STL_ROOF_WORKERS", "1")
    return tmp_path


def test_matches_the_serial_path_and_second_call_is_cached(store, monkeypatch):
    jobs = _jobs()
    want = [_roofed(p, pr, zf, hi, 1.0, STYLE, cap, base) for p, pr, zf, hi, cap, base in jobs]
    assert any(len(m) for m in want)
    first = roofed_cache.roofed_many(jobs, STYLE, 1.0)
    for a, b in zip(first, want, strict=True):
        _same(a, b)
    assert roofed_cache.db_path().exists()
    # second call must not build anything
    monkeypatch.setattr(roofed_cache, "_build_one", lambda *a, **k: pytest.fail("rebuilt a cached building"))
    second = roofed_cache.roofed_many(jobs, STYLE, 1.0)
    for a, b in zip(second, want, strict=True):
        _same(a, b)


def test_a_changed_input_misses(store):
    jobs = _jobs(2)
    roofed_cache.roofed_many(jobs, STYLE, 1.0)
    k1 = roofed_cache.job_key(jobs[0], STYLE, 1.0)
    moved = (jobs[0][0], jobs[0][1], jobs[0][2] + 0.5, *jobs[0][3:])
    assert roofed_cache.job_key(moved, STYLE, 1.0) != k1
    assert roofed_cache.job_key(jobs[0], STYLE, 2.0) != k1


def test_pool_path_equals_serial(store, monkeypatch):
    jobs = _jobs(8)
    want = roofed_cache.roofed_many(jobs, STYLE, 1.0)
    monkeypatch.setenv("MAP2STL_ROOFED_CACHE", "0")
    monkeypatch.setenv("MAP2STL_ROOF_WORKERS", "2")
    monkeypatch.setattr(roofed_cache, "PARALLEL_MIN", 2)
    monkeypatch.setattr(roofed_cache, "_build_one", lambda *a, **k: pytest.fail("built in this process"))
    got = roofed_cache.roofed_many(jobs, STYLE, 1.0)   # must come from the worker subprocesses
    for a, b in zip(got, want, strict=True):
        _same(a, b)


def test_city_model_uses_it():
    assert city_model.roofed_many is roofed_cache.roofed_many
