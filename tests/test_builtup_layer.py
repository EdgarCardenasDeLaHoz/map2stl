"""The Built-up layer: OSM landuse residential / commercial / retail / industrial as a flat
plateau under the buildings (city2stl/fetch.py ``builtup`` job, city_model ``builtup`` style,
city_data.builtup_for_scale, run_city_model's auto-on below 1:5000)."""

import numpy as np
import pytest
from test_city_data_cache import BBOX as CACHE_BBOX
from test_city_data_cache import _building, _fc, _get, _payload, _seed
from test_city_model_reduce_cache import BBOX, FLAT, _b, _rect
from test_city_preview_only import _cleanup, city_body  # noqa: F401  (fixture)

import app.server.core.export.city_model_task as task_mod
import city2stl.city_model as cm
from app.server.core.city import city_data
from app.server.core.city.city_data import ROOF_MIN_MM_PER_M, builtup_for_scale
from app.server.core.export.export_tasks import ExportTask
from city2stl import fetch


def _poly(x0, y0, w, h, **props):
    return {"geometry": _rect(x0, y0, w, h), "properties": {"landuse": "residential", **props}}


def _scale():
    return cm.choose_scale(BBOX, FLAT.shape, 100, 100)


# ---------------------------------------------------------------------------
# Style and priority
# ---------------------------------------------------------------------------

def test_default_style_is_a_raised_plateau_off_until_asked():
    s = cm.DEFAULT_LAYERS["builtup"]
    assert (s.mode, s.enabled, s.offset_mm) == ("raised", False, 0.5)
    assert cm.resolve_layers({"builtup": {"enabled": True}})["builtup"].enabled


def test_priority_buildings_roads_water_and_green_win_over_it():
    order = cm.LAYER_PRIORITY
    for stronger in ("buildings", "roads", "railways", "waterways", "green"):
        assert order.index(stronger) < order.index("builtup")
    assert "builtup" in order


def test_the_city_task_fetches_it_like_the_other_osm_layers():
    assert "builtup" in task_mod.OSM_LAYERS


# ---------------------------------------------------------------------------
# Fetch
# ---------------------------------------------------------------------------

def test_fetch_job_asks_for_the_four_landuse_values(monkeypatch):
    seen = {}

    def fake(ox, bbox, **kw):
        seen.update(kw)
        return {"type": "FeatureCollection", "features": []}

    monkeypatch.setattr(fetch, "_fetch_polygon_layer", fake)
    jobs = fetch._layer_jobs(None, (1, 0, 1, 0), 0.0, 0.0, 0.0)
    assert "builtup" in jobs
    jobs["builtup"]()
    assert seen["tags"] == {"landuse": ["residential", "commercial", "retail", "industrial"]}
    assert seen["label"] == "builtup"


def test_a_cached_city_fetches_only_the_missing_builtup_layer_and_caches_it(tmp_data_dir):
    _seed(_payload([_building(100, 100, 20, 15)]), tol=3.0, min_area=5.0)
    area = {"type": "Feature", "properties": {"landuse": "retail"},
            "geometry": {"type": "Polygon", "coordinates": [[[-75.16, 39.951], [-75.15, 39.951],
                                                            [-75.15, 39.955], [-75.16, 39.955],
                                                            [-75.16, 39.951]]]}}
    layers = ("buildings", "roads", "waterways", "builtup")
    out, fetch_mock = _get(3.0, 5.0, layers=layers, fetched={"builtup": _fc(area)})
    assert fetch_mock.call_count == 1 and fetch_mock.call_args[0][4] == ["builtup"]
    assert len(out["builtup"]["features"]) == 1 and out["buildings"]["features"]
    out, fetch_mock = _get(3.0, 5.0, layers=layers)
    assert fetch_mock.call_count == 0 and len(out["builtup"]["features"]) == 1


def test_builtup_does_not_depend_on_min_area(tmp_data_dir):
    area = {"type": "Feature", "properties": {"landuse": "residential"},
            "geometry": {"type": "Polygon", "coordinates": [[[-75.16, 39.951], [-75.159, 39.951],
                                                            [-75.159, 39.9511], [-75.16, 39.951]]]}}
    assert CACHE_BBOX["north"] > 39.95
    _, _ = _get(3.0, 5.0, layers=("builtup",), fetched={"builtup": _fc(area)})
    out, fetch_mock = _get(3.0, 1200.0, layers=("builtup",))
    assert fetch_mock.call_count == 0 and len(out["builtup"]["features"]) == 1


# ---------------------------------------------------------------------------
# Auto-on gate
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("layers,mm_per_m,expect", [
    (None, 0.0673, True),                          # Breckenridge, 1:14,865
    ({}, 0.0673, True),
    ({"builtup": {"offset_mm": 0.8}}, 0.0673, True),   # style tweaks do not count as a choice
    ({"builtup": {"enabled": False}}, 0.0673, False),  # an explicit Off stays off
    ({"builtup": {"enabled": True}}, 0.0673, False),   # already on: nothing to switch
    (None, ROOF_MIN_MM_PER_M, False),              # 1:5000 itself keeps buildings alone
    (None, 0.5, False),
    (None, 0.0, False)])                           # unknown scale never switches it on
def test_builtup_for_scale(layers, mm_per_m, expect):
    assert builtup_for_scale(layers, mm_per_m) is expect


def test_the_gate_shares_the_roof_threshold():
    assert city_data.BUILTUP_AUTO_MM_PER_M == ROOF_MIN_MM_PER_M


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------

def _model(**overrides):
    z = _scale().z_mm(FLAT)
    layers = {"buildings": {"type": "FeatureCollection", "features": [_b(0, 60, 20.0)]},
              "builtup": {"type": "FeatureCollection", "features": [_poly(-200, -100, 600, 300)]}}
    return cm.build_on_terrain(z, BBOX, _scale(), layers, cache=False, layer_overrides=overrides)


def test_the_layer_is_off_in_a_plain_build_and_a_part_when_enabled():
    assert "builtup" not in _model().parts
    on = _model(builtup={"enabled": True})
    assert "builtup" in on.parts and on.parts["builtup"].is_watertight
    assert on.report["layers"]["builtup"]["mode"] == "raised"


def test_the_plateau_is_half_a_millimetre_above_the_terrain():
    z = _scale().z_mm(FLAT)
    on = _model(builtup={"enabled": True})
    assert on.parts["builtup"].bounds[1][2] == pytest.approx(float(np.max(z)) + 0.5, abs=0.06)
    thick = _model(builtup={"enabled": True, "offset_mm": 0.8})
    assert thick.parts["builtup"].bounds[1][2] > on.parts["builtup"].bounds[1][2] + 0.2


def test_buildings_stand_on_the_plateau_unchanged():
    base = _model(builtup={"enabled": False})
    on = _model(builtup={"enabled": True})
    assert on.parts["buildings"].volume == pytest.approx(base.parts["buildings"].volume, rel=0.02)


# ---------------------------------------------------------------------------
# run_city_model
# ---------------------------------------------------------------------------

@pytest.fixture
def seen_build(monkeypatch):
    """Records what run_city_model asked for: the OSM layer names and the build's overrides."""
    seen = {}

    def fake_layers(n, s, e, w, names, *a, **k):
        seen["names"] = list(names)
        return {"buildings": {"type": "FeatureCollection", "features": [_b(0)]},
                "builtup": {"type": "FeatureCollection", "features": [_poly(-200, -100, 600, 300)]}}

    real = task_mod.build_on_terrain

    def spy(*a, **k):
        seen["overrides"] = k.get("layer_overrides")
        seen["layers"] = list(a[3])
        return real(*a, **k)

    monkeypatch.setattr(task_mod, "get_city_layers", fake_layers)
    monkeypatch.setattr(task_mod, "build_on_terrain", spy)
    return seen


def _run(body, name, extra):
    task = ExportTask(name)
    task_mod.run_city_model({**body, "preview_only": True, **extra}, task)
    try:
        assert task.status == "complete", task.message
    finally:
        _cleanup(task)


def test_a_fine_model_turns_the_layer_on_by_itself(city_body, seen_build):   # noqa: F811
    _run(city_body, "b1", {"mm_per_pixel": 1})            # 60 px over ~3 km: 1:50,000
    assert "builtup" in seen_build["names"] and "builtup" in seen_build["layers"]
    assert seen_build["overrides"]["builtup"]["enabled"] is True


def test_an_explicit_off_stays_off(city_body, seen_build):   # noqa: F811
    _run(city_body, "b2", {"mm_per_pixel": 1, "layers": {"builtup": {"enabled": False}}})
    assert "builtup" not in seen_build["names"] and "builtup" not in seen_build["layers"]


def test_a_large_scale_model_leaves_it_off(city_body, seen_build):   # noqa: F811
    _run(city_body, "b3", {"mm_per_pixel": 50})           # ~1 mm per ground metre
    assert "builtup" not in seen_build["names"]


def test_an_explicit_on_is_built_at_any_scale(city_body, seen_build):   # noqa: F811
    _run(city_body, "b4", {"mm_per_pixel": 50, "layers": {"builtup": {"enabled": True}}})
    assert "builtup" in seen_build["names"] and "builtup" in seen_build["layers"]


def test_an_outage_on_the_auto_layer_does_not_fail_the_build(city_body, monkeypatch):   # noqa: F811
    asked = []

    def fake_layers(n, s, e, w, names, *a, **k):
        asked.append(list(names))
        if "builtup" in names:
            raise RuntimeError("Overpass is not answering")
        return {"buildings": {"type": "FeatureCollection", "features": [_b(0)]}}

    monkeypatch.setattr(task_mod, "get_city_layers", fake_layers)
    _run(city_body, "b5", {"mm_per_pixel": 1})
    assert "builtup" in asked[0] and "builtup" not in asked[1]
