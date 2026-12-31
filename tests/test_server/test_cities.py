"""
Tests for the OSM cities endpoint.

POST /api/cities        — fetch building/road/waterway data
GET  /api/cities/cached — check local cache status
POST /api/cities/raster — rasterize OSM features to a DEM-format height map
"""
import gzip
import json
from unittest.mock import patch

import numpy as np

from city2stl.cache_policy import CITY_PIPELINE_VERSION

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _osm_key(bbox, tol=2.0, min_area=20.0):
    """Return the expected cache key for the given bbox and defaults."""
    from app.server.core.storage.cache import osm_cache_key
    return osm_cache_key(
        bbox["north"], bbox["south"], bbox["east"], bbox["west"], tol, min_area
    )


# ---------------------------------------------------------------------------
# GET /api/cities/cached
# ---------------------------------------------------------------------------

class TestCitiesCached:
    # Small bbox (Philadelphia area, ~2 km diagonal)
    BBOX = {"north": 39.960, "south": 39.950, "east": -75.140, "west": -75.170}

    def test_returns_false_when_not_cached(self, client):
        resp = client.get("/api/cities/cached", params=self.BBOX)
        assert resp.status_code == 200
        data = resp.json()
        assert data["cached"] is False
        assert "cache_key" in data

    def test_returns_true_when_cache_file_exists(self, client, tmp_data_dir):
        key = _osm_key(self.BBOX)
        # The new cache stores .json.gz under CACHE_ROOT/osm/
        osm_dir = tmp_data_dir["cache_root"] / "osm"
        osm_dir.mkdir(parents=True, exist_ok=True)
        cache_file = osm_dir / f"{key}.json.gz"
        cache_file.write_bytes(
            gzip.compress(json.dumps(
                {"buildings": {"type": "FeatureCollection", "features": []}}).encode())
        )

        resp = client.get("/api/cities/cached", params=self.BBOX)
        assert resp.json()["cached"] is True
        assert resp.json()["cache_key"] == key

    def test_true_for_other_settings_when_a_finer_entry_exists(self, client, tmp_data_dir):
        from app.server.core.storage.cache import write_osm_cache
        b = self.BBOX
        raw_key = _osm_key(b, 0.0, 0.0)
        write_osm_cache(raw_key, {"buildings": {"type": "FeatureCollection", "features": []}},
                        {**b, "tol": 0.0, "min_area": 0.0})
        # Any coarser settings are derived from the raw entry ...
        resp = client.get("/api/cities/cached", params={**b, "simplify_tolerance": 3.0,
                                                        "min_area": 1200.0})
        assert resp.json()["cached"] is True
        assert resp.json()["source_key"] == raw_key
        assert resp.json()["cache_key"] == _osm_key(b, 3.0, 1200.0)

    def test_false_when_only_a_coarser_entry_exists(self, client, tmp_data_dir):
        from app.server.core.storage.cache import write_osm_cache
        b = self.BBOX
        write_osm_cache(_osm_key(b, 3.0, 1200.0),
                        {"buildings": {"type": "FeatureCollection", "features": []}},
                        {**b, "tol": 3.0, "min_area": 1200.0})
        resp = client.get("/api/cities/cached", params={**b, "simplify_tolerance": 3.0,
                                                        "min_area": 5.0})
        assert resp.json()["cached"] is False


# ---------------------------------------------------------------------------
# POST /api/cities — size guard
# ---------------------------------------------------------------------------

class TestCitiesPostSizeGuard:
    def test_rejects_bbox_larger_than_15km(self, client):
        resp = client.post("/api/cities", json={
            "north": 60.0, "south": 50.0, "east": 30.0, "west": 10.0
        })
        assert resp.status_code == 422
        assert "too large" in resp.json()["error"].lower()

    def test_accepts_small_bbox(self, client, tmp_data_dir):
        """A ~2 km bbox should not be rejected by the size guard."""
        empty_fc = {"type": "FeatureCollection", "features": []}
        mock_result = {"buildings": empty_fc,
                       "roads": empty_fc, "waterways": empty_fc}

        with patch("app.server.core.city.city_data.fetch_osm_data", return_value=mock_result):
            resp = client.post("/api/cities", json={
                "north": 39.960, "south": 39.950, "east": -75.140, "west": -75.170,
                "layers": ["buildings", "roads", "waterways"]
            })
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# POST /api/cities — detail="coarse" tier (F-COMPOSITE2)
# ---------------------------------------------------------------------------

class TestCitiesCoarseDetailTier:
    """Regions between the 15km full-detail cap and 25km coarse cap should
    still return city data — just roads/waterways/large-buildings only, no
    walls or small-building detail. Reproduces the SF bbox (~18km diagonal)
    that previously returned nothing for city/OSM data at all."""

    # ~18.3 km diagonal — between the 15km full cap and 25km coarse cap.
    MID_BBOX = {"north": 37.812, "south": 37.708, "east": -122.353, "west": -122.514}
    # >25km — should be rejected even in coarse mode.
    HUGE_BBOX = {"north": 60.0, "south": 50.0, "east": 30.0, "west": 10.0}

    def test_full_detail_rejects_18km_bbox(self, client):
        """Sanity check: without detail='coarse', the existing 15km cap still applies."""
        resp = client.post("/api/cities", json={**self.MID_BBOX})
        assert resp.status_code == 422

    def test_coarse_detail_accepts_18km_bbox(self, client, tmp_data_dir):
        empty_fc = {"type": "FeatureCollection", "features": []}
        mock_result = {"buildings": empty_fc, "roads": empty_fc, "waterways": empty_fc}

        with patch("app.server.core.city.city_data.fetch_osm_data", return_value=mock_result) as mock_fn:
            resp = client.post("/api/cities", json={**self.MID_BBOX, "detail": "coarse"})
        assert resp.status_code == 200
        assert mock_fn.call_count == 1

    def test_coarse_detail_rejects_beyond_25km(self, client):
        resp = client.post("/api/cities", json={**self.HUGE_BBOX, "detail": "coarse"})
        assert resp.status_code == 422
        assert "too large" in resp.json()["error"].lower()

    def test_coarse_detail_drops_walls_layer(self, client, tmp_data_dir):
        """Coarse tier must never request walls, even if the client asks for them."""
        empty_fc = {"type": "FeatureCollection", "features": []}
        mock_result = {"buildings": empty_fc, "roads": empty_fc, "waterways": empty_fc}

        with patch("app.server.core.city.city_data.fetch_osm_data", return_value=mock_result) as mock_fn:
            client.post("/api/cities", json={
                **self.MID_BBOX, "detail": "coarse",
                "layers": ["buildings", "walls", "roads", "waterways"],
            })
        called_layers = mock_fn.call_args[0][4]
        assert "walls" not in called_layers

    def test_coarse_detail_raises_min_area(self, client, tmp_data_dir):
        """Coarse tier keeps large buildings only (min_area floor), applied on read:
        Overpass is asked for the raw layers, the response is filtered."""
        from app.server.config import COARSE_MIN_BUILDING_AREA_M2
        from app.server.core.city.city_data import RAW_MIN_AREA
        empty_fc = {"type": "FeatureCollection", "features": []}
        mock_result = {"buildings": empty_fc, "roads": empty_fc, "waterways": empty_fc}

        with patch("app.server.core.city.city_data.fetch_osm_data", return_value=mock_result) as mock_fn:
            resp = client.post("/api/cities", json={
                **self.MID_BBOX, "detail": "coarse", "min_area": 5.0,
            })
        assert mock_fn.call_args[0][6] == RAW_MIN_AREA
        assert resp.json()["cache_key"] == _osm_key(self.MID_BBOX, 0.5, COARSE_MIN_BUILDING_AREA_M2)

    def test_full_and_coarse_use_different_cache_entries(self, client, tmp_data_dir):
        """A bbox under 15km could be requested in either tier — the two
        results must not collide in cache (different min_area -> different key)."""
        empty_fc = {"type": "FeatureCollection", "features": []}
        small_bbox = {"north": 39.960, "south": 39.950, "east": -75.140, "west": -75.170}
        # One road, so the answer is not all-empty: all-empty answers are never cached.
        road_fc = {"type": "FeatureCollection", "features": [{
            "type": "Feature", "properties": {"highway": "residential"},
            "geometry": {"type": "LineString", "coordinates": [[-75.16, 39.955], [-75.15, 39.955]]}}]}
        mock_result = {"buildings": empty_fc, "roads": road_fc, "waterways": empty_fc}

        with patch("app.server.core.city.city_data.fetch_osm_data", return_value=mock_result) as mock_fn:
            coarse_resp = client.post("/api/cities", json={**small_bbox, "detail": "coarse"})
            full_resp = client.post("/api/cities", json={**small_bbox, "detail": "full"})
            coarse_again = client.post("/api/cities", json={**small_bbox, "detail": "coarse"})

        # One raw fetch serves both tiers (derived on read, each under its own key).
        assert mock_fn.call_count == 1
        assert full_resp.json()["cache_key"] != coarse_resp.json()["cache_key"]
        assert coarse_again.json()["cache_key"] == coarse_resp.json()["cache_key"]


# ---------------------------------------------------------------------------
# POST /api/cities — caching behaviour
# ---------------------------------------------------------------------------

class TestCitiesPostCaching:
    SMALL_BBOX = {"north": 39.960, "south": 39.950,
                  "east": -75.140, "west": -75.170}
    LAYERS = ["buildings", "roads", "waterways"]

    def test_result_is_cached_after_first_request(self, client, tmp_data_dir):
        empty_fc = {"type": "FeatureCollection", "features": []}
        # One road, so the answer is not all-empty: all-empty answers are never cached.
        road_fc = {"type": "FeatureCollection", "features": [{
            "type": "Feature", "properties": {"highway": "residential"},
            "geometry": {"type": "LineString", "coordinates": [[-75.16, 39.955], [-75.15, 39.955]]}}]}
        mock_result = {"buildings": empty_fc,
                       "roads": road_fc, "waterways": empty_fc}

        with patch("app.server.core.city.city_data.fetch_osm_data", return_value=mock_result) as mock_fn:
            client.post("/api/cities",
                        json={**self.SMALL_BBOX, "layers": self.LAYERS})
            assert mock_fn.call_count == 1

            # Second request should be served from cache — fetch_osm_data NOT called again
            client.post("/api/cities",
                        json={**self.SMALL_BBOX, "layers": self.LAYERS})
            assert mock_fn.call_count == 1  # Still 1

    def test_response_includes_cache_key_and_diagonal(self, client, tmp_data_dir):
        empty_fc = {"type": "FeatureCollection", "features": []}
        mock_result = {"buildings": empty_fc,
                       "roads": empty_fc, "waterways": empty_fc}

        with patch("app.server.core.city.city_data.fetch_osm_data", return_value=mock_result):
            resp = client.post(
                "/api/cities", json={**self.SMALL_BBOX, "layers": self.LAYERS})

        body = resp.json()
        assert "cache_key" in body
        assert "diagonal_km" in body
        assert body["diagonal_km"] < 15

    def test_response_structure_has_expected_geojson_layers(self, client, tmp_data_dir):
        empty_fc = {"type": "FeatureCollection", "features": []}
        mock_result = {"buildings": empty_fc,
                       "roads": empty_fc, "waterways": empty_fc}

        with patch("app.server.core.city.city_data.fetch_osm_data", return_value=mock_result):
            resp = client.post(
                "/api/cities", json={**self.SMALL_BBOX, "layers": self.LAYERS})

        body = resp.json()
        for layer in self.LAYERS:
            assert layer in body
            assert body[layer]["type"] == "FeatureCollection"

    def test_osmnx_not_installed_returns_500(self, client, tmp_data_dir):
        def raise_runtime(*args, **kwargs):
            raise RuntimeError("osmnx is not installed")

        with patch("app.server.core.city.city_data.fetch_osm_data", side_effect=raise_runtime):
            resp = client.post(
                "/api/cities", json={**self.SMALL_BBOX, "layers": self.LAYERS})
        assert resp.status_code == 500
        assert "OSM fetch failed" in resp.json()["error"]

    def test_stale_cached_payload_is_ignored_and_refetched(self, client, tmp_data_dir):
        key = _osm_key(self.SMALL_BBOX, tol=0.5, min_area=5.0)
        osm_dir = tmp_data_dir["cache_root"] / "osm"
        osm_dir.mkdir(parents=True, exist_ok=True)

        stale_payload = {
            "buildings": {
                "type": "FeatureCollection",
                "features": [{
                    "type": "Feature",
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [[
                            [-75.170, 39.950],
                            [-75.168, 39.950],
                            [-75.168, 39.952],
                            [-75.170, 39.952],
                            [-75.170, 39.950],
                        ]],
                    },
                    "properties": {"height_m": 10.0},
                }],
            },
            "roads": {"type": "FeatureCollection", "features": []},
            "waterways": {"type": "FeatureCollection", "features": []},
            "cache_key": key,
            "diagonal_km": 1.2,
        }
        cache_file = osm_dir / f"{key}.json.gz"
        cache_file.write_bytes(gzip.compress(json.dumps(stale_payload).encode()))

        fresh_payload = {
            "buildings": {
                "type": "FeatureCollection",
                "features": [{
                    "type": "Feature",
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [[
                            [-75.170, 39.950],
                            [-75.168, 39.950],
                            [-75.168, 39.952],
                            [-75.170, 39.952],
                            [-75.170, 39.950],
                        ]],
                    },
                    "properties": {
                        "height_m": 12.0,
                        "height_source": "default",
                        "building:part": "yes",
                    },
                }],
            },
            "roads": {"type": "FeatureCollection", "features": []},
            "waterways": {"type": "FeatureCollection", "features": []},
            "city_pipeline_version": CITY_PIPELINE_VERSION,
        }

        with patch("app.server.core.city.city_data.fetch_osm_data", return_value=fresh_payload) as mock_fn:
            resp = client.post("/api/cities", json={**self.SMALL_BBOX, "layers": self.LAYERS})

        assert resp.status_code == 200
        assert mock_fn.call_count == 1
        body = resp.json()
        props = body["buildings"]["features"][0]["properties"]
        assert props["height_source"] == "default"
        assert props["building:part"] == "yes"


# ---------------------------------------------------------------------------
# POST /api/cities/raster
# ---------------------------------------------------------------------------

EMPTY_FC = {"type": "FeatureCollection", "features": []}
SMALL_BBOX = {"north": 39.960, "south": 39.950,
              "east": -75.140, "west": -75.170}


def _values(body) -> list[float]:
    """The raster's values, decoded from ``values_b64`` (docs/issues.md §0f)."""
    import base64

    return np.frombuffer(base64.b64decode(body["values_b64"]), dtype="<f4").tolist()


class TestCityRaster:
    """POST /api/cities/raster — rasterize OSM features to a DEM-format height map."""

    def _payload(self, dim=10, buildings=None, roads=None, waterways=None):
        return {
            **SMALL_BBOX,
            "dim": dim,
            "buildings":  buildings or EMPTY_FC,
            "roads":      roads or EMPTY_FC,
            "waterways":  waterways or EMPTY_FC,
        }

    def test_returns_200_with_empty_features(self, client, tmp_data_dir):
        resp = client.post("/api/cities/raster", json=self._payload())
        assert resp.status_code == 200

    def test_response_has_dem_format_fields(self, client, tmp_data_dir):
        resp = client.post("/api/cities/raster", json=self._payload())
        body = resp.json()
        for key in ("values_b64", "width", "height", "vmin", "vmax", "bbox"):
            assert key in body, f"Missing field: {key}"

    def test_dimensions_match_dim_param(self, client, tmp_data_dir):
        """dim is the longest side after projection (user decision 2026-10-13):
        the raster lands on the DEM's grid, projected_shape, not a dim x dim square."""
        from geo2stl.projections import projected_shape

        dim = 12
        resp = client.post("/api/cities/raster", json=self._payload(dim=dim))
        body = resp.json()
        b = SMALL_BBOX
        h, w = projected_shape((b["north"], b["south"], b["east"], b["west"]), "none", dim)
        assert (body["height"], body["width"]) == (h, w)
        assert max(h, w) == dim
        assert len(_values(body)) == h * w

    def test_empty_features_produce_zero_values(self, client, tmp_data_dir):
        resp = client.post("/api/cities/raster", json=self._payload())
        body = resp.json()
        assert all(v == 0.0 for v in _values(body))

    def test_building_feature_raises_nonzero_values(self, client, tmp_data_dir):
        """A building covering the full bbox should produce nonzero height values."""
        building_fc = {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[
                        [-75.170, 39.950], [-75.140, 39.950],
                        [-75.140, 39.960], [-75.170, 39.960],
                        [-75.170, 39.950],
                    ]]
                },
                "properties": {"height_m": 10.0}
            }]
        }
        resp = client.post("/api/cities/raster",
                           json=self._payload(dim=10, buildings=building_fc))
        body = resp.json()
        assert any(v > 0 for v in _values(body))

    def test_cache_hit_returns_same_values(self, client, tmp_data_dir):
        """Two identical requests should return identical results (cache hit on second)."""
        payload = self._payload(dim=10)
        r1 = client.post("/api/cities/raster", json=payload).json()
        r2 = client.post("/api/cities/raster", json=payload).json()
        assert _values(r1) == _values(r2)

    def test_multipolygon_building_rasterizes_all_parts(self, client, tmp_data_dir):
        """A MultiPolygon footprint should burn all constituent polygons into the raster."""
        building_fc = {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "geometry": {
                    "type": "MultiPolygon",
                    "coordinates": [
                        [[
                            [-75.1695, 39.9505],
                            [-75.1665, 39.9505],
                            [-75.1665, 39.9535],
                            [-75.1695, 39.9535],
                            [-75.1695, 39.9505],
                        ]],
                        [[
                            [-75.1435, 39.9565],
                            [-75.1405, 39.9565],
                            [-75.1405, 39.9595],
                            [-75.1435, 39.9595],
                            [-75.1435, 39.9565],
                        ]],
                    ],
                },
                "properties": {"height_m": 8.0},
            }],
        }

        dim = 40
        resp = client.post("/api/cities/raster",
                           json=self._payload(dim=dim, buildings=building_fc))
        assert resp.status_code == 200
        body = resp.json()
        h, w = body["height"], body["width"]
        arr = np.array(_values(body), dtype=np.float32).reshape(h, w)

        # One polygon in SW-ish area and one in NE-ish area should both appear as raised cells.
        sw_nonzero = np.count_nonzero(arr[h // 2:, : w // 2] > 0)
        ne_nonzero = np.count_nonzero(arr[: h // 2, w // 2:] > 0)
        assert sw_nonzero > 0
        assert ne_nonzero > 0

    def test_projection_non_finite_values_are_sanitized(self, client, tmp_data_dir):
        """Projected raster with NaN/Inf should be JSON-safe and return 200."""
        payload = self._payload(dim=10)
        payload["projection"] = "cosine"
        payload["clip_valid_region"] = False

        bad_grid = np.arange(100, dtype=np.float32).reshape(10, 10)
        bad_grid[0, 1] = np.nan
        bad_grid[3, 7] = np.inf
        bad_grid[5, 2] = -np.inf

        with patch("geo2stl.projections.project_grid", return_value=bad_grid):
            resp = client.post("/api/cities/raster", json=payload)

        assert resp.status_code == 200
        body = resp.json()
        assert len(_values(body)) == 100
        assert all(np.isfinite(v) for v in _values(body))
        assert np.isfinite(body["vmin"])
        assert np.isfinite(body["vmax"])
