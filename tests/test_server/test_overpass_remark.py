"""An Overpass "remark, no elements" answer is a failure, never "nothing matched".

Overloaded mirrors answer HTTP 200 with ``{"elements": [], "remark": "runtime error: Query timed
out ..."}``. osmnx only logs the remark, so such a answer used to become an empty layer and was
cached (Snowbird, 12.8 km box, 2026-12). Covers the raw query, the osmnx path, the cache write
and the self-heal of an entry that was already poisoned.
"""

import pytest
from test_city_data_cache import _building, _fc, _get, _no_roof_imagery_fetch, _seed  # noqa: F401 (autouse)

from app.server.core.city import city_data
from app.server.core.storage.cache import osm_cache_key, read_osm_cache
from city2stl import fetch
from city2stl.cache_policy import CITY_PIPELINE_VERSION
from geo2stl import osm
from geo2stl.osm import OverpassRemarkError, check_overpass_remark

REMARK = {"elements": [], "remark": "runtime error: Query timed out in \"query\" at line 4"}
BIG = dict(north=40.60, south=40.50, east=-111.60, west=-111.75)   # ~15 km diagonal


class _Resp:
    def __init__(self, body, url="https://overpass.example/api/interpreter"):
        self._body, self.url, self.status_code, self.ok = body, url, 200, True
        self.content, self.reason, self.text = b"{}", "OK", "{}"

    def raise_for_status(self):
        pass

    def json(self):
        return self._body


def test_check_remark_rules():
    with pytest.raises(OverpassRemarkError):
        check_overpass_remark(REMARK)
    # A runtime error beside elements is a partial answer (2026-12-24): a failure too.
    with pytest.raises(OverpassRemarkError):
        check_overpass_remark({"elements": [{"id": 1}], "remark": "runtime error: partial"})
    check_overpass_remark({"elements": [{"id": 1}], "remark": "runtime remark: Timeout is 180"})
    check_overpass_remark({"elements": []})
    check_overpass_remark({"elements": [], "remark": "something harmless"})


def test_overpass_query_raises_on_remark_and_tries_next_url(monkeypatch):
    seen = []

    def post(url, **kw):
        seen.append(url)
        return _Resp(REMARK if url == "https://a" else {"elements": [{"id": 7}]})

    monkeypatch.setattr("geo2stl.net.post", post)
    assert osm.overpass_query("q", urls=("https://a", "https://b"), attempts=2) == [{"id": 7}]
    assert seen == ["https://a", "https://b"]


def test_overpass_query_raises_when_every_mirror_remarks(monkeypatch):
    monkeypatch.setattr("geo2stl.net.post", lambda url, **kw: _Resp(REMARK))
    with pytest.raises(OverpassRemarkError):
        osm.overpass_query("q", urls=("https://a",), attempts=2)


def test_osmnx_parse_response_raises_on_remark(monkeypatch):
    ox = pytest.importorskip("osmnx")
    from osmnx import _http
    monkeypatch.setattr(_http, "_parse_response", _http._parse_response)  # restored afterwards
    fetch._patch_osmnx_remark_check(ox)
    with pytest.raises(OverpassRemarkError):
        _http._parse_response(_Resp(REMARK))
    assert _http._parse_response(_Resp({"elements": [{"id": 1}]})) == {"elements": [{"id": 1}]}


class _HtmlResp(_Resp):
    """A mirror's "at capacity" page: HTTP 200, not JSON."""

    def __init__(self):
        super().__init__(None)
        self.text = "<html>This Overpass API server is currently at capacity.</html>"

    def json(self):
        from requests.exceptions import JSONDecodeError
        raise JSONDecodeError("Expecting value", self.text, 0)   # what requests raises on HTML


def test_osmnx_non_json_page_is_a_failure_not_an_empty_area(monkeypatch):
    """osmnx turns a non-JSON 200 into InsufficientResponseError, the same error as "nothing
    matched"; the patch makes it a mirror failure (Snowbird cached empty layers this way)."""
    ox = pytest.importorskip("osmnx")
    from osmnx import _http
    monkeypatch.setattr(_http, "_parse_response", _http._parse_response)  # restored afterwards
    fetch._patch_osmnx_remark_check(ox)
    with pytest.raises(OverpassRemarkError):
        _http._parse_response(_HtmlResp())


def test_layer_fetch_reports_remark_as_error_not_empty():
    class Ox:
        @staticmethod
        def features_from_bbox(*a, **k):
            raise OverpassRemarkError("Overpass remarked with no data: timed out")

    fc = fetch._fetch_buildings(Ox, (0, 0, 1, 1), 0.0, 0.5, 5.0)
    assert fc["features"] == [] and "timed out" in fc["error"]
    assert fetch._layers_failed({"buildings": fc}, ["buildings"]) == ["buildings"]


def test_errored_layer_is_not_cached(tmp_data_dir):
    erred = {"buildings": {**_fc(), "error": "timed out"}, "roads": _fc(), "waterways": _fc(),
             "city_pipeline_version": CITY_PIPELINE_VERSION}
    out, fetch_mock = _get(0.5, 5.0, bbox=BIG, fetched=erred)
    assert fetch_mock.call_count == 1
    assert read_osm_cache(osm_cache_key(*BIG.values(), 0.5, 5.0)) is None
    assert read_osm_cache(city_data.raw_cache_key(*BIG.values())) is None


def _empty_payload():
    return {"buildings": _fc(), "roads": _fc(), "waterways": _fc(),
            "city_pipeline_version": CITY_PIPELINE_VERSION}


def test_all_empty_large_box_entry_is_refetched(tmp_data_dir):
    _seed(_empty_payload(), 0.5, 5.0, bbox=BIG)
    x, y = BIG["west"] + 0.05, BIG["south"] + 0.05
    ring = [[x, y], [x + 0.0003, y], [x + 0.0003, y + 0.0003], [x, y + 0.0003], [x, y]]
    good = {**_empty_payload(), "buildings": _fc({
        "type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
        "properties": {"height_m": 9.0, "height_source": "osm"}})}
    out, fetch_mock = _get(0.5, 5.0, bbox=BIG, fetched=good)
    assert fetch_mock.call_count == 1
    assert out["buildings"]["features"]


def test_all_empty_small_box_entry_is_served(tmp_data_dir):
    small = dict(north=40.501, south=40.500, east=-111.699, west=-111.700)   # ~0.14 km
    _seed(_empty_payload(), 0.5, 5.0, bbox=small)
    _, fetch_mock = _get(0.5, 5.0, bbox=small)
    assert fetch_mock.call_count == 0


def test_large_box_with_any_feature_is_served(tmp_data_dir):
    p = {**_empty_payload(), "roads": _fc(_building(0, 0, 5, 5))}
    _seed(p, 0.5, 5.0, bbox=BIG)
    _, fetch_mock = _get(0.5, 5.0, bbox=BIG)
    assert fetch_mock.call_count == 0


def test_all_empty_trails_answer_is_neither_cached_nor_served(monkeypatch):
    """An overloaded mirror looked like a box with no trails; Snowbird cached 0 ski runs."""
    from geo2stl import trails
    store = {}
    monkeypatch.setattr(trails, "read_json_cache", lambda ns, k: store.get(k))
    monkeypatch.setattr(trails, "write_json_cache", lambda ns, k, v: store.__setitem__(k, v))
    empty = {"ski": {"features": []}, "hiking": {"features": []}}
    full = {"ski": {"features": [{"id": 1}]}, "hiking": {"features": []}}
    answers = iter([empty, full])
    layer = trails.OsmTrailsLayer()
    monkeypatch.setattr(layer, "_fetch_uncached", lambda *a, **k: next(answers))
    assert layer.fetch(1.0, 0.0, 1.0, 0.0) == empty
    assert not store                                   # empty answer not cached
    store[trails.trails_cache_key(1.0, 0.0, 1.0, 0.0)] = empty   # an entry poisoned earlier
    assert layer.fetch(1.0, 0.0, 1.0, 0.0) == full     # treated as a miss and refetched
