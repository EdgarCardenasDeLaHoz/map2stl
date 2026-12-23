"""city2stl.canopy: the majority (binary median) filter on the tree mask.

Synthetic stands of spiky lidar crowns: the filter must fill the gaps between crowns of a
stand, drop isolated speckle, keep the bbox edge, and leave the old behaviour reachable
with ``majority_mm=0``.
"""

from __future__ import annotations

import numpy as np

from city2stl import canopy as cn

PX_M = (2.0, 2.0)
MM_PER_M = 0.075          # Breckenridge-like plate: 2 m cell = 0.15 mm, 1 mm = 13 m


def _stand(shape=(200, 200), rows=slice(40, 160), cols=slice(40, 160), cover=0.65, seed=0):
    """A forest stand of single-cell crowns covering ``cover`` of its box, ground elsewhere."""
    rng = np.random.default_rng(seed)
    ndsm = np.zeros(shape, np.float32)
    box = ndsm[rows, cols]
    box[rng.random(box.shape) < cover] = 12.0
    return ndsm


def _mask(ndsm, **kw):
    p = cn.CanopyParams(**kw)
    exg = np.full(ndsm.shape, 0.3, np.float32)        # everything green: the test is the shape
    return cn.canopy_mask(ndsm, px_m=PX_M, mm_per_m=MM_PER_M, exg=exg, params=p)


class TestMajorityFilter:
    def test_fills_gaps_and_drops_speckle(self):
        m = np.zeros((60, 60), bool)
        m[10:40, 10:40] = True
        m[20, 20] = m[25, 31] = False                 # gaps inside the stand
        m[50, 50] = True                              # lone speckle
        out = cn.majority_filter(m, 2.5)
        assert out[20, 20] and out[25, 31]
        assert not out[50, 50]
        assert out[12:38, 12:38].all()

    def test_edge_is_not_eroded(self):
        m = np.ones((30, 30), bool)
        assert cn.majority_filter(m, 3.0).all()

    def test_frac_sets_the_vote(self):
        m = np.zeros((41, 41), bool)
        m[:, :20] = True                              # 44 % of the disk centred at (20, 20)
        r = 6.0
        assert not cn.majority_filter(m, r, 0.5)[20, 20]
        assert cn.majority_filter(m, r, 0.3)[20, 20]

    def test_radius_below_one_cell_is_identity(self):
        m = np.random.default_rng(1).random((20, 20)) > 0.5
        assert np.array_equal(cn.majority_filter(m, 0.4), m)


class TestCanopyMaskWithMajority:
    def test_open_stand_survives_and_is_solid(self):
        ndsm = _stand(cover=0.65)
        new, st = _mask(ndsm)
        old, _ = _mask(ndsm, majority_mm=0.0, open_mm=0.8)
        inner = (slice(55, 145), slice(55, 145))
        assert new[inner].mean() > 0.95
        assert old[inner].mean() < 0.5               # the opening alone erased the open stand
        assert st["majority_ha"] > 0
        assert not new[:30].any() and not new[170:].any()   # ground stays ground

    def test_scattered_speckle_is_removed(self):
        ndsm = _stand(rows=slice(0, 200), cols=slice(0, 200), cover=0.15, seed=3)
        new, _ = _mask(ndsm)
        assert new.mean() < 0.01

    def test_filter_size_is_in_model_mm(self):
        # a 2-cell (4 m = 0.3 mm) gap between two solid stands: a 1 mm filter closes it,
        # a 0.3 mm one (one-cell radius at this scale) does not
        ndsm = np.zeros((120, 120), np.float32)
        ndsm[20:100, 20:58] = 12.0
        ndsm[20:100, 60:100] = 12.0
        wide, _ = _mask(ndsm, majority_mm=1.0, open_mm=0.0)
        narrow, _ = _mask(ndsm, majority_mm=0.3, open_mm=0.0)
        assert wide[40:80, 58:60].all()
        assert not narrow[40:80, 58:60].any()

    def test_does_not_bridge_into_buildings(self):
        ndsm = _stand(cover=0.7)
        bld = np.zeros(ndsm.shape, bool)
        bld[90:110, 90:110] = True
        exg = np.full(ndsm.shape, 0.3, np.float32)
        mask, _ = cn.canopy_mask(ndsm, px_m=PX_M, mm_per_m=MM_PER_M, buildings=bld, exg=exg)
        # the vote would fill a house inside a stand; the building buffer is applied after it
        assert not mask[bld].any()
        assert mask[60:80, 60:80].mean() > 0.95


def test_params_and_version_invalidate_cached_layers():
    p = cn.CanopyParams()
    assert p.majority_mm == 1.0 and p.majority_frac == 0.5 and p.open_mm == 0.4
    assert cn.CANOPY_VERSION >= 2
    assert {"majority_mm", "majority_frac"} <= set(p.__dict__)   # part of _layer_key
