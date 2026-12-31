"""city2stl.canopy.canopy_layer disk cache (namespace ``city_canopy``): hit, miss, key changes."""

from __future__ import annotations

import numpy as np
import pytest

import geo2stl.cache as geo_cache
from city2stl import canopy as cn
from city2stl.city_model import choose_scale
from city2stl.height.providers._survey import lonlat_grid

BBOX = dict(north=37.1840, south=37.1800, east=-3.5980, west=-3.6040)


@pytest.fixture
def env(monkeypatch, tmp_path, settings_override):
    monkeypatch.setattr(geo_cache, "CACHE_ROOT", tmp_path)
    settings_override(city_cache=True)
    h, w, tr = lonlat_grid(BBOX, 4.0)
    nd = np.zeros((h, w), np.float32)
    nd[10:40, 10:40] = 9.0
    calls = {"ndsm": 0, "rgb": 0}
    state = {"fp": {"v": 1}}

    def ndsm(b, p):
        calls["ndsm"] += 1
        return "rediam_mdhn", nd, tr

    def rgb(b):
        calls["rgb"] += 1
        return np.zeros((4, 4, 3), np.uint8), {}

    monkeypatch.setattr(cn, "exg_on_grid", lambda *a, **k: np.ones((h, w), np.float32))
    fetch = cn.CanopyFetch(ndsm=ndsm, rgb=rgb, fingerprint=lambda b, p: state["fp"])
    return dict(fetch=fetch, calls=calls, state=state, tmp=tmp_path)


def _scale():
    return choose_scale(BBOX, (40, 60), 100.0, 110.0, mm_per_px=2.0)


def _run(env, green=None, **kw):
    return cn.canopy_layer(BBOX, None, green, _scale(), fetch=env["fetch"], **kw)


def test_second_call_is_a_hit_and_identical(env):
    a = _run(env)
    assert a and env["calls"] == {"ndsm": 1, "rgb": 1}
    b = _run(env)
    assert env["calls"] == {"ndsm": 1, "rgb": 1}            # nothing reloaded
    assert b.stats["cache"] == "hit"
    np.testing.assert_array_equal(np.nan_to_num(a.height_m, nan=-1), np.nan_to_num(b.height_m, nan=-1))
    assert list(a.transform) == list(b.transform) and a.provider == b.provider
    assert a.digest() == b.digest()


def test_key_changes_recompute(env):
    _run(env)
    _run(env, preview=True)                                  # params differ
    assert env["calls"]["ndsm"] == 2
    env["state"]["fp"] = {"v": 2}                            # data changed on disk
    _run(env)
    assert env["calls"]["ndsm"] == 3
    green = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [
            [[-3.603, 37.181], [-3.602, 37.181], [-3.602, 37.182], [-3.603, 37.181]]]}}]}
    _run(env, green=green)                                   # OSM green differs
    assert env["calls"]["ndsm"] == 4
    _run(env)                                                # first key still stored
    assert env["calls"]["ndsm"] == 4


def test_switch_off_bypasses(env, monkeypatch, settings_override):
    settings_override(city_cache=False)
    _run(env)
    _run(env)
    assert env["calls"]["ndsm"] == 2
    assert not (env["tmp"] / cn.NS_CANOPY).exists()


def test_no_fingerprint_means_no_cache(env):
    env["state"]["fp"] = None
    _run(env)
    _run(env)
    assert env["calls"]["ndsm"] == 2


def test_incomplete_layer_is_not_stored(env):
    env["fetch"].rgb = lambda b: (_ for _ in ()).throw(RuntimeError("offline"))
    green = {"type": "FeatureCollection", "features": []}
    _run(env, green=green)
    _run(env, green=green)
    assert env["calls"]["ndsm"] == 2


def test_custom_loaders_without_fingerprint_are_never_cached():
    f = cn.CanopyFetch(ndsm=lambda b, p: None)
    assert f.fingerprint is None
    assert cn.CanopyFetch().fingerprint is not None
