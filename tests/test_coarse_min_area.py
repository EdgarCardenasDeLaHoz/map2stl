"""Coarse-tier building floor by print size (city_data.coarse_min_area, city_osm_params,
/api/cities tier logic) and its interaction with the OSM cache's derive-from-finer rule."""


import pytest
from test_city_data_cache import BBOX, _building, _get, _payload, _seed

from app.server.config import COARSE_MIN_BUILDING_AREA_M2
from app.server.core.city import city_data
from app.server.core.city.city_data import CITY_MIN_AREA_M2, coarse_min_area
from app.server.core.export.city_model_task import city_osm_params
from app.server.core.storage.cache import osm_cache_key, read_osm_cache
from app.server.routers.cities import _resolve_city_request
from app.server.schemas import CityRequest

BRECKENRIDGE = 0.0673          # mm per ground metre at 1:14,865


@pytest.mark.parametrize("mm_per_m,expect", [
    (BRECKENRIDGE, 220.0),     # a 1 mm building is 14.9 m across: 220.8 m2, rounded down
    (0.0337, 880.0),           # (1 / 0.0337)^2 = 880.5 m2
    (0.03, COARSE_MIN_BUILDING_AREA_M2),   # 1111 m2 is under the cap ...
    (0.02, COARSE_MIN_BUILDING_AREA_M2),   # ... 2500 m2 is clamped to it
    (None, COARSE_MIN_BUILDING_AREA_M2),
    (0, COARSE_MIN_BUILDING_AREA_M2),
    (float("nan"), COARSE_MIN_BUILDING_AREA_M2),
    ("garbage", COARSE_MIN_BUILDING_AREA_M2)])
def test_coarse_min_area_by_print_size(mm_per_m, expect):
    got = coarse_min_area(mm_per_m)
    assert got == (1110.0 if mm_per_m == 0.03 else expect)


def test_a_fine_model_never_goes_below_the_panel_minimum():
    assert coarse_min_area(5.0) == CITY_MIN_AREA_M2


def test_large_mode_is_the_old_fixed_floor():
    assert coarse_min_area(BRECKENRIDGE, "large") == COARSE_MIN_BUILDING_AREA_M2
    assert coarse_min_area(BRECKENRIDGE, "print") == 220.0
    assert coarse_min_area(BRECKENRIDGE) == 220.0


def test_the_step_keeps_nearby_scales_on_one_cache_key():
    # dragging Max size a little changes the scale but not the entry
    assert coarse_min_area(0.0673) == coarse_min_area(0.0672) == coarse_min_area(0.0674)


def test_city_osm_params_follows_the_scale_only_in_the_coarse_tier():
    tol, area = city_osm_params({"detail": "coarse", "mm_per_m": BRECKENRIDGE, "min_area": 5})
    assert (tol, area) == (3.0, 220.0)
    assert city_osm_params({"detail": "coarse", "mm_per_m": BRECKENRIDGE,
                            "coarse_buildings": "large"})[1] == COARSE_MIN_BUILDING_AREA_M2
    assert city_osm_params({"detail": "coarse"})[1] == COARSE_MIN_BUILDING_AREA_M2   # no scale
    assert city_osm_params({"detail": "full", "mm_per_m": BRECKENRIDGE})[1] == CITY_MIN_AREA_M2
    # a larger panel min_area still wins
    assert city_osm_params({"detail": "coarse", "mm_per_m": BRECKENRIDGE, "min_area": 500})[1] == 500.0


def _request(**kw):
    return CityRequest(north=39.51, south=39.43, east=-106.03, west=-106.125, **kw)


def test_api_cities_tier_uses_the_scale():
    _, area, _, err = _resolve_city_request(_request(detail="coarse", mm_per_m=BRECKENRIDGE))
    assert err is None and area == 220.0
    _, area, _, _ = _resolve_city_request(_request(detail="coarse", mm_per_m=BRECKENRIDGE,
                                                    coarse_buildings="large"))
    assert area == COARSE_MIN_BUILDING_AREA_M2
    _, area, _, _ = _resolve_city_request(_request(detail="coarse"))
    assert area == COARSE_MIN_BUILDING_AREA_M2
    _, area, _, _ = _resolve_city_request(_request(detail="full", mm_per_m=BRECKENRIDGE))
    assert area == 5.0


class TestCacheReuse:
    """A coarse request at 220 m2 and one at 1200 m2 share entries the way min_area always did."""

    def test_the_1200_request_is_derived_from_a_220_entry(self, tmp_data_dir):
        mid = _building(100, 100, 20, 15)        # 300 m2: kept at 220, dropped at 1200
        big = _building(300, 300, 40, 40)        # 1600 m2: kept at both
        _seed(_payload([mid, big]), tol=3.0, min_area=220.0)
        out, fetch = _get(3.0, 1200.0)
        assert fetch.call_count == 0
        assert len(out["buildings"]["features"]) == 1
        key = osm_cache_key(*BBOX.values(), 3.0, 1200.0)
        assert len(read_osm_cache(key)["buildings"]["features"]) == 1

    def test_a_220_request_cannot_come_from_a_1200_entry(self, tmp_data_dir):
        big = _building(300, 300, 40, 40)
        mid = _building(100, 100, 20, 15)
        _seed(_payload([big]), tol=3.0, min_area=1200.0)
        out, fetch = _get(3.0, 220.0, fetched=_payload([big, mid]))
        assert fetch.call_count == 1             # the 1200 entry has lost the 300 m2 building
        assert len(out["buildings"]["features"]) == 2

    def test_the_raw_fetch_then_serves_both_floors(self, tmp_data_dir):
        mid, big = _building(100, 100, 20, 15), _building(300, 300, 40, 40)
        _, fetch = _get(3.0, 220.0, fetched=_payload([mid, big]))
        assert fetch.call_count == 1
        out, fetch = _get(3.0, 1200.0)
        assert fetch.call_count == 0 and len(out["buildings"]["features"]) == 1
        out, fetch = _get(3.0, 220.0)
        assert fetch.call_count == 0 and len(out["buildings"]["features"]) == 2


def test_helper_lives_next_to_the_roof_gate():
    assert city_data.coarse_min_area is coarse_min_area
    assert hasattr(city_data, "ROOF_MIN_MM_PER_M")
