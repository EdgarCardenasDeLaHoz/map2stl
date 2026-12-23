"""Regression: non-convex roofed footprints on the SNAP_MM precision grid get pitched tops
(``roofs.building_solids`` buffered gridded pieces, which came back empty -> flat prism)."""

from __future__ import annotations

import numpy as np
import pytest
import shapely
from shapely.geometry import Polygon

from city2stl import city_model, roofs

L_SHAPE = Polygon([(0, 0), (20, 0), (20, 8), (8, 8), (8, 20), (0, 20)])


def _pitched(solids) -> bool:
    return any(len(np.unique(np.round(v[:, 2], 6))) > 2 for v, _ in solids)


@pytest.mark.parametrize("shape", ["gabled", "hipped"])
def test_gridded_l_shape_has_pitched_top(shape):
    poly = shapely.set_precision(L_SHAPE, city_model.SNAP_MM)
    assert len(roofs.convex_pieces(poly)) > 1
    solids = roofs.building_solids(poly, 0.0, 5.0, 4.0, shape)
    assert len(solids) > 1
    assert _pitched(solids)
    assert max(v[:, 2].max() for v, _ in solids) > 5.0 + 3.0


def test_clip_halfplane_matches_shapely():
    ring = np.asarray(Polygon([(0, 0), (4, 0), (4, 3), (0, 3)]).exterior.coords)[:-1]
    got = Polygon(roofs._clip_halfplane(ring, 1.0, 1.0, -4.0))
    want = Polygon(ring).intersection(shapely.box(-1, -1, 5, 4)).intersection(
        roofs._halfplane(shapely.box(-1, -1, 5, 4), 1.0, 1.0, -4.0))
    assert got.symmetric_difference(want).area < 1e-12
    assert len(roofs._clip_halfplane(ring, 1.0, 0.0, 1.0)) == 0
