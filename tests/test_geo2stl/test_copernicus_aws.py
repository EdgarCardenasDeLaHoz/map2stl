"""Copernicus DEM from AWS Open Data (geo2stl.copernicus_aws): tiles, buckets, stitching,
cache, routing. No network: the tile HEAD and read are replaced."""
import numpy as np
import pytest

from geo2stl import copernicus_aws as cop
from geo2stl import dem

BOX = (10.9, 10.1, -75.1, -75.9)       # inside tile N10_00_W076_00


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """Tiles that exist (value = lat0 * 1000 + lon0 + 500 so each tile is distinct);
    records every read."""
    monkeypatch.setattr(cop._geo_cache, "CACHE_ROOT", tmp_path)
    state = {"reads": [], "missing": set(), "missing30": set()}

    def exists(lat0, lon0, bucket):
        if bucket == "30m" and (lat0, lon0) in state["missing30"]:
            return False
        return (lat0, lon0) not in state["missing"]

    def read(lat0, lon0, bucket, bounds, shape):
        state["reads"].append((lat0, lon0, bucket, bounds, shape))
        return np.full(shape, lat0 * 1000 + lon0 + 500, dtype=np.float32)

    monkeypatch.setattr(cop, "_tile_exists", exists)
    monkeypatch.setattr(cop, "_read_block", read)
    return state


def test_tile_names_across_signs():
    assert cop.tile_name(10, -76) == "N10_00_W076_00"
    assert cop.tile_name(-1, 5) == "S01_00_E005_00"
    assert cop.tile_name(0, 0) == "N00_00_E000_00"
    assert cop.tile_name(-34, 151) == "S34_00_E151_00"
    assert cop.tile_url(10, -76, "30m") == (
        "https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_N10_00_W076_00_DEM/"
        "Copernicus_DSM_COG_10_N10_00_W076_00_DEM.tif")
    assert "copernicus-dem-90m" in cop.tile_url(10, -76, "90m")
    assert "COG_30_N10_00_W076_00_DEM" in cop.tile_url(10, -76, "90m")


def test_tiles_for_bbox_crossing_zero_and_edges():
    assert cop.tiles_for_bbox(0.5, -0.5, 0.5, -0.5) == [(-1, -1), (-1, 0), (0, -1), (0, 0)]
    assert cop.tiles_for_bbox(11, 10, -75, -76) == [(10, -76)]     # edges on borders
    assert cop.tiles_for_bbox(10.5, 10.2, -75.2, -75.8) == [(10, -76)]


def test_bucket_by_cell_size_and_area():
    box = (10.5, 10.0, -75.5, -76.0)          # 55 km
    assert cop.bucket_for(*box, (1000, 1000)) == "30m"              # 55 m cells
    assert cop.bucket_for(*box, (400, 400)) == "90m"                # 138 m cells
    big = (40.0, 30.0, 10.0, 0.0)             # ~1.0 M km2 > 450,000
    assert cop.bucket_for(*big, (20000, 20000)) == "90m"
    with pytest.raises(ValueError, match="at most"):
        cop.bucket_for(70.0, 0.0, 90.0, 0.0, (1000, 1000))
    # No area cap of OpenTopography's: Colombia's 20 x 20 degree box (4.9 M km2) is read.
    assert cop.bucket_for(14.0, -6.0, -64.0, -84.0, (1000, 1000)) == "90m"


def test_missing_tile_is_sea_level(fake):
    fake["missing"].add((10, -76))
    grid = cop.fetch_copernicus_aws(*BOX, 200)
    assert grid.dtype == np.float64 and grid.shape[1] == 200
    assert not grid.any()


def test_tile_withheld_from_glo30_is_read_from_glo90(fake):
    # GLO-30 does not publish Armenia/Azerbaijan; a small box there must not come back flat
    small = (10.405, 10.400, -75.545, -75.550)
    assert cop.bucket_for(*small, cop.grid_shape(*small, 100)) == "30m"
    fake["missing30"].add((10, -76))
    grid = cop.fetch_copernicus_aws(*small, 100)
    assert (grid == 10 * 1000 - 76 + 500).all()
    assert {r[2] for r in fake["reads"]} == {"90m"}


def test_two_tiles_stitch_into_their_halves(fake):
    N, S, E, W = 10.6, 10.2, -74.6, -75.4     # straddles lon -75, wider than tall
    grid = cop.fetch_copernicus_aws(N, S, E, W, 400)
    h, w = grid.shape
    assert w == 400
    left, right = 10 * 1000 - 76 + 500, 10 * 1000 - 75 + 500
    assert (grid[:, : w // 2 - 1] == left).all()
    assert (grid[:, w // 2 + 1:] == right).all()
    assert len(fake["reads"]) == 2


def test_cache_hit_does_no_reads(fake):
    a = cop.fetch_copernicus_aws(*BOX, 300)
    n = len(fake["reads"])
    assert n == 1
    b = cop.fetch_copernicus_aws(*BOX, 300)
    assert len(fake["reads"]) == n
    np.testing.assert_array_equal(a, b)
    cop.fetch_copernicus_aws(*BOX, 301)          # other shape: new entry
    assert len(fake["reads"]) == n + 1


def test_over_the_cap_raises(fake):
    with pytest.raises(ValueError):
        cop.fetch_copernicus_aws(70.0, 0.0, 90.0, 0.0, 500)


def test_fetch_layer_data_routes(fake):
    g = dem.fetch_layer_data("COP_AWS", *BOX, 150)
    assert g.shape[1] == 150 and (g == 10 * 1000 - 76 + 500).all()


def test_fetch_dem_routes(fake, monkeypatch):
    monkeypatch.setattr(dem, "apply_water_and_depth", lambda raw, *a, **k: (raw, None))
    im = dem.fetch_dem(BOX, 150, source="COP_AWS", subtract_water=False)
    assert im.shape[1] == 150 and len(fake["reads"]) == 1


def test_huge_box_falls_back_to_a_coarser_source(fake, monkeypatch):
    monkeypatch.setattr("geo2stl.tiles.get_tile_files", lambda: [])
    seen = {}

    def opentopo(n, s, e, w, demtype, api_key, dim):
        seen["type"] = demtype
        return np.zeros((2, 2))

    monkeypatch.setattr(dem, "fetch_opentopo_dem", opentopo)
    dem.fetch_layer_data("COP_AWS", 70.0, 0.0, 90.0, 0.0, 100)
    assert seen["type"] == "SRTM15Plus" and not fake["reads"]


def test_default_source_with_and_without_key():
    assert dem.default_dem_source(False) == "COP_AWS"
    assert dem.default_dem_source(True) == "SRTMGL1"


def test_registered_everywhere():
    from app.session._terrain_session._constants import _VALID_DEM_SOURCES
    assert "COP_AWS" in _VALID_DEM_SOURCES
    assert dem.native_resolution_m("COP_AWS") == 30
    assert dem.is_shared_base_source("COP_AWS")


def test_sources_endpoint_lists_it(client):
    body = client.get("/api/terrain/sources").json()
    src = {s["id"]: s for s in body["sources"]}
    assert src["COP_AWS"]["available"] and not src["COP_AWS"]["requires_api_key"]
    assert src["COP_AWS"]["provider"] == "AWS Open Data"


def test_grid_returns_the_asked_shape_and_shares_the_cache(fake):
    grid = cop.fetch_copernicus_grid(*BOX, (37, 53), "30m")
    assert grid.shape == (37, 53) and grid.dtype == np.float64
    n = len(fake["reads"])
    cop.fetch_copernicus_grid(*BOX, (37, 53), "30m")
    assert len(fake["reads"]) == n                       # cache hit
    shape = cop.grid_shape(*BOX, 200)
    a = cop.fetch_copernicus_aws(*BOX, 200)
    n = len(fake["reads"])
    b = cop.fetch_copernicus_grid(*BOX, shape, cop.bucket_for(*BOX, shape))
    assert len(fake["reads"]) == n and (a == b).all()    # same cache key


def test_grid_withheld_30m_tile_reads_from_90m(fake):
    small = (10.405, 10.400, -75.545, -75.550)
    fake["missing30"].add((10, -76))
    grid = cop.fetch_copernicus_grid(*small, (12, 12), "30m")
    assert (grid == 10 * 1000 - 76 + 500).all()
    assert {r[2] for r in fake["reads"]} == {"90m"}


def test_grid_rejects_unknown_bucket(fake):
    with pytest.raises(ValueError):
        cop.fetch_copernicus_grid(*BOX, (10, 10), "10m")
