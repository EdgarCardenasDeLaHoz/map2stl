"""Cache keys must never move (F-BBOX 2): five known keys per format, recorded before the
``BBox`` wrappers were added."""

from __future__ import annotations

import pytest

from geo2stl.cache import make_cache_key, make_cache_key_bbox, osm_cache_key, osm_cache_key_bbox
from geo2stl.geo import BBox

# (north, south, east, west), make_cache_key("dem", ..., {"dim": 300, "a": 1}),
# osm_cache_key(...), osm_cache_key(..., 1.0, 10.0)
PINNED = [
    ((40.0, 39.9, -3.5, -3.6), "c42d3b1c2e84f1995c961ecef8e7302c",
     "5ae3964adfe5497d31abc29cae1525da", "6bb9e8472dadf5b2b782a7d974562cc9"),
    ((37.1873, 37.1693, -3.578, -3.6093), "30c47e50e4e365f3783b9327309bb47d",
     "403ac47a87f615e9dc9c0e89de8f03c0", "b65a8f66ff9a17d974fba903f6abf018"),
    ((-33.85, -33.9, 151.25, 151.15), "26de613e4bcf1c8e65361ca5b2101ee1",
     "d161101c0f3cac361c6b0e92ea5ecbf2", "17ec938843dbe6c04ee570944ecc1e69"),
    ((0.0, -0.0001, 180.0, 179.9), "2beb2bcf1fe4c2cc6dc7acecb40eb971",
     "25f7e7ab1b8ad5feb592779ad3e01db1", "76a3826f95de0c757513199b4bb1ee14"),
    ((51.123456, 51.0, 0.00005, -0.12345), "7c3de5e8166e835dcb8e3e0ba1abec24",
     "29d1c33ac30a1ea5eea0687786585ea5", "2bddc4d6e96ab0fdc8e7dd5755f86fb7"),
]
EXTRA = {"dim": 300, "a": 1}


@pytest.mark.parametrize("box,dem,osm,osm_tuned", PINNED)
def test_keys_are_pinned(box, dem, osm, osm_tuned):
    n, s, e, w = box
    b = BBox(n, s, e, w)
    assert make_cache_key("dem", n, s, e, w, EXTRA) == dem
    assert make_cache_key_bbox("dem", b, EXTRA) == dem
    assert osm_cache_key(n, s, e, w) == osm == osm_cache_key_bbox(b)
    assert osm_cache_key(n, s, e, w, 1.0, 10.0) == osm_tuned == osm_cache_key_bbox(b, 1.0, 10.0)
