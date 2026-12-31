"""Route-boundary conversions to ``BBox`` (F-BBOX 3)."""

from __future__ import annotations

import pytest

from app.server.core.validation import BboxQueryParams
from app.server.schemas import CityRequest, RegionCreate
from geo2stl.geo import BBox


def test_bboxqueryparams_to_bbox():
    assert BboxQueryParams(40.0, 39.9, -3.5, -3.6).to_bbox() == BBox(40.0, 39.9, -3.5, -3.6)


def test_incomplete_params_raise():
    with pytest.raises(ValueError):
        BboxQueryParams(40.0, None, -3.5, -3.6).to_bbox()


def test_request_models_expose_a_bbox_property():
    r = RegionCreate(name="x", north=40.0, south=39.9, east=-3.5, west=-3.6)
    assert r.bbox == BBox(40.0, 39.9, -3.5, -3.6)
    assert "bbox" not in r.model_dump() and "bbox" not in CityRequest.model_fields


def test_inverted_box_in_a_request_body_is_422(client):
    r = client.post("/api/regions", json={"name": "inv", "north": 39.9, "south": 40.0,
                                          "east": -3.5, "west": -3.6})
    assert r.status_code == 422
    assert "north must be greater than south" in r.text


def test_dem_cache_key_bbox_matches_the_positional_key():
    from app.server.core.dem.dem_cache import dem_cache_key, dem_cache_key_bbox
    b = BBox(40.0, 39.9, -3.5, -3.6)
    assert dem_cache_key_bbox(b, {"dim": 300}) == dem_cache_key(40.0, 39.9, -3.5, -3.6, {"dim": 300})


def test_entry_bbox_returns_a_bbox_and_skips_unusable_records(tmp_path):
    import json

    from app.server.core.storage.cache import _entry_bbox
    good = tmp_path / "a.json"
    good.write_text(json.dumps({"bbox": [-3.6, 39.9, -3.5, 40.0]}))   # wsen list
    assert _entry_bbox([good]) == BBox(40.0, 39.9, -3.5, -3.6)
    inverted = tmp_path / "b.json"
    inverted.write_text(json.dumps({"north": 1, "south": 2, "east": 3, "west": 2}))
    assert _entry_bbox([inverted]) is None
    zero = tmp_path / "c.json"
    zero.write_text(json.dumps({"bbox": [0, 0, 0, 0]}))
    assert _entry_bbox([zero]) is None


def test_dem_store_put_accepts_a_bbox(tmp_data_dir):
    import numpy as np

    from app.server.core.dem.dem_store import DemStore
    store = DemStore()
    dem_id = store.put(np.zeros((3, 3)), BBox(40.0, 39.9, -3.5, -3.6))
    assert store.get(dem_id)[1] == {"north": 40.0, "south": 39.9, "east": -3.5, "west": -3.6}
