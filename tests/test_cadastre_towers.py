"""A tower's cadastre height publishes when an image reading agrees within 25 % (2026-12-23):
``co_catastro.confirming_reading`` and ``city2stl/cadastre_towers.py`` on a city payload."""

import math

import numpy as np
import pytest
from shapely.geometry import box, mapping

from city2stl import cadastre_towers as ct
from city2stl import panorama_heights as ph
from city2stl.height.providers import co_catastro as cc
from city2stl.height.satellite import readings as sr

LAT, LON = 10.40, -75.55
M = 1 / 111320.0
K = M / math.cos(math.radians(LAT))
DS = cc.DATASETS["cartagena"]
BBOX = (10.41, 10.39, -75.54, -75.56)
PH_CODE = "1300101010000006109109" + "00000691"
NPH_CODE = "1300101040000064900030" + "00000000"


def sq(x_m, y_m, w_m=30.0):
    return box(LON + x_m * K, LAT + y_m * M, LON + (x_m + w_m) * K, LAT + (y_m + w_m) * M)


def layer(rows):
    """rows: (geometry, floors, codigo)."""
    return cc.CadastreLayer(
        geometry=np.array([r[0] for r in rows], dtype=object),
        floors=np.array([float(r[1]) if 0 < r[1] < cc.MAX_FLOORS else np.nan for r in rows]),
        raw_floors=np.array([r[1] for r in rows]), basements=np.zeros(len(rows), int),
        mezzanines=np.zeros(len(rows), int), zone=np.full(len(rows), -1), zones=[],
        codigo=np.array([r[2] for r in rows], dtype="S30"))


def feature(g, height=9.0, source="default"):
    return {"type": "Feature", "geometry": mapping(g),
            "properties": {"height_m": height, "height_source": source}}


def fc(*feats):
    return {"type": "FeatureCollection", "features": list(feats)}


def point(g, *readings):
    c = g.centroid
    return {"lon": c.x, "lat": c.y, "readings": list(readings)}


TOWER = sq(0, 0)                       # 25 floors: 25 x 4.13 + 3 = 106.25 m
LOW = sq(200, 0)                       # 10 floors: 10 x 3 + 1 = 31 m, not a tower
LAYER = layer([(TOWER, 25, PH_CODE), (LOW, 10, NPH_CODE)])
TOWER_M = cc.height_m(DS, 25)


def run(payload, rows=(), points=()):
    return ct.apply_cadastre_towers(payload, BBOX, rows, points=list(points), layer=LAYER, ds=DS)


# ------------------------------------------------------------------ the rule

def test_agrees_is_measured_against_the_cadastre():
    assert cc.agrees(75.0, 100.0) and cc.agrees(125.0, 100.0)
    assert not cc.agrees(74.9, 100.0) and not cc.agrees(125.1, 100.0)
    assert not cc.agrees(None, 100.0) and not cc.agrees(80.0, 0.0)
    assert cc.TOWER_AGREE == 0.25
    assert cc.CONF_TOWER < cc.CONF_TOWER_CONFIRMED <= cc.CONF_LOW


def test_confirming_reading_takes_the_closest_agreeing_reading_of_a_valid_tower():
    rs = [("lean", 60.0), ("photo_mask", 97.0), ("drone", 120.0)]
    assert cc.confirming_reading(25, TOWER_M, rs) == ("photo_mask", 97.0)
    assert cc.confirming_reading(25, TOWER_M, [("lean", 60.0)]) is None
    assert cc.confirming_reading(25, TOWER_M, []) is None
    assert cc.confirming_reading(cc.TOWER_FLOORS, 31.0, [("drone", 31.0)]) is None   # not a tower
    assert cc.confirming_reading(cc.MAX_FLOORS, 200.0, [("drone", 200.0)]) is None   # invalid count
    assert cc.confirming_reading(float("nan"), 100.0, [("drone", 100.0)]) is None


# ------------------------------------------------------------------ on a city payload

def test_agreeing_reading_publishes_the_cadastre_height():
    out, summary = run(fc(feature(TOWER)), points=[point(TOWER, ("photo_mask", 97.0))])
    p = out["features"][0]["properties"]
    assert p["height_m"] == round(TOWER_M, 1) and p["height_source"] == "cadastre"
    assert p["height_tier"] == ct.TIER and p["height_confirmed_by"] == "photo_mask"
    assert p["height_confirm_m"] == 97.0 and p["height_conf"] == cc.CONF_TOWER_CONFIRMED
    assert p["cadastre_floors"] == 25
    assert (p["height_prev_m"], p["height_prev_source"]) == (9.0, "default")
    assert summary["applied"] == 1 and summary["confirmed_by"] == {"photo_mask": 1}


def test_disagreeing_reading_keeps_the_current_height():
    payload = fc(feature(TOWER))
    out, summary = run(payload, points=[point(TOWER, ("drone", 60.0), ("stereo", 140.0))])
    assert out is payload
    assert out["features"][0]["properties"] == {"height_m": 9.0, "height_source": "default"}
    assert summary["towers"] == 1 and summary["disagree"] == 1 and summary["applied"] == 0


def test_no_reading_keeps_the_current_height():
    payload = fc(feature(TOWER))
    out, summary = run(payload)
    assert out is payload and summary["candidates"] == 0 and summary["applied"] == 0


def test_a_non_tower_is_unaffected_by_an_agreeing_reading():
    payload = fc(feature(LOW))
    out, summary = run(payload, points=[point(LOW, ("drone", 38.0))])   # 23 % over 31 m
    assert out is payload and summary["towers"] == 0 and summary["applied"] == 0


def test_lower_bounds_and_low_stereo_are_not_readings():
    row = {"tier": "prior", "footprint_lonlat": list(TOWER.exterior.coords), "n_views": 0,
           "satellite": {"shadow": [100.0, 0.9]}}
    assert ct.row_readings(row) == []
    assert ct.row_readings({**row, "satellite": {"stereo": [35.0, 1.0]}}) == []
    out, summary = run(fc(feature(TOWER)), rows=[row])
    assert summary["applied"] == 0


def test_a_report_rows_drone_or_floors_reading_confirms():
    row = {"tier": "prior", "footprint_lonlat": list(TOWER.exterior.coords),
           "n_views": 2, "median_height_m": 110.0, "satellite": {"lean": [20.0, 0.3]}}
    out, _ = run(fc(feature(TOWER)), rows=[row])
    assert out["features"][0]["properties"]["height_confirmed_by"] == "drone"
    floors_row = {"tier": "prior", "footprint_lonlat": list(TOWER.exterior.coords),
                  "floors": 24, "storey_m": 4.0}
    out, _ = run(fc(feature(TOWER)), rows=[floors_row])
    assert out["features"][0]["properties"]["height_confirmed_by"] == "floors"


@pytest.mark.parametrize("source", ["osm_tag", "survey", "user_override", "panorama_single"])
def test_measured_or_already_applied_heights_are_kept(source):
    payload = fc(feature(TOWER, 50.0, source))
    out, summary = run(payload, points=[point(TOWER, ("photo_mask", 100.0))])
    assert out is payload and summary["candidates"] == 0


def test_outside_a_cadastre_nothing_is_read():
    payload = fc(feature(TOWER))
    out, summary = ct.apply_cadastre_towers(payload, (1.0, 0.0, 1.0, 0.0), points=None)
    assert out is payload and summary["dataset"] is None


def test_without_a_cached_layer_nothing_changes(monkeypatch):
    monkeypatch.setattr(cc, "fetch_layer", lambda ds, cached_only=False: None)
    payload = fc(feature(TOWER))
    out, summary = ct.apply_cadastre_towers(payload, BBOX, points=[point(TOWER, ("drone", 100.0))],
                                            ds=DS)
    assert out is payload and "not cached" in summary["error"]


# ------------------------------------------------------------------ through apply_heights

def test_apply_heights_publishes_and_off_strips_it(tmp_path, monkeypatch):
    readings = tmp_path / "satellite" / "x" / "readings.json"
    c = TOWER.centroid
    sr.save(readings, {"b0001": [sr.SatReading("photo_mask", 95.0, 0.5, lower_bound=False)]},
            {"region": "x"}, {"b0001": {"lat": c.y, "lon": c.x, "osm_id": None}})
    monkeypatch.setattr(ct, "readings_files", lambda *a, **k: [readings])
    monkeypatch.setattr(cc, "fetch_layer", lambda ds, cached_only=False: LAYER)
    empty = tmp_path / "none"
    empty.mkdir()
    out, summary = ph.apply_heights(fc(feature(TOWER)), BBOX, "auto", reports_dir=empty,
                                    photos_dir=empty)
    p = out["features"][0]["properties"]
    assert p["height_source"] == "cadastre" and summary["buildings"] == 1
    assert summary["cadastre_towers"]["applied"] == 1
    assert ph.signature(BBOX, "auto", reports_dir=empty, photos_dir=empty).startswith("_ph")
    back, _ = ph.apply_heights(out, BBOX, "off")
    assert back["features"][0]["properties"] == {"height_m": 9.0, "height_source": "default"}
