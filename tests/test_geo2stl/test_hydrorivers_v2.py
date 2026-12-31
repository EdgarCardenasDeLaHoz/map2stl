"""HydroRIVERS v2 storage (geo2stl/hydrology.py): lean sorted parquet, zip build, merged tier,
tier selection. Synthetic data only; no network, no real cache."""
from __future__ import annotations

import time
import zipfile
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pyarrow.parquet as pq
import pytest
from shapely.geometry import LineString

from geo2stl import hydrology as hy


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(hy, "_cache_dir", lambda: tmp_path)
    hy._RIVERS_MEMO.clear()
    yield tmp_path
    hy._RIVERS_MEMO.clear()


def _reaches(n=60):
    """n short reaches spread over 10 x 6 degrees; order cycles 1..5, discharge grows with order."""
    rows = []
    for i in range(n):
        x, y = -5.0 + (i % 10) + 0.2, 36.0 + (i // 10) + 0.2
        order = 1 + i % 5
        rows.append((order, 2.0 ** order, LineString([(x, y), (x + 0.3, y + 0.1), (x + 0.6, y)])))
    return gpd.GeoDataFrame(
        {"HYRIV_ID": range(n), "LENGTH_KM": 1.0, "ORD_STRA": [r[0] for r in rows],
         "DIS_AV_CMS": [r[1] for r in rows], "geometry": [r[2] for r in rows]}, crs="EPSG:4326")


def _write_old(cache, gdf):
    gdf.to_parquet(cache / "HydroRIVERS_v10_eu.parquet", write_covering_bbox=True)


def test_v2_from_old_parquet_is_lean_sorted_and_row_grouped(cache, monkeypatch):
    monkeypatch.setattr(hy, "_ROW_GROUP_ROWS", 8)
    _write_old(cache, _reaches())
    monkeypatch.setattr(hy, "_download_zip", lambda *a: pytest.fail("no download expected"))
    full = hy._ensure_region_parquet("eu", "full")
    assert full == cache / "HydroRIVERS_v10_eu_v2.parquet"
    assert (cache / "HydroRIVERS_v10_eu_v2_o3.parquet").exists()
    assert (cache / "HydroRIVERS_v10_eu_v2_merged.parquet").exists()

    f = pq.ParquetFile(full)
    assert f.metadata.num_row_groups > 1 and f.metadata.num_rows == 60
    assert f.metadata.row_group(0).column(0).compression == "ZSTD"
    assert [n for n in f.schema_arrow.names if n != "bbox"] == ["ORD_STRA", "DIS_AV_CMS", "geometry"]
    assert str(f.schema_arrow.field("ORD_STRA").type) == "int8"
    assert str(f.schema_arrow.field("DIS_AV_CMS").type) == "float"      # arrow name of float32
    assert "bbox" in f.schema_arrow.names                      # covering columns

    gdf = gpd.read_parquet(full)
    assert gdf.crs.to_epsg() == 4326
    ids = hy._cell_order(gdf.geometry.values)
    assert (ids == np.arange(len(gdf))).all()                   # already in cell order

    o3 = gpd.read_parquet(cache / "HydroRIVERS_v10_eu_v2_o3.parquet")
    assert len(o3) == 36 and o3["ORD_STRA"].min() == 3

    got = hy._read_region_parquets(["eu"], -5.0, 36.0, -2.5, 37.5, "full", time)
    bx = gdf.geometry.bounds
    want = gdf[(bx.maxx >= -5.0) & (bx.minx <= -2.5) & (bx.maxy >= 36.0) & (bx.miny <= 37.5)]
    assert 0 < len(got) < 60 and len(got) == len(want)
    assert sorted(got["DIS_AV_CMS"]) == sorted(want["DIS_AV_CMS"])


def test_v2_from_zip_leaves_no_shapefile_or_temp_zip(cache, monkeypatch, tmp_path_factory):
    from geo2stl import net
    src = tmp_path_factory.mktemp("shp")
    _reaches().to_file(src / "HydroRIVERS_v10_eu.shp")
    zbytes = tmp_path_factory.mktemp("zip") / "eu.zip"
    with zipfile.ZipFile(zbytes, "w") as z:
        for p in sorted(src.iterdir()):
            z.write(p, f"HydroRIVERS_v10_eu/{p.name}")
    data = zbytes.read_bytes()
    monkeypatch.setitem(hy._REGION_URLS, "eu", "http://invalid.test/eu.zip")
    resp = SimpleNamespace(
        iter_content=lambda chunk_size=0: [data[i:i + 1000] for i in range(0, len(data), 1000)],
        raise_for_status=lambda: None)
    monkeypatch.setattr(net, "get", lambda *a, **k: resp)

    assert hy._ensure_region_parquet("eu", "o3") is not None
    names = sorted(p.name for p in cache.iterdir())
    assert names == ["HydroRIVERS_v10_eu_v2.parquet", "HydroRIVERS_v10_eu_v2_merged.parquet",
                     "HydroRIVERS_v10_eu_v2_o3.parquet"]
    assert len(gpd.read_parquet(cache / names[0])) == 60


def test_merged_tier_merges_same_order_and_bin(cache):
    # Three connected order-4 reaches of similar discharge, plus one far-off order-5 reach.
    line = lambda a, b: LineString([a, (a[0] + 0.5 * (b[0] - a[0]), a[1] + 0.001), b])   # noqa: E731
    o3 = gpd.GeoDataFrame({
        "ORD_STRA": np.array([4, 4, 4, 5], dtype=np.int8),
        "DIS_AV_CMS": np.array([20.0, 24.0, 28.0, 400.0], dtype=np.float32),
        "geometry": [line((0, 40), (0.2, 40)), line((0.2, 40), (0.4, 40)),
                     line((0.4, 40), (0.6, 40)), line((3, 41), (3.2, 41))]}, crs="EPSG:4326")
    m = hy._merge_reaches(o3)
    assert len(m) == 2
    assert m["ORD_STRA"].dtype == np.int8 and m["DIS_AV_CMS"].dtype == np.float32
    four = m[m["ORD_STRA"] == 4].iloc[0]
    assert four["DIS_AV_CMS"] == pytest.approx(24.0)             # median of the bin
    assert four.geometry.geom_type == "LineString"
    assert four.geometry.bounds == pytest.approx((0.0, 40.0, 0.6, 40.0))
    assert len(four.geometry.coords) == 2                          # the 0.001 deg wiggle is simplified away
    assert m[m["ORD_STRA"] == 5].iloc[0]["DIS_AV_CMS"] == pytest.approx(400.0)


def test_merged_tier_shrinks_a_dense_network(cache):
    gdf = _reaches(60)
    o3 = hy._lean_sorted(gdf)
    o3 = o3[o3["ORD_STRA"] >= 3]
    assert len(hy._merge_reaches(o3)) <= len(o3)


@pytest.mark.parametrize("min_order, px_m, tier", [
    (3, 2500.0, "merged"), (3, 9000.0, "merged"), (3, 2499.0, "o3"), (3, None, "o3"),
    (1, 9000.0, "full"), (2, 9000.0, "full"), (5, 5000.0, "merged"),
])
def test_tier_selection(cache, monkeypatch, min_order, px_m, tier):
    seen = []

    def fake(regions, w, s, e, n, t, _time):
        seen.append(t)
        return gpd.GeoDataFrame({"ORD_STRA": np.array([6], dtype=np.int8),
                                 "DIS_AV_CMS": np.array([1.0], dtype=np.float32),
                                 "geometry": [LineString([(w, s), (e, n)])]}, crs="EPSG:4326")

    monkeypatch.setattr(hy, "_read_region_parquets", fake)
    out = hy.fetch_hydrorivers(37.0, 36.0, -3.0, -4.0, min_order=min_order, px_m=px_m)
    assert seen == [tier] and len(out) == 1


def test_memo_keeps_tiers_apart(cache, monkeypatch):
    seen = []

    def fake(regions, w, s, e, n, t, _time):
        seen.append(t)
        return gpd.GeoDataFrame({"ORD_STRA": np.array([6], dtype=np.int8),
                                 "DIS_AV_CMS": np.array([1.0], dtype=np.float32),
                                 "geometry": [LineString([(w, s), (e, n)])]}, crs="EPSG:4326")

    monkeypatch.setattr(hy, "_read_region_parquets", fake)
    for px in (None, 5000.0, None, 5000.0):
        hy.fetch_hydrorivers(37.0, 36.0, -3.0, -4.0, min_order=3, px_m=px)
    assert seen == ["o3", "merged"]


def test_grid_pixel_m():
    assert hy.grid_pixel_m(1.0, 0.0, 1.0, 0.0, 100) == pytest.approx(1113.2, rel=0.01)
