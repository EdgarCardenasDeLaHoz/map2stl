"""Roof classification: negative cache entries and the in-process model memo."""

from __future__ import annotations

import copy

import pytest

import geo2stl.cache as geo_cache
from app.server.core import city_data
from city2stl import roof_cache, roof_classifier, roof_model


def _bld(i):
    x = -3.6 + i * 0.001
    ring = [[x, 37.18], [x + 0.0004, 37.18], [x + 0.0004, 37.1803], [x, 37.1803], [x, 37.18]]
    return {"type": "Feature", "properties": {"building": "yes", "name": f"b{i}"},
            "geometry": {"type": "Polygon", "coordinates": [ring]}}


FC = {"type": "FeatureCollection", "features": [_bld(i) for i in range(3)]}
BBOX = (37.179, 37.181, -3.601, -3.596)


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(geo_cache, "CACHE_ROOT", str(tmp_path))
    monkeypatch.setattr(roof_cache, "model_id", lambda path=None: "m")
    st = {"loads": 0, "sent": [], "skip": {"b1"}}

    def load(*a, **k):
        st["loads"] += 1
        return object()

    def fake(fc, rgb, bbox, **kw):
        out = []
        for f in fc["features"]:
            f = copy.deepcopy(f)
            st["sent"].append(f["properties"]["name"])
            if f["properties"]["name"] not in st["skip"]:
                f["properties"].update({"roof:shape": "gabled", "roof_source": "roof_model_gbm",
                                        "roof_confidence": 0.9})
            out.append(f)
        return {**fc, "features": out}

    monkeypatch.setattr(roof_model, "load", load)
    monkeypatch.setattr(roof_classifier, "classify_roof_shapes", fake)
    return st


def test_skipped_building_is_not_classified_again_and_model_not_loaded(env):
    out, stats = city_data._classify_buildings(FC, BBOX)
    assert env["sent"] == ["b0", "b1", "b2"] and env["loads"] == 1
    assert stats["classified"] == 2 and stats["skipped"] == 1
    env["sent"].clear()
    out, stats = city_data._classify_buildings(FC, BBOX)
    assert env["sent"] == [] and env["loads"] == 1            # no classifier, no model load
    assert stats["classified"] == 2 and stats["cached"] == 3 and stats["skipped"] == 1
    assert "roof:shape" not in out["features"][1]["properties"]   # negative entry applies nothing
    assert out["features"][0]["properties"]["roof:shape"] == "gabled"


def test_outage_does_not_store_negatives(env):
    env["skip"] = {"b0", "b1", "b2"}
    city_data._classify_buildings(FC, BBOX)
    env["sent"].clear()
    env["skip"] = set()
    out, stats = city_data._classify_buildings(FC, BBOX)
    assert env["sent"] == ["b0", "b1", "b2"] and stats["classified"] == 3


def test_load_is_memoised_per_process(monkeypatch, tmp_path):
    f = tmp_path / "m.joblib"
    f.write_bytes(b"x")
    roof_model._cache.clear()
    n = {"c": 0}

    class Boom:
        @staticmethod
        def load(p):
            n["c"] += 1
            raise OSError("bad")

    import sys
    monkeypatch.setitem(sys.modules, "joblib", Boom)
    assert roof_model.load(str(f)) is None and roof_model.load(str(f)) is None
    assert n["c"] == 1
    roof_model._cache.clear()
