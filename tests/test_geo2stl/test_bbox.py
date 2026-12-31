"""``geo2stl.geo.BBox`` (F-BBOX 1): round trips, validation parity with the request schema,
byte-identical cache tokens, not iterable."""

from __future__ import annotations

import random

import pytest

from geo2stl.cache import make_cache_key, make_cache_key_bbox, osm_cache_key, osm_cache_key_bbox
from geo2stl.geo import BBox, bbox_diagonal_km, bbox_size_m

GOOD = [
    (40.0, 39.9, -3.5, -3.6),
    (90.0, -90.0, 180.0, -180.0),
    (10.0, 9.0, -179.9, 179.9),          # antimeridian: east < west still constructs
]
BAD = [
    (39.9, 40.0, -3.5, -3.6),            # north < south
    (40.0, 40.0, -3.5, -3.6),            # north == south
    (91.0, 39.9, -3.5, -3.6),
    (40.0, -91.0, -3.5, -3.6),
    (40.0, 39.9, 181.0, -3.6),
    (40.0, 39.9, -3.5, -181.0),
    (float("nan"), 39.9, -3.5, -3.6),
]


@pytest.mark.parametrize("n,s,e,w", GOOD)
def test_good_boxes_construct_and_round_trip(n, s, e, w):
    b = BBox.from_nsew(n, s, e, w)
    assert b.as_nsew() == (n, s, e, w) and b.as_wsen() == (w, s, e, n)
    assert BBox.from_wsen(*b.as_wsen()) == b
    assert BBox.from_dict({**b.to_dict(), "extra": 1}) == b
    assert BBox.coerce(b) is b and BBox.coerce(b.to_dict()) == b


@pytest.mark.parametrize("n,s,e,w", BAD)
def test_bad_boxes_raise_like_the_request_schema(n, s, e, w):
    from pydantic import ValidationError

    from app.server.schemas import BoundingBox
    with pytest.raises(ValueError):
        BBox(n, s, e, w)
    # The schema's north > south validator never fires (it runs on ``north``, before ``south``
    # is parsed), so only the range checks are compared; BBox is the stricter of the two.
    in_range = (-90 <= n <= 90 and -90 <= s <= 90 and -180 <= e <= 180 and -180 <= w <= 180)
    if not in_range and n == n:
        with pytest.raises(ValidationError):
            BoundingBox(north=n, south=s, east=e, west=w)


@pytest.mark.parametrize("n,s,e,w", GOOD)
def test_schema_agrees_on_good_boxes(n, s, e, w):
    from app.server.schemas import BoundingBox
    assert BoundingBox(north=n, south=s, east=e, west=w).bbox == BBox(n, s, e, w)


def test_coerce_rejects_tuples_and_bbox_is_not_iterable():
    with pytest.raises(TypeError):
        BBox.coerce((40.0, 39.9, -3.5, -3.6))
    b = BBox(40.0, 39.9, -3.5, -3.6)
    with pytest.raises(TypeError):
        iter(b)
    with pytest.raises(TypeError):
        b[0]
    with pytest.raises(AttributeError):
        b.north = 1.0


def test_size_and_center_match_the_dict_functions():
    d = {"north": 40.0, "south": 39.9, "east": -3.5, "west": -3.6}
    b = BBox.from_dict(d)
    assert b.size_m() == bbox_size_m(d) == bbox_size_m(b)
    assert b.diagonal_km() == bbox_diagonal_km(d)
    assert b.center == pytest.approx((39.95, -3.55))


def test_tokens_equal_the_positional_cache_keys_for_random_boxes():
    rng = random.Random(7)
    for _ in range(20):
        s = rng.uniform(-80, 79)
        n = s + rng.uniform(0.001, 1)
        w = rng.uniform(-179, 178)
        e = w + rng.uniform(0.001, 1)
        b = BBox(n, s, e, w)
        extra = {"dim": rng.randint(50, 900)}
        assert make_cache_key_bbox("dem", b, extra) == make_cache_key("dem", n, s, e, w, extra)
        assert osm_cache_key_bbox(b, 1.0, 10.0) == osm_cache_key(n, s, e, w, 1.0, 10.0)
        assert osm_cache_key_bbox(b) == osm_cache_key(n, s, e, w)
