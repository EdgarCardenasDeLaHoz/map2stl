"""Trails Display switches (Ski / Hiking / Area fill) choose which trail features are built."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np

from app.server.core.export import city_model_task as cmt
from city2stl import city_model as cm


@dataclass
class _Scale:
    mm_per_px: float


def _f(geom_type, **props):
    coords = [[0, 0], [0, 1], [1, 1], [0, 0]] if geom_type == "Polygon" else [[0, 0], [1, 1]]
    if geom_type == "Polygon":
        coords = [coords]
    return {"type": "Feature", "properties": props,
            "geometry": {"type": geom_type, "coordinates": coords}}


PISTE_LINE = _f("LineString", **{"piste:type": "downhill"})
PISTE_AREA = _f("Polygon", **{"piste:type": "downhill"})
SKI_ROUTE = _f("LineString", route="ski")
SKI_AREA = _f("Polygon", landuse="winter_sports")
PATH = _f("LineString", highway="path")
ALL = [PISTE_LINE, PISTE_AREA, SKI_ROUTE, SKI_AREA, PATH]


def test_classification():
    assert cm.trail_kind({"piste:type": "nordic"}) == "ski"
    assert cm.trail_kind({"piste:difficulty": "easy"}) == "ski"
    assert cm.trail_kind({"route": "piste"}) == "ski"
    assert cm.trail_kind({"landuse": "winter_sports"}) == "ski"
    assert cm.trail_kind({"highway": "path"}) == "hiking"
    assert cm.trail_kind({"route": "hiking"}) == "hiking"
    assert cm.trail_kind({}) == "hiking"


def test_default_keeps_everything():
    assert cm.filter_trail_kinds(ALL, None) == ALL
    assert cm.filter_trail_kinds(ALL, {"ski": True, "bogus": False}) == ALL


def test_ski_off_drops_ski_only():
    assert cm.filter_trail_kinds(ALL, {"ski": False}) == [PATH]


def test_hiking_off_drops_hiking_only():
    assert cm.filter_trail_kinds(ALL, {"hiking": False}) == [PISTE_LINE, PISTE_AREA, SKI_ROUTE, SKI_AREA]


def test_areas_off_drops_polygons_keeps_lines():
    assert cm.filter_trail_kinds(ALL, {"areas": False}) == [PISTE_LINE, SKI_ROUTE, PATH]


def test_cache_key_differs(monkeypatch):
    style = cm.LayerStyle("raised")
    terrain = SimpleNamespace(bbox={"north": 1, "south": 0, "east": 1, "west": 0}, scale=_Scale(1.0), z=np.zeros((4, 4)))
    keys = set()
    for kinds in (None, {"ski": False}, {"areas": False}):
        feats = cm.filter_trail_kinds(ALL, kinds)
        keys.add(cm._polygons_key("trails", feats, style, terrain, None))
    assert len(keys) == 3


def test_ski_off_does_not_force_trails_on(monkeypatch):
    monkeypatch.setattr(cmt, "_trails", lambda bbox, cached_only=False:
                        {"type": "FeatureCollection", "features": [PISTE_LINE, PATH]})
    bbox = {"north": 46.1, "south": 46.0, "east": 8.1, "west": 8.0}
    dem = np.array([[0.0, 1000.0]])
    assert cmt.wants_ski_trails({}, bbox, dem) is True
    off = {"layers": {"trails": {"kinds": {"ski": False}}}}
    assert cmt.wants_ski_trails(off, bbox, dem) is False
    only_area = {"layers": {"trails": {"kinds": {"areas": False}}}}
    monkeypatch.setattr(cmt, "_trails", lambda bbox, cached_only=False:
                        {"type": "FeatureCollection", "features": [PISTE_AREA, PATH]})
    assert cmt.wants_ski_trails(only_area, bbox, dem) is False
