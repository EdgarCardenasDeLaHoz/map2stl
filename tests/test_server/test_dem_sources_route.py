"""``/api/terrain/sources``, ``/api/diagnostics`` and the session's valid-id set all read
``DEM_SOURCES`` (F-DEMSOURCES 4): a source registered in a test shows up in each."""

from __future__ import annotations

import numpy as np
import pytest

from geo2stl import dem
from geo2stl.dem_adapters.base import BaseDemSource
from geo2stl.dem_registry import DEM_SOURCES, register_dem_source

ROW_KEYS = {"id", "label", "provider", "resolution_m", "native_resolution_m",
            "requires_api_key", "available", "note"}


class _TestSource(BaseDemSource):
    id = "TEST_DEM"
    label = "Test DEM"
    provider = "test"
    resolution_m = 12
    arcsec = 0.4
    note = "for tests"

    def fetch(self, bbox, dim, *, api_key=None, notes=None):
        return np.full((dim, dim), 7.0)


@pytest.fixture
def test_source():
    src = register_dem_source(_TestSource())
    yield src
    DEM_SOURCES.pop(src.id, None)


def test_sources_route_has_one_row_per_registered_source(client):
    body = client.get("/api/terrain/sources").json()
    assert [s["id"] for s in body["sources"]] == list(DEM_SOURCES)
    for row in body["sources"]:
        assert ROW_KEYS <= set(row)
    by_id = {s["id"]: s for s in body["sources"]}
    assert by_id["IDEE_MDT"]["coverage"] and "coverage" not in by_id["COP_AWS"]
    assert by_id["SRTMGL1"]["requires_api_key"] is True
    assert "default_source" in body


def test_a_registered_source_appears_everywhere_and_is_fetched(client, test_source):
    from app.session._terrain_session._constants import valid_dem_sources
    rows = {s["id"]: s for s in client.get("/api/terrain/sources").json()["sources"]}
    assert rows["TEST_DEM"]["label"] == "Test DEM" and rows["TEST_DEM"]["native_resolution_m"] == 12
    assert "TEST_DEM" in client.get("/api/diagnostics").json()["dem_sources"]
    assert "TEST_DEM" in valid_dem_sources()
    grid = dem.fetch_dem((1.0, 0.0, 1.0, 0.0), 5, "TEST_DEM")
    assert float(np.mean(grid)) == 7.0


def test_unknown_dem_source_is_a_400(client):
    r = client.get("/api/terrain/dem", params={
        "north": 1.0, "south": 0.0, "east": 1.0, "west": 0.0, "dim": 50,
        "dem_source": "REMOVED_DEM"})
    assert r.status_code == 400 and "REMOVED_DEM" in r.text
