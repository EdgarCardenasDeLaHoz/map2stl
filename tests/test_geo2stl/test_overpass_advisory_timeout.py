"""The advisory edge-landmark check must not wait out Overpass's full retry schedule."""
from unittest import mock

from geo2stl import landmarks, osm

BBOX = dict(north=37.18, south=37.17, east=-3.59, west=-3.60)


def test_fetch_edge_features_passes_short_total_timeout():
    with mock.patch("geo2stl.osm.overpass_query", return_value=[]) as q:
        landmarks.fetch_edge_features(BBOX, use_cache=False)
    assert q.call_args.kwargs["total_timeout_s"] == landmarks._ADVISORY_TIMEOUT_S <= 10


def test_overpass_query_caps_each_request_to_remaining_budget():
    seen = []

    def post(url, data, timeout, headers):
        seen.append(timeout)
        raise RuntimeError("down")

    with mock.patch("geo2stl.net.post", side_effect=post), \
            mock.patch.object(osm, "overpass_wait"):
        try:
            osm.overpass_query("x", attempts=3, timeout_s=60, total_timeout_s=10)
        except RuntimeError:
            pass
    assert seen and all(t[1] <= 10 and t[0] <= 10 for t in seen)


def test_overpass_query_default_timeout_unchanged():
    seen = []

    def post(url, data, timeout, headers):
        seen.append(timeout)
        raise RuntimeError("down")

    with mock.patch("geo2stl.net.post", side_effect=post), \
            mock.patch.object(osm, "overpass_wait"):
        try:
            osm.overpass_query("x", attempts=1, timeout_s=60)
        except RuntimeError:
            pass
    assert seen == [(20, 90)]


def test_overpass_query_stops_when_budget_spent():
    with mock.patch("geo2stl.net.post", side_effect=RuntimeError("down")) as post, \
            mock.patch.object(osm, "overpass_wait"), \
            mock.patch.object(osm.time, "monotonic", side_effect=[0, 0, 11, 11]):
        try:
            osm.overpass_query("x", attempts=3, total_timeout_s=10)
        except RuntimeError:
            pass
    assert post.call_count == 1
