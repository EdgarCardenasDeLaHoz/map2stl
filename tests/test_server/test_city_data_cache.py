"""OSM layer cache reuse (app/server/core/city/city_data.lookup_city_layers).

A request whose exact (tolerance, min_area) entry is missing is served from a
finer entry for the same or an enclosing bbox - filtered, re-simplified and
clipped locally - instead of going to Overpass.
"""

import math
from unittest.mock import patch

import pytest
import shapely
from shapely.geometry import shape

from app.server.core.city import city_data
from app.server.core.storage.cache import osm_cache_key, read_osm_cache, write_osm_cache
from city2stl.cache_policy import CITY_PIPELINE_VERSION
from geo2stl.cache import list_osm_cache_params
from geo2stl.geo import M_PER_DEG_LAT

BBOX = dict(north=39.960, south=39.950, east=-75.140, west=-75.170)
LAT = 39.955
DLAT = 1 / M_PER_DEG_LAT                      # one metre, in degrees
DLON = 1 / (M_PER_DEG_LAT * math.cos(math.radians(LAT)))


def _building(x_m, y_m, w_m, h_m, jog_m=0.0, **props):
    """A w x h metre rectangle at (x, y) metres from the bbox's SW corner; ``jog_m``
    pushes a vertex out of the middle of its top edge (removed by simplification
    at a tolerance above it)."""
    x0, y0 = BBOX["west"] + x_m * DLON, BBOX["south"] + y_m * DLAT
    x1, y1 = x0 + w_m * DLON, y0 + h_m * DLAT
    ring = [[x0, y0], [x1, y0], [x1, y1], [(x0 + x1) / 2, y1 + jog_m * DLAT], [x0, y1], [x0, y0]]
    return {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
            "properties": {"height_m": 10.0, "height_source": "osm", **props}}


def _fc(*feats):
    return {"type": "FeatureCollection", "features": list(feats)}


def _payload(buildings, **layers):
    return {"buildings": _fc(*buildings), "roads": layers.get("roads", _fc()),
            "waterways": _fc(), "city_pipeline_version": CITY_PIPELINE_VERSION}


def _seed(payload, tol, min_area, bbox=BBOX, params=True):
    key = osm_cache_key(bbox["north"], bbox["south"], bbox["east"], bbox["west"], tol, min_area)
    write_osm_cache(key, payload, {**bbox, "tol": tol, "min_area": min_area} if params else None)
    return key


@pytest.fixture(autouse=True)
def _no_roof_imagery_fetch():
    """The roof pass would prefetch satellite tiles (``roof_tiles.prefetch_bbox``) on a cache read."""
    with patch("app.server.core.city.city_data._classify_buildings",
               side_effect=lambda fc, bbox, progress=None: (None, {"mode": "auto", "total": 0})):
        yield


def _get(tol, min_area, bbox=BBOX, layers=("buildings", "roads", "waterways"), fetched=None):
    # enhance_city_data would fetch height/footprint providers over the network: stub it out.
    with patch("app.server.core.city.city_data.fetch_osm_data",
               return_value=fetched or {}) as fetch, \
            patch("app.server.core.city.city_data.enhance_city_data", side_effect=lambda d, *a, **k: d):
        out = city_data.get_city_layers(bbox["north"], bbox["south"], bbox["east"], bbox["west"],
                                        list(layers), tol, min_area)
    return out, fetch


class TestFinerEntryReuse:
    def test_finer_entry_is_filtered_and_resimplified_without_fetching(self, tmp_data_dir):
        big = _building(100, 100, 20, 10, jog_m=1.0)       # 200 m^2, 1 m jog
        small = _building(300, 300, 3, 3)                  # 9 m^2
        _seed(_payload([big, small]), tol=0.5, min_area=5.0)
        out, fetch = _get(3.0, 20.0)
        assert fetch.call_count == 0
        feats = out["buildings"]["features"]
        assert len(feats) == 1                             # 9 m^2 < 20 m^2 dropped
        # The 1 m jog is below the 3 m tolerance: the rectangle's 4 corners remain.
        assert len(shape(feats[0]["geometry"]).exterior.coords) == 5
        assert feats[0]["properties"]["height_m"] == 10.0

    def test_derived_entry_is_written_under_the_requested_key(self, tmp_data_dir):
        _seed(_payload([_building(100, 100, 20, 10)]), tol=0.5, min_area=5.0)
        _get(3.0, 20.0)
        key = osm_cache_key(*BBOX.values(), 3.0, 20.0)
        assert read_osm_cache(key)["buildings"]["features"]
        meta = {m["key"]: m for m in list_osm_cache_params()}[key]
        assert meta["tol"] == 3.0 and meta["min_area"] == 20.0 and meta["derived_from"]

    def test_coarser_entry_is_not_used(self, tmp_data_dir):
        _seed(_payload([_building(100, 100, 20, 10)]), tol=5.0, min_area=5.0)
        _, fetch = _get(3.0, 5.0, fetched=_payload([_building(100, 100, 20, 10)]))
        assert fetch.call_count == 1

    def test_larger_min_area_entry_is_not_used(self, tmp_data_dir):
        _seed(_payload([_building(100, 100, 20, 10)]), tol=0.5, min_area=50.0)
        _, fetch = _get(3.0, 5.0, fetched=_payload([]))
        assert fetch.call_count == 1

    def test_stale_candidate_is_not_used(self, tmp_data_dir):
        old = _payload([_building(100, 100, 20, 10)])
        old["city_pipeline_version"] = CITY_PIPELINE_VERSION - 2
        _seed(old, tol=0.5, min_area=5.0)
        _, fetch = _get(3.0, 5.0, fetched=_payload([]))
        assert fetch.call_count == 1

    def test_buildings_only_stale_candidate_supplies_the_other_layers(self, tmp_data_dir):
        from city2stl.cache_policy import BUILDINGS_ONLY_STALE_VERSIONS

        old = _payload([_building(100, 100, 20, 10)], roads=_fc(_building(0, 0, 5, 5)))
        old["city_pipeline_version"] = min(BUILDINGS_ONLY_STALE_VERSIONS)
        _seed(old, tol=0.5, min_area=5.0)
        fresh = {"buildings": _fc(_building(100, 100, 20, 10, name="fresh"))}
        out, fetch = _get(3.0, 5.0, fetched=fresh)
        assert fetch.call_count == 1 and fetch.call_args.args[4] == ["buildings"]
        assert out["buildings"]["features"][0]["properties"]["name"] == "fresh"
        assert out["roads"]["features"]

    def test_legacy_entry_without_params_is_found_by_probing(self, tmp_data_dir):
        key = _seed(_payload([_building(100, 100, 20, 10)]), tol=0.5, min_area=5.0, params=False)
        assert list_osm_cache_params() == []
        _, fetch = _get(3.0, 5.0)
        assert fetch.call_count == 0
        # ... and its params were recorded for the next lookup.
        assert key in {m["key"] for m in list_osm_cache_params()}

    def test_int_and_float_keys_are_the_same_settings(self, tmp_data_dir):
        _seed(_payload([_building(100, 100, 20, 10)]), tol=3, min_area=5, params=False)
        out, fetch = _get(3.0, 5.0)
        assert fetch.call_count == 0 and out["buildings"]["features"]

    def test_only_layers_missing_from_the_candidate_are_fetched(self, tmp_data_dir):
        payload = _payload([_building(100, 100, 20, 10)])
        del payload["roads"]
        _seed(payload, tol=0.5, min_area=5.0)
        out, fetch = _get(3.0, 5.0, fetched={"roads": _fc()})
        assert fetch.call_count == 1
        assert fetch.call_args.args[4] == ["roads"]
        assert out["buildings"]["features"]


class TestRawFetch:
    """Overpass is asked once, for raw layers; settings are applied on read."""

    def test_fetch_is_raw_and_stored_under_the_raw_key(self, tmp_data_dir):
        big = _building(100, 100, 20, 10, jog_m=1.0)
        small = _building(300, 300, 3, 3)
        out, fetch = _get(3.0, 20.0, fetched=_payload([big, small]))
        assert fetch.call_args.args[5:7] == (city_data.RAW_TOLERANCE, city_data.RAW_MIN_AREA)
        assert len(out["buildings"]["features"]) == 1       # filtered on read
        raw = read_osm_cache(city_data.raw_cache_key(*BBOX.values()))
        assert len(raw["buildings"]["features"]) == 2       # raw keeps the small one
        assert read_osm_cache(osm_cache_key(*BBOX.values(), 3.0, 20.0))

    def test_changing_min_area_or_tolerance_never_refetches(self, tmp_data_dir):
        feats = [_building(100, 100, 20, 10), _building(300, 300, 3, 3)]
        _get(5.0, 5.0, fetched=_payload(feats))
        for tol, area in ((5.0, 1200.0), (0.5, 5.0), (2.0, 20.0), (0.0, 0.0)):
            _, fetch = _get(tol, area)
            assert fetch.call_count == 0, (tol, area)

    def test_breckenridge_case_min_area_1200_then_5(self, tmp_data_dir):
        _get(3.0, 1200.0, fetched=_payload([_building(100, 100, 50, 40)]))   # 2000 m^2
        out, fetch = _get(3.0, 5.0)
        assert fetch.call_count == 0 and len(out["buildings"]["features"]) == 1

    def test_legacy_entry_at_the_requested_settings_is_still_used(self, tmp_data_dir):
        _seed(_payload([_building(100, 100, 20, 10)]), tol=3.0, min_area=5.0)
        _, fetch = _get(3.0, 5.0)
        assert fetch.call_count == 0

    def test_new_layers_merge_into_the_raw_entry(self, tmp_data_dir):
        _get(3.0, 5.0, layers=("buildings",), fetched={"buildings": _fc(_building(100, 100, 20, 10))})
        out, fetch = _get(3.0, 5.0, fetched={"roads": _fc(), "waterways": _fc()})
        assert fetch.call_args.args[4] == ["roads", "waterways"]
        assert out["buildings"]["features"]
        raw = read_osm_cache(city_data.raw_cache_key(*BBOX.values()))
        assert set(raw) >= {"buildings", "roads", "waterways"}

    def test_layers_are_gathered_across_entries(self, tmp_data_dir):
        a = _payload([_building(100, 100, 20, 10)])
        del a["roads"], a["waterways"]
        _seed(a, tol=3.0, min_area=5.0)                       # buildings only, settings 3/5
        b = {"roads": _fc(_building(0, 0, 5, 5)), "city_pipeline_version": CITY_PIPELINE_VERSION}
        _seed(b, tol=0.0, min_area=0.0)                       # raw: roads only
        out, fetch = _get(5.0, 5.0, layers=("buildings", "roads"))
        assert fetch.call_count == 0
        assert out["buildings"]["features"] and out["roads"]["features"]


class TestEnclosingBbox:
    def test_sub_bbox_is_clipped_from_a_larger_entry(self, tmp_data_dir):
        inside = _building(100, 100, 20, 10, name="inside")
        crossing = _building(1240, 100, 30, 10, name="crossing")   # straddles the east edge
        outside = _building(2000, 100, 20, 10, name="outside")
        _seed(_payload([inside, crossing, outside]), tol=0.5, min_area=5.0)
        sub = dict(north=BBOX["north"], south=BBOX["south"],
                   east=BBOX["west"] + 1250 * DLON, west=BBOX["west"])
        out, fetch = _get(0.5, 5.0, bbox=sub)
        assert fetch.call_count == 0
        names = sorted(f["properties"]["name"] for f in out["buildings"]["features"])
        assert names == ["crossing", "inside"]
        # A crossing feature is kept whole, as an Overpass bbox query returns it.
        got = [f for f in out["buildings"]["features"] if f["properties"]["name"] == "crossing"][0]
        assert shapely.equals(shape(got["geometry"]), shape(crossing["geometry"]))

    def test_exact_bbox_is_preferred_over_an_enclosing_one(self, tmp_data_dir):
        _seed(_payload([_building(100, 100, 20, 10, name="exact")]), tol=0.5, min_area=5.0)
        wider = dict(BBOX, east=BBOX["east"] + 0.01)
        _seed(_payload([_building(100, 100, 20, 10, name="wider")]), tol=1.0, min_area=5.0,
              bbox=wider)
        out, _ = _get(3.0, 5.0)
        assert out["buildings"]["features"][0]["properties"]["name"] == "exact"

    def test_a_bbox_not_covered_is_fetched(self, tmp_data_dir):
        _seed(_payload([_building(100, 100, 20, 10)]), tol=0.5, min_area=5.0)
        wider = dict(BBOX, east=BBOX["east"] + 0.01)
        _, fetch = _get(0.5, 5.0, bbox=wider, fetched=_payload([]))
        assert fetch.call_count == 1


class TestAnyToleranceRead:
    """Raster readers find the panel's 3.0 m entry (audit 2026-10-05: they read
    only the 0.5 m key, so the composite osm_* channels came back as zeros)."""

    def _read(self, bbox=BBOX, min_area=5.0):
        return city_data.read_city_layers_any_tolerance(
            bbox["north"], bbox["south"], bbox["east"], bbox["west"], min_area=min_area)

    def test_coarser_entry_is_found(self, tmp_data_dir):
        key = _seed(_payload([_building(100, 100, 20, 10, jog_m=1.0)]), tol=3.0, min_area=5.0)
        out, used = self._read()
        assert used == key
        assert len(out["buildings"]["features"]) == 1

    def test_enclosing_entry_is_clipped(self, tmp_data_dir):
        inner = dict(north=39.955, south=39.950, east=-75.155, west=-75.170)
        _seed(_payload([_building(100, 100, 20, 10), _building(2000, 900, 20, 10)]),
              tol=3.0, min_area=5.0)
        out, _ = self._read(bbox=inner)
        assert len(out["buildings"]["features"]) == 1

    def test_nothing_cached(self, tmp_data_dir):
        assert self._read() == ({}, None)


class TestStaleFallbackWhenOverpassIsDown:
    def _down(self, exc=None):
        from city2stl.fetch import OverpassUpstreamError
        return patch("app.server.core.city.city_data.fetch_osm_data",
                     side_effect=exc or OverpassUpstreamError("All 2 Overpass mirror(s) failed"))

    def _call(self, tol=0.5, min_area=5.0):
        return city_data.get_city_layers(BBOX["north"], BBOX["south"], BBOX["east"], BBOX["west"],
                                         ["buildings", "roads", "waterways"], tol, min_area)

    def test_outdated_payload_is_served_with_a_warning_and_not_rewritten(self, tmp_data_dir):
        old = _payload([_building(100, 100, 20, 10)])
        old["city_pipeline_version"] = CITY_PIPELINE_VERSION - 2
        key = _seed(old, tol=0.5, min_area=5.0)
        with self._down():
            out = self._call()
        assert out["buildings"]["features"]
        assert "outdated cached copy" in out["stale_cache_warning"]
        assert read_osm_cache(key)["city_pipeline_version"] == CITY_PIPELINE_VERSION - 2

    def test_a_finer_outdated_entry_is_derived_for_the_request(self, tmp_data_dir):
        old = _payload([_building(100, 100, 20, 10), _building(300, 300, 3, 3)])
        old["city_pipeline_version"] = CITY_PIPELINE_VERSION - 2
        _seed(old, tol=0.5, min_area=5.0)
        with self._down():
            out = self._call(tol=3.0, min_area=20.0)
        assert len(out["buildings"]["features"]) == 1
        assert out["stale_cache_warning"]

    def test_the_osmnx_less_runtime_error_for_no_healthy_mirror_also_falls_back(self, tmp_data_dir):
        old = _payload([_building(100, 100, 20, 10)])
        old["city_pipeline_version"] = CITY_PIPELINE_VERSION - 2
        _seed(old, tol=0.5, min_area=5.0)
        with self._down(RuntimeError("No Overpass endpoint answered its /status probe: a, b")):
            assert self._call()["stale_cache_warning"]

    def test_no_cache_at_all_still_raises(self, tmp_data_dir):
        import pytest

        from city2stl.fetch import OverpassUpstreamError
        with self._down(), pytest.raises(OverpassUpstreamError):
            self._call()

    def test_an_unrelated_runtime_error_is_not_swallowed(self, tmp_data_dir):
        import pytest
        old = _payload([_building(100, 100, 20, 10)])
        old["city_pipeline_version"] = CITY_PIPELINE_VERSION - 2
        _seed(old, tol=0.5, min_area=5.0)
        with self._down(RuntimeError("osmnx is not installed")), pytest.raises(RuntimeError):
            self._call()



class TestRefresh:
    """``refresh=True`` re-fetches from Overpass even with an exact cache entry."""

    def _get_refresh(self, fetched):
        with patch("app.server.core.city.city_data.fetch_osm_data", return_value=fetched) as fetch, \
                patch("app.server.core.city.city_data.enhance_city_data", side_effect=lambda d, *a: d):
            out = city_data.get_city_layers(BBOX["north"], BBOX["south"], BBOX["east"],
                                            BBOX["west"], ["buildings", "roads", "waterways"],
                                            0.5, 5.0, refresh=True)
        return out, fetch

    def test_refresh_fetches_and_replaces_the_cached_entry(self, tmp_data_dir):
        key = _seed(_payload([_building(100, 100, 20, 10)]), tol=0.5, min_area=5.0)
        _, fetch = _get(0.5, 5.0)
        assert fetch.call_count == 0                       # the cache serves a plain request
        new = _payload([_building(100, 100, 20, 10), _building(300, 300, 20, 10)])
        out, fetch = self._get_refresh({k: v for k, v in new.items() if k != "city_pipeline_version"})
        assert fetch.call_count == 1
        assert sorted(fetch.call_args.args[4]) == ["buildings", "roads", "waterways"]
        assert len(out["buildings"]["features"]) == 2
        assert len(read_osm_cache(key)["buildings"]["features"]) == 2
        _, fetch = _get(0.5, 5.0)                          # and later requests get the new data
        assert fetch.call_count == 0

    def test_refresh_updates_every_tolerance_of_the_area(self, tmp_data_dir):
        # Cartagena 2026-12-24: a refresh at 0.5 m left the 3.0 m entry the app reads stale.
        old = _payload([_building(100, 100, 20, 10)])
        coarse = _seed(old, tol=3.0, min_area=5.0)
        legacy = _seed(old, tol=1.0, min_area=5.0, params=False)
        inner_bbox = dict(north=39.958, south=39.9505, east=-75.145, west=-75.169)
        inner = _seed(old, tol=3.0, min_area=5.0, bbox=inner_bbox)
        outer_bbox = dict(north=39.970, south=39.940, east=-75.130, west=-75.180)
        outer = _seed(old, tol=3.0, min_area=5.0, bbox=outer_bbox)
        tall = _building(300, 300, 20, 10)
        tall["properties"]["height_m"] = 55.0
        new = _payload([_building(100, 100, 20, 10), tall])
        self._get_refresh({k: v for k, v in new.items() if k != "city_pipeline_version"})
        for key in (coarse, legacy):
            assert len(read_osm_cache(key)["buildings"]["features"]) == 2
        assert len(read_osm_cache(inner)["buildings"]["features"]) == 2   # inside the refresh
        assert len(read_osm_cache(outer)["buildings"]["features"]) == 1   # larger: left alone
        payload, _ = city_data.read_city_layers_any_tolerance(
            BBOX["north"], BBOX["south"], BBOX["east"], BBOX["west"], panorama_heights="off")
        assert len(payload["buildings"]["features"]) == 2

    def test_refresh_keeps_an_entry_s_other_layers(self, tmp_data_dir):
        road = {"type": "Feature", "properties": {"highway": "residential"},
                "geometry": {"type": "LineString",
                             "coordinates": [[BBOX["west"], BBOX["south"]],
                                             [BBOX["east"], BBOX["north"]]]}}
        coarse = _seed(_payload([_building(100, 100, 20, 10)], roads=_fc(road)),
                       tol=3.0, min_area=5.0)
        new = _payload([_building(100, 100, 20, 10), _building(300, 300, 20, 10)])
        with patch("app.server.core.city.city_data.fetch_osm_data",
                   return_value={"buildings": new["buildings"]}), \
                patch("app.server.core.city.city_data.enhance_city_data", side_effect=lambda d, *a: d):
            city_data.get_city_layers(BBOX["north"], BBOX["south"], BBOX["east"], BBOX["west"],
                                      ["buildings"], 0.5, 5.0, refresh=True)
        entry = read_osm_cache(coarse)
        assert len(entry["buildings"]["features"]) == 2
        assert len(entry["roads"]["features"]) == 1

    def test_failed_refresh_keeps_the_cached_layer(self, tmp_data_dir):
        key = _seed(_payload([_building(100, 100, 20, 10)]), tol=0.5, min_area=5.0)
        new = _payload([_building(100, 100, 20, 10), _building(300, 300, 20, 10)])
        fetched = {"buildings": {"type": "FeatureCollection", "features": [], "error": "timeout"},
                   "roads": new["roads"], "waterways": new["waterways"]}
        out, fetch = self._get_refresh(fetched)
        assert fetch.call_count == 1
        assert len(out["buildings"]["features"]) == 1          # the cached copy, not the error
        assert "error" not in out["buildings"]
        assert len(read_osm_cache(key)["buildings"]["features"]) == 1
