"""/api/settings/* (routers/settings.py)."""
import pytest


@pytest.fixture
def no_key(monkeypatch):
    import geo2stl.opentopo as ot
    monkeypatch.setattr(ot, "get_api_key", lambda: None)


def test_colormaps(client):
    r = client.get("/api/settings/colormaps")
    assert r.status_code == 200
    cms = r.json()["colormaps"]
    ids = [c["id"] for c in cms]
    assert "terrain" in ids and "viridis" in ids and len(ids) == len(set(ids))
    assert all(c["description"] for c in cms)


def test_projections(client):
    r = client.get("/api/settings/projections")
    assert r.status_code == 200
    ps = r.json()["projections"]
    assert ps and all("id" in p for p in ps)
    assert "cosine" in [p["id"] for p in ps]


def test_datasets(client):
    ds = client.get("/api/settings/datasets").json()["datasets"]
    by_id = {d["id"]: d for d in ds}
    assert {"esa", "copernicus", "gebco"} <= set(by_id)
    assert by_id["gebco"]["requires_auth"] is False
    assert by_id["esa"]["requires_auth"] is True


def test_combined_settings(client):
    d = client.get("/api/settings").json()
    assert set(d) == {"projections", "colormaps", "datasets"}
    assert d["colormaps"] == client.get("/api/settings/colormaps").json()["colormaps"]


def test_default_dem_source_without_key(client, no_key):
    s = client.get("/api/settings/default").json()["settings"]
    assert s["dem"]["dem_source"] == "COP_AWS"
    assert s["projection"]["projection"] == "cosine"
    assert s["cuts"] == {"active": None, "items": []}


def test_default_dem_source_with_key(client, monkeypatch):
    import geo2stl.opentopo as ot
    monkeypatch.setattr(ot, "get_api_key", lambda: "fake-key")
    s = client.get("/api/settings/default").json()["settings"]
    assert s["dem"]["dem_source"] == "SRTMGL1"


def test_default_with_bbox_still_valid(client, no_key):
    r = client.get("/api/settings/default", params={"north": 40, "south": 39.9, "east": -75.1, "west": -75.2})
    assert r.status_code == 200 and r.json()["settings"]["dem"]["dem_source"] == "COP_AWS"


def test_default_bad_param_is_422(client):
    assert client.get("/api/settings/default?north=abc").status_code == 422


def test_default_route_equals_region_defaults(client, no_key):
    from app.server.core.defaults import region_defaults
    assert client.get("/api/settings/default").json()["settings"] == region_defaults()
