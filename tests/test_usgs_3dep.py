"""USGS 3DEP DEM source (geo2stl.usgs_3dep): request size, warping, coverage, routing. No network."""
import io

import numpy as np
import pytest

from geo2stl import dem, usgs_3dep

PHILADELPHIA = (40.05, 40.0, -75.0, -75.05)          # ~4.3 x 5.6 km
SNOWBIRD = (40.60, 40.55, -111.62, -111.68)
VANCOUVER = (49.30, 49.20, -123.0, -123.2)           # Canada, inside the rough extent's longitude


def _geotiff(arr, north, south, east, west) -> bytes:
    import rasterio
    from affine import Affine

    buf = io.BytesIO()
    with rasterio.open(buf, "w", driver="GTiff", height=arr.shape[0], width=arr.shape[1], count=1,
                       dtype="float32", crs="EPSG:4326",
                       transform=Affine((east - west) / arr.shape[1], 0, west,
                                         0, -(north - south) / arr.shape[0], north)) as ds:
        ds.write(arr.astype(np.float32), 1)
    return buf.getvalue()


@pytest.fixture
def fake_server(tmp_path, monkeypatch):
    """Heights = 1000 m + 1 m per 0.001 deg of latitude north of 40. Like the real server, the
    answer's box is widened to the image's aspect, so a module that skips the warp is off."""
    calls = []
    monkeypatch.setattr(usgs_3dep, "CACHE_PATH", tmp_path)

    def request(n, s, e, w, cols, rows):
        calls.append((cols, rows))
        pad = 0.2 * (n - s)                                  # widened north and south
        n2, s2 = n + pad, s - pad
        lat = np.linspace(n2, s2, rows)[:, None] * np.ones((1, cols))
        return _geotiff(1000.0 + (lat - 40.0) * 1000.0, n2, s2, e, w)

    monkeypatch.setattr(usgs_3dep, "_request", request)
    return calls


@pytest.fixture
def usa(monkeypatch):
    from geo2stl import borders as b
    monkeypatch.setattr(b, "land_share_by_country",
                        lambda n, s, e, w: {"CAN": 0.6, "USA": 0.3} if n > 49.1 else {"USA": 1.0})


def test_covers_the_usa_only():
    assert usgs_3dep.covers(*PHILADELPHIA)
    assert usgs_3dep.covers(*SNOWBIRD)
    assert usgs_3dep.covers(21.32, 21.28, -157.8, -157.85)        # Honolulu
    assert not usgs_3dep.covers(48.9, 48.8, 2.4, 2.3)             # Paris
    assert not usgs_3dep.covers(52.05, 52.0, -100.0, -100.05)     # Canadian prairie


def test_whole_box_excludes_neighbours(usa):
    assert usgs_3dep.covers_whole_box(*PHILADELPHIA)
    assert not usgs_3dep.covers_whole_box(*VANCOUVER)             # Canada gets fill heights


def test_request_keeps_the_box_aspect_and_the_cap():
    cols, rows = usgs_3dep._size(*PHILADELPHIA, cell_m=5.0)
    assert cols / rows == pytest.approx(1.0, rel=0.01)           # 0.05 x 0.05 deg
    assert 1050 < rows < 1150                                     # 5.5 km / 5 m (the taller side)
    cols, rows = usgs_3dep._size(45.0, 40.0, -70.0, -80.0, cell_m=1.0)
    assert max(cols, rows) == usgs_3dep.MAX_PX
    assert cols / rows == pytest.approx(2.0, rel=0.01)


def test_fetch_warps_onto_the_exact_box(fake_server):
    z = usgs_3dep.fetch_usgs_3dep(*PHILADELPHIA, dim=200)
    assert max(z.shape) == 200
    assert z[0].mean() == pytest.approx(1050.0, abs=0.5)          # north edge 40.05
    assert z[-1].mean() == pytest.approx(1000.0, abs=0.5)         # south edge 40.0
    cols, rows = fake_server[-1]
    assert max(cols, rows) >= 2 * 200                             # half-pixel cells


def test_fetch_is_cached(fake_server):
    usgs_3dep.fetch_usgs_3dep(*PHILADELPHIA, dim=100)
    usgs_3dep.fetch_usgs_3dep(*PHILADELPHIA, dim=100)
    assert len(fake_server) == 1


def test_outside_the_usa_is_refused(fake_server):
    with pytest.raises(usgs_3dep.OutsideCoverage):
        usgs_3dep.fetch_usgs_3dep(48.9, 48.8, 2.4, 2.3, dim=50)


def test_relief(fake_server):
    assert usgs_3dep.relief_m(*PHILADELPHIA) == pytest.approx(48.0, abs=2)   # 96 % of 50 m


def test_routed_through_fetch_dem(fake_server):
    z = dem.fetch_dem(PHILADELPHIA, 120, source="USGS_3DEP")
    assert np.nanmax(z) > 1000


def test_default_for_us_regions(usa, monkeypatch):
    monkeypatch.setattr(usgs_3dep, "relief_m", lambda *a: 50.0)
    assert dem.default_dem_source(True, False, bbox=PHILADELPHIA) == "USGS_3DEP"
    assert dem.default_dem_source(True, False, bbox=VANCOUVER) == "SRTMGL1"
    monkeypatch.setattr(usgs_3dep, "relief_m", lambda *a: 1500.0)   # 0.18 mm at 30 mm: no
    assert dem.default_dem_source(True, False, bbox=SNOWBIRD) == "SRTMGL1"
    assert dem.default_dem_source(True, False, bbox=SNOWBIRD, model_height_mm=60) == "USGS_3DEP"


def test_listed_as_a_source(client):
    ids = {s["id"]: s for s in client.get("/api/terrain/sources").json()["sources"]}
    assert ids["USGS_3DEP"]["available"] and not ids["USGS_3DEP"]["requires_api_key"]
    assert ids["USGS_3DEP"]["provider"] == "USGS"
    assert "IDEE_MDT" in ids
