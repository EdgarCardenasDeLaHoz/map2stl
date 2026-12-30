"""F-CUT: cut parsing, grid crop, scale rule, ExportContext hook (core/export/cut.py)."""

import numpy as np
import pytest

from app.server.core.export.cut import MIN_CELLS, crop_grid, cut_filename, cut_size, parse_cut
from app.server.core.export.export_params import ExportContext
from geo2stl.geo import GeoGrid

REGION = {"north": 37.2, "south": 37.0, "east": -3.5, "west": -3.7}
H, W = 100, 120


def _cut(**shape):
    box = {"north": 37.15, "south": 37.05, "east": -3.55, "west": -3.65, **shape}
    return {"id": "c1", "name": "Alham bra!", "shape": {"type": "rect", **box}}


def _grid():
    return np.arange(H * W, dtype=float).reshape(H, W)


def _body(**extra):
    return {"dem_values": _grid().ravel().tolist(), "height": H, "width": W, "bbox": REGION,
            "name": "Granada", "mm_per_pixel": 0.5, "z_mode": "true", **extra}


class TestParse:
    def test_absent_is_whole_region(self):
        assert parse_cut({"bbox": REGION}) is None
        assert parse_cut({"bbox": REGION, "cut": None}) is None

    def test_valid(self):
        c = parse_cut({"bbox": REGION, "cut": _cut()})
        assert c.name == "Alham bra!" and c.to_dict()["shape"]["type"] == "rect"

    def test_clips_within_tolerance(self):
        c = parse_cut({"bbox": REGION, "cut": _cut(north=37.2001)})
        assert c.north == REGION["north"]

    @pytest.mark.parametrize("bad", [
        {"north": 37.5}, {"west": -4.0}, {"north": 37.0}, {"type": "poly"}])
    def test_rejects(self, bad):
        cut = _cut()
        if "type" in bad:
            cut["shape"]["type"] = bad["type"]
        else:
            cut["shape"].update(bad)
        with pytest.raises(ValueError):
            parse_cut({"bbox": REGION, "cut": cut})

    def test_filename(self):
        c = parse_cut({"bbox": REGION, "cut": _cut()})
        assert cut_filename("Granada", c) == "Granada_Alham_bra"
        assert cut_filename("Granada", None) == "Granada"


class TestCrop:
    def test_linear_crop_keeps_alignment(self):
        c = parse_cut({"bbox": REGION, "cut": _cut()})
        vals, h, w, bbox, _ = crop_grid(_grid().ravel().tolist(), H, W, REGION, c)
        sub = np.asarray(vals).reshape(h, w)
        dlat, dlon = 0.2 / H, 0.2 / W
        r0 = round((REGION["north"] - bbox["north"]) / dlat)
        c0 = round((bbox["west"] - REGION["west"]) / dlon)
        assert np.array_equal(sub, _grid()[r0:r0 + h, c0:c0 + w])
        # the kept bbox covers the cut and overshoots by under a cell
        assert bbox["north"] >= c.north - 1e-9 and bbox["south"] <= c.south + 1e-9
        assert bbox["north"] - c.north < dlat and c.west - bbox["west"] < dlon

    def test_carve_and_water_cropped_alike(self):
        c = parse_cut({"bbox": REGION, "cut": _cut()})
        water = {"still": np.ones((H, W)), "lake_carve": np.zeros((H, W))}
        vals, h, w, _, carve = crop_grid(_grid().ravel().tolist(), H, W, REGION, c,
                                         water=water, carve_m=np.zeros((H, W)))
        assert water["still"].shape == (h, w) == carve.shape == water["lake_carve"].shape

    def test_too_small(self):
        c = parse_cut({"bbox": REGION, "cut": _cut(north=37.0101, south=37.01, east=-3.61,
                                                    west=-3.6101)})
        with pytest.raises(ValueError, match="too small"):
            crop_grid(_grid().ravel().tolist(), H, W, REGION, c)
        assert MIN_CELLS == 4

    def test_projected_crop_through_cosine(self):
        from geo2stl.projections import projected_shape
        n, s, e, w = (REGION[k] for k in ("north", "south", "east", "west"))
        shape = projected_shape((n, s, e, w), "cosine", 100, False)
        h, wd = shape
        c = parse_cut({"bbox": REGION, "cut": _cut()})
        vals, ch, cw, bbox, _ = crop_grid(np.zeros(h * wd).tolist(), h, wd, REGION, c,
                                          {"projection": "cosine", "dim": 100})
        assert 0 < ch < h and 0 < cw < wd
        assert abs(bbox["north"] - c.north) < 0.2 * 2 / h + 1e-9


class TestScale:
    def test_cut_size_keeps_mm_per_m(self):
        c = parse_cut({"bbox": REGION, "cut": _cut()})
        _, h, w, bbox, _ = crop_grid(_grid().ravel().tolist(), H, W, REGION, c)
        whole = 0.5 / GeoGrid(REGION, (H, W)).m_per_px
        mm = cut_size(0.5, REGION, (H, W), bbox, (h, w))
        assert mm / GeoGrid(bbox, (h, w)).m_per_px == pytest.approx(whole, rel=0.005)


class TestContext:
    def test_no_cut_unchanged(self):
        p = ExportContext.from_request(_body())
        q = ExportContext.from_request(_body(cut=None))
        assert p.cut is None and (p.height, p.width, p.name, p.mm_per_pixel) == (H, W, "Granada", 0.5)
        assert p.dem_values == q.dem_values and p.bbox == q.bbox == REGION

    def test_cut_crops_and_names(self):
        p = ExportContext.from_request(_body(cut=_cut()))
        assert p.height < H and p.width < W and len(p.dem_values) == p.height * p.width
        assert p.name == "Granada_Alham_bra"
        assert p.region_bbox == REGION and p.region_shape == (H, W)
        whole = ExportContext.from_request(_body())
        def r(c):
            return c.mm_per_pixel / GeoGrid(c.bbox, (c.height, c.width)).m_per_px
        assert r(p) == pytest.approx(r(whole), rel=0.005)

    def test_bad_cut_is_value_error(self):
        with pytest.raises(ValueError):
            ExportContext.from_request(_body(cut=_cut(north=40.0)))
