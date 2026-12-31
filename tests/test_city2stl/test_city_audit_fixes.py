"""Regression tests for the 2026-12 audit fixes (C1, C3, C4, C5, C8, C9, C12)."""
import types

import numpy as np
import pytest
from shapely.geometry import box

from city2stl import city_model as cm
from city2stl import fetch as osm_fetch
from city2stl import model_cache as mc
from city2stl.city_model import LayerStyle
from city2stl.rasterize import rasterize_city_data


class _Terrain:
    rect = box(-50, -50, 500, 500)
    bbox = {"north": 1.0, "south": 0.0, "east": 1.0, "west": 0.0}
    scale = types.SimpleNamespace(z_mm_per_m=1.0)

    def project(self, geoms):
        return geoms

    def ranges_under(self, polys):
        z = np.zeros(len(polys))
        return z, z

    def seats(self, polys, hi):   # no level pads: every building seats on its highest ground
        return hi


def _part(**props):
    return {"geometry": {"type": "Polygon", "coordinates": [[[0, 0], [20, 0], [20, 20],
                                                              [0, 20], [0, 0]]]},
            "properties": {"building:part": "yes", **props}}


def _zrange(feat, style=None):
    solids, stats = cm.build_layer("buildings", [feat], style or LayerStyle("extrude"),
                                   _Terrain())
    return solids, stats


def test_part_with_height_below_base_keeps_a_body():
    solids, stats = _zrange(_part(min_height=20, height_m=10))
    assert len(solids) == 1
    z = np.asarray(solids[0][0])[:, 2]
    assert z.min() == pytest.approx(20.0, abs=0.01)
    assert z.max() == pytest.approx(30.0, abs=0.01)


def test_part_without_height_above_default_keeps_a_body():
    solids, _ = _zrange(_part(min_height=20))
    assert len(solids) == 1


def test_default_roof_follows_the_parts_own_extent():
    shape, roof = cm._roof({"roof:shape": "dome"}, 50.0, 1.0, base_m=40.0)
    assert shape == "dome" and roof == pytest.approx(3.0)      # 0.3 * 10 m
    _, capped = cm._roof({"roof:shape": "dome", "roof:height": "30"}, 50.0, 1.0, base_m=40.0)
    assert capped == pytest.approx(5.0)                          # 0.5 * extent


def test_roofed_dome_part_stays_above_its_base():
    props = {"building:part": "yes", "roof:shape": "dome", "height_m": 50.0, "min_height": 40}
    poly = box(0, 0, 20, 20)
    solids = cm._roofed(poly, props, 40.0, 0.0, 1.0, LayerStyle("extrude"), 50.0, 40.0)
    assert solids
    assert min(np.asarray(m[0])[:, 2].min() for m in solids) >= 40.0 - 1e-6


def test_slender_cap_cannot_push_roof_below_floor():
    props = {"building:part": "yes", "roof:shape": "dome", "roof:height": "20",
             "height_m": 50.0, "min_height": 40}
    solids = cm._roofed(box(0, 0, 20, 20), props, 40.0, 0.0, 1.0, LayerStyle("extrude"),
                        42.0, 40.0)
    for m in solids:
        assert np.asarray(m[0])[:, 2].min() >= 40.0 - 1e-6


def _fc(feats):
    return {"type": "FeatureCollection", "features": feats}


def _poly(x0, y0, x1, y1, **props):
    return {"type": "Feature", "properties": props, "geometry": {
        "type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}}


def test_buildings_do_not_raise_water_depressions_elsewhere():
    water = _fc([_poly(0.0, 0.0, 1.0, 1.0)])
    bld = _fc([_poly(0.1, 0.1, 0.3, 0.3, height_m=10)])
    res = rasterize_city_data(1.0, 0.0, 1.0, 0.0, dim=16, buildings_geojson=bld,
                              roads_geojson=_fc([]), waterways_geojson=water)
    grid = np.array(res["values"]).reshape(16, 16)
    assert grid.min() == pytest.approx(-2.0)
    assert grid.max() == pytest.approx(10.0, abs=0.01)


def test_null_road_width_uses_default():
    road = {"type": "Feature", "properties": {"road_width_m": None},
            "geometry": {"type": "LineString", "coordinates": [[0.0, 0.5], [1.0, 0.5]]}}
    res = rasterize_city_data(1.0, 0.0, 1.0, 0.0, dim=16, buildings_geojson=_fc([]),
                              roads_geojson=_fc([road]), waterways_geojson=_fc([]))
    assert res["width"] == 16


def test_polygons_key_depends_on_mode():
    import dataclasses
    bbox = {"north": 1, "south": 0, "east": 1, "west": 0}
    scale_dc = dataclasses.make_dataclass("S", [("a", float)])(1.0)
    keys = [mc.polygons_key("buildings", "d", bbox, scale_dc, (4, 4), LayerStyle(m), {})
            for m in ("extrude", "raised")]
    assert keys[0] != keys[1]


def test_non_mirror_error_is_a_layer_error_not_a_mirror_failure():
    class Ox:
        def features_from_bbox(self, bbox, tags):
            raise KeyError("bug")

    fc0 = osm_fetch._fetch_buildings(Ox(), (0, 0, 1, 1), 0.0, 0.0, 0.0)
    assert fc0["error"] and fc0["non_mirror_error"]
    assert osm_fetch._layers_failed({"buildings": fc0}, ["buildings"]) == []

    class Net:
        def features_from_bbox(self, bbox, tags):
            raise ConnectionError("down")

    fc = osm_fetch._fetch_buildings(Net(), (0, 0, 1, 1), 0.0, 0.0, 0.0)
    assert osm_fetch._layers_failed({"buildings": fc}, ["buildings"]) == ["buildings"]


def test_layer_cache_key_changes_with_tags(monkeypatch):
    seen = []
    import geo2stl.cache as gc
    monkeypatch.setattr(gc, "read_osm_cache", lambda key: seen.append(key) or {"features": []})
    osm_fetch._cached_layer("osm_lakes", "lakes", 1, 0, 1, 0, 1)
    monkeypatch.setattr(osm_fetch, "_LAKES_TAGS", {"natural": "water"})
    osm_fetch._cached_layer("osm_lakes", "lakes", 1, 0, 1, 0, 1)
    assert seen[0] != seen[1]


def test_no_data_is_empty_without_retry(monkeypatch):
    from osmnx._errors import InsufficientResponseError

    from city2stl import osm_raster
    calls = []

    class Ox:
        def features_from_bbox(self, bbox, tags):
            calls.append(1)
            raise InsufficientResponseError("none")

    monkeypatch.setattr(osm_raster, "_ox", lambda: Ox())
    monkeypatch.setattr(osm_raster.time, "sleep", lambda s: pytest.fail("slept"))
    assert osm_raster._features_from_bbox(1, 0, 1, 0, {"building": True}) is None
    assert len(calls) == 1


def test_network_error_still_retried(monkeypatch):
    from city2stl import osm_raster
    calls = []

    class Ox:
        def features_from_bbox(self, bbox, tags):
            calls.append(1)
            raise ConnectionError("x")

    monkeypatch.setattr(osm_raster, "_ox", lambda: Ox())
    monkeypatch.setattr(osm_raster.time, "sleep", lambda s: None)
    with pytest.raises(ConnectionError):
        osm_raster._features_from_bbox(1, 0, 1, 0, {"building": True}, attempts=3)
    assert len(calls) == 3
