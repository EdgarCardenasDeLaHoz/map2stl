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
