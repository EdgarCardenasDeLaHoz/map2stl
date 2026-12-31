"""POST /api/cities/enhance-heights (routers/cities.py): provider mocked, no network."""
import numpy as np
import pytest

BBOX = {"north": 40.01, "south": 40.0, "east": -75.0, "west": -75.01}


def _buildings():
    ring = [[-75.008, 40.002], [-75.002, 40.002], [-75.002, 40.008], [-75.008, 40.008], [-75.008, 40.002]]
    return {"type": "FeatureCollection", "features": [{
        "type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
        "properties": {"height_m": 10.0, "height_source": "default"}}]}


@pytest.fixture
def provider(monkeypatch):
    from city2stl.height.providers import google_3d as g
    monkeypatch.setattr(g, "get_api_key", lambda: "fake-key")

    class Result:
        raster = np.full((64, 64), 42.0, dtype=np.float32)
        confidence = np.ones((64, 64), dtype=np.float32)

    class FakeProvider:
        def fetch_heights(self, bbox, dim):
            FakeProvider.seen = (bbox, dim)
            return Result()

    monkeypatch.setattr(g, "Google3DProvider", FakeProvider)
    return FakeProvider


def test_happy_path(client, provider):
    r = client.post("/api/cities/enhance-heights", json={**BBOX, "dim": 64, "buildings": _buildings()})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "stats" in body
    feats = body["buildings"]["features"]
    assert len(feats) == 1
    assert feats[0]["properties"]["height_m"] == pytest.approx(42.0)
    assert feats[0]["properties"]["height_source"] == "google3d"
    assert body["stats"]["enhanced"] == 1
    assert provider.seen == ((40.01, 40.0, -75.0, -75.01), (64, 64))


def test_no_api_key_is_400(client, monkeypatch):
    from city2stl.height.providers import google_3d as g
    monkeypatch.setattr(g, "get_api_key", lambda: None)
    r = client.post("/api/cities/enhance-heights", json={**BBOX, "buildings": _buildings()})
    assert r.status_code == 400 and "API key" in r.json()["error"]


def test_missing_buildings_and_empty_cache_is_400(client, provider):
    r = client.post("/api/cities/enhance-heights", json=BBOX)
    assert r.status_code == 400 and "Buildings not found" in r.json()["error"]


def test_bbox_too_large_is_422(client, provider):
    r = client.post("/api/cities/enhance-heights",
                    json={"north": 50, "south": 40, "east": 10, "west": 0, "buildings": _buildings()})
    assert r.status_code == 422


@pytest.mark.parametrize("body", [
    {**BBOX, "dim": 8},
    {**BBOX, "dim": 99999},
    {"north": 1, "south": 0},
    {**BBOX, "dim": "x"},
])
def test_bad_input_is_422(client, provider, body):
    assert client.post("/api/cities/enhance-heights", json=body).status_code == 422


def test_provider_failure_is_500(client, provider, monkeypatch):
    def boom(self, bbox, dim):
        raise RuntimeError("tiles down")
    monkeypatch.setattr(provider, "fetch_heights", boom)
    r = client.post("/api/cities/enhance-heights", json={**BBOX, "buildings": _buildings()})
    assert r.status_code == 500 and "tiles down" in r.json()["error"]
