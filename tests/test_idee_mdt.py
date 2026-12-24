"""IDEE MDT DEM source (geo2stl.idee_mdt): coverage choice, smoothing, routing. No network."""
import io

import numpy as np
import pytest

from geo2stl import dem, idee_mdt, usgs_3dep

GRANADA = (37.1873, 37.1693, -3.578, -3.6093)


def _geotiff(arr: np.ndarray, north, south, east, west) -> bytes:
    import rasterio
    from affine import Affine

    buf = io.BytesIO()
    with rasterio.open(buf, "w", driver="GTiff", height=arr.shape[0], width=arr.shape[1],
                       count=1, dtype="int16", crs="EPSG:4326",
                       transform=Affine((east - west) / arr.shape[1], 0, west,
                                         0, -(north - south) / arr.shape[0], north)) as ds:
        ds.write(arr.astype(np.int16), 1)
    return buf.getvalue()


@pytest.fixture
def borders(monkeypatch):
    """Country land shares per box without Natural Earth: Granada all Spain, Iberia with
    Portugal, Gibraltar with the Rock, Philadelphia the USA."""
    from geo2stl import borders as b

    def shares(n, s, e, w):
        if w < -9.0 and e > 0:
            return {"ESP": 0.34, "PRT": 0.06, "FRA": 0.06}
        if -5.7 < w < -5.1:
            return {"ESP": 0.33, "MAR": 0.31, "GIB": 0.003}
        if -76 < w < -74:
            return {"USA": 0.93}
        return {"ESP": 1.0}

    monkeypatch.setattr(b, "land_share_by_country", shares)
    # Relief: Sierra Nevada's tall range, otherwise a 200 m town.
    monkeypatch.setattr(idee_mdt, "relief_m",
                        lambda n, s, e, w: 2221.0 if e - w > 0.5 else 200.0)
    monkeypatch.setattr(usgs_3dep, "relief_m", lambda n, s, e, w: 40.0)


@pytest.fixture
def fake_wcs(tmp_path, monkeypatch):
    """Serve a gentle north-south ramp, rounded to whole metres, as the WCS would."""
    calls = []
    monkeypatch.setattr(idee_mdt, "CACHE_PATH", tmp_path)

    def request(cov, north, south, east, west):
        calls.append(cov)
        rows, cols = 400, 695
        ramp = np.linspace(700.0, 712.0, rows)[:, None] * np.ones((1, cols))
        return _geotiff(np.round(ramp), north, south, east, west)

    monkeypatch.setattr(idee_mdt, "_request", request)
    return calls


def test_covers_spain_only():
    assert idee_mdt.covers(*GRANADA)
    assert idee_mdt.covers(28.5, 28.4, -16.2, -16.3)          # Tenerife
    assert not idee_mdt.covers(43.62, 43.58, 1.46 + 3.5, 1.42 + 3.5)   # beyond 4.4 E
    assert not idee_mdt.covers(48.9, 48.8, 2.4, 2.3)           # Paris


def test_coverage_picks_finest_that_fits_the_server_cap():
    assert idee_mdt.coverage_for(*GRANADA)[0] == "Elevacion4258_5"
    assert idee_mdt.coverage_for(37.3, 37.05, -3.5, -3.75)[0] == "Elevacion4258_25"   # 0.25 deg
    assert idee_mdt.coverage_for(38.5, 37.0, -2.0, -4.0)[0] == "Elevacion4258_200"    # 2 deg
    for cov, step in idee_mdt.COVERAGES[:2]:
        span = (idee_mdt.MAX_PX - 2) * step
        assert idee_mdt.coverage_for(37 + span, 37, -3, -3 - span)[0] == cov


def test_dequantise_removes_terraces_and_keeps_half_metre():
    true = np.linspace(700.0, 712.0, 300)[:, None] * np.ones((1, 50))
    q = np.round(true)
    z = idee_mdt.dequantise(q)
    assert np.all(np.abs(z - q) <= 0.5 + 1e-5)
    # Terraces gone: the published steps are 0 or 1 m, the smoothed ones near uniform.
    steps_q = np.diff(q[:, 25])
    steps_z = np.diff(z[20:-20, 25])
    assert steps_q.max() == 1.0 and (steps_q == 0).mean() > 0.9
    assert steps_z.max() < 0.25 and steps_z.min() > 0.0
    assert np.abs(z - true).max() < np.abs(q - true).max()


def test_dequantise_keeps_a_cliff():
    q = np.zeros((40, 40), np.float32)
    q[:, 20:] = 30.0
    z = idee_mdt.dequantise(q)
    assert z[:, 19].max() <= 0.5 and z[:, 20].min() >= 29.5


def test_fetch_routes_through_fetch_dem_and_caches(fake_wcs, monkeypatch):
    monkeypatch.setattr(dem, "apply_water_and_depth", lambda raw, *a, **k: (raw, None))
    im = dem.fetch_dem(GRANADA, 300, source="IDEE_MDT", subtract_water=False)
    assert max(im.shape) == 300
    assert 699.0 < np.nanmin(im) and np.nanmax(im) < 713.0
    assert np.isfinite(im).all()
    im2 = dem.fetch_layer_data("IDEE_MDT", *GRANADA, 500)
    assert max(im2.shape) == 500
    assert fake_wcs == ["Elevacion4258_5"]          # second read from the disk cache


def test_outside_spain_is_refused(fake_wcs):
    with pytest.raises(idee_mdt.OutsideCoverage, match="Spain only"):
        idee_mdt.fetch_idee_mdt(48.9, 48.8, 2.4, 2.3, 200)
    assert fake_wcs == []


def test_all_zero_box_is_refused(tmp_path, monkeypatch):
    """Lisbon: inside the rough extent, but the survey answers 0 everywhere."""
    monkeypatch.setattr(idee_mdt, "CACHE_PATH", tmp_path)
    monkeypatch.setattr(idee_mdt, "_request",
                        lambda cov, n, s, e, w: _geotiff(np.zeros((40, 60)), n, s, e, w))
    with pytest.raises(idee_mdt.OutsideCoverage, match="no ground here"):
        idee_mdt.fetch_idee_mdt(38.72, 38.70, -9.13, -9.16, 100)


def test_source_tables():
    info = dem.DEM_SOURCE_INFO["IDEE_MDT"]
    assert info["native_resolution_m"] == 5
    s = dem.dem_sampling("IDEE_MDT", GRANADA, (400, 695))
    assert 350 < s["native_samples"][0] < 450


def test_sampling_reports_the_coverage_actually_fetched():
    """A 74 km box comes from the 25 m coverage, so it has 25 m samples, not 5 m ones."""
    sierra = (37.25, 36.92, -2.85, -3.68)
    s = dem.dem_sampling("IDEE_MDT", sierra, (301, 600))
    assert s["native_resolution_m"] == 25
    assert 3500 < s["native_samples"][1] < 3800


def test_sources_endpoint_lists_it(client):
    r = client.get("/api/terrain/sources")
    src = {s["id"]: s for s in r.json()["sources"]}
    assert src["IDEE_MDT"]["available"] and not src["IDEE_MDT"]["requires_api_key"]
    assert "Spain" in src["IDEE_MDT"]["note"]



def test_dem_response_suggests_the_spain_source(client, fake_wcs, borders):
    """A global source over Spain names the finer lidar ground model; outside Spain, or once
    chosen, it does not."""
    spain = "north=37.1873&south=37.1693&east=-3.578&west=-3.6093&dim=300"
    usa = "north=40.05&south=40.0&east=-75.0&west=-75.05&dim=300"
    res = client.get(f"/api/terrain/dem?{spain}&dem_source=SRTMGL1").json()["source_resolution"]
    assert res["finer_source"]["id"] == "IDEE_MDT"
    res = client.get(f"/api/terrain/dem?{usa}&dem_source=SRTMGL1").json()["source_resolution"]
    assert res["finer_source"]["id"] == "USGS_3DEP"                      # its own model
    paris = "north=48.9&south=48.8&east=2.4&west=2.3&dim=300"
    res = client.get(f"/api/terrain/dem?{paris}&dem_source=SRTMGL1").json()["source_resolution"]
    assert "finer_source" not in res
    body = client.get(f"/api/terrain/dem?{spain}&dem_source=IDEE_MDT").json()
    assert body["source_resolution"]["native_resolution_m"] == 5
    assert "finer_source" not in body["source_resolution"]


IBERIA = (44.0, 36.0, 3.5, -9.6)
GIBRALTAR = (36.3, 35.9, -5.2, -5.6)
PHILADELPHIA = (40.05, 40.0, -75.0, -75.05)


def test_default_is_the_best_source_covering_the_box(borders):
    assert dem.default_dem_source(True, False, bbox=GRANADA) == "IDEE_MDT"
    assert dem.default_dem_source(False, False, bbox=GRANADA) == "IDEE_MDT"   # needs no key
    assert dem.default_dem_source(True, False, bbox=dict(zip(("north", "south", "east", "west"),
                                                               GRANADA, strict=True))) == "IDEE_MDT"
    # Portugal, the Rock or another country's land in the box: the model reads 0 m there.
    assert dem.default_dem_source(True, False, bbox=IBERIA) == "SRTMGL1"
    assert dem.default_dem_source(True, False, bbox=GIBRALTAR) == "SRTMGL1"
    assert dem.default_dem_source(True, False, bbox=PHILADELPHIA) == "USGS_3DEP"   # its own model
    assert dem.default_dem_source(True, False) == "SRTMGL1"                     # no box
    assert dem.default_dem_source(False, False, bbox=(-30.0, -30.1, 150.1, 150.0)) == "local"


def test_default_stays_global_without_borders(monkeypatch):
    from geo2stl import borders as b

    def broken(*a):
        raise OSError("offline")
    monkeypatch.setattr(b, "land_share_by_country", broken)
    assert dem.default_dem_source(True, False, bbox=GRANADA) == "SRTMGL1"


def test_settings_default_takes_the_region_box(client, borders, monkeypatch):
    from geo2stl import opentopo
    monkeypatch.setattr(opentopo, "get_api_key", lambda: "k")
    q = "north=37.1873&south=37.1693&east=-3.578&west=-3.6093"
    assert client.get(f"/api/settings/default?{q}").json()["settings"]["dem"]["dem_source"] == "IDEE_MDT"
    q = "north=44.0&south=36.0&east=3.5&west=-9.6"
    assert client.get(f"/api/settings/default?{q}").json()["settings"]["dem"]["dem_source"] == "SRTMGL1"
    assert client.get("/api/settings/default").json()["settings"]["dem"]["dem_source"] == "SRTMGL1"


SIERRA_NEVADA = (37.25, 36.9167, -2.75, -3.5833)     # 74 x 37 km


def test_finer_ground_only_where_it_shows_in_the_print(borders):
    """9 m of global error is 0.12 mm on a 30 mm print of Sierra Nevada's 2221 m: under a layer."""
    assert dem.default_dem_source(True, False, bbox=SIERRA_NEVADA) == "SRTMGL1"
    assert dem.default_dem_source(True, False, bbox=SIERRA_NEVADA, model_height_mm=80) == "IDEE_MDT"
    assert dem.default_dem_source(True, False, bbox=GRANADA) == "IDEE_MDT"      # 1.35 mm
    assert dem.default_dem_source(True, False, bbox=GRANADA, model_height_mm=3) == "SRTMGL1"


def test_unknown_relief_keeps_the_regional_model(borders, monkeypatch):
    def offline(*a):
        raise RuntimeError("offline")
    monkeypatch.setattr(idee_mdt, "relief_m", offline)
    assert dem.default_dem_source(True, False, bbox=SIERRA_NEVADA) == "IDEE_MDT"


def test_relief_from_a_coarse_coverage(fake_wcs):
    """A 3 km box needs ~100 cells: the 25 m coverage, not the 5 m one."""
    r = idee_mdt.relief_m(*GRANADA)
    assert r > 0
    assert fake_wcs[-1] == "Elevacion4258_25"


def test_settings_default_takes_the_print_height(client, borders, monkeypatch):
    from geo2stl import opentopo
    monkeypatch.setattr(opentopo, "get_api_key", lambda: "k")
    q = "north=37.25&south=36.9167&east=-2.75&west=-3.5833"
    get = lambda extra="": client.get(f"/api/settings/default?{q}{extra}").json()["settings"]["dem"]["dem_source"]  # noqa: E731
    assert get() == "SRTMGL1"
    assert get("&model_height=80") == "IDEE_MDT"
