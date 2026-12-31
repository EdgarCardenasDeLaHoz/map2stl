"""F-ERRORS step 8: geo2stl failures that used to read as data now raise."""
import pytest

from geo2stl import hydrology, tiles, trails
from geo2stl.errors import UnavailableError, UpstreamError

LINE = {"type": "FeatureCollection", "features": [
    {"type": "Feature", "properties": {},
     "geometry": {"type": "LineString", "coordinates": [[0.1, 0.1], [0.9, 0.9]]}}]}
BBOX = (0.0, 0.0, 1.0, 1.0)


def _boom(*a, **k):
    raise RuntimeError("burn failed")


def test_natural_earth_fetch_failure_is_upstream_error(monkeypatch):
    monkeypatch.setattr(hydrology.net, "get", _boom)
    with pytest.raises(UpstreamError, match="Natural Earth rivers fetch failed"):
        hydrology.fetch_natural_earth_rivers()


def test_river_rasterization_failure_raises(monkeypatch):
    monkeypatch.setattr(hydrology, "burn_polygons", _boom)
    with pytest.raises(RuntimeError, match="burn failed"):
        hydrology.rasterize_rivers_with_buffering(LINE, BBOX, 8)


def test_hydrology_fetch_failure_is_not_no_rivers(monkeypatch):
    class Layer:
        def fetch_and_rasterize(self, *a, **k):
            raise UpstreamError("down")
    monkeypatch.setattr(hydrology, "HYDROLOGY_LAYER", Layer())
    with pytest.raises(UpstreamError):
        hydrology.fetch_and_rasterize_hydrology(1, 0, 1, 0, 8, 10, -5.0, water_surface=False)


def test_hydrorivers_rasterization_failure_raises(monkeypatch):
    import geopandas as gpd
    from shapely.geometry import LineString
    gdf = gpd.GeoDataFrame({"ORD_STRA": [5]}, geometry=[LineString([(0.1, 0.1), (0.9, 0.9)])],
                           crs="EPSG:4326")
    monkeypatch.setattr(hydrology, "_burn_orders", _boom)
    with pytest.raises(RuntimeError, match="burn failed"):
        hydrology.rasterize_hydrorivers_orders(gdf, 1.0, 0.0, 1.0, 0.0, 8)


def test_trail_rasterization_failure_raises(monkeypatch):
    monkeypatch.setattr(trails, "burn_polygons", _boom)
    with pytest.raises(RuntimeError, match="burn failed"):
        trails.rasterize_trails(LINE, BBOX, 8)


def test_usfs_outage_is_trails_upstream_error(monkeypatch):
    monkeypatch.setattr(trails.net, "get", _boom)
    with pytest.raises(trails.TrailsUpstreamError, match="USFS"):
        trails.UsfsTrailsLayer().fetch(45.0, 44.9, -110.0, -110.1)


def test_usfs_error_body_is_trails_upstream_error(monkeypatch):
    class Resp:
        def raise_for_status(self): pass
        def json(self): return {"error": {"code": 500}}
    monkeypatch.setattr(trails.net, "get", lambda *a, **k: Resp())
    with pytest.raises(trails.TrailsUpstreamError, match="without features"):
        trails.UsfsTrailsLayer().fetch(45.0, 44.9, -110.0, -110.1)


def test_unreadable_tile_raises_not_skipped(monkeypatch):
    monkeypatch.setattr(tiles, "get_tile_files", lambda: ["N10E010.tif"])
    monkeypatch.setattr(tiles, "parse_extent_from_filename", lambda f: (11.0, 10.0, 11.0, 10.0))
    monkeypatch.setattr(tiles, "intersect_bbox", lambda a, b: (11.0, 10.0, 11.0, 10.0))
    monkeypatch.setattr(tiles.io, "imread", _boom)
    with pytest.raises(UnavailableError, match="N10E010.tif"):
        tiles._stitch_tiles((11.0, 10.0, 11.0, 10.0))
