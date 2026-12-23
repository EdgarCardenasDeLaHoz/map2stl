"""Regression: non-convex roofed footprints on the SNAP_MM precision grid get pitched tops
(``roofs.building_solids`` buffered gridded pieces, which came back empty -> flat prism)."""

from __future__ import annotations

import manifold3d as mf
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


# Three Granada buildings meeting at (530.03, 372.15): with the pieces buffered off the
# grid the merged model was not watertight there (2026-12-23).
GRANADA_CORNER = [
    ("POLYGON ((532.06 368.58, 534.46 369.83, 533.62 371.34, 531.21 370.08, 530.03 372.15, "
     "533.97 374.19, 536.7 369.2, 532.92 367.08, 532.06 368.58), "
     "(531.81 372.55, 532.18 371.84, 532.78 373.02, 531.81 372.55))",
     20.430736018806154, 23.53653728173904, 1.0410543936898216),
    ("POLYGON ((531.29 369.94, 528.5 369.29, 529.62 367.35, 525.92 365.29, 524.93 367.33, "
     "527.71 368.86, 526.83 370.39, 530.03 372.15, 531.29 369.94))",
     19.9820653041285, 24.001640008646085, 1.388072524919762),
    ("POLYGON ((522.96 371.38, 531.31 375.82, 532.6 373.48, 530.03 372.15, 526.83 370.39, "
     "524.16 368.92, 522.96 371.38))",
     20.342441430658983, 23.67064185768296, 1.0410543936898216),
]


def _solids_ok(polys_args) -> list:
    """Every solid closed for manifold3d."""
    out = []
    for poly, args in polys_args:
        solids = roofs.building_solids(poly, *args)
        assert all(city_model._manifold(m).status() == mf.Error.NoError for m in solids)
        out += solids
    return out


def _merged_watertight(solids) -> bool:
    u = mf.Manifold.batch_boolean([city_model._manifold(m) for m in solids], mf.OpType.Add)
    return city_model.welded_watertight(city_model._to_trimesh(u))


@pytest.mark.parametrize("shape", ["gabled", "hipped"])
def test_gridded_l_shape_solids_fuse_watertight(shape):
    poly = shapely.set_precision(L_SHAPE, city_model.SNAP_MM)
    solids = _solids_ok([(poly, (0.0, 5.0, 4.0, shape))])
    u = mf.Manifold.batch_boolean([city_model._manifold(m) for m in solids], mf.OpType.Add)
    assert len(u.decompose()) == 1            # pieces overlap, not touch face to face
    assert _merged_watertight(solids)


def test_granada_corner_merges_watertight():
    polys_args = [(shapely.set_precision(shapely.from_wkt(w), city_model.SNAP_MM, mode="pointwise"),
                   (z0, ze, rise, "gabled")) for w, z0, ze, rise in GRANADA_CORNER]
    solids = _solids_ok(polys_args)
    assert _pitched(solids)
    assert _merged_watertight(solids)
