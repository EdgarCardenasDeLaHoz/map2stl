"""DEM backend regressions (COP_AWS and neighbours): bucket-aware sampling, diagnostics list,
cache TTLs, 404-only sea, the tile-cap fallback and its note, failures that must not be cached,
dem_source defaulting and validation, degenerate and antimeridian boxes. No network."""
import os
import time
from unittest import mock

import numpy as np
import pytest

from geo2stl import cache as geo_cache
from geo2stl import copernicus_aws as cop
from geo2stl import dem

BOX = (10.9, 10.1, -75.1, -75.9)       # inside tile N10_00_W076_00
HUGE = (70.0, 0.0, 90.0, 0.0)          # 140 tiles x ... over MAX_TILES


@pytest.fixture
def fake(tmp_data_dir, monkeypatch):
    """Every tile exists (value = lat0 * 1000 + lon0 + 500); records reads."""
    state = {"reads": [], "missing": set()}

    def exists(lat0, lon0, bucket):
        return (lat0, lon0) not in state["missing"]

    def read(lat0, lon0, bucket, bounds, shape):
        state["reads"].append((lat0, lon0, bucket, bounds, shape))
        return np.full(shape, lat0 * 1000 + lon0 + 500, dtype=np.float32)

    monkeypatch.setattr(cop, "_tile_exists", exists)
    monkeypatch.setattr(cop, "_read_block", read)
    monkeypatch.setattr(cop._geo_cache, "CACHE_ROOT", tmp_data_dir["cache_root"])
    state["cache_root"] = tmp_data_dir["cache_root"]
    return state


def _files(root, ns):
    d = root / ns
    return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


def _route_on(monkeypatch):
    import app.server.routers._terrain.dem as route
    monkeypatch.setattr(route, "TEST_MODE", False)


def _q(box, **extra):
    n, s, e, w = box
    q = f"north={n}&south={s}&east={e}&west={w}&dim=60&projection=none&subtract_water=false"
    return q + "".join(f"&{k}={v}" for k, v in extra.items())


# 1. dem_sampling follows the bucket -------------------------------------------------

def test_sampling_30m_bucket_claims_one_arcsec():
    small = (10.405, 10.400, -75.545, -75.550)
    r = dem.dem_sampling("COP_AWS", small, cop.grid_shape(*small, 100))
    assert r["native_resolution_m"] == 30


def test_sampling_90m_bucket_claims_three_arcsec():
    box = (10.5, 10.0, -75.5, -75.0)
    shape = (100, 100)                       # ~555 m cells -> 90 m bucket
    assert cop.bucket_for(*box, shape) == "90m"
    r = dem.dem_sampling("COP_AWS", box, shape)
    assert r["native_resolution_m"] == 90
    assert r["native_samples"] == [round(0.5 * 1200), round(0.5 * 1200)]


def test_sampling_over_tile_cap_claims_the_coarse_fallback():
    r = dem.dem_sampling("COP_AWS", HUGE, (100, 100))
    assert r["native_resolution_m"] == 460


# 2. diagnostics lists every source ----------------------------------------------------

def test_diagnostics_lists_copernicus_and_idee(client):
    body = client.get("/api/diagnostics").json()
    src = body["dem_sources"]
    from geo2stl.dem_registry import DEM_SOURCES
    assert set(src) == set(DEM_SOURCES)
    assert src["COP_AWS"]["available"] and src["COP_AWS"]["label"] == cop.LABEL
    for entry in src.values():
        assert "label" in entry and "available" in entry     # what MainHeader.vue reads


# 3. cache TTLs ------------------------------------------------------------------------

@pytest.mark.parametrize("ns", ["copernicus_aws", "idee_mdt", "shared_base"])
def test_dem_namespaces_have_a_ttl_and_are_pruned(ns, tmp_data_dir):
    from app.server.core.storage import cache as app_cache
    assert ns in geo_cache.NAMESPACE_TTL
    d = geo_cache.CACHE_ROOT / ns
    d.mkdir(parents=True)
    old, new = d / "aaaa.npy", d / "bbbb.npy"
    old.write_bytes(b"x")
    new.write_bytes(b"x")
    past = time.time() - geo_cache.NAMESPACE_TTL[ns] - 86400
    os.utime(old, (past, past))
    assert app_cache.prune_all_caches()[ns] == 1
    assert not old.exists() and new.exists()


# 4. _tile_exists: only 404 is sea -------------------------------------------------------

class _Resp:
    def __init__(self, code):
        self.status_code = code

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"{self.status_code}")


def _head(monkeypatch, codes):
    seq = list(codes)
    calls = []

    def head(url, timeout=None):
        calls.append(url)
        return _Resp(seq.pop(0))

    monkeypatch.setattr("geo2stl.net.head", head)
    cop._tile_exists.cache_clear()
    return calls


def test_tile_exists_404_is_sea_200_is_land(monkeypatch):
    _head(monkeypatch, [404, 200])
    assert cop._tile_exists(1, 1, "30m") is False
    assert cop._tile_exists(2, 2, "30m") is True
    cop._tile_exists.cache_clear()


@pytest.mark.parametrize("code", [403, 500, 503])
def test_tile_exists_other_statuses_raise(monkeypatch, code):
    import requests
    _head(monkeypatch, [code])
    with pytest.raises(requests.HTTPError):
        cop._tile_exists(3, 3, "30m")
    cop._tile_exists.cache_clear()


def test_a_503_is_not_cached_and_the_retry_reads_the_tile(monkeypatch, tmp_data_dir):
    import requests
    calls = _head(monkeypatch, [503, 200])
    monkeypatch.setattr(cop._geo_cache, "CACHE_ROOT", tmp_data_dir["cache_root"])
    monkeypatch.setattr(cop, "_read_block",
                        lambda la, lo, b, bounds, shape: np.full(shape, 7, np.float32))
    with pytest.raises(requests.HTTPError):
        cop.fetch_copernicus_aws(*BOX, 50)
    assert _files(tmp_data_dir["cache_root"], "copernicus_aws") == []
    grid = cop.fetch_copernicus_aws(*BOX, 50)
    assert (grid == 7).all() and len(calls) == 2
    cop._tile_exists.cache_clear()


# 5. tile cap: typed error, note, no disk write under the COP_AWS key ------------------------

def test_bucket_for_raises_the_typed_error():
    with pytest.raises(cop.TooManyTiles) as ei:
        cop.bucket_for(*HUGE, (1000, 1000))
    assert isinstance(ei.value, ValueError) and ei.value.max_tiles == cop.MAX_TILES


def test_only_the_tile_cap_falls_back(monkeypatch):
    def boom(*a, **k):
        raise ValueError("some other bug")
    monkeypatch.setattr(cop, "fetch_copernicus_aws", boom)
    with pytest.raises(ValueError, match="other bug"):
        dem._fetch_copernicus_aws(*BOX, 50)


def test_fallback_adds_a_note(monkeypatch):
    monkeypatch.setattr("geo2stl.tiles.get_tile_files", lambda: [])
    monkeypatch.setattr(dem, "fetch_opentopo_dem", lambda *a, **k: np.zeros((2, 2)))
    notes = []
    dem.fetch_layer_data("COP_AWS", *HUGE, 100, notes=notes)
    assert len(notes) == 1
    assert "needs" in notes[0] and "1,500" in notes[0] and "SRTM15+" in notes[0]
    assert dem.copernicus_fallback_note(*HUGE) is not None
    assert dem.copernicus_fallback_note(*BOX) is None


def test_shared_base_does_not_store_a_fallback_under_the_cop_key(fake, monkeypatch):
    monkeypatch.setattr("geo2stl.tiles.get_tile_files", lambda: [])
    monkeypatch.setattr(dem, "fetch_opentopo_dem",
                        lambda *a, **k: np.arange(100.0).reshape(10, 10))
    dem._SHARED_BASE_MEMO.clear()
    dem.shared_base_grid("COP_AWS", *HUGE, 100)
    assert _files(fake["cache_root"], "shared_base") == []
    # a box inside the cap is still stored (needs relief: a flat grid is never stored)
    monkeypatch.setattr(cop, "_read_block", lambda la, lo, b, bounds, shape:
                        np.arange(shape[0] * shape[1], dtype=np.float32).reshape(shape))
    dem.shared_base_grid("COP_AWS", *BOX, 100)
    assert any(n.endswith(".npz") for n in _files(fake["cache_root"], "shared_base"))
    dem._SHARED_BASE_MEMO.clear()


def test_route_reports_the_fallback(fake, monkeypatch, client):
    _route_on(monkeypatch)
    monkeypatch.setattr("geo2stl.tiles.get_tile_files", lambda: [])
    monkeypatch.setattr(dem, "fetch_opentopo_dem",
                        lambda n, s, e, w, demtype, api_key, dim: np.linspace(0, 100, 30 * 40).reshape(30, 40))
    dem._SHARED_BASE_MEMO.clear()
    r = client.get("/api/terrain/dem?" + _q(HUGE, dem_source="COP_AWS"))
    assert r.status_code == 200, r.text
    note = r.json()["source_note"]
    assert "Copernicus DEM" in note and "1,500" in note
    assert _files(fake["cache_root"], "dem") == []          # a noted DEM is not cached
    dem._SHARED_BASE_MEMO.clear()


# 6 and 7. failures that must not be cached --------------------------------------------------

def test_network_error_is_an_error_status_and_caches_nothing(fake, monkeypatch, client):
    _route_on(monkeypatch)

    def down(*a, **k):
        raise OSError("connection reset")
    monkeypatch.setattr(cop, "_read_block", down)
    dem._SHARED_BASE_MEMO.clear()
    r = client.get("/api/terrain/dem?" + _q(BOX, dem_source="COP_AWS"))
    assert r.status_code >= 400 and "error" in r.json()
    for ns in ("dem", "copernicus_aws", "shared_base"):
        assert _files(fake["cache_root"], ns) == [], ns
    dem._SHARED_BASE_MEMO.clear()


def test_all_ocean_box_warns_and_is_not_cached(fake, monkeypatch, client):
    _route_on(monkeypatch)
    fake["missing"].add((10, -76))
    dem._SHARED_BASE_MEMO.clear()
    r = client.get("/api/terrain/dem?" + _q(BOX, dem_source="COP_AWS"))
    assert r.status_code == 200
    body = r.json()
    assert body["dem_empty"] is True and body["dem_warning"]
    for ns in ("dem", "copernicus_aws", "shared_base"):
        assert _files(fake["cache_root"], ns) == [], ns
    dem._SHARED_BASE_MEMO.clear()


# 8. dem_source default and validation ---------------------------------------------------------

def test_unknown_dem_source_is_400(monkeypatch, client):
    _route_on(monkeypatch)
    r = client.get("/api/terrain/dem?" + _q(BOX, dem_source="NOPE"))
    assert r.status_code == 400 and "dem_source" in r.json()["error"]


def test_omitted_dem_source_uses_the_default(monkeypatch, client):
    import app.server.routers._terrain.dem as route
    from geo2stl import opentopo
    _route_on(monkeypatch)
    seen = []

    def fake_fetch(bbox, dim, source, *a, **k):
        seen.append(source)
        return np.linspace(0, 50, 60 * 60).reshape(60, 60)
    monkeypatch.setattr(route, "_fetch_dem", fake_fetch)
    for key, expected in ((None, "COP_AWS"), ("k", "SRTMGL1")):
        monkeypatch.setattr(opentopo, "get_api_key", lambda key=key: key)
        client.get("/api/terrain/dem?" + _q(BOX))
        assert seen[-1] == expected


def test_valid_source_set_matches_the_session_and_the_export_default():
    from app.server.core.dem.dem_cache import default_source, normalize_dem_settings
    from app.session._terrain_session._constants import default_settings, valid_dem_sources
    from geo2stl.dem_registry import DEM_SOURCES
    assert set(DEM_SOURCES) == set(valid_dem_sources())
    with mock.patch("geo2stl.opentopo.get_api_key", return_value=None):
        assert default_settings()["dem"]["dem_source"] == dem.default_dem_source(False)
        assert normalize_dem_settings({})["dem_source"] == default_source()


# 9. degenerate box -------------------------------------------------------------------------------

def test_degenerate_box_in_the_local_failure_branch_is_a_clear_error(monkeypatch):
    def nope(*a, **k):
        raise RuntimeError("no tiles")
    monkeypatch.setattr(dem, "fetch_local_dem", nope)
    with pytest.raises(ValueError, match="Degenerate"):
        dem.fetch_dem((10.0, 10.0, 5.0, 4.0), 100, source="local")
    with pytest.raises(ValueError, match="Degenerate"):
        dem.fetch_dem((10.0, 9.0, 5.0, 5.0), 100, source="local")


# 10. antimeridian regions ---------------------------------------------------------------------------

def test_region_create_and_update_reject_east_not_above_west(client):
    body = {"name": "Fiji", "north": -16.0, "south": -17.0, "east": -179.5, "west": 179.5}
    r = client.post("/api/regions", json=body)
    assert r.status_code == 422 and "east must be greater than west" in r.text
    r = client.put("/api/regions/TestRegion", json={**body, "name": "TestRegion"})
    assert r.status_code == 422
    ok = {**body, "east": 180.0, "west": 179.5}
    assert client.post("/api/regions", json=ok).status_code == 201
    assert client.get("/api/regions").status_code == 200


# 11. assumptions ---------------------------------------------------------------------------------------

def _cell_m(N, S, E, W, shape):
    lat_m = abs(N - S) * cop.M_PER_DEG_LAT / shape[0]
    import math
    lon_m = abs(E - W) * cop.M_PER_DEG_LAT * math.cos(math.radians((N + S) / 2)) / shape[1]
    return max(lat_m, lon_m)


def test_bucket_switches_exactly_at_90_m(monkeypatch):
    box, shape = (10.5, 10.0, -75.5, -76.0), (1000, 1000)
    cell = _cell_m(*box, shape)
    monkeypatch.setattr(cop, "COARSE_CELL_M", cell)
    assert cop.bucket_for(*box, shape) == "90m"           # >= : exactly 90 m is coarse
    monkeypatch.setattr(cop, "COARSE_CELL_M", cell + 1e-6)
    assert cop.bucket_for(*box, shape) == "30m"
    monkeypatch.undo()
    assert cop.COARSE_CELL_M == 90.0


def test_bucket_switches_exactly_at_the_area_cap(monkeypatch):
    cap = cop.OPENTOPO_DATASETS["COP30"]["max_area_km2"]
    box, shape = (10.5, 10.0, -75.5, -76.0), (1000, 1000)
    monkeypatch.setattr(cop, "bbox_area_km2", lambda *a: cap)
    assert cop.bucket_for(*box, shape) == "30m"           # at the cap: still 30 m
    monkeypatch.setattr(cop, "bbox_area_km2", lambda *a: cap + 1)
    assert cop.bucket_for(*box, shape) == "90m"


def test_longitude_cells_shrink_with_latitude_at_60_to_70():
    # 150 m of longitude per cell on the equator is under 90 m at 65 N (cos 65 = 0.42)
    cols, rows = 100, 1000
    span = 150.0 * cols / cop.M_PER_DEG_LAT
    box = (65.5, 65.0, 10.0 + span, 10.0)
    assert cop.bucket_for(*box, (rows, cols)) == "30m"
    assert cop.bucket_for(0.5, 0.0, 10.0 + span, 10.0, (rows, cols)) == "90m"
    for lat in (60.0, 70.0):
        assert cop.bucket_for(lat + 0.5, lat, 10.0 + span, 10.0, (rows, cols)) == "30m"


@pytest.mark.parametrize("box", [(-34.0, -35.0, 151.0, 150.0), (1.0, -1.0, 1.0, -1.0),
                                 (0.5, -0.5, 0.0, -1.0)])
def test_integer_degree_edges_stitch_without_gaps_or_duplicates(fake, box):
    N, S, E, W = box
    grid = cop.fetch_copernicus_aws(N, S, E, W, 80)
    reads = fake["reads"]
    tiles = [(r[0], r[1]) for r in reads]
    assert len(tiles) == len(set(tiles)) == len(cop.tiles_for_bbox(N, S, E, W))
    assert all(r[4][0] > 0 and r[4][1] > 0 for r in reads)
    assert sum(r[4][0] * r[4][1] for r in reads) == grid.shape[0] * grid.shape[1]
    assert (grid != 0).all()                               # every pixel came from a tile


def test_corrupt_cache_entry_is_refetched(fake):
    a = cop.fetch_copernicus_aws(*BOX, 60)
    assert len(fake["reads"]) == 1
    (entry,) = (fake["cache_root"] / "copernicus_aws").glob("*.npy")
    entry.write_bytes(b"not an npy file")
    b = cop.fetch_copernicus_aws(*BOX, 60)
    assert len(fake["reads"]) == 2
    np.testing.assert_array_equal(a, b)
    assert np.load(entry).shape == b.shape                 # rewritten, readable again


def test_dem_setting_defaults_and_cache_key_are_pinned():
    """F-DEFAULTS: DEM_SETTING_DEFAULTS is built from app/defaults.py; changing a value
    orphans every cached DEM, so the values and two known keys are pinned."""
    from app.server.core.dem.dem_cache import DEM_SETTING_DEFAULTS, dem_cache_key
    assert DEM_SETTING_DEFAULTS == {
        "dim": 600, "dem_source": "COP_AWS", "depth_scale": 0.5, "water_scale": 0.05,
        "subtract_water": True, "maintain_dimensions": False, "show_sat": False}
    assert dem_cache_key(1, 0, 1, 0, {"dem_source": "COP_AWS"}) == \
        "51385e8d6b552a47df1cfca0395e1e1b"
    assert dem_cache_key(41.5, 41.3, 2.3, 2.1, {
        "dem_source": "SRTMGL1", "dim": 800, "projection": "cosine", "depth_scale": 0.7,
        "subtract_water": False}) == "094f9f08741ecb71af882a2a747bb60d"
