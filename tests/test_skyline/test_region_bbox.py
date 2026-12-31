"""RegionBBox converts to the shared BBox without changing its own fields."""

import dataclasses

from geo2stl.geo import BBox
from skyline.region_types import RegionBBox


def test_region_bbox_converts_to_bbox():
    r = RegionBBox("x", north=41.0, south=40.0, east=-73.0, west=-74.0)
    assert r.bbox == BBox(north=41.0, south=40.0, east=-73.0, west=-74.0)
    assert [f.name for f in dataclasses.fields(r)] == ["name", "north", "south", "east", "west"]
