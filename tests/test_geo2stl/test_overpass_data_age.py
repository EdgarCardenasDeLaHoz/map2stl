"""Lagging Overpass mirrors and partial answers (geo2stl.osm)."""

import time
from datetime import UTC, datetime

import pytest

from geo2stl import osm


def _body(age_days, elements=({"type": "way", "id": 1},), remark=None):
    stamp = datetime.fromtimestamp(time.time() - age_days * 86400, UTC)
    b = {"osm3s": {"timestamp_osm_base": stamp.strftime("%Y-%m-%dT%H:%M:%SZ")},
         "elements": list(elements)}
    if remark:
        b["remark"] = remark
    return b


@pytest.fixture(autouse=True)
def _clean():
    osm._DATA_BASE.clear()
    yield
    osm._DATA_BASE.clear()


def test_partial_answer_after_a_timeout_is_a_failure():
    with pytest.raises(osm.OverpassRemarkError):
        osm.check_overpass_remark(_body(0, remark='runtime error: Query timed out in "query" at line 3'))
    osm.check_overpass_remark(_body(0, remark="runtime remark: Timeout is 180 and maxsize is 536870912."))


def test_lagging_mirror_is_learned_and_moved_last():
    a, b = osm.OVERPASS_ENDPOINTS[:2]
    assert osm.note_data_base(a, _body(200)) > 199 * 86400
    osm.note_data_base(b, _body(0.01))
    assert osm.lagging_overpass_endpoints() == {a}
    assert osm.current_data_last([a, b]) == [b, a]


def test_require_current_data_counts_nesting():
    assert osm._REQUIRE_CURRENT == 0
    with osm.require_current_data():
        with osm.require_current_data():
            assert osm._REQUIRE_CURRENT == 2
    assert osm._REQUIRE_CURRENT == 0


def test_refresh_turns_osmnx_cache_off_and_back_on():
    ox = pytest.importorskip("osmnx")
    before = ox.settings.use_cache
    ox.settings.use_cache = True
    try:
        with osm.require_current_data():
            assert ox.settings.use_cache is False
            with osm.require_current_data():
                assert ox.settings.use_cache is False
            assert ox.settings.use_cache is False
        assert ox.settings.use_cache is True
    finally:
        ox.settings.use_cache = before


def test_guard_rejects_old_data_only_when_current_is_required(monkeypatch):
    _http = pytest.importorskip("osmnx._http")
    old = _http._parse_response
    monkeypatch.setattr(_http, "_parse_response", lambda r: _body(200))

    class _Ox:
        pass
    osm.guard_osmnx_responses(_Ox)
    resp = type("R", (), {"url": osm.OVERPASS_ENDPOINTS[1] + "/interpreter"})()
    assert _http._parse_response(resp)["elements"]
    with osm.require_current_data(), pytest.raises(osm.OverpassRemarkError, match="days old"):
        _http._parse_response(resp)
    monkeypatch.setattr(_http, "_parse_response", old)
