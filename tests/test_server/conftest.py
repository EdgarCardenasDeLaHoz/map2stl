"""Server tests never reach the network: the background fetches a route can start are stubbed here.

A route that builds a city or starts a registration runs fetches in threads that can outlive the
test (roof imagery tiles, the Natural Earth country polygons, plate terrain). A test that wants one
of them patches it itself; the default is no fetch.
"""

import pytest


@pytest.fixture(autouse=True)
def _no_background_fetches(monkeypatch):
    from city2stl import roof_tiles
    from geo2stl import borders

    monkeypatch.setattr(roof_tiles, "prefetch_bbox", lambda *a, **k: 0)
    monkeypatch.setattr(roof_tiles, "crop_for_ring", lambda *a, **k: None)   # no tile: the model declines
    monkeypatch.setattr(borders, "country_polygons", lambda *a, **k: _no_countries())


def _no_countries():
    import geopandas as gpd  # lazy: heavy, only the tests that reach the borders call this

    return gpd.GeoDataFrame({"ADM0_A3": []}, geometry=[], crs="EPSG:4326")
