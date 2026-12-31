"""F-ERRORS step 6c: the city and terrain routes let a domain error answer with its own status.

Before, a broad ``except Exception`` turned every fault into a 500 with a generic message; a
``Map2stlError`` now keeps its ``http_status`` and ``code``. An optional satellite overlay that fails
is reported in ``source_note`` instead of only in the log.
"""

from __future__ import annotations

import numpy as np
import pytest

import app.server.routers._terrain.dem as dem_route
import app.server.routers._terrain.hydrology as hydro_route
import app.server.routers._terrain.layers as layers_route
import app.server.routers._terrain.vector as vector_route
import app.server.routers.cities as cities_route
from geo2stl.errors import UnavailableError, UpstreamError

BOX = {"north": 46.5, "south": 46.0, "east": 7.5, "west": 7.0}
SMALL = {"north": 46.01, "south": 46.0, "east": 7.01, "west": 7.0}   # city fetches are limited to 15 km


def _raises(exc):
    def f(*a, **k):
        raise exc
    return f


def _async_raises(exc):
    async def f(*a, **k):
        raise exc
    return f


def _check(r, status, code, message):
    assert r.status_code == status, r.text
    body = r.json()
    assert (body["error"], body["detail"], body["code"]) == (message, message, code)


class _Down(UnavailableError):
    pass


class _Remote(UpstreamError):
    pass


def test_city_fetch_domain_error_keeps_its_status(client, monkeypatch):
    monkeypatch.setattr(cities_route, "get_city_layers", _raises(_Remote("overpass is down")))
    r = client.post("/api/cities", json={**SMALL, "layers": ["buildings"]})
    _check(r, 502, "_Remote", "overpass is down")


def test_city_fetch_unforeseen_error_is_still_500_with_the_message(client, monkeypatch):
    monkeypatch.setattr(cities_route, "get_city_layers", _raises(RuntimeError("odd")))
    r = client.post("/api/cities", json={**SMALL, "layers": ["buildings"]})
    assert r.status_code == 500 and "odd" in r.json()["error"]


def test_height_reports_narrowed_to_file_errors(client, monkeypatch):
    monkeypatch.setattr(cities_route, "find_reports", _raises(OSError("unreadable")))
    r = client.get("/api/cities/height-reports", params=BOX)
    assert r.status_code == 500 and "unreadable" in r.json()["error"]
    monkeypatch.setattr(cities_route, "find_reports", _raises(TypeError("bug")))
    with pytest.raises(TypeError):
        client.get("/api/cities/height-reports", params=BOX)


def test_dem_domain_error_keeps_its_status(client, monkeypatch):
    monkeypatch.setattr(dem_route, "TEST_MODE", False)
    monkeypatch.setattr(dem_route, "read_array_cache", lambda *a, **k: None)
    monkeypatch.setattr(dem_route, "_fetch_dem", _raises(_Down("no network")))
    r = client.get("/api/terrain/dem", params={**BOX, "dim": 40, "dem_source": "SRTMGL1"})
    _check(r, 503, "_Down", "no network")


def test_dem_satellite_overlay_failure_is_reported(client, monkeypatch):
    monkeypatch.setattr(dem_route, "TEST_MODE", False)
    monkeypatch.setattr(dem_route, "read_array_cache", lambda *a, **k: None)
    monkeypatch.setattr(dem_route, "write_array_cache", lambda *a, **k: None)
    relief = np.linspace(0, 100, 40 * 40, dtype=np.float32).reshape(40, 40)
    monkeypatch.setattr(dem_route, "_fetch_dem", lambda *a, **k: relief)
    monkeypatch.setattr(dem_route, "_fetch_sat_overlay", _raises(RuntimeError("earth engine quota")))
    r = client.get("/api/terrain/dem", params={**BOX, "dim": 40, "projection": "none", "show_sat": "true",
                                                "dem_source": "SRTMGL1"})
    assert r.status_code == 200
    body = r.json()
    assert body["sat_available"] is False
    assert "earth engine quota" in body["source_note"]


def test_water_mask_and_esa_domain_errors_keep_their_status(client, monkeypatch):
    monkeypatch.setattr(layers_route, "TEST_MODE", False)
    monkeypatch.setattr(layers_route, "read_array_cache", lambda *a, **k: None)
    monkeypatch.setattr(layers_route, "_fetch_water_mask", _raises(_Down("no earth engine")))
    monkeypatch.setattr(layers_route, "_fetch_water_mask_images", _raises(_Down("no earth engine")))
    for path in ("water-mask", "esa-land-cover"):
        r = client.get(f"/api/terrain/{path}", params={**BOX, "dim": 40})
        _check(r, 503, "_Down", "no earth engine")


def test_hydrology_domain_error_keeps_its_status(client, monkeypatch):
    monkeypatch.setattr(hydro_route, "TEST_MODE", False)
    monkeypatch.setattr(hydro_route, "dedupe", _async_raises(_Down("hydrorivers archive missing")))
    r = client.get("/api/terrain/hydrology", params={**BOX, "dim": 40, "source": "hydrorivers"})
    _check(r, 503, "_Down", "hydrorivers archive missing")


def test_trails_domain_error_keeps_its_status(client, monkeypatch):
    monkeypatch.setattr(vector_route, "TEST_MODE", False)
    monkeypatch.setattr(vector_route, "read_array_cache", lambda *a, **k: None)
    monkeypatch.setattr(vector_route, "dedupe", _async_raises(_Remote("overpass is down")))
    r = client.get("/api/terrain/trails", params={**BOX, "dim": 40})
    _check(r, 502, "_Remote", "overpass is down")


def test_geocode_search_narrowed(client, monkeypatch):
    import app.server.routers.geocode as geo
    monkeypatch.setattr(geo._geocode, "search_places", _raises(OSError("dns")))
    r = client.get("/api/geocode", params={"q": "x"})
    assert r.status_code == 502 and "dns" in r.json()["error"]
    monkeypatch.setattr(geo._geocode, "search_places", _raises(KeyError("bug")))
    with pytest.raises(KeyError):
        client.get("/api/geocode", params={"q": "x"})
